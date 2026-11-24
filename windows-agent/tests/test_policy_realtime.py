"""In-process policy commit and protocol fixture. No live API or Windows actions."""

from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import threading
import time

from websocket import WebSocketTimeoutException

from ogk_agent.cache import Cache
from ogk_agent.config import Config
from ogk_agent.realtime import CommandRealtime
from ogk_agent.runtime import AgentRuntime
from test_runtime_recovery import CHILD, DEVICE, PUBLIC, SID, policy_broadcast, policy_join, realtime_join, realtime_system, signed_policy


class PolicyRealtimeWorkerTests(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.cache = Cache(directory / "cache.sqlite3", bytes(range(32)))
        self.addCleanup(self.cache.close)
        self.envelopes = {version: signed_policy(version) for version in range(1, 5)}
        self.cache.set_many({
            "credentials": {"device_id": DEVICE, "child_id": CHILD, "policy_public_key": PUBLIC,
                            "access_token": "fixture-access", "expires_at": time.time() + 900},
            "policy_envelope": self.envelopes[1], "policy_version": 1, "generation": 0,
        })
        self.config = Config("http://127.0.0.1:54321", "public", SID, insecure_local=True)
        self.server_version = 1
        self.transport = Mock(
            purge_status=Mock(return_value=None),
            heartbeat=Mock(side_effect=lambda *_: {"generation": 0, "policy_version": self.server_version, "commands": []}),
            policy=Mock(side_effect=lambda: self.envelopes[self.server_version]),
            request=Mock(return_value={}),
        )
        self.runtime = AgentRuntime(self.config, self.cache, self.transport, directory)

    def test_policy_broadcast_interrupts_heartbeat_wait_and_applies_signed_revisions(self):
        realtime = CommandRealtime(self.config, self.cache, self.runtime.wake)
        frames = Queue()
        frames.put(json.dumps(policy_join()))
        frames.put(json.dumps(realtime_join()))
        frames.put(json.dumps(realtime_system()))

        def receive():
            try:
                return frames.get(timeout=.25)
            except Empty:
                raise WebSocketTimeoutException() from None

        connection = Mock(recv=Mock(side_effect=receive), close=Mock(side_effect=lambda: frames.put("")))
        parked = Queue()
        applied = Queue()
        runtime_wait = self.runtime.wake.wait
        install = self.runtime._install_policy

        def wait(timeout):
            if timeout >= 10:
                parked.put(timeout)
            return runtime_wait(timeout)

        def apply(envelope, minimum_version=0):
            result = install(envelope, minimum_version)
            applied.put((self.runtime.policy.version, time.perf_counter()))
            return result

        latency_ms = []
        with (patch.object(realtime, "_connect", return_value=connection),
              patch.object(self.runtime.wake, "wait", side_effect=wait),
              patch.object(self.runtime, "_install_policy", side_effect=apply)):
            realtime.start()
            deadline = time.monotonic() + 3
            while not realtime.connected and time.monotonic() < deadline:
                time.sleep(.005)
            sync = threading.Thread(target=self.runtime._sync, daemon=True)
            sync.start()
            try:
                self.assertTrue(realtime.connected)
                for version in range(2, 5):
                    self.assertGreaterEqual(parked.get(timeout=3), 10)
                    self.server_version = version
                    commit_time = time.perf_counter()
                    # The unsigned message intentionally lies about its policy
                    # version. Only the API response is used or persisted.
                    frames.put(json.dumps(policy_broadcast(version=1_000_000)))
                    actual, applied_at = applied.get(timeout=3)
                    self.assertEqual(actual, version)
                    self.assertEqual(self.cache.get("policy_version"), version)
                    latency_ms.append(round((applied_at - commit_time) * 1000, 2))
                self.assertEqual(self.transport.policy.call_count, 3)
            finally:
                realtime.close()
                self.runtime.stopped.set()
                self.runtime.wake.set()
                sync.join(timeout=3)
        self.assertFalse(sync.is_alive())
        print("Policy latency fixture (commit to verified apply, ms):", latency_ms)

    def test_heartbeat_applies_signed_policy_with_no_realtime(self):
        waits = []

        def wait(timeout):
            waits.append(timeout)
            if len(waits) == 2:
                self.server_version = 2
            elif len(waits) == 3:
                self.runtime.stopped.set()

        with (patch("ogk_agent.runtime.time.monotonic", return_value=100),
              patch.object(self.runtime.wake, "wait", side_effect=wait)):
            self.runtime._sync()
        self.assertEqual(waits, [0, 60, 60])
        self.assertEqual(self.cache.get("policy_version"), 2)
        self.transport.policy.assert_called_once_with()

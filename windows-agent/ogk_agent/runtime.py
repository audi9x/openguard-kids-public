"""Service orchestration. Windows interaction stays in the visible user-session helper."""

from collections import deque
from datetime import datetime, timezone
from urllib.parse import urlsplit
import logging
import queue
import re
import threading
import time
import uuid
from cryptography.exceptions import InvalidSignature

from .client import ApiError
from .counter import ScreenCounter
from .dns import DNSProxy, Resolver
from .ipc import PipeServer
from .policy import hostname, make_event, timestamp, verify_policy
from .realtime import CommandRealtime
from .windows import DNSAdapters, ProcessMonitor

log = logging.getLogger("openguard")


class AgentRuntime:
    def __init__(self, config, cache, client, data_dir):
        self.config, self.cache, self.client = config, cache, client
        self.data_dir = data_dir
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.state_lock = threading.RLock()
        self.notices = deque(maxlen=50)
        self.notice_history = deque(maxlen=50)
        self.notice_times = {}
        self.acknowledgments = queue.Queue()
        self.session = {"idle_seconds": 301.0, "locked": True, "foreground_pid": 0}
        self.last_pulse = 0.0
        self.companion_pid = None
        self.online = False
        self.last_sync = cache.get("last_sync")
        self.network_error = None
        self.desired_locked = bool(cache.get("desired_locked", False))
        self.pending_locks = {}
        self.worker = None
        self.dns = None
        self.pipe = None
        self.realtime = None
        self.credentials = cache.get("credentials")
        if not self.credentials:
            raise RuntimeError("Enroll the agent before running it.")
        self.generation = int(cache.get("generation", 0))
        self.recovery_only = bool(cache.get("purge_pending", False))
        self.policy = None
        self.counter = None
        self.monitor = None
        if self.recovery_only:
            if not self.credentials.get("device_id") or not self.credentials.get("purge_token"):
                raise RuntimeError("Incomplete deletion-recovery credentials; management stays disabled.")
        else:
            envelope = cache.get("policy_envelope")
            self.policy = verify_policy(
                envelope, self.credentials["policy_public_key"], self.credentials["child_id"],
                int(cache.get("policy_version", 0)),
            )
            self.counter = ScreenCounter(self.policy, datetime.now(timezone.utc), time.monotonic(), cache.get("counter"))
            self.monitor = ProcessMonitor(config.child_sid)
        self.app_seconds = cache.get("app_seconds", {})
        self.unreported_app_seconds = {}
        self.adapters = DNSAdapters(data_dir / "dns-adapters.json")
        self.enforcement_ready = False
        self.purged = False
        self._last_report = time.monotonic()
        self._last_retention = 0.0
        self._clock_rollback_announced = False

    def actor(self):
        return (self.policy.payload.get("actor_name") if self.policy else None) or "Phụ huynh của con"

    def notice(self, title, message, key=None):
        with self.state_lock:
            key = key or title + message
            if time.monotonic() - self.notice_times.get(key, -1000) < 30:
                return
            self.notice_times[key] = time.monotonic()
            value = {"id": str(uuid.uuid4()), "title": title, "message": message,
                     "created_at": datetime.now(timezone.utc).isoformat()}
            self.notices.append(value)
            self.notice_history.append(value)
            if len(self.notice_times) > 200:
                self.notice_times = {key: time.monotonic()}

    def event(self, kind, subject, duration=0):
        if self.recovery_only:
            return
        self.cache.enqueue(make_event(
            self.credentials["device_id"], self.credentials["child_id"],
            self.policy.policy_id, kind, subject, int(duration),
            at=self.counter.trusted_now(),
        ), self.generation)

    def dns_query(self, name, allowed, reason):
        if not self.management_allowed():
            return
        self.event("domain_query" if allowed else "blocked_domain", name)
        if not allowed:
            self.notice("Website đang được giới hạn", f"{reason}\nNgười đặt quy tắc: {self.actor()}.", key="dns:" + name)

    def management_allowed(self):
        return (not self.recovery_only and self.last_pulse > 0 and time.monotonic() - self.last_pulse <= 5
                and self.enforcement_ready and not self.cache.get("purge_pending", False))

    def _install_policy(self, envelope):
        policy = verify_policy(envelope, self.credentials["policy_public_key"],
                               self.credentials["child_id"], self.policy.version)
        if policy.version == self.policy.version and envelope["payload"] != self.policy.envelope["payload"]:
            raise ValueError("A policy revision cannot replace different signed bytes at the same version.")
        with self.state_lock:
            self.cache.set_many({"policy_envelope": envelope, "policy_version": policy.version})
            self.policy = policy
            self.counter.policy = policy

    def _snapshot(self):
        with self.state_lock:
            now = self.counter.trusted_now() if self.counter else datetime.now(timezone.utc)
            quota = int(self.counter.effective_quota(now)) if self.counter else 0
            return {
                "device_id": self.credentials["device_id"], "child_id": self.credentials.get("child_id"),
                "device_name": self.cache.get("device_name", "Thiết bị này"),
                "used_seconds": int(self.counter.used_seconds) if self.counter else 0,
                "remaining_seconds": max(0, quota - int(self.counter.used_seconds)) if self.counter else 0,
                "effective_limit_seconds": quota, "policy_version": self.policy.version if self.policy else 0,
                "locked": bool(self.session["locked"]), "desired_locked": self.desired_locked,
                "online": self.online, "last_sync": self.last_sync, "network_error": self.network_error,
                "actor": self.actor(), "policy_expired": self.policy.expired(now) if self.policy else False,
                "management_active": self.management_allowed(), "purge_pending": self.recovery_only or self.cache.get("purge_pending", False),
                "generation": self.generation,
                "grace_remaining_seconds": (max(0, self.counter.grace_deadline - time.monotonic())
                                            if self.counter and self.counter.grace_deadline is not None else None),
                "notice_history": list(self.notice_history),
                "queued_request_count": len(self.cache.queued_requests(include_failed=False)),
            }

    def ipc(self, message):
        if not isinstance(message, dict):
            raise ValueError("IPC messages must be objects.")
        operation = message.get("op")
        if operation == "pulse":
            from .windows import validate_companion_process
            peer_pid = message.get("_ipc_pid")
            if (type(peer_pid) is not int or peer_pid <= 0
                    or message.get("_ipc_sid") != self.config.child_sid
                    or not validate_companion_process(peer_pid, self.config.child_sid)):
                raise PermissionError("A pulse must come from the protected visible companion process.")
            idle = message.get("idle_seconds")
            pid = message.get("foreground_pid")
            if type(idle) not in (int, float) or not 0 <= idle <= 31_536_000 or type(pid) is not int or pid < 0:
                raise ValueError("Invalid session observation.")
            if type(message.get("locked")) is not bool or type(message.get("icon_visible")) is not bool:
                raise ValueError("Invalid session status.")
            with self.state_lock:
                self.companion_pid = peer_pid
                self.session = {"idle_seconds": float(idle), "locked": message["locked"], "foreground_pid": pid}
                self.last_pulse = time.monotonic() if message["icon_visible"] else 0
                notices = list(self.notices)
                self.notices.clear()
                value = self._snapshot()
                value["notices"] = notices
                value["lock_required"] = self.management_allowed() and (self.desired_locked or bool(self.pending_locks))
                return value
        if operation == "status":
            return self._snapshot()
        if operation == "request":
            if self.recovery_only:
                raise RuntimeError("Dữ liệu đang được xóa; không nhận yêu cầu mới.")
            value = self._request_payload(message.get("request"))
            record = self._local_request(self.cache.enqueue_request(value))
            self.wake.set()
            try:
                return self._deliver_request(record)
            except (OSError, RuntimeError, ValueError):
                # The stable ID and encrypted payload remain durable. A caller
                # receives an explicit queued status instead of invented delivery.
                return next((self._local_request(item) for item in self.cache.queued_requests() if item["id"] == record["id"]), record)
        if operation == "requests":
            cached = self.cache.get("child_requests") or {"requests": []}
            queued = [self._local_request(item) for item in self.cache.queued_requests()]
            pending_ids = {item["id"] for item in queued}
            records = [*queued, *(item for item in cached.get("requests", []) if item["id"] not in pending_ids)]
            return {"data": {"requests": records}, "last_sync": self.last_sync, "online": self.online}
        if operation in {"reports", "audit"}:
            return {"data": self.cache.get("child_" + operation), "last_sync": self.last_sync, "online": self.online}
        if operation == "rules":
            return {"document": self.policy.document if self.policy else None,
                    "actor": self.actor(), "version": self.policy.version if self.policy else 0}
        raise ValueError("Unknown IPC operation.")

    def _local_request(self, value):
        return {**value, "child_id": self.credentials.get("child_id"),
                "device_id": self.credentials["device_id"], "decided_at": None}

    def _request_payload(self, value):
        if not isinstance(value, dict) or value.get("kind") not in {"time", "app", "website"}:
            raise ValueError("Invalid request.")
        kind = value["kind"]
        result = {"kind": kind}
        if kind == "time":
            if type(value.get("minutes")) is not int or value["minutes"] not in (15, 30):
                raise ValueError("Chọn thêm 15 hoặc 30 phút.")
            result["minutes"] = value["minutes"]
        elif kind == "app":
            app_id = value.get("app_id", value.get("appId"))
            if not isinstance(app_id, str) or not any(app["id"] == app_id for app in self.policy.document["apps"]):
                raise ValueError("Ứng dụng không thuộc chính sách hiện tại.")
            result["app_id"] = app_id
        else:
            result["website"] = hostname(value.get("website"))
        if value.get("note"):
            note = value["note"]
            if not isinstance(note, str) or not 1 <= len(note.strip()) <= 160:
                raise ValueError("Lời nhắn cần từ 1 đến 160 ký tự.")
            result["note"] = note.strip()
        return result

    def _deliver_request(self, record):
        payload = {key: record[key] for key in ("id", "kind", "minutes", "app_id", "website", "note") if key in record}
        try:
            accepted = self.client.request("POST", "device/requests", payload)
        except ApiError as error:
            if error.status in (400, 403, 404, 409, 410, 422):
                code = error.body.get("error", {}).get("code", "request_rejected") if isinstance(error.body, dict) else "request_rejected"
                code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,60}", code) else "request_rejected"
                self.cache.fail_request(record["id"], code)
                self.notice("Yêu cầu chưa được chấp nhận", "Máy chủ từ chối yêu cầu. Con có thể xem trạng thái và gửi lại sau khi kiểm tra quy tắc.")
            raise
        if not isinstance(accepted, dict) or accepted.get("id") != record["id"]:
            raise ValueError("The server did not acknowledge the stable child-request ID.")
        self.cache.acknowledge_request(record["id"])
        self.notice("Đã gửi đến phụ huynh", "Yêu cầu đã được máy chủ ghi nhận.")
        return accepted

    def _command(self, command):
        command_id = command["id"]
        known = self.cache.command(command_id)
        if known and known["status"] in {"executed", "failed"}:
            self.acknowledgments.put((command_id, known["status"], known["result"]))
            return
        if timestamp(command["expires_at"]) <= datetime.now(timezone.utc):
            self.cache.save_command(command_id, "failed", "Lệnh đã hết hạn.")
            self.acknowledgments.put((command_id, "failed", "Lệnh đã hết hạn."))
            return
        self.cache.save_command(command_id, "received", "")
        self.acknowledgments.put((command_id, "received", ""))
        kind = command["kind"]
        with self.state_lock:
            if kind == "grant_time":
                previous = self.counter.snapshot()
                self.counter.grant(command["payload"]["minutes"])
                result = "Đã cộng thời gian vào hạn mức hôm nay."
                try:
                    self.cache.complete_command(command_id, result, {"counter": self.counter.snapshot()})
                except BaseException:
                    self.counter = ScreenCounter(self.policy, datetime.now(timezone.utc), time.monotonic(), previous)
                    raise
                self.event("override_granted", "Thêm thời gian")
                self.notice("Con có thêm thời gian", f"{self.actor()} đã cho con thêm {command['payload']['minutes']} phút.")
            elif kind == "unlock":
                self.desired_locked = False
                self.pending_locks.clear()
                result = "Đã bỏ yêu cầu khóa của OpenGuard. Người dùng đăng nhập Windows bình thường để trở lại desktop."
                self.cache.complete_command(command_id, result, {"desired_locked": False})
                self.notice("Phụ huynh đã cho phép tiếp tục", result)
            elif kind == "lock":
                if not self.management_allowed():
                    result = "Chưa có Tray hiển thị trong phiên trẻ. Không thực hiện khóa ngầm."
                    self.cache.save_command(command_id, "failed", result)
                    self.acknowledgments.put((command_id, "failed", result))
                    return
                self.desired_locked = True
                self.cache.set("desired_locked", True)
                self.pending_locks[command_id] = time.monotonic() + 4
                self.notice("Máy tính cần nghỉ", f"{self.actor()} đã gửi yêu cầu khóa máy. Chức năng khẩn cấp của Windows vẫn khả dụng.")
                return
            elif kind == "purge":
                self._begin_purge(int(command["payload"]["generation"]))
                return
            else:
                result = "Loại lệnh chưa được hỗ trợ."
                self.cache.save_command(command_id, "failed", result)
                self.acknowledgments.put((command_id, "failed", result))
                return
        self.acknowledgments.put((command_id, "executed", result))

    def _begin_purge(self, generation):
        with self.state_lock:
            self.generation = generation
            self.recovery_only = True
            self.enforcement_ready = False
            self.desired_locked = False
            self.pending_locks.clear()
        with self.state_lock:
            self.cache.begin_purge(generation)
            self.credentials = self.cache.get("credentials")
            self.policy = self.counter = self.monitor = None
            self.app_seconds.clear()
            self.unreported_app_seconds.clear()
            self.notices.clear()
            self.notice_history.clear()
        self.adapters.restore()
        if self.realtime:
            self.realtime.close()
            self.realtime = None

    def _sync(self):
        failures = 0
        next_heartbeat = 0.0
        while not self.stopped.is_set():
            remaining = max(0, next_heartbeat - time.monotonic())
            self.wake.wait(min(remaining, 60))
            self.wake.clear()
            if self.stopped.is_set():
                break
            try:
                if self.cache.get("purge_pending", False):
                    # A restarted recovery-only process must restore any saved
                    # adapter configuration before declaring erasure complete.
                    self.adapters.restore()
                    response = self.client.purge_acknowledge(self.generation)
                    if not response.get("purged"):
                        raise ValueError("Deletion has not been acknowledged.")
                    self.cache.finish_purge()
                    self.purged = True
                    self.notice("Đã xóa dữ liệu", "Dữ liệu cục bộ đã được xóa theo yêu cầu của phụ huynh.")
                    self.stopped.set()
                    return
                purge_status = self.client.purge_status()
                if purge_status and (purge_status.get("purge_required") or purge_status.get("revoked")):
                    self._begin_purge(int(purge_status["generation"]))
                    continue
                snapshot = self._snapshot()
                response = self.client.heartbeat(
                    snapshot["used_seconds"], self.policy.version, self.generation, snapshot["locked"],
                    snapshot["effective_limit_seconds"],
                )
                if response.get("purge_required"):
                    self._begin_purge(int(response["generation"]))
                    continue
                if int(response["generation"]) != self.generation:
                    raise ValueError("Server data generation differs from the enrolled cache.")
                if int(response["policy_version"]) > self.policy.version:
                    self._install_policy(self.client.policy())
                    self.notice("Quy tắc vừa được cập nhật", f"Con có thể xem các thay đổi của {self.actor()} trong Lịch sử.")
                for command in response.get("commands", []):
                    self._command(command)
                while not self.acknowledgments.empty():
                    item = self.acknowledgments.queue[0]
                    self.client.acknowledge(*item)
                    self.acknowledgments.get_nowait()
                for item in self.cache.queued_requests(limit=4, include_failed=False):
                    try:
                        self._deliver_request(item)
                    except ApiError as error:
                        if error.status not in (400, 403, 404, 409, 410, 422):
                            raise
                for _ in range(4):
                    batch = self.cache.batch(self.generation)
                    if not batch:
                        break
                    self.client.upload(batch)
                for endpoint in ("reports", "audit", "requests"):
                    received = self.client.request("GET", "device/" + endpoint)
                    if endpoint == "requests":
                        previous = self.cache.get("child_requests") or {"requests": []}
                        old = {item["id"]: item for item in previous.get("requests", [])}
                        for item in received.get("requests", []):
                            if (item["status"] in ("approved", "rejected")
                                    and old.get(item["id"], {}).get("status") != item["status"]):
                                decision = "đồng ý" if item["status"] == "approved" else "chưa đồng ý"
                                self.notice("Phụ huynh đã phản hồi", f"{self.actor()} {decision} với yêu cầu của con.", key="request:" + item["id"])
                    self.cache.set("child_" + endpoint, received)
                self.online = True
                self.network_error = None
                self.last_sync = datetime.now(timezone.utc).isoformat()
                self.cache.set("last_sync", self.last_sync)
                failures = 0
                next_heartbeat = time.monotonic() + 60
            except (OSError, ValueError, ApiError, RuntimeError, KeyError, TypeError, InvalidSignature) as error:
                self.online = False
                self.network_error = type(error).__name__
                failures += 1
                next_heartbeat = time.monotonic() + min(60, 2 ** min(failures, 6))
                log.warning("Cloud synchronization failed (%s). Cached policy and events are retained.", type(error).__name__)

    def _block_app(self, rule, entry):
        if not self.management_allowed() or self.policy.expired(self.counter.trusted_now()):
            return False
        used = self.app_seconds.get(rule["id"], 0)
        schedule = rule.get("schedule", {})
        local = self.counter._local(self.counter.trusted_now())
        clock = local.strftime("%H:%M")
        outside = rule.get("scheduleEnabled", False) and not schedule.get("start", "00:00") <= clock < schedule.get("end", "24:00")
        blocked = not rule["allowed"] or outside or used >= rule["limitMinutes"] * 60
        if blocked:
            reason = "Ứng dụng thuộc danh sách giới hạn" if not rule["allowed"] else "Ứng dụng ngoài khung giờ hoặc đã hết thời lượng"
            self.event("blocked_app", rule["name"])
            self.notice("Ứng dụng cần nghỉ", f"{rule['name']}: {reason}. Người đặt quy tắc: {self.actor()}.", key="app:" + rule["id"])
        return blocked

    def tick(self):
        with self.state_lock:
            if self.recovery_only or self.cache.get("purge_pending", False):
                return
            now, monotonic = datetime.now(timezone.utc), time.monotonic()
            allowed = self.management_allowed()
            if not allowed and self.enforcement_ready:
                self.enforcement_ready = False
                self.adapters.restore()
                self.notice("Đang chờ biểu tượng đồng hành", "Quản lý thiết bị được dừng khi không có Tray hiển thị.")
            old_day = self.counter.day
            observation = self.counter.tick(now, monotonic, self.session["idle_seconds"], self.session["locked"], allowed)
            if old_day != self.counter.day:
                self.app_seconds = {}
            if observation.clock_rollback:
                if not self._clock_rollback_announced:
                    log.warning("System clock rollback detected. Monotonic quota accounting remains active.")
                    self.event("quota_warning", "Đồng hồ hệ thống bị điều chỉnh")
                    self.notice("Đồng hồ đã thay đổi", "Thời gian còn lại không tăng khi đồng hồ Windows bị chỉnh lùi.")
                    self._clock_rollback_announced = True
            else:
                self._clock_rollback_announced = False
            for minute in observation.warnings:
                self.event("quota_warning", f"Còn {minute} phút")
                self.notice("Sắp đến giờ nghỉ", f"Con còn {minute} phút. Nhớ lưu bài trước khi hết giờ nhé.")
            if observation.must_lock and not self.session["locked"]:
                self.pending_locks.setdefault("quota", monotonic + 4)
                self.notice("Đã đến giờ nghỉ", f"{observation.reason} Người đặt quy tắc: {self.actor()}.")
            for command_id, deadline in list(self.pending_locks.items()):
                if self.session["locked"]:
                    self.event("locked", "Khóa theo quy tắc")
                    if command_id != "quota":
                        result = "Tray đã xác nhận phiên Windows ở trạng thái khóa."
                        self.cache.complete_command(command_id, result, {"desired_locked": self.desired_locked})
                        self.acknowledgments.put((command_id, "executed", result))
                    del self.pending_locks[command_id]
                    self.wake.set()
                elif monotonic >= deadline:
                    if command_id != "quota":
                        result = "Không xác nhận được trạng thái khóa Windows trong thời hạn."
                        self.cache.save_command(command_id, "failed", result)
                        self.acknowledgments.put((command_id, "failed", result))
                        self.desired_locked = False
                        self.cache.set("desired_locked", False)
                    del self.pending_locks[command_id]
                    self.wake.set()
            if allowed:
                before = {pid: entry["seconds"] for pid, entry in self.monitor.running.items()}
                started, _ = self.monitor.sample(self.policy.document["apps"], self.session["foreground_pid"], observation.charged_seconds, self._block_app)
                for entry in started:
                    self.event("app_start", entry["name"])
                for pid, entry in self.monitor.running.items():
                    seconds = max(0, entry["seconds"] - before.get(pid, 0))
                    app_id = entry["rule"]["id"]
                    self.app_seconds[app_id] = self.app_seconds.get(app_id, 0) + seconds
                    self.unreported_app_seconds[entry["name"]] = self.unreported_app_seconds.get(entry["name"], 0) + seconds
            if monotonic - self._last_report >= 15:
                for name, seconds in self.unreported_app_seconds.items():
                    if int(seconds):
                        self.event("app_stop", name, int(seconds))
                self.unreported_app_seconds = {name: seconds % 1 for name, seconds in self.unreported_app_seconds.items()}
                self._last_report = monotonic
            self.cache.set("counter", self.counter.snapshot())
            self.cache.set("app_seconds", self.app_seconds)
            if monotonic - self._last_retention > 3600:
                self.cache.retain(now)
                self._last_retention = monotonic

    def _check_companion_visibility(self):
        fresh = bool(self.last_pulse and time.monotonic() - self.last_pulse <= 5)
        if self.companion_pid is not None and not fresh:
            raise RuntimeError("The visible child-session Tray is no longer available.")
        if fresh and not self.enforcement_ready:
            self.enforcement_ready = True

    def run(self):
        self.pipe = PipeServer(self.config.ipc_name, self.config.child_sid, self.ipc)
        self.pipe.start()
        try:
            if not self.recovery_only:
                resolver = Resolver(lambda: self.policy if self.management_allowed() else None,
                                    (self.config.dns_upstream, self.config.dns_upstream_port), self.dns_query,
                                    now=lambda: self.counter.trusted_now(),
                                    infrastructure_domains=(urlsplit(self.config.supabase_url).hostname,))
                self.dns = DNSProxy(resolver, self.config.dns_port)
                self.dns.start()
            self.worker = threading.Thread(target=self._sync, daemon=True, name="OGK-Cloud")
            self.worker.start()
            if not self.recovery_only:
                self.realtime = CommandRealtime(self.config, self.cache, self.wake)
                self.realtime.start()
            while not self.stopped.wait(1):
                if self.pipe.error or (self.dns and not self.dns.healthy()):
                    raise RuntimeError("Local companion or DNS proxy is unhealthy.")
                if self.worker and not self.worker.is_alive() and not self.stopped.is_set():
                    raise RuntimeError("Cloud/cache worker stopped unexpectedly; management is being stopped.")
                if self.recovery_only:
                    continue
                self._check_companion_visibility()
                self.tick()
        finally:
            self.stopped.set()
            self.wake.set()
            try:
                self.adapters.restore()
            finally:
                if self.realtime:
                    self.realtime.close()
                if self.worker:
                    self.worker.join(timeout=8)
                if self.dns:
                    self.dns.close()
                if self.pipe:
                    self.pipe.close()

    def stop(self):
        self.stopped.set()
        self.wake.set()

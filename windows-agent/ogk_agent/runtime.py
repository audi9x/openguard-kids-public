"""Service-owned enforcement; Tray is a replaceable display/request client."""

from collections import deque
from datetime import datetime, timedelta, timezone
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
from .dns import CLOUDFLARE_PEERS, DNSBindError, DNSProxy, Resolver
from .ipc import PipeServer, tray_pulse_pipe
from .policy import hostname, make_event, registrable_domain, timestamp, verify_policy
from .realtime import CommandRealtime
from .windows import DNSAdapters, ProcessMonitor, browser_doh_risk, flush_dns
from .session_worker import SessionWorker, active_child_session, exclusive_child_session
from .tray_recovery import TrayRecovery, TrayVisibility

log = logging.getLogger("openguard")
EVENT_VALIDATION_ERRORS = {"invalid_event_fields", "invalid_event_type", "invalid_event_subject", "invalid_event_time", "invalid_domain",
                           "invalid_input"}
TRAY_PULSE_LEASE_SECONDS = 12
# Let the installer's bounded IPC/DNS readiness checks finish and request
# the enrolled Tray even when the previous runtime left an exhausted budget.
TRAY_STARTUP_GRACE_SECONDS = 135


class AgentRuntime:
    def __init__(self, config, cache, client, data_dir, *, pre_enrollment=False):
        self.config, self.cache, self.client = config, cache, client
        self.data_dir = data_dir
        self.pre_enrollment = pre_enrollment
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.state_lock = threading.RLock()
        self.notices = deque(maxlen=50)
        self.notice_history = deque(maxlen=50)
        self.notice_times = {}
        self._startup_notified_sessions = set()
        self.dns_log_times = {}
        self._dns_log_lock = threading.Lock()
        self.acknowledgments = queue.Queue()
        self.session_changes = queue.SimpleQueue()
        self.session_wake = threading.Event()
        self.session_locked_by_windows = None
        self.session = {"idle_seconds": 301.0, "locked": True, "foreground_pid": 0}
        self.last_pulse = 0.0
        self.companion_pid = None
        self.tray_visibility = None
        self.session_id = None
        self.session_checked_at = 0.0
        self.session_worker = SessionWorker(config.child_sid, config.ipc_name)
        self.tray_recovery = TrayRecovery(config.child_sid, config.ipc_name, cache)
        self._tray_stop_after = time.monotonic() + TRAY_STARTUP_GRACE_SECONDS
        self.admin_protection = cache.get("admin_protection", {"paused": False})
        self.display_names = cache.get("display_names", {})
        self.online = False
        self.last_sync = cache.get("last_sync")
        self.cloud_policy_version = None
        self.policy_applied_at = cache.get("policy_applied_at")
        self.network_error = None
        self.desired_locked = bool(cache.get("desired_locked", False))
        self.pending_locks = {}
        self.worker = None
        self.dns = None
        self.dns_error = None
        self.dns_route = {"state": "not_configured"}
        self._dns_diagnostic = {"stage": "binding", "reason": None}
        self._dns_verified_at = None
        self._browser_dns = {}
        self._dns_cache_refresh = threading.Event()
        self._dns_wake = threading.Event()
        self._dns_lock = threading.Lock()
        self._dns_worker = None
        self.dns_shutdown_restored = False
        self.pipe = None
        self.tray_pipe = None
        self.realtime = None
        self.credentials = {} if pre_enrollment else cache.get("credentials")
        if not pre_enrollment and not self.credentials:
            raise RuntimeError("Enroll the agent before running it.")
        self.generation = int(cache.get("generation", 0))
        self.recovery_only = not pre_enrollment and bool(cache.get("purge_pending", False))
        self.policy = None
        self.counter = None
        self.monitor = None
        if self.recovery_only:
            if not self.credentials.get("device_id") or not self.credentials.get("purge_token"):
                raise RuntimeError("Incomplete deletion-recovery credentials; management stays disabled.")
        elif not pre_enrollment:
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

    def actor(self, policy=None):
        policy = policy or self.policy
        return self.display_names.get("parent_name") or (
            policy.payload.get("actor_name") if policy else None
        ) or "Phụ huynh của con"

    def _update_display_names(self, value):
        limits = {"parent_name": 60, "child_name": 30, "device_name": 60}
        if not isinstance(value, dict) or any(
            not isinstance(value.get(key), str) or not 2 <= len(value[key].strip()) <= size
            for key, size in limits.items()
        ):
            return
        names = {key: value[key].strip() for key in limits}
        with self.state_lock:
            if names != self.display_names:
                self.cache.set("display_names", names)
                self.display_names = names

    def notice(self, title, message, key=None, *, blocked_domain=None):
        with self.state_lock:
            key = key or title + message
            if time.monotonic() - self.notice_times.get(key, -1000) < 30:
                return
            self.notice_times[key] = time.monotonic()
            value = {"id": str(uuid.uuid4()), "title": title, "message": message,
                     "created_at": datetime.now(timezone.utc).isoformat()}
            if blocked_domain:
                value["blocked_domain"] = blocked_domain
            else:
                self.notices.append(value)
            self.notice_history.append(value)
            if len(self.notice_times) > 200:
                self.notice_times = {key: time.monotonic()}

    def event(self, kind, subject, duration=0, *, policy=None):
        if self.recovery_only:
            return
        policy = policy or self.policy
        self.cache.enqueue(make_event(
            self.credentials["device_id"], self.credentials["child_id"],
            policy.policy_id, kind, subject, int(duration),
            at=self.counter.trusted_now(),
        ), self.generation)

    def dns_query(self, name, allowed, reason, policy):
        if policy is None or not policy.document["web"].get("enabled", True):
            return
        subject = registrable_domain(name)
        if not subject:
            return  # DNS policy still applies to private names; they are not usage metadata.
        explain = False
        if not allowed:
            now = time.monotonic()
            key = (subject, policy.version)
            with self._dns_log_lock:
                if now - self.dns_log_times.get(key, -300) >= 300:
                    self.dns_log_times[key] = now
                    if len(self.dns_log_times) > 256:
                        self.dns_log_times.pop(next(iter(self.dns_log_times)))
                    log.warning("DNS refused by signed policy: domain=%s policy_version=%s", subject, policy.version)
                    explain = True
        # Machine DNS cannot attribute a request to a process or Windows user.
        # Retain the existing conservative scope for the child's report only.
        if self.management_allowed() and exclusive_child_session(self.session_id, self.config.child_sid):
            with self.state_lock:
                if self.management_allowed():
                    self.event("domain_query" if allowed else "blocked_domain", subject, policy=policy)
                    if explain:
                        actor = self.actor(policy)
                        self.notice("Website bị chặn", f"{subject} · {reason} Người đặt quy tắc: {actor}.",
                                    key="website:" + subject, blocked_domain=subject)

    def visible_child_session(self):
        return (self.session_id is not None and time.monotonic() - self.session_checked_at <= 3
                and self.tray_recovery.state == "visible" and self.last_pulse > 0
                and time.monotonic() - self.last_pulse <= TRAY_PULSE_LEASE_SECONDS)

    def management_allowed(self):
        return (not self.pre_enrollment and not self.recovery_only and not self.admin_protection.get("paused", False)
                and self.visible_child_session()
                and self.enforcement_ready and not self.cache.get("purge_pending", False))

    def management_state(self):
        if self.pre_enrollment:
            return "pending_enrollment"
        if self.recovery_only or self.cache.get("purge_pending", False):
            return "purge_pending"
        if self.admin_protection.get("paused", False):
            return "admin_paused"
        if self.session_id is None or time.monotonic() - self.session_checked_at > 3:
            return "child_session_inactive"
        if not self.visible_child_session():
            return "tray_unavailable" if self.tray_recovery.state == "unavailable" else "tray_recovering"
        if self.session_worker.error or time.monotonic() - self.session_worker.last_observation > 3:
            return "session_worker_unavailable"
        return "active"

    def dns_routing_required(self):
        # One lifecycle latch for all protection. The website policy determines
        # which responses to deny, not whether the OS is routed through the proxy.
        return (not self.recovery_only and not self.stopped.is_set()
                and not self.admin_protection.get("paused", False)
                and (self.pre_enrollment or not self.cache.get("purge_pending", False)))

    def dns_policy(self):
        policy, counter = self.policy, self.counter
        if self.dns_routing_required() and self.visible_child_session() and policy and counter and not policy.expired(counter.trusted_now()):
            return policy
        return None

    def dns_management_allowed(self):
        policy = self.dns_policy()
        return bool(policy and policy.document["web"].get("enabled", True))

    def protection_status(self):
        ready = bool(self.dns and self.dns.healthy())
        policy = self.dns_policy()
        active = bool(policy and policy.document["web"].get("enabled", True))
        routing = self.dns_route
        route = routing.get("state", "unknown")
        state = "error" if self.dns_error else route
        required = self.dns_routing_required()
        verified = (ready and route == "configured" and self._dns_verified_at is not None
                    and time.monotonic() - self._dns_verified_at <= 30)
        if not self.dns_error:
            if not required:
                state = "suspended"
            elif verified:
                state = "active" if active else "forwarding"
            elif route in {"configured", "not_configured", "unknown"}:
                state = "checking"
        return {"state": state, "listener_ready": ready, "error": self.dns_error,
                "route": route, "scope": "machine", "requested": required, "system_path_verified": bool(verified),
                "policy_version": policy.version if ready and policy else None,
                "browser_doh": self._browser_dns, "browser_bypass_verified": False,
                "unverified_families": routing.get("unverified_families", []), **self._dns_diagnostic}

    def _install_policy(self, envelope, minimum_version=0):
        policy = verify_policy(envelope, self.credentials["policy_public_key"],
                               self.credentials["child_id"], max(minimum_version, self.policy.version))
        with self.state_lock:
            if policy.version < self.policy.version:
                raise ValueError("Policy version rollback rejected.")
            if policy.version == self.policy.version:
                if envelope["payload"] != self.policy.envelope["payload"]:
                    raise ValueError("A policy revision cannot replace different signed bytes at the same version.")
                return
            now = self.counter.trusted_now()
            web_changed = (policy.document["web"] != self.policy.document["web"]
                           or policy.expired(now) != self.policy.expired(now))
            applied_at = datetime.now(timezone.utc).isoformat()
            self.cache.set_many({"policy_envelope": envelope, "policy_version": policy.version, "policy_applied_at": applied_at})
            self.policy = policy
            self.counter.policy = policy
            self.policy_applied_at = applied_at
        log.info("Signed policy applied: version=%s issued_at=%s applied_at=%s web_changed=%s",
                 policy.version, policy.payload["issued_at"], applied_at, web_changed)
        if web_changed:
            self._dns_cache_refresh.set()
            if self.dns is not None and self._dns_verified_at is not None and self.dns_routing_required():
                self._refresh_dns_cache()
            self._dns_wake.set()

    def _snapshot(self):
        with self.state_lock:
            now = self.counter.trusted_now() if self.counter else datetime.now(timezone.utc)
            quota = int(self.counter.effective_quota(now)) if self.counter else 0
            return {
                "device_id": self.credentials.get("device_id"), "child_id": self.credentials.get("child_id"),
                "service_state": "running",
                "device_name": self.display_names.get("device_name") or self.cache.get("device_name", "Thiết bị này"),
                "child_name": self.display_names.get("child_name"),
                "used_seconds": int(self.counter.used_seconds) if self.counter else 0,
                "remaining_seconds": max(0, quota - int(self.counter.used_seconds)) if self.counter else 0,
                "effective_limit_seconds": quota, "policy_version": self.policy.version if self.policy else 0,
                "cloud_policy_version": self.cloud_policy_version, "policy_applied_at": self.policy_applied_at,
                "locked": self.session_id is not None and (
                    self.session_locked_by_windows is True or (
                        self.session_locked_by_windows is None and self.session["locked"]
                        and 0 < self.session_worker.last_observation
                        and time.monotonic() - self.session_worker.last_observation <= 3
                    )
                ), "desired_locked": self.desired_locked,
                "online": self.online, "last_sync": self.last_sync, "network_error": self.network_error,
                "actor": self.actor(), "policy_expired": self.policy.expired(now) if self.policy else False,
                "management_active": self.management_allowed(), "purge_pending": self.recovery_only or self.cache.get("purge_pending", False),
                "management_state": self.management_state(),
                "tray": self.tray_recovery.snapshot(),
                "generation": self.generation,
                "dns": self.protection_status(),
                "grace_remaining_seconds": (max(0, self.counter.grace_deadline - time.monotonic())
                                            if self.counter and self.counter.grace_deadline is not None else None),
                "notice_history": list(self.notice_history),
                "queued_request_count": len(self.cache.queued_requests(include_failed=False)),
            }

    def _tray_pulse(self, message):
        from .windows import validate_companion_process
        peer_pid = message.get("_ipc_pid")
        if (message.get("op") != "pulse" or type(peer_pid) is not int or peer_pid <= 0
                or message.get("_ipc_sid") != self.config.child_sid):
            raise PermissionError("A pulse must come from the protected visible companion process.")
        if type(message.get("icon_visible")) is not bool:
            raise ValueError("Invalid session status.")
        source_handle = message.get("visibility_handle")
        if source_handle is not None and (type(source_handle) is not int or not 0 < source_handle <= 0xFFFFFFFF):
            raise ValueError("Invalid Tray event handle.")
        with self.state_lock:
            visibility = self.tray_visibility
            if source_handle is not None:
                if self.session_id is None:
                    raise PermissionError("No active enrolled session for the Tray event.")
                if visibility is None or visibility.pid != peer_pid or visibility.source_handle != source_handle:
                    replacement = TrayVisibility(peer_pid, source_handle, self.config.child_sid, self.session_id)
                    self._close_tray_visibility()
                    self.tray_visibility = replacement
                    self.companion_pid = peer_pid
            elif not validate_companion_process(peer_pid, self.config.child_sid):
                raise PermissionError("A pulse must come from the protected visible companion process.")
            elif visibility is None:
                # A companion from the previous build may still be exiting.
                self.companion_pid = peer_pid
                self.last_pulse = time.monotonic() if message["icon_visible"] else 0
            if not message["icon_visible"] and self.companion_pid == peer_pid:
                self.last_pulse = 0
            if (message["icon_visible"] and source_handle is not None and self.companion_pid == peer_pid
                    and not self.recovery_only and not self.pre_enrollment
                    and not self.admin_protection.get("paused", False)
                    and self.session_id not in self._startup_notified_sessions):
                self._startup_notified_sessions.add(self.session_id)
                self.notice("OpenGuard Kids đang hoạt động",
                            "Con có thể mở biểu tượng OpenGuard Kids để xem thời gian, quy tắc và gửi yêu cầu.",
                            key=f"startup:{self.session_id}")
            notices = list(self.notices)
            self.notices.clear()
        return {"notices": notices, "lock_required": False}

    def _close_tray_visibility(self):
        if self.tray_visibility is not None:
            self.tray_visibility.close()
            self.tray_visibility = None
        self.companion_pid = None
        self.last_pulse = 0

    def ipc(self, message):
        if not isinstance(message, dict):
            raise ValueError("IPC messages must be objects.")
        operation = message.get("op")
        if operation == "protection-control":
            from .ipc import PipePeer
            from .windows import process_identity, process_is_elevated
            peer = message.get("_ipc_peer")
            if (not isinstance(peer, PipePeer) or not peer.elevated_admin or peer.sid == "S-1-5-18"
                    or process_identity(peer.pid) != (peer.sid, True) or not process_is_elevated(peer.pid)):
                raise PermissionError("An elevated Windows Administrator token is required.")
            if message.get("action") != "exit":
                raise ValueError("Invalid protection action.")
            from .windows import validate_exit_target
            supplied_id = message.get("request_id")
            if not isinstance(supplied_id, str):
                raise ValueError("Exit request ID must be a UUID string.")
            request_id = str(uuid.UUID(supplied_id))
            if not validate_exit_target(message.get("tray_pid"), message.get("tray_created")):
                raise PermissionError("The Exit target is no longer the same protected GUI in its primary session.")
            with self.state_lock:
                record = {"paused": True, "actor_sid": peer.sid, "reason": "exit",
                          "changed_at": datetime.now(timezone.utc).isoformat()}
                self.cache.set("admin_protection", record)
                self.admin_protection = record
            log.warning("Windows Administrator authorized OpenGuard Kids Exit.")
            with self._dns_lock:
                self._dns_verified_at = None
                if not self._restore_dns(verify_unmanaged_loopback=True):
                    # Retain a forwarding listener if Windows still references it.
                    return {**self._snapshot(), "dns_restored": False}
                self._close_dns()
                self.dns_route = {"state": "restored"}
                self._set_dns_error(None)
            self._dns_wake.set()
            return {**self._snapshot(), "dns_restored": True,
                    "exit_receipt": {"request_id": request_id, "tray_pid": message["tray_pid"]}}
        if operation == "session-observation":
            with self.state_lock:
                if not self.session_worker.accepts(message.get("_ipc_peer")):
                    raise PermissionError("Only the Service-owned session worker may report observations.")
                idle, pid, locked = message.get("idle_seconds"), message.get("foreground_pid"), message.get("locked")
                if type(idle) not in (int, float) or not 0 <= idle <= 31_536_000 or type(pid) is not int or pid < 0 or type(locked) is not bool:
                    raise ValueError("Invalid session observation.")
                self.session = {"idle_seconds": float(idle), "locked": locked, "foreground_pid": pid}
                self.session_worker.last_observation = time.monotonic()
                return {"lock_required": self.management_allowed() and (self.desired_locked or bool(self.pending_locks))}
        if operation == "pulse":
            pulse = self._tray_pulse(message)
            return {**self._snapshot(), **pulse}  # Compatibility with installed older clients.
        if operation == "status":
            return self._snapshot()
        if operation == "request":
            if self.recovery_only:
                raise RuntimeError("Dữ liệu đang được xóa; không nhận yêu cầu mới.")
            value = self._request_payload(message.get("request"))
            record = self._local_request(self.cache.enqueue_request(value))
            if value["kind"] == "time" and (self.desired_locked or self.pending_locks or self.session_locked_by_windows is True):
                self.event("unlock_request", "Xin thêm giờ để tiếp tục")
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
                    result = "Phiên trẻ chưa hoạt động hoặc quản trị viên đã tạm dừng bảo vệ."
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
            self.display_names = {}
            self.policy_applied_at = self.cloud_policy_version = None
            self.app_seconds.clear()
            self.unreported_app_seconds.clear()
            self.notices.clear()
            self.notice_history.clear()
        with self._dns_lock:
            self.adapters.restore()
        self._dns_wake.set()
        if self.realtime:
            self.realtime.close()
            self.realtime = None

    def _heartbeat(self, snapshot):
        return self.client.heartbeat(
            snapshot["used_seconds"], snapshot["policy_version"], self.generation,
            snapshot["locked"], snapshot["effective_limit_seconds"],
        )

    def _sync(self):
        failures = 0
        next_heartbeat = 0.0
        while not self.stopped.is_set():
            remaining = max(0, next_heartbeat - time.monotonic())
            self.wake.wait(min(remaining, 60))
            self.wake.clear()
            if self.stopped.is_set():
                break
            stage = "device_identity"
            policy_synced = False
            try:
                if self.cache.get("purge_pending", False):
                    # A restarted recovery-only process must restore any saved
                    # adapter configuration before declaring erasure complete.
                    with self._dns_lock:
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
                stage = "heartbeat"
                response = self._heartbeat(snapshot)
                if response.get("purge_required"):
                    self._begin_purge(int(response["generation"]))
                    continue
                if int(response["generation"]) != self.generation:
                    raise ValueError("Server data generation differs from the enrolled cache.")
                self._update_display_names(response.get("display_names"))
                stage = "signed_policy"
                advertised_version = int(response["policy_version"])
                self.cloud_policy_version = advertised_version
                if advertised_version > self.policy.version:
                    self._install_policy(self.client.policy(), minimum_version=advertised_version)
                    self.cloud_policy_version = self.policy.version
                    self.notice("Quy tắc vừa được cập nhật", f"Con có thể xem các thay đổi của {self.actor()} trong Lịch sử.")
                # A successful heartbeat and verified policy prove Cloud sync.
                # A rejected activity batch must not falsely report offline.
                self.last_sync = datetime.now(timezone.utc).isoformat()
                self.cache.set("last_sync", self.last_sync)
                self.online = True
                self.network_error = None
                policy_synced = True
                next_heartbeat = time.monotonic() + 60
                stage = "commands"
                for command in response.get("commands", []):
                    self._command(command)
                while not self.acknowledgments.empty():
                    item = self.acknowledgments.queue[0]
                    if item[1] == "executed":
                        observed = self._snapshot()
                        if any(observed[field] != snapshot[field] for field in ("locked", "effective_limit_seconds")):
                            # An executed receipt must not race ahead of the state the Parent Web displays.
                            response = self._heartbeat(observed)
                            if response.get("purge_required"):
                                self._begin_purge(int(response["generation"]))
                                break
                            if int(response["generation"]) != self.generation:
                                raise ValueError("Server data generation differs from the enrolled cache.")
                            snapshot = observed
                    self.client.acknowledge(*item)
                    self.acknowledgments.get_nowait()
                if self.recovery_only or self.wake.is_set():
                    continue
                stage = "optional_runtime_status"
                try:
                    self.client.request("POST", "device/runtime-status", {
                        "dns": self.protection_status()["state"],
                        "website_tracking": False,
                        "browser_rules_version": None,
                    })
                except ApiError as error:
                    if error.status not in (404, 400):
                        log.warning("Optional runtime status was rejected (HTTP %s).", error.status)
                stage = "requests"
                for item in self.cache.queued_requests(limit=4, include_failed=False):
                    if self.wake.is_set():
                        break
                    try:
                        self._deliver_request(item)
                    except ApiError as error:
                        if error.status not in (400, 403, 404, 409, 410, 422):
                            raise
                stage = "activity_upload"
                recent_cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
                for index in range(12):
                    if self.wake.is_set():
                        break
                    # Give new activity one upload slot without changing or
                    # displacing the retry key of any already-assigned batch.
                    batch = self.cache.batch(self.generation, since=recent_cutoff) if index == 0 else None
                    if batch is None:
                        batch = self.cache.batch(self.generation)
                    if not batch:
                        break
                    try:
                        self.client.upload(batch)
                    except ApiError as error:
                        if error.status != 400 or error.code not in EVENT_VALIDATION_ERRORS:
                            raise  # A timeout or an ambiguous receipt must retry the original batch key.
                        count = self.cache.isolate_rejected_batch(batch["batch_id"], error.code)
                        log.warning("Activity batch rejected (%s); %s %s event(s).", error.code,
                                    "isolated" if count == 1 else "split", count)
                stage = "reports"
                for endpoint in ("reports", "audit", "requests"):
                    if self.wake.is_set():
                        break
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
                failures = 0
            except (OSError, ValueError, ApiError, RuntimeError, KeyError, TypeError, InvalidSignature) as error:
                if not policy_synced:
                    self.online = False
                    self.network_error = type(error).__name__
                failures += 1
                next_heartbeat = time.monotonic() + min(60, 2 ** min(failures, 6))
                log.warning("Cloud operation %s failed (%s, HTTP %s). Cached policy and events are retained.",
                            stage, type(error).__name__, getattr(error, "status", "n/a"))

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
            old_day = self.counter.day
            locked = self.session["locked"] or self.session_locked_by_windows is True
            observation = self.counter.tick(now, monotonic, self.session["idle_seconds"], locked, allowed)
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
            if observation.must_lock and not locked:
                self.pending_locks.setdefault("quota", monotonic + 4)
                self.notice("Đã đến giờ nghỉ", f"{observation.reason} Người đặt quy tắc: {self.actor()}.")
            for command_id, deadline in list(self.pending_locks.items()):
                if self.session_locked_by_windows is True:
                    self.event("locked", "Khóa theo quy tắc")
                    if command_id != "quota":
                        result = "Tiến trình phiên do Service quản lý đã xác nhận Windows ở trạng thái khóa."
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
                started, stopped = self.monitor.sample(
                    self.policy.document["apps"], self.session["foreground_pid"], observation.charged_seconds,
                    self._block_app, session_id=self.session_id,
                )
                for entry in started:
                    self.event("app_start", entry["name"])
                for pid, entry in self.monitor.running.items():
                    seconds = max(0, entry["seconds"] - before.get(pid, 0))
                    app_id = entry["rule"]["id"]
                    self.app_seconds[app_id] = self.app_seconds.get(app_id, 0) + seconds
                    self.unreported_app_seconds[entry["name"]] = self.unreported_app_seconds.get(entry["name"], 0) + seconds
                for entry in stopped:
                    seconds = self.unreported_app_seconds.pop(entry["name"], 0)
                    self.event("app_stop", entry["name"], int(seconds))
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

    def _refresh_child_session(self):
        """WTS/kernel state alone selects enforcement scope, never Tray state."""
        with self.state_lock:
            selected = active_child_session(self.config.child_sid)
            if selected != self.session_id:
                self._close_tray_visibility()
                if selected is not None:
                    # Explorer and the logon task start afresh in each WTS session.
                    self._tray_stop_after = time.monotonic() + TRAY_STARTUP_GRACE_SECONDS
                self.session_locked_by_windows = None
                self.session = {"idle_seconds": 301.0, "locked": True, "foreground_pid": 0}
                log.warning("Enrolled interactive session %s.", "active" if selected is not None else "inactive")
            self.session_id = selected
            self.session_checked_at = time.monotonic()
            self.enforcement_ready = selected is not None
            self._refresh_tray()
            try:
                self.session_worker.ensure(selected, self.session_checked_at)
            except Exception as error:
                reason = type(error).__name__
                if self.session_worker.error != reason:
                    log.warning("Service session worker unavailable: %s", reason)
                self.session_worker.error = reason
            if time.monotonic() - self.session_worker.last_observation > 3:
                # No fabricated foreground/idle/lock measurements. App and web
                # rules still apply in the verified session; status is degraded.
                self.session = {"idle_seconds": 301.0, "locked": True, "foreground_pid": 0}

    def _refresh_tray(self):
        import pywintypes
        from .windows import validate_companion_process
        now = time.monotonic()
        visibility = self.tray_visibility
        if visibility is not None:
            try:
                if not visibility.alive():
                    self._close_tray_visibility()
                elif visibility.consume():
                    self.last_pulse = now
            except pywintypes.error as error:
                log.warning("Tray visibility event unavailable (Windows error %s).", error.winerror)
                self._close_tray_visibility()
        pulse_age = now - self.last_pulse if self.last_pulse else None
        identity_verified = (pulse_age is not None and pulse_age <= TRAY_PULSE_LEASE_SECONDS
                             and (self.tray_visibility is not None
                                  or validate_companion_process(self.companion_pid, self.config.child_sid)))
        before = self.tray_recovery.state
        state = self.tray_recovery.update(self.session_id,
            not self.recovery_only and not self.admin_protection.get("paused", False), identity_verified, now)
        if (state == "visible") != (before == "visible"):
            self._dns_cache_refresh.set()
            self._dns_wake.set()
        if state != before and state in ("recovering", "unavailable"):
            log.error("Tray visibility %s; child session management suspended, policy/counters retained. Attempts: %s. Pulse age: %s seconds. IPC error: %s.",
                      state, self.tray_recovery.attempts, round(pulse_age, 2) if pulse_age is not None else "none",
                      getattr(self.tray_pipe, "last_client_error", None))
            self.notice("Đang khôi phục biểu tượng OpenGuard Kids" if state == "recovering" else "Không khôi phục được biểu tượng OpenGuard Kids",
                        "Bảo vệ tạm ngừng trong khi chưa xác minh được Tray. Chính sách và thời gian đã dùng được giữ nguyên.", key="tray:" + state)

    def session_changed(self, session_id, locked):
        self.session_changes.put((session_id, locked))
        self.session_wake.set()

    def _tray_failure_current(self, session_id):
        # DNS restoration can take long enough for a new Tray pulse or logoff.
        if (session_id != self.session_id or self.admin_protection.get("paused", False)
                or active_child_session(self.config.child_sid) != session_id):
            return False
        self._refresh_tray()
        return self.tray_recovery.state == "unavailable" and self.tray_recovery.exhausted

    def _stop_for_invisible_tray(self):
        # Only a failed recovery in a currently enrolled interactive session
        # is terminal. Boot before sign-in and an Admin desktop are not failures.
        if (self.session_id is None or self.tray_recovery.state != "unavailable"
                or not self.tray_recovery.exhausted or self.admin_protection.get("paused", False)
                or time.monotonic() < self._tray_stop_after):
            return
        self._tray_stop_after = time.monotonic() + 15
        session_id = self.session_id
        with self._dns_lock:
            with self.state_lock:
                if not self._tray_failure_current(session_id):
                    return
            if not self._restore_dns(preserve_ownership=True, verify_unmanaged_loopback=True):
                # The runtime already suspended enforcement. Keep forwarding
                # existing local DNS clients until their route can be restored.
                return
            with self.state_lock:
                if not self._tray_failure_current(session_id):
                    self._dns_verified_at = None
                    self._dns_wake.set()
                    return
                self.dns_shutdown_restored = True
                log.error("Stopping OpenGuard Kids: the enrolled Tray could not be restored; original DNS is verified.")
                self.stop()

    def _observe_session_changes(self):
        with self.state_lock:
            while not self.session_changes.empty():
                session_id, locked = self.session_changes.get_nowait()
                if session_id == self.session_id and active_child_session(self.config.child_sid) == session_id:
                    self.session_locked_by_windows = locked
                    log.info("Windows confirmed enrolled session %s.", "lock" if locked else "unlock")

    def _restore_dns(self, *, preserve_ownership=False, verify_unmanaged_loopback=False):
        try:
            options = {"preserve_ownership": preserve_ownership}
            if verify_unmanaged_loopback:
                options["verify_unmanaged_loopback"] = True
            result = self.adapters.restore(**options)
            if verify_unmanaged_loopback and not result.get("safe_to_remove_agent"):
                raise RuntimeError("Original DNS could not be verified.")
            return True
        except (OSError, ValueError, RuntimeError) as error:
            self._set_dns_error("restore_failed")
            log.warning("DNS recovery needs administrator review: %s", type(error).__name__)
            return False

    def _set_dns_error(self, value):
        if value and value != self.dns_error:
            log.warning("Machine DNS is not protected: %s", value)
        self.dns_error = value

    def _set_dns_stage(self, stage, reason=None, *, bind=None):
        diagnostic = {"stage": stage, "reason": reason}
        if bind is not None:
            diagnostic["bind"] = bind
        if reason and diagnostic != self._dns_diagnostic:
            log.warning("Machine DNS verification: stage=%s reason=%s bind=%s", stage, reason, bind)
        self._dns_diagnostic = diagnostic

    def _verify_windows_resolver(self):
        for delay in (0, 0.5, 1.5):
            if self.stopped.wait(delay) or not self.dns_routing_required():
                return False
            if self.dns.probe_system_path():
                return True
            self._dns_verified_at = None
        return False

    def _refresh_dns_cache(self):
        if self._dns_cache_refresh.is_set():
            self._dns_cache_refresh.clear()
            try:
                flush_dns()
            except OSError:
                self._dns_cache_refresh.set()
                log.warning("Windows resolver cache refresh failed; cached answers may remain.")

    def _close_dns(self):
        if self.dns:
            self.dns.close()
            self.dns = None

    def _maintain_dns(self):
        if not self.dns_routing_required():
            self._set_dns_stage("restoring")
            self._dns_verified_at = None
            self.dns_route = {"state": "restoring" if self.dns else "restored"}
            if self._restore_dns(verify_unmanaged_loopback=bool(self.dns)):
                self._close_dns()
                self.dns_route = {"state": "restored"}
                self._set_dns_error(None)
            return

        stage, reason = "binding", "proxy_unavailable"
        try:
            backend_host = urlsplit(self.config.supabase_url).hostname
            if self.dns and not self.dns.healthy():
                self._dns_verified_at = None
                if not self._restore_dns(preserve_ownership=True):
                    return
                self._close_dns()
            if self.dns is None:
                if not self.dns_routing_required():
                    return
                self._set_dns_stage(stage)
                alternate = CLOUDFLARE_PEERS.get(self.config.dns_upstream)
                resolver = Resolver(self.dns_policy,
                                    (self.config.dns_upstream, self.config.dns_upstream_port), self.dns_query,
                                    now=lambda: self.counter.trusted_now() if self.counter else datetime.now(timezone.utc),
                                    infrastructure_domains=(backend_host,),
                                    alternate_upstream=(alternate, self.config.dns_upstream_port) if alternate else None)
                self.dns = DNSProxy(resolver, self.config.dns_port)
                self.dns.start()

            stage, reason = "listeners", "listener_failed"
            self._set_dns_stage(stage)
            self.dns.probe_listeners()
            if self.stopped.is_set():
                return
            stage, reason = "adapters", "adapter_error"
            self._set_dns_stage(stage)
            self.dns.resolver.set_network_upstreams(self.adapters.original_resolvers())
            if self.stopped.is_set():
                return
            stage, reason = "upstream", "upstream_unavailable"
            self._set_dns_stage(stage)
            self.dns.probe_upstream(backend_host if not self.config.insecure_local else "example.com")
            if not self.dns_routing_required():
                return
            stage, reason = "adapters", "adapter_error"
            self._set_dns_stage(stage)
            route = self.adapters.reconcile(port=self.config.dns_port)
            if self.stopped.is_set():
                return
            if route.get("bindings_changed") or route.get("state") != "configured":
                self._dns_verified_at = None
            self.dns_route = route
            self._set_dns_error(None)
            if self.dns_route.get("state") == "configured":
                stage, reason = "windows_resolver", "not_observed"
                self._set_dns_stage(stage)
                if self._verify_windows_resolver():
                    self._dns_verified_at = time.monotonic()
                    self._refresh_dns_cache()
                    self._set_dns_stage("ready")
                elif self.dns_routing_required():
                    reason = self.dns.last_system_probe_status
                    if reason not in ("not_observed", "answer_mismatch"):
                        reason = "not_observed"
                    self._dns_verified_at = None
                    self.dns_route = {"state": "bypassed"}
                    self._set_dns_stage(stage, reason)
                    # Keep the Proxy running if restoration fails and Windows
                    # may still send it traffic. Preserve originals for retry.
                    self._restore_dns(preserve_ownership=True)
            else:
                self._dns_verified_at = None
                if self.dns_route.get("state") == "unknown":
                    reason = "no_active_binding"
                elif self.dns_route.get("ownership_conflict"):
                    reason = "ownership_conflict"
                else:
                    reason = "unmanaged_binding"
                self._set_dns_stage(stage, reason)
            self._browser_dns = browser_doh_risk()
        except (OSError, RuntimeError, ValueError) as error:
            self._dns_verified_at = None
            self.dns_route = {"state": "unknown"}
            bind = None
            if isinstance(error, DNSBindError):
                number = error.winerror or error.errno
                bind = {"family": error.family, "protocol": error.transport, "code": number}
                if number in (13, 48, 98, 10013, 10048):
                    reason = "port_unavailable"
            self._set_dns_stage(stage, reason, bind=bind)
            self._set_dns_error(reason)
            if self._restore_dns(preserve_ownership=True):
                self._close_dns()

    def _run_dns(self):
        fast_retries = 0
        while not self.stopped.is_set():
            self._dns_wake.clear()
            try:
                with self._dns_lock:
                    self._maintain_dns()
            except Exception as error:
                self._dns_verified_at = None
                self._set_dns_stage(self._dns_diagnostic["stage"], "dns_worker_error")
                self._set_dns_error("dns_worker_error")
                log.warning("Unexpected machine DNS error: %s", type(error).__name__)
                if self._restore_dns(preserve_ownership=True):
                    self._close_dns()
            pending = self.dns_routing_required() and self._dns_verified_at is None
            if not pending:
                fast_retries = 0
            elif fast_retries < 2:
                fast_retries += 1
                self._dns_wake.wait(2)
                continue
            self._dns_wake.wait(15)

    def run(self):
        self.pipe = PipeServer(self.config.ipc_name, self.config.child_sid, self.ipc)
        self.pipe.start()
        try:
            if not self.pre_enrollment and not self.recovery_only:
                # A report read from Child UI or a worker request must not delay
                # verification that the icon is visible in the enrolled session.
                self.tray_pipe = PipeServer(tray_pulse_pipe(self.config.ipc_name), self.config.child_sid, self._tray_pulse)
                self.tray_pipe.start()
            self._dns_worker = threading.Thread(target=self._run_dns, daemon=True, name="OGK-Machine-DNS")
            self._dns_worker.start()
            if not self.pre_enrollment:
                self.worker = threading.Thread(target=self._sync, daemon=True, name="OGK-Cloud")
                self.worker.start()
            if not self.pre_enrollment and not self.recovery_only:
                self.realtime = CommandRealtime(self.config, self.cache, self.wake)
                self.realtime.start()
            while not self.stopped.is_set():
                if self.pipe.error:
                    raise RuntimeError("Local companion pipe is unhealthy.")
                if self.worker and not self.worker.is_alive() and not self.stopped.is_set():
                    raise RuntimeError("Cloud/cache worker stopped unexpectedly; management is being stopped.")
                if not self.pre_enrollment and not self.recovery_only:
                    self._refresh_child_session()
                    self._observe_session_changes()
                    self._stop_for_invisible_tray()
                    if self.stopped.is_set():
                        break
                    self.tick()
                self.session_wake.wait(1)
                self.session_wake.clear()
        finally:
            self.stopped.set()
            self.wake.set()
            self._dns_wake.set()
            if self._dns_worker:
                self._dns_worker.join()
            try:
                if not self.dns_shutdown_restored:
                    self.dns_shutdown_restored = self._restore_dns(preserve_ownership=True)
            finally:
                if self.realtime:
                    self.realtime.close()
                try:
                    self.session_worker.close()
                except Exception as error:
                    log.warning("Session worker cleanup failed: %s", type(error).__name__)
                if self.worker:
                    self.worker.join(timeout=8)
                self._close_dns()
                if self.pipe:
                    self.pipe.close()
                if self.tray_pipe:
                    self.tray_pipe.close()
                with self.state_lock:
                    self._close_tray_visibility()

    def stop(self):
        self.stopped.set()
        self.wake.set()
        self.session_wake.set()
        self._dns_wake.set()

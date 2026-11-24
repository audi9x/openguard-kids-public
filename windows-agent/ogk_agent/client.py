"""Supabase Edge Function transport with CA validation and a certificate pin."""

from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import quote, urlsplit
import hmac
import json
import re
import ssl
import threading
import time

from .config import Config


class ApiError(RuntimeError):
    def __init__(self, status: int, body):
        super().__init__(f"Agent API request failed with HTTP {status}.")
        self.status = status
        self.body = body

    @property
    def code(self):
        error = self.body.get("error") if isinstance(self.body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        return code if isinstance(code, str) and re.fullmatch("[a-z_]{1,60}", code) else None


class PinnedConnection(HTTPSConnection):
    def __init__(self, *args, certificate_sha256: str, **kwargs):
        self.certificate_sha256 = certificate_sha256.lower()
        super().__init__(*args, **kwargs)

    def connect(self):
        super().connect()
        actual = sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        if not hmac.compare_digest(actual, self.certificate_sha256):
            self.close()
            raise ssl.SSLError("Server certificate fingerprint does not match the configured pin.")


class ApiClient:
    def __init__(self, config: Config, cache, timeout: float = 5.0):
        self.config = config
        self.cache = cache
        self.timeout = timeout
        self._lock = threading.RLock()
        self.origin = urlsplit(config.supabase_url)

    def _connection(self):
        if self.origin.scheme == "https":
            context = ssl.create_default_context(cafile=self.config.ca_file)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            return PinnedConnection(
                self.origin.hostname, self.origin.port or 443, timeout=self.timeout,
                context=context, certificate_sha256=self.config.certificate_sha256,
            )
        return HTTPConnection(self.origin.hostname, self.origin.port or 80, timeout=self.timeout)

    def _send(self, method: str, route: str, payload=None, token: str | None = None):
        return self._send_path(method, "/functions/v1/ogk-api/" + route, payload, token)

    def _send_path(self, method: str, path: str, payload=None, token: str | None = None):
        connection = self._connection()
        headers = {"apikey": self.config.anon_key, "Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = None
        if payload is not None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            # HTTPSConnection verifies the certificate pin before sending headers or secrets.
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            raw = response.read(2_097_153)
            if len(raw) > 2_097_152:
                raise ValueError("Agent response exceeds the size limit.")
            value = json.loads(raw) if raw else {}
            if response.status >= 400:
                raise ApiError(response.status, value)
            return value
        finally:
            connection.close()

    def enroll(self, code: str, fingerprint: str, name: str):
        if len(code) != 8 or not code.isalnum():
            raise ValueError("Enrollment codes contain exactly eight alphanumeric characters.")
        if self.cache.get("credentials") or self.cache.get("purge_pending", False):
            raise RuntimeError("Thiết bị đã có định danh. Giữ liên kết hiện tại hoặc hoàn tất thu hồi trước khi ghép lại.")
        if self.origin.scheme == "https" and not self.config.policy_public_key:
            raise ValueError("Production enrollment requires the independently configured policy public key.")
        value = self._send("POST", "enroll", {"code": code.upper(), "fingerprint": fingerprint, "name": name})
        required = {"device_id", "child_id", "access_token", "refresh_token", "expires_in", "policy_public_key", "policy", "purge_token"}
        if not required.issubset(value):
            raise ValueError("Incomplete enrollment response.")
        if self.config.policy_public_key and value["policy_public_key"] != self.config.policy_public_key:
            raise ValueError("Enrollment policy key does not match the independently configured key.")
        from .policy import verify_policy
        verify_policy(value["policy"], value["policy_public_key"], value["child_id"])
        self.cache.set_many({
            "credentials": self._credentials(value), "policy_envelope": value["policy"],
            "policy_version": json.loads(value["policy"]["payload"])["version"],
            "generation": 0, "device_name": name,
        })
        return value

    def _credentials(self, value: dict):
        current = self.cache.get("credentials", {})
        for field in ("device_id", "child_id"):
            if field in current and field in value and value[field] != current[field]:
                raise ValueError("A refresh cannot move this installation to another device or child.")
        lifetime = value.get("expires_in", 900)
        if type(lifetime) is not int or not 0 < lifetime <= 900:
            raise ValueError("Device access-token lifetime may not exceed fifteen minutes.")
        current.update({key: value[key] for key in (
            "device_id", "child_id", "access_token", "refresh_token", "policy_public_key", "purge_token",
        ) if key in value})
        current["expires_at"] = time.time() + lifetime
        return current

    def _save_credentials(self, value: dict):
        current = self._credentials(value)
        self.cache.set("credentials", current)

    def _refresh(self):
        credentials = self.cache.get("credentials")
        if not credentials:
            raise RuntimeError("The agent has not been enrolled.")
        value = self._send("POST", "device/refresh", {"refresh_token": credentials["refresh_token"]})
        self._save_credentials(value)

    def request(self, method: str, route: str, payload=None):
        with self._lock:
            credentials = self.cache.get("credentials")
            if not credentials:
                raise RuntimeError("The agent has not been enrolled.")
            if credentials["expires_at"] <= time.time() + 30:
                self._refresh()
                credentials = self.cache.get("credentials")
            try:
                return self._send(method, route, payload, credentials["access_token"])
            except ApiError as error:
                if error.status != 401:
                    raise
                self._refresh()
                return self._send(method, route, payload, self.cache.get("credentials")["access_token"])

    def heartbeat(self, used_seconds: int, policy_version: int, generation: int, locked: bool,
                  effective_limit_seconds: int | None = None):
        return self.request("POST", "device/heartbeat", {
            "used_seconds": used_seconds, "policy_version": policy_version,
            "generation": generation, "locked": locked, "effective_limit_seconds": effective_limit_seconds,
        })

    def policy(self):
        return self.request("GET", "device/policy")

    def upload(self, batch: dict):
        response = self.request("POST", "device/events", batch)
        if response.get("generation") != batch["generation"]:
            raise ValueError("Event generation mismatch; retained batch was not acknowledged.")
        if not response.get("duplicate") and response.get("accepted") != len(batch["events"]):
            raise ValueError("Partial activity upload was not acknowledged.")
        self.cache.acknowledge_batch(batch["batch_id"])
        return response

    def acknowledge(self, command_id: str, status: str, result: str = ""):
        return self.request("POST", f"device/commands/{quote(command_id, safe='')}/ack", {
            "status": status, "result": result[:500],
        })

    def purge_status(self):
        credentials = self.cache.get("credentials", {})
        if not credentials.get("purge_token"):
            return None
        return self._send("POST", "device/purge-status", {
            "device_id": credentials["device_id"], "purge_token": credentials["purge_token"],
        })

    def purge_acknowledge(self, generation: int):
        credentials = self.cache.get("credentials", {})
        if credentials.get("purge_token"):
            return self._send("POST", "device/purgeack", {
                "device_id": credentials["device_id"], "purge_token": credentials["purge_token"],
                "generation": generation,
            })
        return self.request("POST", "device/purgeack", {"generation": generation})

    def sign_out_device(self) -> bool:
        """Revoke this native Auth session during explicit uninstall.

        This does not claim to unlink/delete the Parent-owned device record.
        The installer may continue local erasure if the network is unavailable.
        """
        with self._lock:
            credentials = self.cache.get("credentials", {})
            if not credentials.get("access_token"):
                return False
            if credentials.get("expires_at", 0) <= time.time() + 30:
                self._refresh()
                credentials = self.cache.get("credentials", {})
            self._send_path("POST", "/auth/v1/logout?scope=local", {}, credentials["access_token"])
            return True

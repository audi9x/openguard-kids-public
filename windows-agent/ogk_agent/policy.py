"""Signed policy verification and pure matching, independent of Windows APIs."""

from base64 import b64decode
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from publicsuffix2 import get_sld

CATEGORIES = {"education", "entertainment", "social", "games", "age-restricted", "unclassified"}
EVENT_TYPES = {
    "app_start", "app_stop", "domain_query", "blocked_app", "blocked_domain",
    "quota_warning", "locked", "unlock_request", "override_granted",
}
EVENT_FIELDS = {"ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id"}
SAFE_SEARCH = {
    "google.com": "forcesafesearch.google.com",
    "www.google.com": "forcesafesearch.google.com",
    "google.com.vn": "forcesafesearch.google.com",
    "www.google.com.vn": "forcesafesearch.google.com",
    "bing.com": "strict.bing.com",
    "www.bing.com": "strict.bing.com",
    "edgeservices.bing.com": "strict.bing.com",
}


def hostname(value: str) -> str:
    if not isinstance(value, str) or "/" in value or ":" in value or "@" in value:
        raise ValueError("Only DNS hostnames are accepted, never URLs.")
    name = value.rstrip(".").lower().encode("idna").decode("ascii")
    if len(name) > 253 or "." not in name or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in name.split(".")
    ):
        raise ValueError("Invalid DNS hostname.")
    return name


def within(name: str, parent: str) -> bool:
    return name == parent or name.endswith("." + parent)


def registrable_domain(value: str) -> str:
    name = hostname(value)
    return get_sld(name, strict=True) or ".".join(name.split(".")[-2:])


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("A timezone is required.")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class VerifiedPolicy:
    payload: dict
    envelope: dict

    @property
    def document(self) -> dict:
        return self.payload["document"]

    @property
    def version(self) -> int:
        return self.payload["version"]

    @property
    def policy_id(self) -> str:
        return self.payload["policy_id"]

    def expired(self, now: datetime) -> bool:
        return now.astimezone(timezone.utc) >= timestamp(self.payload["expires_at"])


def verify_policy(envelope: dict, pinned_public_key: str, child_id: str,
                  minimum_version: int = 0, now: datetime | None = None) -> VerifiedPolicy:
    if envelope.get("key_id") != "ogk-policy-1" or envelope.get("public_key") != pinned_public_key:
        raise ValueError("Policy signing key does not match the enrollment pin.")
    raw = envelope.get("payload")
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 1_048_576:
        raise ValueError("Invalid policy payload.")
    key = Ed25519PublicKey.from_public_bytes(b64decode(pinned_public_key, validate=True))
    key.verify(b64decode(envelope["signature"], validate=True), raw.encode("utf-8"))
    value = json.loads(raw)
    if value.get("child_id") != child_id or type(value.get("version")) is not int or value["version"] < 1:
        raise ValueError("Policy does not belong to this child.")
    if value["version"] < minimum_version or not isinstance(value.get("policy_id"), str):
        raise ValueError("Policy version rollback rejected.")
    issued, expiry = timestamp(value["issued_at"]), timestamp(value["expires_at"])
    current = now or datetime.now(timezone.utc)
    if issued > current.astimezone(timezone.utc) + timedelta(minutes=5):
        raise ValueError("Policy issue time is in the future.")
    if expiry <= issued or (expiry - issued).total_seconds() > 7 * 86400 + 1:
        raise ValueError("Policy validity may not exceed seven days.")
    document = value["document"]
    ZoneInfo(document["timezone"])
    time_policy = document["time"]
    for field in ("weekdayMinutes", "weekendMinutes"):
        if type(time_policy.get(field)) is not int or not 1 <= time_policy[field] <= 1440:
            raise ValueError("Invalid daily quota.")
    slots = time_policy["weeklySlots"]
    if len(slots) != 7 or any(len(day) != 48 or any(type(slot) is not bool for slot in day) for day in slots):
        raise ValueError("The weekly schedule must contain exactly 7 by 48 boolean slots.")
    if document.get("expiryMode") != "fail-open" or document.get("offlineMaxDays") != 7:
        raise ValueError("Unsupported offline policy decision.")
    if document.get("warningsMinutes") != [10, 5, 1] or document.get("graceSeconds") != 60:
        raise ValueError("The required warning and grace configuration is missing.")
    web = document["web"]
    for flag in ("enabled", "safeSearch", "includeSubdomains"):
        if flag in web and type(web[flag]) is not bool:
            raise ValueError("Invalid web-policy flag.")
    if not set(web.get("blockedCategories", [])).issubset(CATEGORIES):
        raise ValueError("Unknown web category.")
    for field in ("schoolDomains", "approvedDomains"):
        if not isinstance(web.get(field), list):
            raise ValueError("Invalid domain exceptions.")
        for domain in web[field]:
            hostname(domain)
    for rule in web.get("rules", []):
        hostname(rule["hostname"])
        if type(rule.get("enabled")) is not bool:
            raise ValueError("Invalid website rule.")
    for entry in web.get("classification", []):
        hostname(entry["hostname"])
        if entry.get("category") not in CATEGORIES:
            raise ValueError("Invalid website classification.")
    for app in document.get("apps", []):
        digest = app.get("sha256")
        if digest and not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError("Invalid executable SHA-256.")
        if not isinstance(app.get("name"), str) or not app["name"] or type(app.get("allowed")) is not bool:
            raise ValueError("Invalid application policy.")
        if type(app.get("limitMinutes")) is not int or not 1 <= app["limitMinutes"] <= 1440:
            raise ValueError("Invalid application time limit.")
        if app.get("processName") and not re.fullmatch(r"[^/\\:]{1,200}\.exe", app["processName"], re.IGNORECASE):
            raise ValueError("Application process name must be an executable basename.")
    return VerifiedPolicy(value, envelope)


@dataclass(frozen=True)
class DomainDecision:
    allowed: bool
    reason: str
    safe_search: str | None = None


def domain_decision(policy: VerifiedPolicy, query: str, now: datetime) -> DomainDecision:
    name = hostname(query)
    web = policy.document["web"]
    if any(within(name, domain) for domain in ["tongdai111.vn", *web["schoolDomains"]]):
        return DomainDecision(True, "Địa chỉ hỗ trợ hoặc trường học luôn được miễn chặn.")
    if policy.expired(now):
        return DomainDecision(True, "Chính sách ngoại tuyến hết hạn; chế độ mở an toàn.")
    if not web.get("enabled", True):
        return DomainDecision(True, "Bộ lọc đang tạm dừng.")
    alias = SAFE_SEARCH.get(name) if web.get("safeSearch") else None
    if name in web["approvedDomains"]:
        return DomainDecision(True, "Phụ huynh đã đồng ý yêu cầu truy cập tên miền này.", alias)
    for rule in web.get("rules", []):
        matches = within(name, rule["hostname"]) if web.get("includeSubdomains") else name == rule["hostname"]
        if rule["enabled"] and matches:
            return DomainDecision(False, "Tên miền thuộc quy tắc chặn do phụ huynh đặt.")
    classification = sorted(web.get("classification", []), key=lambda item: len(item["hostname"]), reverse=True)
    category = next((item["category"] for item in classification if within(name, item["hostname"])), "unclassified")
    if category in web["blockedCategories"]:
        return DomainDecision(False, f"Nhóm website {category} đang được phụ huynh giới hạn.")
    return DomainDecision(True, "Tên miền được chính sách cho phép.", alias)


def make_event(device_id: str, child_id: str, policy_id: str, kind: str,
               subject: str, duration_sec: int = 0, at: datetime | None = None) -> dict:
    if kind not in EVENT_TYPES or type(duration_sec) is not int or not 0 <= duration_sec <= 86400:
        raise ValueError("Invalid metadata event.")
    if kind in {"domain_query", "blocked_domain"}:
        subject = registrable_domain(subject)
    elif "/" in subject or "\\" in subject or len(subject) > 200:
        raise ValueError("Application subjects must be names, never paths or content.")
    return {
        "ts": (at or datetime.now(timezone.utc)).isoformat(),
        "device_id": device_id, "child_id": child_id, "type": kind,
        "subject": subject, "duration_sec": duration_sec, "policy_id": policy_id,
    }

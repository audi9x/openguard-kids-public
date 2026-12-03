"""Signed policy verification and pure matching, independent of Windows APIs."""

from base64 import b64decode
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache, cached_property
from ipaddress import ip_address
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from publicsuffix2 import PublicSuffixList

CATEGORIES = {"education", "entertainment", "social", "games", "age-restricted", "unclassified"}
EVENT_TYPES = {
    "app_start", "app_stop", "domain_query", "blocked_app", "blocked_domain",
    "quota_warning", "locked", "unlock_request", "override_granted",
}
EVENT_FIELDS = {"ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id"}
PERMANENT_WEB_EXEMPTIONS = frozenset({
    "tongdai111.vn",
    "canhsatpccc.bocongan.gov.vn",
    "vmrcc.gov.vn",
})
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


@cache
def _public_suffixes():
    with Path(__file__).with_name("public_suffix_list.dat").open(encoding="utf-8") as source:
        return PublicSuffixList(source)


def registrable_domain(value: str) -> str | None:
    name = hostname(value)
    if name.endswith(".arpa"):
        return None  # Reverse lookups and infrastructure are not website metadata.
    try:
        ip_address(name)
    except ValueError:
        pass
    else:
        return None
    suffixes = _public_suffixes()
    suffix = suffixes.get_tld(name, strict=True)
    if not suffix or suffix == name:
        return None
    return suffixes.get_sld(name, strict=True)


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

    @cached_property
    def website_domains(self):
        """Normalize the signed lists once instead of for each DNS request."""
        web = self.document["web"]
        exemptions = PERMANENT_WEB_EXEMPTIONS.union(hostname(domain) for domain in web["schoolDomains"])
        approved = frozenset(hostname(domain) for domain in web["approvedDomains"])
        rules = {}
        for rule in web.get("rules", []):
            domain = hostname(rule["hostname"])
            rules[domain] = rules.get(domain, False) or rule["enabled"]
        classification = {}
        for entry in web.get("classification", []):
            classification.setdefault(hostname(entry["hostname"]), entry["category"])
        return exemptions, approved, rules, classification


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
    classification = web.get("classification", [])
    if not isinstance(classification, list):
        raise ValueError("Invalid website classification.")
    for entry in classification:
        if not isinstance(entry, dict) or "hostname" not in entry:
            raise ValueError("Invalid website classification entry.")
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
    skip_cache: bool = False


def domain_decision(policy: VerifiedPolicy, query: str, now: datetime) -> DomainDecision:
    name = hostname(query)
    web = policy.document["web"]
    labels = name.split(".")
    suffixes = [".".join(labels[i:]) for i in range(len(labels) - 1)]
    exemptions, approved, rules, classification = policy.website_domains
    if any(domain in exemptions for domain in suffixes):
        return DomainDecision(True, "Địa chỉ hỗ trợ hoặc trường học luôn được miễn chặn.")
    if policy.expired(now):
        return DomainDecision(True, "Chính sách ngoại tuyến hết hạn; chế độ mở an toàn.")
    candidates = suffixes if web.get("includeSubdomains") else (name,)
    matched_rules = [rules[domain] for domain in candidates if domain in rules]
    category = next((classification[domain] for domain in suffixes if domain in classification), None)
    blocked_categories = web["blockedCategories"]
    if category is None and classification and "unclassified" in blocked_categories and registrable_domain(name):
        # Only a lookup in a populated signed catalog can establish a public website is unclassified.
        category = "unclassified"
    alias = SAFE_SEARCH.get(name) if web.get("safeSearch") else None
    search_endpoint = web.get("safeSearch") and (alias or name in SAFE_SEARCH.values())
    category_blocked = category in blocked_categories and not (category == "unclassified" and search_endpoint)
    if not web.get("enabled", True):
        return DomainDecision(True, "Bộ lọc đang tạm dừng.", skip_cache=bool(matched_rules) or category_blocked)
    # The conventional www address shares the registered site's approval
    # when subdomain scope is enabled. Other approvals stay exact.
    www_alias_approved = (web.get("includeSubdomains") and name.startswith("www.")
                          and name[4:] in approved and registrable_domain(name) == name[4:])
    if name in approved or www_alias_approved:
        return DomainDecision(True, "Phụ huynh đã đồng ý yêu cầu truy cập tên miền này.", alias,
                              skip_cache=bool(matched_rules) or category_blocked)
    if any(matched_rules):
        return DomainDecision(False, "Tên miền thuộc quy tắc chặn do phụ huynh đặt.")
    if category_blocked:
        if category == "unclassified":
            return DomainDecision(False, "Website chưa được phân loại và bố mẹ đã bật chặn các website này.")
        return DomainDecision(False, f"Nhóm website {category} đang được phụ huynh giới hạn.")
    if not classification and "unclassified" in blocked_categories and not search_endpoint:
        return DomainDecision(True, "Chưa có danh mục phân loại để đối chiếu website.", skip_cache=bool(matched_rules))
    return DomainDecision(True, "Tên miền được chính sách cho phép.", alias, skip_cache=bool(matched_rules))


def make_event(device_id: str, child_id: str, policy_id: str, kind: str,
               subject: str, duration_sec: int = 0, at: datetime | None = None) -> dict:
    if kind not in EVENT_TYPES or type(duration_sec) is not int or not 0 <= duration_sec <= 86400:
        raise ValueError("Invalid metadata event.")
    if kind in {"domain_query", "blocked_domain"}:
        subject = registrable_domain(subject)
        if subject is None:
            raise ValueError("DNS activity requires a registrable domain.")
    elif not subject.strip() or re.search(r"[\x00-\x1f/\\]", subject) or len(subject) > 200:
        raise ValueError("Application subjects must be names, never paths or content.")
    return {
        "ts": (at or datetime.now(timezone.utc)).isoformat(),
        "device_id": device_id, "child_id": child_id, "type": kind,
        "subject": subject, "duration_sec": duration_sec, "policy_id": policy_id,
    }

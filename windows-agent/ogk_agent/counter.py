"""Monotonic usage accounting. Wall clock changes cannot refund used quota."""

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .policy import VerifiedPolicy


@dataclass(frozen=True)
class CounterResult:
    charged_seconds: float
    remaining_seconds: float
    warnings: tuple[int, ...]
    must_lock: bool
    reason: str | None
    clock_rollback: bool
    grace_remaining: float | None


class ScreenCounter:
    def __init__(self, policy: VerifiedPolicy, now: datetime, monotonic: float, saved: dict | None = None):
        self.policy = policy
        saved = saved or {}
        self.day = saved.get("day", self._local(now).date().isoformat())
        self.used_seconds = float(saved.get("used_seconds", 0))
        self.extra_seconds = float(saved.get("extra_seconds", 0))
        self.wall_high_water = max(float(saved.get("wall_high_water", now.timestamp())), now.timestamp())
        self.last_monotonic = monotonic
        self.warned = set(saved.get("warned", []))
        grace_remaining = saved.get("grace_remaining")
        self.grace_deadline = monotonic + float(grace_remaining) if grace_remaining is not None else None
        # A service can receive a command before its first one-second tick. Roll
        # yesterday's cache forward now so a new grant is not erased by that tick.
        self.tick(now, monotonic, 301, True, management_allowed=False)

    def _local(self, now: datetime) -> datetime:
        return now.astimezone(ZoneInfo(self.policy.document["timezone"]))

    def snapshot(self) -> dict:
        return {
            "day": self.day, "used_seconds": self.used_seconds,
            "extra_seconds": self.extra_seconds, "wall_high_water": self.wall_high_water,
            "warned": sorted(self.warned),
            "grace_remaining": max(0.0, self.grace_deadline - self.last_monotonic) if self.grace_deadline is not None else None,
        }

    def grant(self, minutes: int):
        if minutes not in (15, 30):
            raise ValueError("Only 15 or 30 minute grants are supported.")
        self.extra_seconds += minutes * 60
        self.grace_deadline = None
        self.warned.clear()

    def effective_quota(self, now: datetime) -> float:
        key = "weekendMinutes" if self._local(now).weekday() >= 5 else "weekdayMinutes"
        return self.policy.document["time"][key] * 60 + self.extra_seconds

    def trusted_now(self) -> datetime:
        """Use the persisted monotonic high-water time for all policy decisions."""
        return datetime.fromtimestamp(self.wall_high_water, timezone.utc)

    def tick(self, now: datetime, monotonic: float, idle_seconds: float, locked: bool,
             management_allowed: bool = True) -> CounterResult:
        elapsed = max(0.0, monotonic - self.last_monotonic)
        self.last_monotonic = monotonic
        rolled_back = now.timestamp() < self.wall_high_water - 2
        self.wall_high_water = max(self.wall_high_water + elapsed, now.timestamp())
        trusted_now = datetime.fromtimestamp(self.wall_high_water, timezone.utc)
        local = self._local(trusted_now)
        new_day = local.date().isoformat()
        if new_day > self.day:
            self.day = new_day
            self.used_seconds = 0
            self.extra_seconds = 0
            self.warned.clear()
            self.grace_deadline = None
        charge = (0.0 if locked or not management_allowed
                  else min(elapsed, max(0.0, 300 - max(0.0, idle_seconds - elapsed))))
        quota = self.effective_quota(trusted_now)
        previous_remaining = max(0.0, quota - self.used_seconds)
        self.used_seconds += charge
        remaining = max(0.0, quota - self.used_seconds)
        allowed = management_allowed and not self.policy.expired(trusted_now)
        warnings = tuple(
            value for value in (10, 5, 1)
            if allowed and remaining <= value * 60 <= previous_remaining and value not in self.warned
        )
        self.warned.update(warnings)
        if remaining > 0:
            self.grace_deadline = None
        elif allowed and self.grace_deadline is None:
            self.grace_deadline = monotonic + 60
        slot = local.hour * 2 + local.minute // 30
        in_schedule = self.policy.document["time"]["weeklySlots"][local.weekday()][slot]
        grace_remaining = max(0.0, self.grace_deadline - monotonic) if self.grace_deadline is not None else None
        reason = None
        if allowed and not in_schedule:
            reason = "Ngoài lịch sử dụng do phụ huynh đặt."
        elif allowed and grace_remaining == 0:
            reason = "Đã hết hạn mức và 60 giây lưu bài."
        return CounterResult(charge, remaining, warnings, reason is not None, reason, rolled_back, grace_remaining)

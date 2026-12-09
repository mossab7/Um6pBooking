"""Centralized booking-window rules for provider-backed resources."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class EligibilityDecision:
    target_date: date
    local_date: date
    earliest_date: date
    latest_date: date
    opening_date: date
    eligible: bool
    expired: bool
    weekday_allowed: bool
    reason: str
    opening_at: datetime | None
    opening_time_verified: bool

    @property
    def waiting_to_open(self) -> bool:
        return not self.eligible and not self.expired and self.weekday_allowed


@dataclass(frozen=True)
class BookingEligibilityPolicy:
    """Calendar-day booking policy, intentionally independent of elapsed hours."""

    timezone: str = "Africa/Casablanca"
    horizon_days: int = 14
    # The gym allocation is Monday–Saturday. Other sports may override this
    # policy once their provider-supported weekdays are known.
    allowed_weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5)
    # Better Campus opening time is not present in captured responses. This is
    # a conservative, configurable first check on the opening date, not a
    # verified provider timestamp.
    opening_check_time: time = time(0, 5)
    opening_time_verified: bool = False

    def local_now(self, now: datetime) -> datetime:
        zone = ZoneInfo(self.timezone)
        return now.astimezone(zone if now.tzinfo else UTC).astimezone(zone)

    def evaluate(self, target: date, now: datetime) -> EligibilityDecision:
        local = self.local_now(now)
        local_date = local.date()
        earliest = local_date
        latest = local_date + timedelta(days=self.horizon_days)
        opening_date = target - timedelta(days=self.horizon_days)
        weekday_allowed = target.weekday() in self.allowed_weekdays
        expired = target < earliest or not weekday_allowed
        eligible = weekday_allowed and earliest <= target <= latest
        reason = "eligible"
        if not weekday_allowed:
            reason = "weekday is not bookable"
        elif target < earliest:
            reason = "booking date has passed"
        elif target > latest:
            reason = "booking window has not opened"
        opening_at = None
        if target > latest:
            opening_at = datetime.combine(
                opening_date, self.opening_check_time, tzinfo=ZoneInfo(self.timezone)
            )
        return EligibilityDecision(
            target,
            local_date,
            earliest,
            latest,
            opening_date,
            eligible,
            expired,
            weekday_allowed,
            reason,
            opening_at,
            self.opening_time_verified,
        )

    def next_run_at(self, target: date, now: datetime) -> datetime | None:
        decision = self.evaluate(target, now)
        if decision.eligible:
            return now if now.tzinfo else now.replace(tzinfo=UTC)
        if decision.opening_at is not None and decision.opening_at <= self.local_now(now):
            return now if now.tzinfo else now.replace(tzinfo=UTC)
        return decision.opening_at.astimezone(UTC) if decision.opening_at else None

    def remaining_starts(
        self, target: date, starts: tuple[str, ...], now: datetime
    ) -> tuple[str, ...]:
        local = self.local_now(now)
        if target != local.date():
            return starts
        return tuple(start for start in starts if time.fromisoformat(start) > local.time())

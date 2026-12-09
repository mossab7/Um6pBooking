from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from .db import Database
from .eligibility import BookingEligibilityPolicy
from .orchestration import choose_slot
from .providers.base import GymProvider, ProviderError
from .scheduler import encode_schedule, parse_schedule


class BookingWorker:
    """Run due intents once; callers can invoke this after restart or on a timer."""

    def __init__(
        self,
        database: Database,
        provider_factory: Callable[[int, str], GymProvider],
        dry_run: bool = True,
        eligibility: BookingEligibilityPolicy | None = None,
    ):
        self.database = database
        self.provider_factory = provider_factory
        self.dry_run = dry_run
        self.eligibility = eligibility or BookingEligibilityPolicy()

    def run_once(self, now: datetime | None = None) -> int:
        current = now or datetime.now(UTC)
        self._extend_indefinite_plans(current)
        processed = 0
        for intent in self.database.list_due_intents(current):
            processed += 1
            self._run_intent(intent, current)
        return processed

    def _extend_indefinite_plans(self, now: datetime) -> None:
        """Maintain a bounded rolling occurrence horizon without provider calls."""
        from .plans import preview_plan

        for plan in self.database.list_active_booking_plans():
            start = date.fromisoformat(plan["start_date"])
            local_date = now.astimezone(ZoneInfo(plan["timezone"])).date()
            weeks_since_start = max(0, (local_date - start).days // 7)
            plan_data = {
                "start_date": plan["start_date"],
                "end_date": plan["end_date"],
                "recurrence_mode": plan["recurrence_mode"],
                "weekly_template": json.loads(plan["weekly_template_json"]),
                "selected_weeks": json.loads(plan["selected_weeks_json"]),
                "excluded_weeks": json.loads(plan["excluded_weeks_json"]),
                "excluded_dates": json.loads(plan["excluded_dates_json"]),
                "overrides": json.loads(plan["overrides_json"]),
            }
            occurrences = preview_plan(
                plan_data,
                horizon_weeks=min(260, weeks_since_start + 52),
                allowed_weekdays=range(6),
            )
            existing = {
                json.loads(item["schedule_json"]).get("selected_date")
                for item in self.database.list_plan_intents(plan["user_id"], plan["id"])
            }
            policy = replace(self.eligibility, timezone=plan["timezone"])
            for occurrence in occurrences:
                if occurrence["date"] in existing:
                    continue
                target = date.fromisoformat(occurrence["date"])
                decision = policy.evaluate(target, now)
                schedule = parse_schedule(
                    {
                        "selected_date": occurrence["date"],
                        "preferred_starts": occurrence["preferred_starts"],
                        "timezone": plan["timezone"],
                        "booking_state": "scheduled" if decision.eligible else "waiting_to_open",
                        "opening_date": decision.opening_date.isoformat(),
                        "opening_time_verified": decision.opening_time_verified,
                    }
                )
                next_run = policy.next_run_at(target, now)
                self.database.create_booking_intent(
                    plan["user_id"],
                    "better-campus",
                    "1370",
                    "8",
                    encode_schedule(schedule),
                    10,
                    0,
                    next_run.astimezone(UTC).isoformat() if next_run else None,
                    plan["id"],
                )
                existing.add(occurrence["date"])

    def _run_intent(self, intent, now: datetime) -> None:
        pause = self.database.get_pause(int(intent["user_id"]))
        if pause is not None:
            until = pause["paused_until"]
            if until is None or datetime.fromisoformat(until) > now:
                return
        schedule = parse_schedule(json.loads(intent["schedule_json"]))
        selected_date = schedule.next_date(now)
        policy = replace(self.eligibility, timezone=schedule.timezone)
        eligibility = policy.evaluate(selected_date, now)
        if eligibility.expired:
            attempt = self.database.attempt_count(int(intent["id"])) + 1
            self.database.reschedule_intent(int(intent["id"]), None, False)
            self.database.record_attempt(
                int(intent["id"]), attempt, "expired", message="session date has passed"
            )
            return
        if not eligibility.eligible:
            opening_at = eligibility.opening_at
            if opening_at is None:
                return
            local_now = policy.local_now(now)
            next_run = now if opening_at <= local_now else opening_at.astimezone(UTC)
            waiting = replace(
                schedule,
                booking_state="waiting_to_open",
                opening_date=eligibility.opening_date,
                opening_time_verified=eligibility.opening_time_verified,
            )
            self.database.update_intent_schedule(int(intent["id"]), encode_schedule(waiting))
            self.database.reschedule_intent(int(intent["id"]), next_run.isoformat(), True)
            return
        remaining = policy.remaining_starts(selected_date, schedule.preferred_starts, now)
        if not remaining:
            attempt = self.database.attempt_count(int(intent["id"])) + 1
            self.database.reschedule_intent(int(intent["id"]), None, False)
            self.database.record_attempt(
                int(intent["id"]), attempt, "expired", message="all preferred sessions have started"
            )
            return
        attempt = self.database.attempt_count(int(intent["id"])) + 1
        max_attempts = int(intent["max_attempts"])
        if max_attempts and attempt > max_attempts:
            self.database.reschedule_intent(int(intent["id"]), None, False)
            return
        if schedule.booking_state != "monitoring":
            self.database.update_intent_schedule(
                int(intent["id"]), encode_schedule(replace(schedule, booking_state="monitoring"))
            )
        if self.database.reservation_exists(
            int(intent["user_id"]), intent["provider"], selected_date.isoformat()
        ):
            self.database.reschedule_intent(int(intent["id"]), None, schedule.weekday is not None)
            return
        try:
            provider = self.provider_factory(int(intent["user_id"]), intent["provider"])
            decision = choose_slot(provider, selected_date, remaining)
            if decision.selected_slot is None:
                self.database.record_attempt(
                    int(intent["id"]), attempt, decision.status, message=decision.reason
                )
                if attempt == 1 and intent["kind"] == "automation" and decision.status == "removed":
                    self.database.create_notification(
                        int(intent["user_id"]),
                        "scheduled_booking_error",
                        f"Scheduled booking could not book {selected_date.isoformat()}: "
                        "the provider no longer exposes the requested session time. "
                        "It may be unavailable because of a holiday, rest day, or schedule change.",
                    )
                self._retry_or_stop(intent, attempt, now)
                return
            if self.dry_run:
                provider_id = "dry-run"
            else:
                provider_id = provider.book(selected_date, decision.selected_slot)
            self.database.record_reservation(
                int(intent["user_id"]),
                int(intent["id"]),
                intent["provider"],
                provider_id,
                selected_date.isoformat(),
                decision.selected_slot.start,
                decision.selected_slot.end,
                "pending" if self.dry_run else "confirmed",
            )
            self.database.record_attempt(
                int(intent["id"]), attempt, "dry_run" if self.dry_run else "confirmed"
            )
            next_date = selected_date + timedelta(days=7) if schedule.weekday is not None else None
            next_run = policy.next_run_at(next_date, now) if next_date else None
            if next_date:
                self.database.update_intent_schedule(
                    int(intent["id"]), encode_schedule(replace(schedule, booking_state="scheduled"))
                )
            self.database.reschedule_intent(
                int(intent["id"]),
                next_run.astimezone(UTC).isoformat() if next_run else None,
                next_date is not None,
            )
        except ProviderError as exc:
            self.database.record_attempt(int(intent["id"]), attempt, "failed", exc.kind, str(exc))
            if attempt == 1 and intent["kind"] == "automation":
                self.database.create_notification(
                    int(intent["user_id"]),
                    "scheduled_booking_error",
                    f"Scheduled booking attempt for {selected_date.isoformat()} failed: {exc}. "
                    "The worker will retry according to the configured policy.",
                )
            self._retry_or_stop(intent, attempt, now, backoff=True)

    def _retry_or_stop(self, intent, attempt: int, now: datetime, backoff: bool = False) -> None:
        max_attempts = int(intent["max_attempts"])
        if max_attempts and attempt >= max_attempts:
            self.database.reschedule_intent(int(intent["id"]), None, False)
            return
        multiplier = min(2 ** min(attempt - 1, 4), 16) if backoff else 1
        delay = int(intent["interval_seconds"]) * multiplier
        self.database.reschedule_intent(
            int(intent["id"]), (now + timedelta(seconds=delay)).isoformat(), True
        )

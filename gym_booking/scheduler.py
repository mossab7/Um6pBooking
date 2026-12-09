from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class BookingSchedule:
    selected_date: date | None
    weekday: int | None
    preferred_starts: tuple[str, ...]
    opening_time: time | None
    timezone: str
    booking_state: str = "scheduled"
    opening_date: date | None = None
    opening_time_verified: bool = False

    def next_date(self, now: datetime) -> date:
        local_now = now.astimezone(ZoneInfo(self.timezone))
        if self.selected_date is not None:
            return self.selected_date
        if self.weekday is None:
            raise ValueError("schedule needs a date or weekday")
        days = (self.weekday - local_now.weekday()) % 7
        if days == 0 and self.opening_time and local_now.time() >= self.opening_time:
            days = 7
        return local_now.date() + timedelta(days=days)


def parse_schedule(payload: dict[str, object]) -> BookingSchedule:
    selected = payload.get("selected_date")
    selected_date = date.fromisoformat(str(selected)) if selected else None
    weekday = int(payload["weekday"]) if payload.get("weekday") is not None else None
    preferred = tuple(str(value) for value in payload.get("preferred_starts", []))
    opening = payload.get("opening_time")
    opening_time = time.fromisoformat(str(opening)) if opening else None
    timezone = str(payload.get("timezone") or "Africa/Casablanca")
    opening_date_value = payload.get("opening_date")
    opening_date = date.fromisoformat(str(opening_date_value)) if opening_date_value else None
    booking_state = str(payload.get("booking_state") or "scheduled")
    opening_time_verified = bool(payload.get("opening_time_verified", False))
    ZoneInfo(timezone)
    if selected_date is None and weekday is None:
        raise ValueError("selected_date or weekday is required")
    if selected_date is not None and weekday is not None:
        raise ValueError("selected_date and weekday cannot both be set")
    if not preferred:
        raise ValueError("at least one preferred start time is required")
    return BookingSchedule(
        selected_date,
        weekday,
        preferred,
        opening_time,
        timezone,
        booking_state,
        opening_date,
        opening_time_verified,
    )


def encode_schedule(schedule: BookingSchedule) -> str:
    return json.dumps(
        {
            "selected_date": schedule.selected_date.isoformat() if schedule.selected_date else None,
            "weekday": schedule.weekday,
            "preferred_starts": list(schedule.preferred_starts),
            "opening_time": schedule.opening_time.isoformat() if schedule.opening_time else None,
            "timezone": schedule.timezone,
            "booking_state": schedule.booking_state,
            "opening_date": schedule.opening_date.isoformat() if schedule.opening_date else None,
            "opening_time_verified": schedule.opening_time_verified,
        },
        sort_keys=True,
    )

from datetime import UTC, datetime

import pytest

from gym_booking.scheduler import encode_schedule, parse_schedule


def test_weekly_schedule_moves_to_next_week_after_opening_time() -> None:
    schedule = parse_schedule(
        {
            "weekday": 0,
            "preferred_starts": ["18:00"],
            "opening_time": "09:00",
            "timezone": "Africa/Casablanca",
        }
    )
    next_date = schedule.next_date(datetime(2026, 12, 7, 10, tzinfo=UTC))
    assert next_date.isoformat() == "2026-12-14"
    assert '"weekday": 0' in encode_schedule(schedule)


def test_schedule_rejects_ambiguous_or_missing_target() -> None:
    with pytest.raises(ValueError):
        parse_schedule({"preferred_starts": ["18:00"]})
    with pytest.raises(ValueError):
        parse_schedule({"selected_date": "2026-12-07", "weekday": 0, "preferred_starts": ["18:00"]})

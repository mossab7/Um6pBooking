from datetime import UTC, date, datetime

from gym_booking.eligibility import BookingEligibilityPolicy


def policy() -> BookingEligibilityPolicy:
    return BookingEligibilityPolicy(timezone="Africa/Casablanca")


def test_inclusive_fourteen_calendar_day_window() -> None:
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    rules = policy()
    assert rules.evaluate(date(2026, 12, 8), now).eligible
    assert rules.evaluate(date(2026, 12, 22), now).eligible
    future = rules.evaluate(date(2026, 12, 23), now)
    assert future.waiting_to_open
    assert future.opening_date == date(2026, 12, 9)
    assert future.opening_at is not None
    assert not future.opening_time_verified


def test_past_is_expired_and_sunday_is_not_a_gym_day() -> None:
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)
    rules = policy()
    assert rules.evaluate(date(2026, 12, 7), now).expired
    sunday = rules.evaluate(date(2026, 12, 13), now)
    assert not sunday.eligible
    assert sunday.expired
    assert not sunday.weekday_allowed


def test_calendar_math_handles_year_boundary_and_leap_year() -> None:
    rules = policy()
    new_year = rules.evaluate(date(2027, 1, 1), datetime(2026, 12, 20, 12, tzinfo=UTC))
    assert new_year.opening_date == date(2026, 12, 18)
    leap = rules.evaluate(date(2028, 3, 1), datetime(2028, 2, 15, 12, tzinfo=UTC))
    assert leap.opening_date == date(2028, 2, 16)


def test_expired_same_day_preferences_are_removed_in_order() -> None:
    rules = policy()
    now = datetime(2026, 12, 8, 17, 30, tzinfo=UTC)
    assert rules.remaining_starts(date(2026, 12, 8), ("18:00", "19:00", "20:00"), now) == (
        "19:00",
        "20:00",
    )

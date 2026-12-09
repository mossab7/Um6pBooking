from datetime import date

import pytest

from gym_booking.plans import preview_plan, validate_plan


def plan_payload(**overrides):
    value = {
        "name": "Spring training",
        "recurrence_mode": "selected_weeks",
        "start_date": "2026-12-07",
        "selected_weeks": ["2026-W50", "2026-W52"],
        "weekly_template": {"0": ["18:00", "19:00"], "2": ["20:00"]},
    }
    value.update(overrides)
    return value


def test_preview_supports_non_consecutive_weeks_and_ordered_alternatives():
    plan = validate_plan(plan_payload(), "Africa/Casablanca")
    preview = preview_plan(plan)
    assert [item["date"] for item in preview] == [
        "2026-12-07",
        "2026-12-09",
        "2026-12-21",
        "2026-12-23",
    ]
    assert preview[0]["preferred_starts"] == ["18:00", "19:00"]


def test_preview_applies_week_override_and_excluded_date():
    plan = validate_plan(
        plan_payload(
            recurrence_mode="date_range",
            end_date="2026-12-20",
            excluded_dates=["2026-12-07"],
            overrides={"2026-W50": {"0": ["21:00"], "5": ["10:00"]}},
        ),
        "Africa/Casablanca",
    )
    preview = preview_plan(plan)
    assert {item["date"] for item in preview} == {"2026-12-12", "2026-12-14", "2026-12-16"}
    assert preview[0]["source"] == "override"
    assert preview[1]["source"] == "template"


def test_indefinite_preview_is_bounded():
    plan = validate_plan(
        plan_payload(
            recurrence_mode="indefinite",
            selected_weeks=[],
            weekly_template={"0": ["18:00"]},
        ),
        "Africa/Casablanca",
    )
    preview = preview_plan(plan, horizon_weeks=3)
    assert len(preview) == 3
    assert preview[-1]["date"] == "2026-12-21"


@pytest.mark.parametrize(
    "payload",
    [
        plan_payload(name=""),
        plan_payload(recurrence_mode="date_range"),
        plan_payload(weekly_template={"0": ["25:00"]}),
        plan_payload(selected_weeks=[], recurrence_mode="selected_weeks"),
    ],
)
def test_invalid_plans_are_rejected(payload):
    with pytest.raises(ValueError):
        validate_plan(payload, "Africa/Casablanca")


def test_week_keys_follow_iso_calendar():
    plan = validate_plan(
        plan_payload(
            recurrence_mode="date_range",
            end_date="2027-01-04",
            weekly_template={"0": ["18:00"]},
        ),
        "Africa/Casablanca",
    )
    assert preview_plan(plan)[-1]["date"] == date(2027, 1, 4).isoformat()

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

VALID_MODES = {"selected_weeks", "date_range", "indefinite"}


def week_key(value: date) -> str:
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def _date_range(start: date, end: date):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def validate_plan(payload: dict[str, Any], timezone: str) -> dict[str, Any]:
    name = str(payload.get("name", "")).strip()
    if not name or len(name) > 120:
        raise ValueError("plan name is required and must be at most 120 characters")
    mode = str(payload.get("recurrence_mode", "")).strip()
    if mode not in VALID_MODES:
        raise ValueError("recurrence_mode must be selected_weeks, date_range, or indefinite")
    start = date.fromisoformat(str(payload.get("start_date")))
    end_value = payload.get("end_date")
    end = date.fromisoformat(str(end_value)) if end_value else None
    if end and end < start:
        raise ValueError("end_date cannot be before start_date")
    if end and (end - start).days > 366:
        raise ValueError("date range must not exceed 366 days")
    if mode == "date_range" and end is None:
        raise ValueError("date_range plans require end_date")
    if mode == "selected_weeks" and not payload.get("selected_weeks"):
        raise ValueError("selected_weeks plans require at least one selected week")
    ZoneInfo(str(payload.get("timezone") or timezone))
    template = _normalize_template(payload.get("weekly_template"))
    selected_weeks = _normalize_strings(payload.get("selected_weeks", []), 1000)
    excluded_weeks = _normalize_strings(payload.get("excluded_weeks", []), 1000)
    excluded_dates = _normalize_dates(payload.get("excluded_dates", []), 5000)
    overrides = _normalize_overrides(payload.get("overrides", {}))
    # Sunday is not a supported gym booking day. Keep this invariant at the
    # persistence boundary so clients cannot create hidden Sunday occurrences.
    template["6"] = []
    overrides = {key: {**value, "6": []} for key, value in overrides.items()}
    if not any(template.values()) and not overrides:
        raise ValueError("select at least one preferred session")
    replacement = bool(payload.get("replacement_enabled", False))
    return {
        "name": name,
        "service_id": str(payload.get("service_id") or "1370").strip(),
        "allowance_id": str(payload.get("allowance_id") or "8").strip(),
        "recurrence_mode": mode,
        "start_date": start.isoformat(),
        "end_date": end.isoformat() if end else None,
        "timezone": str(payload.get("timezone") or timezone),
        "weekly_template": template,
        "selected_weeks": selected_weeks,
        "excluded_weeks": excluded_weeks,
        "excluded_dates": excluded_dates,
        "overrides": overrides,
        "monitoring_enabled": bool(payload.get("monitoring_enabled", False)),
        "replacement_enabled": replacement,
    }


def _normalize_template(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        raise ValueError("weekly_template must be an object keyed by weekday 0-6")
    result: dict[str, list[str]] = {str(day): [] for day in range(7)}
    for key, starts in value.items():
        if str(key) not in result or not isinstance(starts, list) or len(starts) > 24:
            raise ValueError("weekly_template must contain lists for weekday keys 0-6")
        normalized = []
        for start in starts:
            text = str(start)
            if len(text) != 5 or text[2] != ":":
                raise ValueError("preferred session times must use HH:MM")
            hour, minute = text.split(":")
            if not (
                hour.isdigit()
                and minute.isdigit()
                and 0 <= int(hour) <= 23
                and 0 <= int(minute) <= 59
            ):
                raise ValueError("preferred session times must use HH:MM")
            if text not in normalized:
                normalized.append(text)
        result[str(key)] = normalized
    return result


def _normalize_strings(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("expected a bounded list")
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def _normalize_dates(value: Any, limit: int) -> list[str]:
    values = _normalize_strings(value, limit)
    for item in values:
        date.fromisoformat(item)
    return values


def _normalize_overrides(value: Any) -> dict[str, dict[str, list[str]]]:
    if not isinstance(value, dict) or len(value) > 1000:
        raise ValueError("overrides must be a bounded object")
    result: dict[str, dict[str, list[str]]] = {}
    for key, template in value.items():
        date.fromisoformat(str(key)) if "-W" not in str(key) else _week_start(str(key))
        result[str(key)] = _normalize_template(template)
    return result


def _week_start(key: str) -> date:
    year_text, week_text = key.split("-W", 1)
    return date.fromisocalendar(int(year_text), int(week_text), 1)


def preview_plan(
    plan: dict[str, Any], horizon_weeks: int = 8, allowed_weekdays: set[int] | range | None = None
) -> list[dict[str, Any]]:
    start = date.fromisoformat(plan["start_date"])
    configured_end = date.fromisoformat(plan["end_date"]) if plan.get("end_date") else None
    if plan["recurrence_mode"] == "indefinite":
        end = start + timedelta(weeks=max(1, min(horizon_weeks, 52))) - timedelta(days=1)
    elif plan["recurrence_mode"] == "selected_weeks":
        selected = plan["selected_weeks"]
        end = max((_week_start(item) for item in selected), default=start) + timedelta(days=6)
    else:
        end = configured_end or start
    if configured_end:
        end = min(end, configured_end)
    excluded_dates = set(plan.get("excluded_dates", []))
    excluded_weeks = set(plan.get("excluded_weeks", []))
    occurrences = []
    for current in _date_range(start, end):
        if allowed_weekdays is not None and current.weekday() not in allowed_weekdays:
            continue
        key = week_key(current)
        if current.isoformat() in excluded_dates or key in excluded_weeks:
            continue
        if plan["recurrence_mode"] == "selected_weeks" and key not in set(plan["selected_weeks"]):
            continue
        overrides = plan.get("overrides", {})
        template = overrides.get(current.isoformat(), overrides.get(key, plan["weekly_template"]))
        starts = list(template.get(str(current.weekday()), []))
        if starts:
            occurrences.append(
                {
                    "date": current.isoformat(),
                    "week": key,
                    "preferred_starts": starts,
                    "source": "override"
                    if key in overrides or current.isoformat() in overrides
                    else "template",
                }
            )
    return occurrences

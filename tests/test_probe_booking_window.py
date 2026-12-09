from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from gym_booking.providers.better_campus import BetterCampusProvider
from scripts.probe_booking_window import (
    BookingWindowProbe,
    Observation,
    ObservationWriter,
    OpeningTracker,
    RequestEvent,
)

ZONE = ZoneInfo("Africa/Casablanca")
TARGET = "2026-12-09"
PAGE = (
    b'<main>AVAILABLE SLOTS</main>{"id":"slot-1","resource":"resource-1",'
    b'"start":"18:00","end":"19:00","capacity":20,"reserved":19,'
    b'"canBook":true,"waitingList":false}'
)


class FixtureTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.events = []
        self.cookie = "session=fixture"

    def __call__(self, url, method, data, content_type, cookie):
        del method, data, content_type, cookie
        status, headers, body = self.responses.pop(0)
        started = datetime(2026, 12, 8, 23, 59, 59, 100000, tzinfo=ZONE)
        finished = datetime(2026, 12, 8, 23, 59, 59, 200000, tzinfo=ZONE)
        self.events.append(
            RequestEvent(started, finished, 100.0, url, "GET", status, headers, body)
        )
        return status, headers, body


def test_rate_limit_retry_after_is_respected_and_recorded():
    transport = FixtureTransport([(429, {"Retry-After": "3"}, b"limited"), (200, {}, PAGE)])
    provider = BetterCampusProvider(
        "student@example.test",
        "unused",
        allowance_id="8",
        transport=transport,
        cookie="session=fixture",
    )
    sleeps = []
    probe = BookingWindowProbe(provider, transport, ZONE, sleep=sleeps.append)

    observation = probe.observe(date.fromisoformat(TARGET), "Gym", "1370", "8")

    assert observation.http_status == 200
    assert observation.http_statuses == [429, 200]
    assert observation.retry_delays_seconds == [3.0]
    assert sleeps == [3.0]
    assert observation.sessions_bookable is True
    assert observation.available_spots == {"18:00": 1}


def make_observation(timestamp, *, sessions, bookable=False, capacity=False):
    return Observation(
        timestamp, timestamp, 10.0, TARGET, "Gym", "1370", "8", 200, [200], 1,
        bool(sessions), bool(sessions), bookable, capacity,
        sessions, {item: bookable for item in sessions},
        {item: 20 for item in sessions}, {item: 20 if not capacity else 19 for item in sessions},
        {item: 0 if not capacity else 1 for item in sessions}, ["resource-1"], [], None, None, [],
    )


def test_opening_tracker_distinguishes_visibility_bookability_and_capacity():
    tracker = OpeningTracker()
    tracker.add(make_observation("2026-12-08T23:59:00.000+01:00", sessions=[]))
    tracker.add(make_observation("2026-12-09T00:00:10.000+01:00", sessions=["18:00"]))
    tracker.add(
        make_observation("2026-12-09T00:00:40.000+01:00", sessions=["18:00"], bookable=True)
    )
    tracker.add(
        make_observation(
            "2026-12-09T00:01:10.000+01:00",
            sessions=["18:00"],
            bookable=True,
            capacity=True,
        )
    )

    summary = tracker.summary()

    assert summary["first_sessions_appeared"] == "2026-12-09T00:00:10.000+01:00"
    assert summary["first_session_bookable"] == "2026-12-09T00:00:40.000+01:00"
    assert summary["first_capacity_available"] == "2026-12-09T00:01:10.000+01:00"
    assert summary["all_sessions_appeared_simultaneously"] is True
    assert summary["visible_opening_interval"] == {
        "after": "2026-12-08T23:59:00.000+01:00",
        "at_or_before": "2026-12-09T00:00:10.000+01:00",
    }


def test_writer_flushes_jsonl_and_csv_immediately(tmp_path: Path):
    writer = ObservationWriter(tmp_path, "night")
    observation = make_observation("2026-12-09T00:00:10.000+01:00", sessions=["18:00"])
    writer.write(observation)
    assert (tmp_path / "night.jsonl").read_text(encoding="utf-8").count("\n") == 1
    assert "target_date" in (tmp_path / "night.csv").read_text(encoding="utf-8")
    writer.write_summary({"observations": 1})
    writer.close()
    assert '"observations": 1' in (tmp_path / "night.summary.json").read_text(encoding="utf-8")

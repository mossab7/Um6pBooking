#!/usr/bin/env python3
"""Read-only overnight investigation of the Better Campus booking window.

The probe authenticates once, then polls one allocation's date page.  It never
calls the provider booking or cancellation endpoints.  Output is written
incrementally so an interrupted overnight run remains useful.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import logging
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

# Make ``uv run python scripts/probe_booking_window.py`` work from the project
# root without requiring callers to set PYTHONPATH manually.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from gym_booking.providers.base import ProviderError, ProviderSlot  # noqa: E402
from gym_booking.providers.better_campus import (  # noqa: E402
    DEFAULT_BASE_URL,
    BetterCampusProvider,
)

LOGGER = logging.getLogger("booking_window_probe")
DEFAULT_TIMEZONE = "Africa/Casablanca"
DEFAULT_POLL_SECONDS = 60
DEFAULT_NEAR_MIDNIGHT_SECONDS = 30
MIN_POLL_SECONDS = 10
RETRY_LIMIT = 5
RETRY_CAP_SECONDS = 15 * 60


def parse_clock(value: str) -> clock_time:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as exc:
        raise argparse.ArgumentTypeError("time must use HH:MM") from exc


def parse_nonnegative_float(value: str) -> float:
    try:
        result = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if result < 0:
        raise argparse.ArgumentTypeError("must be non-negative")
    return result


def local_stamp(moment: datetime, zone: ZoneInfo) -> str:
    return moment.astimezone(zone).isoformat(timespec="milliseconds")


def retry_after_seconds(headers: dict[str, str]) -> float | None:
    value = next((v for k, v in headers.items() if k.lower() == "retry-after"), None)
    if value is None:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        return None


def backoff_seconds(retry_number: int, retry_after: float | None = None) -> float:
    if retry_after is not None:
        return min(retry_after, RETRY_CAP_SECONDS)
    return min(float(2 ** retry_number), RETRY_CAP_SECONDS)


@dataclass
class RequestEvent:
    started_at: datetime
    finished_at: datetime
    duration_ms: float
    url: str
    method: str
    status: int
    headers: dict[str, str]
    body: bytes
    error: str | None = None


class RecordingTransport:
    """urllib transport compatible with BetterCampusProvider's test hook."""

    def __init__(self, zone: ZoneInfo, timeout: float = 20.0):
        self.zone = zone
        self.timeout = timeout
        self.cookie: str | None = None
        self.events: list[RequestEvent] = []

    def __call__(
        self,
        url: str,
        method: str,
        data: bytes | None,
        content_type: str | None,
        cookie: str | None,
    ) -> tuple[int, dict[str, str], bytes]:
        started = datetime.now(self.zone)
        started_clock = monotonic()
        headers = {"Accept": "*/*", "User-Agent": "GymBookingWindowProbe/1.0"}
        active_cookie = self.cookie or cookie
        if active_cookie:
            headers["Cookie"] = active_cookie
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        status = 599
        response_headers: dict[str, str] = {}
        body = b""
        error: str | None = None
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
                response_headers = {str(k): str(v) for k, v in response.headers.items()}
                body = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            response_headers = {str(k): str(v) for k, v in exc.headers.items()}
            body = exc.read()
            error = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            error = f"network error: {type(exc).__name__}"
        finished = datetime.now(self.zone)
        self.events.append(
            RequestEvent(
                started,
                finished,
                (monotonic() - started_clock) * 1000,
                url,
                method,
                status,
                response_headers,
                body,
                error,
            )
        )
        set_cookie = next(
            (v for k, v in response_headers.items() if k.lower() == "set-cookie"), None
        )
        if set_cookie:
            self.cookie = set_cookie.split(";", 1)[0]
        return status, response_headers, body


def opening_metadata(document: bytes) -> list[str]:
    """Return only small key/value snippets, never the full provider document."""
    text = document.decode("utf-8", "replace")
    found: list[str] = []
    pattern = re.compile(
        r'"([^"]*(?:opening|available.?from|book.?from|window)[^"]*)"\s*:\s*([^,}\]]+)',
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        item = f"{match.group(1)}={match.group(2).strip()[:120]}"
        if item not in found:
            found.append(item)
    return found


@dataclass
class Observation:
    request_timestamp: str
    response_timestamp: str
    request_duration_ms: float
    target_date: str
    sport: str
    service_id: str
    allowance_id: str
    http_status: int | None
    http_statuses: list[int]
    request_count: int
    date_visible: bool
    sessions_appeared: bool
    sessions_bookable: bool
    capacity_available: bool
    session_times: list[str]
    can_book: dict[str, bool]
    capacity: dict[str, int]
    reserved: dict[str, int]
    available_spots: dict[str, int]
    resources: list[str]
    opening_metadata: list[str]
    provider_error: str | None = None
    restriction: str | None = None
    retry_delays_seconds: list[float] = field(default_factory=list)


def _target_events(
    events: list[RequestEvent], target: date, service: str, allowance: str
) -> list[RequestEvent]:
    marker = f"/services/{service}/{allowance}?date={target.isoformat()}"
    return [event for event in events if marker in event.url]


class OpeningTracker:
    def __init__(self) -> None:
        self.observations: list[Observation] = []

    def add(self, observation: Observation) -> None:
        self.observations.append(observation)

    def summary(self) -> dict[str, Any]:
        observations = self.observations
        visible = [item for item in observations if item.sessions_appeared]
        bookable = [item for item in observations if item.sessions_bookable]
        available = [item for item in observations if item.capacity_available]
        def first(items: list[Observation]) -> str | None:
            return items[0].request_timestamp if items else None
        def last(items: list[Observation]) -> str | None:
            return items[-1].request_timestamp if items else None
        first_visible = first(visible)
        first_bookable = first(bookable)
        first_available = first(available)
        last_unavailable = None
        for item in observations:
            if not item.sessions_appeared:
                last_unavailable = item.request_timestamp
        return {
            "observations": len(observations),
            "target_date": observations[0].target_date if observations else None,
            "last_observation_without_sessions": last_unavailable,
            "first_sessions_appeared": first_visible,
            "first_session_bookable": first_bookable,
            "first_capacity_available": first_available,
            "visible_opening_interval": self._interval(last_unavailable, first_visible),
            "bookable_opening_interval": self._interval(
                last([item for item in observations if not item.sessions_bookable]), first_bookable
            ),
            "capacity_opening_interval": self._interval(
                last([item for item in observations if not item.capacity_available]),
                first_available,
            ),
            "all_sessions_appeared_simultaneously": self._all_times_same(visible),
            "sessions_seen_after_first_visibility": sorted(
                {time for item in visible for time in item.session_times}
            ),
            "errors": sum(1 for item in observations if item.provider_error),
            "note": "Times are observation bounds, not exact provider timestamps.",
        }

    @staticmethod
    def _interval(previous: str | None, first: str | None) -> dict[str, str | None] | None:
        if not first:
            return None
        return {"after": previous, "at_or_before": first}

    @staticmethod
    def _all_times_same(observations: list[Observation]) -> bool | None:
        if not observations:
            return None
        return len({tuple(item.session_times) for item in observations}) == 1


class BookingWindowProbe:
    def __init__(
        self,
        provider: BetterCampusProvider,
        transport: RecordingTransport,
        zone: ZoneInfo,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[ZoneInfo], datetime] | None = None,
    ):
        self.provider = provider
        self.transport = transport
        self.zone = zone
        self.sleep = sleep
        self.now = now or (lambda current_zone: datetime.now(current_zone))

    def observe(
        self,
        target: date,
        sport: str,
        service_id: str,
        allowance_id: str,
        retries: int = RETRY_LIMIT,
    ) -> Observation:
        before = len(self.transport.events)
        retry_delays: list[float] = []
        provider_error: str | None = None
        slots: list[ProviderSlot] = []
        for attempt in range(retries + 1):
            try:
                slots = self.provider.list_slots(target)
                provider_error = None
                break
            except ProviderError as exc:
                provider_error = f"{exc.kind}: {exc}"
                if not exc.retryable and exc.kind != "auth":
                    break
                if attempt >= retries:
                    break
                events = _target_events(
                    self.transport.events[before:], target, service_id, allowance_id
                )
                headers = events[-1].headers if events else {}
                delay = backoff_seconds(attempt, retry_after_seconds(headers))
                retry_delays.append(delay)
                self.sleep(delay)
                if exc.kind == "auth":
                    # Reuse the adapter's credentials only after an auth failure;
                    # this is recovery, not per-observation authentication.
                    self.provider.authenticate(self.provider.email, self.provider.password)
        events = _target_events(self.transport.events[before:], target, service_id, allowance_id)
        now = self.now(self.zone)
        if events:
            first_event, last_event = events[0], events[-1]
            request_timestamp = local_stamp(first_event.started_at, self.zone)
            response_timestamp = local_stamp(last_event.finished_at, self.zone)
            duration = (last_event.finished_at - first_event.started_at).total_seconds() * 1000
            statuses = [event.status for event in events]
            raw_body = last_event.body
            status = last_event.status
            metadata = opening_metadata(raw_body)
        else:
            request_timestamp = local_stamp(now, self.zone)
            response_timestamp = request_timestamp
            duration = 0.0
            statuses = []
            raw_body = b""
            status = None
            metadata = []
        normalized = raw_body.decode("utf-8", "replace").upper()
        date_visible = bool(slots) or "AVAILABLE SLOTS" in normalized
        times = [slot.start for slot in slots]
        can_book = {slot.start: slot.can_book for slot in slots}
        capacity = {slot.start: slot.capacity for slot in slots}
        reserved = {slot.start: slot.reserved for slot in slots}
        available_spots = {slot.start: slot.available_spots for slot in slots}
        restriction = None
        if statuses and statuses[-1] in (401, 403):
            restriction = "authentication required or session rejected"
        elif statuses and statuses[-1] == 429:
            restriction = "provider rate limited the request"
        elif not date_visible and not provider_error:
            restriction = "date page was not visible or was not a valid allocation page"
        return Observation(
            request_timestamp,
            response_timestamp,
            round(duration, 3),
            target.isoformat(),
            sport,
            service_id,
            allowance_id,
            status,
            statuses,
            len(events),
            date_visible,
            bool(slots),
            any(can_book.values()),
            any(value > 0 for value in available_spots.values()),
            times,
            can_book,
            capacity,
            reserved,
            available_spots,
            sorted({slot.resource_id for slot in slots}),
            metadata,
            provider_error,
            restriction,
            retry_delays,
        )


CSV_FIELDS = [
    "request_timestamp", "response_timestamp", "request_duration_ms", "target_date", "sport",
    "service_id", "allowance_id", "http_status", "http_statuses", "request_count", "date_visible",
    "sessions_appeared", "sessions_bookable", "capacity_available", "session_times", "can_book",
    "capacity", "reserved", "available_spots", "resources", "opening_metadata", "provider_error",
    "restriction", "retry_delays_seconds",
]


def observation_row(observation: Observation) -> dict[str, Any]:
    row = asdict(observation)
    for key in CSV_FIELDS:
        if isinstance(row.get(key), (list, dict)):
            row[key] = json.dumps(row[key], ensure_ascii=False, separators=(",", ":"))
    return row


class ObservationWriter:
    def __init__(self, output_dir: Path, stem: str):
        output_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = output_dir / f"{stem}.jsonl"
        self.csv_path = output_dir / f"{stem}.csv"
        self.summary_path = output_dir / f"{stem}.summary.json"
        self._csv = self.csv_path.open("a", newline="", encoding="utf-8")
        self._jsonl = self.jsonl_path.open("a", encoding="utf-8")
        self._csv_writer = csv.DictWriter(self._csv, fieldnames=CSV_FIELDS)
        if self.csv_path.stat().st_size == 0:
            self._csv_writer.writeheader()
            self._csv.flush()

    def write(self, observation: Observation) -> None:
        self._jsonl.write(json.dumps(asdict(observation), ensure_ascii=False) + "\n")
        self._jsonl.flush()
        self._csv_writer.writerow(observation_row(observation))
        self._csv.flush()

    def write_summary(self, summary: dict[str, Any]) -> None:
        self.summary_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def close(self) -> None:
        self._jsonl.close()
        self._csv.close()


def in_window(moment: datetime, start: clock_time, stop: clock_time) -> bool:
    current = moment.timetz().replace(tzinfo=None)
    if start < stop:
        return start <= current < stop
    return current >= start or current < stop


def next_start(moment: datetime, start: clock_time) -> datetime:
    candidate = datetime.combine(moment.date(), start, tzinfo=moment.tzinfo)
    if candidate <= moment:
        candidate += timedelta(days=1)
    return candidate


def observation_target(moment: datetime, start: clock_time, horizon_days: int) -> date:
    transition_date = (
        moment.date() + timedelta(days=1)
        if moment.timetz().replace(tzinfo=None) >= start
        else moment.date()
    )
    return transition_date + timedelta(days=horizon_days)


def seconds_until(moment: datetime, target: datetime) -> float:
    return max(0.0, (target - moment).total_seconds())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", default=os.environ.get("BETTER_CAMPUS_EMAIL"))
    parser.add_argument("--cookie-header", default=os.environ.get("BETTER_CAMPUS_COOKIE"))
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--service-id", default="1370")
    parser.add_argument("--allowance-id", default="8")
    parser.add_argument("--sport", default="Strength training & Cardio")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument("--start-time", type=parse_clock, default=clock_time(23, 30))
    parser.add_argument("--stop-time", type=parse_clock, default=clock_time(8, 0))
    parser.add_argument("--horizon-days", type=int, default=14)
    parser.add_argument(
        "--poll-interval", type=parse_nonnegative_float, default=DEFAULT_POLL_SECONDS
    )
    parser.add_argument(
        "--near-midnight-interval",
        type=parse_nonnegative_float,
        default=DEFAULT_NEAR_MIDNIGHT_SECONDS,
    )
    parser.add_argument("--midnight-window-minutes", type=float, default=15)
    parser.add_argument("--allow-increased-frequency", action="store_true")
    parser.add_argument("--nights", type=int, default=1, help="0 runs indefinitely")
    parser.add_argument("--output-dir", type=Path, default=Path("data/booking-window-probes"))
    parser.add_argument("--target-date", type=date.fromisoformat, help="fixture/testing override")
    return parser


def make_provider(args: argparse.Namespace, transport: RecordingTransport) -> BetterCampusProvider:
    email = args.email
    cookie = args.cookie_header
    password = ""
    if not cookie:
        if not email:
            raise SystemExit(
                "provide --email/BETTER_CAMPUS_EMAIL or "
                "--cookie-header/BETTER_CAMPUS_COOKIE"
            )
        password = getpass.getpass("Better Campus password (not logged): ")
    return BetterCampusProvider(
        email or "probe-session@invalid",
        password,
        service_id=args.service_id,
        allowance_id=args.allowance_id,
        base_url=args.base_url,
        transport=transport,
        cookie=cookie,
    )


def run_night(
    args: argparse.Namespace,
    probe: BookingWindowProbe,
    writer: ObservationWriter,
    target: date,
    end: datetime,
) -> OpeningTracker:
    tracker = OpeningTracker()
    while datetime.now(probe.zone) < end and not STOP_REQUESTED:
        observation = probe.observe(target, args.sport, args.service_id, args.allowance_id)
        tracker.add(observation)
        writer.write(observation)
        print(
            f"{observation.request_timestamp} target={target} status={observation.http_status} "
            f"visible={observation.sessions_appeared} bookable={observation.sessions_bookable} "
            f"capacity={observation.capacity_available} "
            f"times={','.join(observation.session_times) or '-'}",
            flush=True,
        )
        now = datetime.now(probe.zone)
        seconds = args.poll_interval
        if args.allow_increased_frequency:
            minutes_since_midnight = now.hour * 60 + now.minute + now.second / 60
            near_midnight = (
                minutes_since_midnight <= args.midnight_window_minutes
                or minutes_since_midnight >= 1440 - args.midnight_window_minutes
            )
            if near_midnight:
                seconds = min(seconds, max(MIN_POLL_SECONDS, args.near_midnight_interval))
        probe.sleep(min(seconds, seconds_until(now, end)))
    summary = tracker.summary()
    writer.write_summary(summary)
    print(f"Summary: {json.dumps(summary, ensure_ascii=False)}", flush=True)
    return tracker


STOP_REQUESTED = False


def request_stop(signum: int, frame: Any) -> None:
    del signum, frame
    global STOP_REQUESTED
    STOP_REQUESTED = True
    print(
        "Stop requested; finishing the current observation and writing the summary.",
        file=sys.stderr,
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.poll_interval < MIN_POLL_SECONDS or args.near_midnight_interval < MIN_POLL_SECONDS:
        raise SystemExit(f"poll intervals must be at least {MIN_POLL_SECONDS} seconds")
    if args.nights < 0:
        raise SystemExit("--nights must be 0 or greater")
    if args.midnight_window_minutes < 0:
        raise SystemExit("--midnight-window-minutes must be non-negative")
    zone = ZoneInfo(args.timezone)
    transport = RecordingTransport(zone)
    provider = make_provider(args, transport)
    if not args.cookie_header:
        provider.authenticate(provider.email, provider.password)
    probe = BookingWindowProbe(provider, transport, zone)
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    nights_completed = 0
    try:
        while args.nights == 0 or nights_completed < args.nights:
            now = datetime.now(zone)
            if not in_window(now, args.start_time, args.stop_time):
                wait_until = next_start(now, args.start_time)
                print(
                    f"Waiting until {local_stamp(wait_until, zone)} to begin observation",
                    flush=True,
                )
                while not STOP_REQUESTED:
                    delay = seconds_until(datetime.now(zone), wait_until)
                    if delay <= 0:
                        break
                    time.sleep(min(delay, 30))
                if STOP_REQUESTED:
                    break
                now = datetime.now(zone)
            target = args.target_date or observation_target(now, args.start_time, args.horizon_days)
            end_date = (
                now.date() + timedelta(days=1)
                if args.start_time >= args.stop_time
                and now.timetz().replace(tzinfo=None) >= args.start_time
                else now.date()
            )
            end = datetime.combine(end_date, args.stop_time, tzinfo=zone)
            if end <= now:
                end += timedelta(days=1)
            stem = f"{now.date().isoformat()}-{args.service_id}-{args.allowance_id}"
            writer = ObservationWriter(args.output_dir, stem)
            try:
                run_night(args, probe, writer, target, end)
            finally:
                writer.close()
            nights_completed += 1
            if STOP_REQUESTED:
                break
    finally:
        print(f"Observation finished; nights completed: {nights_completed}", flush=True)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(main())

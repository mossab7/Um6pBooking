#!/usr/bin/env python3
"""Conservative Better Campus appointment watcher.

The script intentionally defaults to dry-run mode.  Authentication is supplied
as a Cookie header through BETTER_CAMPUS_COOKIE or --cookie-header; credentials
are never stored by this script.
"""

from __future__ import annotations

import argparse
import getpass
import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any

DEFAULT_BASE_URL = "https://better-campus.vercel.app"
SLOT_OBJECT_RE = re.compile(r'"slot"\s*:\s*\{(?P<body>[^{}]*)\}')
DURATION_RE = re.compile(r"^(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>[smh])$", re.IGNORECASE)


@dataclass(frozen=True)
class Slot:
    slot_id: str
    resource: str
    start: str
    end: str
    capacity: int
    reserved: int
    can_book: bool
    waiting_list: bool

    @property
    def available_spots(self) -> int:
        return max(self.capacity - self.reserved, 0)


class BookingError(RuntimeError):
    """Raised for an error that should stop polling."""


def parse_duration(value: str) -> float:
    """Parse a polling duration such as 60s, 1m, or 1h into seconds."""

    match = DURATION_RE.fullmatch(value.strip())
    if not match:
        raise argparse.ArgumentTypeError("duration must look like 60s, 1m, or 1h")
    multipliers = {"s": 1.0, "m": 60.0, "h": 3600.0}
    return float(match.group("amount")) * multipliers[match.group("unit").lower()]


def _field(body: str, name: str) -> str | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*"([^"]*)"', body)
    return match.group(1) if match else None


def _number(body: str, name: str) -> int | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*(-?\d+)', body)
    return int(match.group(1)) if match else None


def _boolean(body: str, name: str) -> bool | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*(true|false)', body)
    return match.group(1) == "true" if match else None


def parse_slots(document: str) -> list[Slot]:
    """Extract slot objects from the HTML/Next.js flight response."""

    # Flight payloads commonly escape quotes and HTML entities inside script
    # elements.  This normalization does not execute or evaluate page content.
    normalized = html.unescape(document).replace(r"\"", '"')
    slots: list[Slot] = []
    seen: set[tuple[str, str]] = set()
    for match in SLOT_OBJECT_RE.finditer(normalized):
        body = match.group("body")
        values: dict[str, Any] = {
            "slot_id": _field(body, "id"),
            "resource": _field(body, "resource"),
            "start": _field(body, "start"),
            "end": _field(body, "end"),
            "capacity": _number(body, "capacity"),
            "reserved": _number(body, "reserved"),
            "can_book": _boolean(body, "canBook"),
            "waiting_list": _boolean(body, "waitingList"),
        }
        if not all(values[name] is not None for name in values):
            continue
        key = (values["slot_id"], values["start"])
        if key in seen:
            continue
        seen.add(key)
        slots.append(Slot(**values))
    return slots


def _request(
    url: str,
    *,
    cookie_header: str,
    method: str = "GET",
    data: bytes | None = None,
    content_type: str | None = None,
    referer: str | None = None,
) -> tuple[str, str]:
    headers = {
        "Accept": "*/*",
        "Cache-Control": "no-cache",
        "Cookie": cookie_header,
        "User-Agent": "IncidentLens-BetterCampusWatcher/0.1",
    }
    if content_type:
        headers["Content-Type"] = content_type
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = "https://better-campus.vercel.app"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.geturl(), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        if exc.code in (401, 403):
            raise BookingError(f"authentication or authorization failed ({exc.code})") from exc
        raise BookingError(f"HTTP {exc.code} from {url}: {body[:200]}") from exc
    except urllib.error.URLError as exc:
        raise BookingError(f"network error contacting {url}: {exc.reason}") from exc


def login(base_url: str, email: str, password: str) -> str:
    """Log in and return the session Cookie header without persisting credentials."""

    payload = json.dumps({"email": email, "password": password}).encode()
    request = urllib.request.Request(
        f"{base_url}/api/login",
        data=payload,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": base_url,
            "Referer": f"{base_url}/login",
            "User-Agent": "IncidentLens-BetterCampusWatcher/0.1",
        },
        method="POST",
    )
    cookie_jar = urllib.request.HTTPCookieProcessor()
    opener = urllib.request.build_opener(cookie_jar)
    try:
        with opener.open(request, timeout=20) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise BookingError("login failed: check the email and password") from exc
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise BookingError(f"login failed with HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise BookingError(
            f"login failed because the network request failed: {exc.reason}"
        ) from exc

    # The site's frontend treats any 2xx response as a successful login and
    # relies on the session cookie, rather than a JSON success field.
    cookies = "; ".join(f"{cookie.name}={cookie.value}" for cookie in cookie_jar.cookiejar)
    if not cookies:
        raise BookingError("login succeeded but no session cookie was returned")
    return cookies


def fetch_slots(
    base_url: str, service_id: str, allowance_id: str, date: str, cookie: str
) -> list[Slot]:
    url = f"{base_url}/services/{service_id}/{allowance_id}?date={date}"
    final_url, document = _request(url, cookie_header=cookie, referer=url)
    if final_url.rstrip("/").endswith("/login"):
        raise BookingError("the supplied session is not authenticated")
    slots = parse_slots(document)
    if not slots:
        raise BookingError("no slot data found; the page format or session may have changed")
    return slots


def _multipart(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = f"----IncidentLens{random.randrange(10**12):012d}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode(),
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def book(
    base_url: str,
    service_id: str,
    allowance_id: str,
    date: str,
    slot: Slot,
    cookie: str,
) -> dict[str, Any]:
    payload, content_type = _multipart(
        {
            "x291": slot.resource,
            "x322": date,
            "x454": date,
            "x242": slot.slot_id,
        }
    )
    url = f"{base_url}/api/appointment"
    _, response_text = _request(
        url,
        cookie_header=cookie,
        method="POST",
        data=payload,
        content_type=content_type,
        referer=f"{base_url}/services/{service_id}/{allowance_id}?date={date}",
    )
    try:
        response: dict[str, Any] = json.loads(response_text)
    except json.JSONDecodeError as exc:
        raise BookingError(f"booking returned non-JSON response: {response_text[:200]}") from exc
    if response.get("success") is not True:
        raise BookingError(str(response.get("message") or "booking was rejected"))
    return response


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="Date in YYYY-MM-DD format")
    parser.add_argument(
        "--time", required=True, dest="slot_time", help="Slot start time, e.g. 18:00"
    )
    parser.add_argument("--service-id", default="1370")
    parser.add_argument("--allowance-id", default="8")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument(
        "--interval",
        type=parse_duration,
        default=60.0,
        help="Base polling interval, for example 60s, 1m, or 1h",
    )
    parser.add_argument("--max-attempts", type=int, default=0, help="0 means no attempt limit")
    parser.add_argument("--confirm", action="store_true", help="Actually submit the booking")
    parser.add_argument(
        "--login",
        action="store_true",
        help="Log in using email and a hidden password prompt",
    )
    parser.add_argument("--email", default=os.environ.get("BETTER_CAMPUS_EMAIL"))
    parser.add_argument("--cookie-header", default=os.environ.get("BETTER_CAMPUS_COOKIE"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        datetime.strptime(args.date, "%Y-%m-%d")
    except ValueError:
        parser.error("--date must use YYYY-MM-DD")
    if args.interval < 10:
        parser.error("--interval must be at least 10 seconds")
    if args.login:
        if not args.email:
            parser.error("--login requires --email or BETTER_CAMPUS_EMAIL")
        args.cookie_header = login(args.base_url, args.email, getpass.getpass("Campus password: "))
    elif not args.cookie_header:
        parser.error("provide BETTER_CAMPUS_COOKIE or use --login")

    attempt = 0
    while args.max_attempts == 0 or attempt < args.max_attempts:
        attempt += 1
        try:
            slots = fetch_slots(
                args.base_url,
                args.service_id,
                args.allowance_id,
                args.date,
                args.cookie_header,
            )
            matching = [slot for slot in slots if slot.start == args.slot_time]
            if not matching:
                available = ", ".join(slot.start for slot in slots)
                raise BookingError(f"no slot starts at {args.slot_time}; available: {available}")
            slot = matching[0]
            print(
                f"attempt={attempt} slot={slot.start}-{slot.end} "
                f"reserved={slot.reserved}/{slot.capacity} available={slot.available_spots} "
                f"can_book={slot.can_book} waiting_list={slot.waiting_list}",
                flush=True,
            )
            if not slot.can_book or slot.available_spots <= 0:
                if args.max_attempts and attempt >= args.max_attempts:
                    return 2
                delay = args.interval * min(4, 1 + attempt // 5) + random.uniform(
                    0, args.interval * 0.25
                )
                time.sleep(delay)
                continue
            if not args.confirm:
                print(
                    "dry-run: slot is bookable; rerun with --confirm to submit",
                    flush=True,
                )
                return 0
            response = book(
                args.base_url,
                args.service_id,
                args.allowance_id,
                args.date,
                slot,
                args.cookie_header,
            )
            print(
                f"booking succeeded: {response.get('message', 'Appointment added')}",
                flush=True,
            )
            return 0
        except BookingError as exc:
            print(f"stopped: {exc}", file=sys.stderr)
            return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

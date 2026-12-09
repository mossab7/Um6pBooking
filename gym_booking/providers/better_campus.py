from __future__ import annotations

import html
import json
import random
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from .base import GymProvider, ProviderError, ProviderSlot

# The provider returns slots as objects inside a React flight array; there is
# no stable `slot` wrapper in the live response.
SLOT_OBJECT_RE = re.compile(r"\{(?P<body>[^{}]*)\}")
DEFAULT_BASE_URL = "https://better-campus.vercel.app"
ALLOCATION_LINK_RE = re.compile(
    r'href=["\'](?:https://[^"\']+)?/services/(?P<service>[^/"\']+)/'
    r'(?P<allowance>[^?"\']+)(?:\?[^"\']*)?["\'][^>]*>(?P<body>.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class SportAllocation:
    service_id: str
    allowance_id: str
    name: str
    duration_minutes: int | None = None
    capacity: int | None = None
    location: str | None = None


KNOWN_SPORT_ALLOCATIONS = (
    ("1", "Basketball", 60, 1),
    ("8", "Strength training & Cardio", 90, 70),
    ("10", "Body Pump", 45, 29),
    ("11", "Taekwondo", 45, 30),
    ("12", "RPM", 45, 28),
    ("14", "Grit", 45, 29),
    ("15", "Thai Boxing", 90, 30),
    ("16", "Yoga", 45, 30),
    ("19", "Step", 45, 25),
    ("20", "Functional Training", 45, 15),
    ("21", "Swimming", 60, 18),
    ("23", "Swimming Class", 60, 12),
    ("24", "Men's Swimming", 60, 12),
    ("25", "Men's Swimming Class", 60, 12),
    ("28", "Aquagym", 60, 25),
    ("30", "Football F1", 60, 1),
    ("32", "Football F3", 60, 1),
    ("33", "Football F4", 60, 1),
    ("34", "Volleyball", 60, 1),
    ("35", "Tennis", 60, 1),
    ("60", "HIIT", 45, 30),
    ("61", "Spinning", 45, 28),
    ("64", "Crossfit", 45, 10),
    ("78", "Water-polo class", 60, 10),
    ("105", "Archery classes", 60, 30),
    ("106", "Ping Pong", 60, 24),
    ("107", "Indoor Basketball", 60, 15),
    ("111", "Padel P1", 60, 1),
    ("112", "Padel P2", 60, 1),
    ("113", "Tennis T1", 60, 1),
    ("114", "Tennis T2", 60, 1),
    ("115", "Tennis T3", 60, 1),
    ("116", "Tennis T4", 60, 1),
    ("117", "Basketball", 60, 3),
    ("118", "Total Abdos", 45, 30),
    ("119", "TBC", 45, 29),
    ("120", "Freestyle", 45, 29),
    ("123", "Squash", 60, 1),
    ("138", "Padel P3 Campus 2", 60, 1),
    ("139", "Padel P4 Campus 2", 60, 1),
    ("140", "Basketball Campus 2", 60, 1),
)


def known_allocations(service_id: str = "1370") -> list[SportAllocation]:
    return [
        SportAllocation(service_id, allowance, name, duration, capacity, "Ben Guerir")
        for allowance, name, duration, capacity in KNOWN_SPORT_ALLOCATIONS
    ]


def parse_allocations(document: str) -> list[SportAllocation]:
    """Parse the Sports Department allocation links from Better Campus HTML."""
    normalized = html.unescape(document).replace(r"\"", '"')
    allocations: list[SportAllocation] = []
    seen: set[tuple[str, str]] = set()
    for match in ALLOCATION_LINK_RE.finditer(normalized):
        service_id, allowance_id = match.group("service"), match.group("allowance")
        key = (service_id, allowance_id)
        if key in seen:
            continue
        visible = re.sub(r"<[^>]+>", " ", match.group("body"))
        visible = re.sub(r"\s+", " ", visible).strip()
        if not visible:
            continue
        duration_match = re.search(r"(\d+)\s*min", visible, re.IGNORECASE)
        numbers = [int(value) for value in re.findall(r"\b\d+\b", visible)]
        duration = int(duration_match.group(1)) if duration_match else None
        capacity = next((value for value in numbers if value != duration), None)
        location_match = re.search(r"\b(Ben Guerir|Benguerir|Rabat|Marrakech)\b", visible, re.I)
        name = visible[: duration_match.start()].strip() if duration_match else visible
        name = re.sub(r"\s+", " ", name).strip(" -–—") or f"Allocation {allowance_id}"
        allocations.append(
            SportAllocation(
                service_id=service_id,
                allowance_id=allowance_id,
                name=name,
                duration_minutes=duration,
                capacity=capacity,
                location=location_match.group(1) if location_match else None,
            )
        )
        seen.add(key)
    return allocations


def _field(body: str, name: str) -> str | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*"([^"]*)"', body)
    return match.group(1) if match else None


def _number(body: str, name: str) -> int | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*(-?\d+)', body)
    return int(match.group(1)) if match else None


def _boolean(body: str, name: str) -> bool | None:
    match = re.search(rf'"{re.escape(name)}"\s*:\s*(true|false)', body)
    return match.group(1) == "true" if match else None


def parse_slots(document: str) -> list[ProviderSlot]:
    normalized = html.unescape(document).replace(r"\"", '"')
    slots: list[ProviderSlot] = []
    seen: set[tuple[str, str]] = set()
    for match in SLOT_OBJECT_RE.finditer(normalized):
        body = match.group("body")
        values: dict[str, Any] = {
            "provider_slot_id": _field(body, "id"),
            "resource_id": _field(body, "resource"),
            "start": _field(body, "start"),
            "end": _field(body, "end"),
            "capacity": _number(body, "capacity"),
            "reserved": _number(body, "reserved"),
            "can_book": _boolean(body, "canBook"),
            "waiting_list": _boolean(body, "waitingList"),
        }
        if any(value is None for value in values.values()):
            continue
        key = (values["provider_slot_id"], values["start"])
        if key in seen:
            continue
        seen.add(key)
        slots.append(ProviderSlot(**values))
    return slots


def _multipart(fields: dict[str, str]) -> tuple[bytes, str]:
    boundary = f"----GymBooking{random.randrange(10**12):012d}"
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


@dataclass
class BetterCampusProvider(GymProvider):
    email: str
    password: str
    service_id: str = "1370"
    allowance_id: str = "8"
    base_url: str = DEFAULT_BASE_URL
    transport: Callable[..., tuple[int, dict[str, str], bytes]] | None = None
    cookie: str | None = None

    def _request(
        self,
        url: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        content_type: str | None = None,
        referer: str | None = None,
    ) -> bytes:
        if self.transport is not None:
            status, response_headers, body = self.transport(
                url, method, data, content_type, self.cookie
            )
            set_cookie = response_headers.get("set-cookie")
            if set_cookie:
                self.cookie = set_cookie.split(";", 1)[0]
            if status in (401, 403):
                raise ProviderError("provider authentication failed", kind="auth")
            if status == 429:
                raise ProviderError(
                    "provider rate limited request", kind="rate_limit", retryable=True
                )
            if status >= 500:
                raise ProviderError("provider server error", kind="server", retryable=True)
            if status >= 400:
                raise ProviderError(f"provider rejected HTTP {status}", kind="http")
            return body
        headers = {"Accept": "*/*", "User-Agent": "GymBooking/0.1"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if content_type:
            headers["Content-Type"] = content_type
        if referer:
            headers["Referer"] = referer
            headers["Origin"] = self.base_url
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                set_cookie = response.headers.get("Set-Cookie")
                if set_cookie:
                    self.cookie = set_cookie.split(";", 1)[0]
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ProviderError("provider authentication failed", kind="auth") from exc
            if exc.code == 429:
                raise ProviderError(
                    "provider rate limited request", kind="rate_limit", retryable=True
                ) from exc
            raise ProviderError(f"provider rejected HTTP {exc.code}", kind="http") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(
                f"provider network error: {exc.reason}", kind="network", retryable=True
            ) from exc

    def authenticate(self, email: str, password: str) -> None:
        payload = json.dumps({"email": email, "password": password}).encode()
        self.email, self.password = email, password
        self._request(
            f"{self.base_url}/api/login",
            method="POST",
            data=payload,
            content_type="application/json",
            referer=f"{self.base_url}/login",
        )

    def list_slots(self, selected_date: date) -> list[ProviderSlot]:
        url = (
            f"{self.base_url}/services/{self.service_id}/{self.allowance_id}"
            f"?date={selected_date.isoformat()}"
        )
        slots, valid_page = self._list_slots_once(url)
        if not slots and not valid_page:
            # A valid session can expire and the site may return a 200 login
            # page instead of a 401. Re-authenticate once before classifying
            # the response as malformed.
            self.authenticate(self.email, self.password)
            slots, valid_page = self._list_slots_once(url)
        if not slots and not valid_page:
            raise ProviderError("provider returned no parseable slots", kind="malformed")
        return slots

    def list_allocations(self) -> list[SportAllocation]:
        url = f"{self.base_url}/services/{self.service_id}"
        allocations = parse_allocations(self._request(url, referer=url).decode("utf-8", "replace"))
        if not allocations:
            # Better Campus can return a 200 login page when the cached
            # session has expired. Re-authenticate once before classifying
            # the catalog as malformed.
            self.authenticate(self.email, self.password)
            allocations = parse_allocations(
                self._request(url, referer=url).decode("utf-8", "replace")
            )
        # The catalog page is a client-rendered React Flight response and can
        # expose only a subset of the allocation links even though each
        # allocation page works. Keep the verified catalog usable while live
        # entries take precedence and availability remains allocation-specific.
        known = known_allocations(self.service_id)
        if not allocations:
            return known
        by_key = {(item.service_id, item.allowance_id): item for item in allocations}
        for item in known:
            by_key.setdefault((item.service_id, item.allowance_id), item)
        return list(by_key.values())

    def refresh_reservations(self) -> None:
        """Ask Better Campus to refresh its reservation list before reading it."""
        body = self._request(
            f"{self.base_url}/api/appointment/list",
            method="DELETE",
            referer=f"{self.base_url}/reservations",
        )
        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "provider returned malformed reservation refresh response", kind="malformed"
            ) from exc
        if result.get("success") is not True:
            raise ProviderError(
                str(result.get("message") or "reservation refresh rejected"),
                kind="http",
            )

    def change_reservation_status(self, first_id: str, second_id: str) -> None:
        """Toggle a provider reservation status using Better Campus' opaque IDs.

        The site calls this endpoint with two reservation-specific IDs. They are
        intentionally kept opaque because the list response determines their
        meaning and can change independently of allocation slot IDs.
        """
        from urllib.parse import urlencode

        query = urlencode({"x291": first_id, "x242": second_id})
        body = self._request(
            f"{self.base_url}/api/appointment/changestatus?{query}",
            method="POST",
            referer=f"{self.base_url}/reservations",
        )
        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "provider returned malformed reservation status response", kind="malformed"
            ) from exc
        if result.get("success") is not True:
            raise ProviderError(
                str(result.get("message") or "reservation status change rejected"),
                kind="booking_rejected",
            )

    def cancel_reservation(self, appointment_id: str) -> None:
        """Cancel an appointment using Better Campus' status code ``3``."""
        self.change_reservation_status(appointment_id, "3")

    def _list_slots_once(self, url: str) -> tuple[list[ProviderSlot], bool]:
        document = self._request(url, referer=url).decode("utf-8", "replace")
        normalized = html.unescape(document).replace(r"\"", '"')
        slots = parse_slots(normalized)
        # A valid allocation page can contain zero slots for a sport/date
        # (closed day, break, or no scheduled session). Treat that as normal
        # availability instead of a provider parsing failure. Login pages do
        # not contain the allocation-page marker and still trigger re-auth.
        valid_page = "AVAILABLE SLOTS" in normalized.upper() or bool(slots)
        return slots, valid_page

    def session_definitions(self, selected_date: date) -> list[dict[str, str]]:
        """Read structural session definitions, even without capacity/booking fields.

        Definitions are evidence for this date, not a guarantee for future weeks.
        """
        url = (
            f"{self.base_url}/services/{self.service_id}/{self.allowance_id}"
            f"?date={selected_date.isoformat()}"
        )
        for attempt in range(2):
            document = html.unescape(self._request(url, referer=url).decode()).replace(r"\"", '"')
            definitions = {}
            for match in SLOT_OBJECT_RE.finditer(document):
                body = match.group("body")
                start, end = _field(body, "start"), _field(body, "end")
                if not _field(body, "id") or not _field(body, "resource"):
                    continue
                if all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", x or "") for x in (start, end)):
                    definitions[start] = {"start": start, "end": end}
            if definitions:
                return list(definitions.values())
            if attempt == 0:
                self.authenticate(self.email, self.password)
        raise ProviderError(
            "No verified session definitions returned for this date", kind="malformed"
        )

    def book(self, selected_date: date, slot: ProviderSlot) -> str:
        payload, content_type = _multipart(
            {
                "x291": slot.resource_id,
                "x322": selected_date.isoformat(),
                "x454": selected_date.isoformat(),
                "x242": slot.provider_slot_id,
            }
        )
        body = self._request(
            f"{self.base_url}/api/appointment",
            method="POST",
            data=payload,
            content_type=content_type,
            referer=f"{self.base_url}/services/{self.service_id}/{self.allowance_id}?date={selected_date.isoformat()}",
        )
        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "provider returned malformed booking response", kind="malformed"
            ) from exc
        if result.get("success") is not True:
            raise ProviderError(
                str(result.get("message") or "booking rejected"), kind="booking_rejected"
            )
        return str(result.get("message") or "Appointment added")

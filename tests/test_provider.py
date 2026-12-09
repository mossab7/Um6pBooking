from datetime import date

import pytest

from gym_booking.providers import (
    BetterCampusProvider,
    ProviderError,
    parse_allocations,
    parse_slots,
)

SLOTS = (
    '<script>{"slot":{"id":"slot-1","resource":"resource-1",'
    '"start":"18:00","end":"19:00","capacity":20,"reserved":19,'
    '"canBook":true,"waitingList":false}}</script>'
)


def test_parse_slots_deduplicates_and_calculates_availability() -> None:
    slots = parse_slots(SLOTS + SLOTS)
    assert len(slots) == 1
    assert slots[0].available_spots == 1


def test_parse_allocations_supports_all_sport_links() -> None:
    document = """
      <a href="/services/1370/8"><span>Strenght training &amp; Cardio</span>
        <b>90 min</b><b>70</b><span>Ben Guerir</span></a>
      <a href="/services/1370/111">PADEL-P1 60 min 1 Ben Guerir</a>
    """
    allocations = parse_allocations(document)
    assert [(item.service_id, item.allowance_id) for item in allocations] == [
        ("1370", "8"),
        ("1370", "111"),
    ]
    assert allocations[0].name == "Strenght training & Cardio"
    assert allocations[1].duration_minutes == 60
    assert allocations[1].capacity == 1


def test_provider_maps_successful_fixture_requests() -> None:
    calls = []

    def transport(url, method, data, content_type, cookie):
        calls.append((url, method))
        if url.endswith("/api/appointment"):
            return 200, {}, b'{"success":true,"message":"Appointment added"}'
        return 200, {}, SLOTS.encode()

    provider = BetterCampusProvider("a@b.test", "secret", transport=transport)
    slots = provider.list_slots(date(2026, 12, 7))
    assert provider.book(date(2026, 12, 7), slots[0]) == "Appointment added"
    assert [method for _, method in calls] == ["GET", "POST"]


def test_provider_uses_selected_allocation_and_refreshes_provider_reservations() -> None:
    calls = []

    def transport(url, method, data, content_type, cookie):
        calls.append((url, method))
        if url.endswith("/api/appointment/list"):
            return 200, {}, b'{"success":true}'
        if url.endswith("/services/1370"):
            return 200, {}, b'<a href="/services/1370/111">PADEL-P1 60 min 1 Ben Guerir</a>'
        if "changestatus" in url:
            return 200, {}, b'{"success":true}'
        return 200, {}, b"{}"

    provider = BetterCampusProvider(
        "a@b.test", "secret", allowance_id="111", transport=transport
    )
    allocations = provider.list_allocations()
    assert allocations[0].allowance_id == "111"
    assert any(item.allowance_id == "35" for item in allocations)
    provider.refresh_reservations()
    provider.cancel_reservation("appointment")
    assert calls[0][0].endswith("/services/1370")
    assert calls[1] == ("https://better-campus.vercel.app/api/appointment/list", "DELETE")
    assert "changestatus?x291=appointment&x242=3" in calls[2][0]


@pytest.mark.parametrize(
    ("status", "kind", "retryable"),
    [(401, "auth", False), (429, "rate_limit", True), (503, "server", True)],
)
def test_provider_classifies_retryable_and_auth_failures(status, kind, retryable) -> None:
    def transport(url, method, data, content_type, cookie):
        return status, {}, b"failure"

    provider = BetterCampusProvider("a@b.test", "secret", transport=transport)
    with pytest.raises(ProviderError) as error:
        provider.list_slots(date(2026, 12, 7))
    assert error.value.kind == kind
    assert error.value.retryable is retryable

from datetime import date

from gym_booking.orchestration import choose_slot, execute_booking
from gym_booking.providers.base import ProviderSlot


class FixtureProvider:
    def __init__(self, slots: list[ProviderSlot]) -> None:
        self.slots = slots
        self.booked: list[str] = []

    def list_slots(self, selected_date: date) -> list[ProviderSlot]:
        return self.slots

    def book(self, selected_date: date, slot: ProviderSlot) -> str:
        self.booked.append(slot.provider_slot_id)
        return "fixture-reservation-1"


def test_choose_slot_observes_priority_and_does_not_mutate() -> None:
    provider = FixtureProvider(
        [
            ProviderSlot("full", "resource", "18:00", "19:30", 70, 70, False, True),
            ProviderSlot("open", "resource", "19:30", "21:00", 70, 69, True, False),
        ]
    )

    decision = choose_slot(provider, date(2026, 12, 7), ["18:00", "19:30"])

    assert decision.status == "ready"
    assert decision.selected_slot is not None
    assert decision.selected_slot.start == "19:30"
    assert provider.booked == []


def test_execute_booking_calls_provider_once_after_selection() -> None:
    provider = FixtureProvider(
        [ProviderSlot("open", "resource", "18:00", "19:30", 70, 1, True, False)]
    )

    decision, reservation_id = execute_booking(provider, date(2026, 12, 7), ["18:00"])

    assert decision.status == "confirmed"
    assert reservation_id == "fixture-reservation-1"
    assert provider.booked == ["open"]

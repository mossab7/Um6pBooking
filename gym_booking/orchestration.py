from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .providers.base import GymProvider, ProviderError, ProviderSlot


@dataclass(frozen=True)
class BookingDecision:
    selected_slot: ProviderSlot | None
    status: str
    reason: str


def choose_slot(
    provider: GymProvider,
    selected_date: date,
    preferred_starts: list[str],
) -> BookingDecision:
    """Choose the first acceptable available slot without mutating the provider."""

    if not preferred_starts:
        return BookingDecision(None, "failed", "no preferred times configured")
    slots = provider.list_slots(selected_date)
    by_start = {slot.start: slot for slot in slots}
    for start in preferred_starts:
        slot = by_start.get(start)
        if slot is not None and slot.can_book and slot.available_spots > 0:
            return BookingDecision(slot, "ready", f"slot {start} is available")
    if not any(start in by_start for start in preferred_starts):
        return BookingDecision(
            None,
            "removed",
            "the provider did not return any requested session time",
        )
    return BookingDecision(None, "waiting", "no preferred slot is currently available")


def execute_booking(
    provider: GymProvider,
    selected_date: date,
    preferred_starts: list[str],
) -> tuple[BookingDecision, str | None]:
    """Choose and book once; callers own retries and durable state transitions."""

    decision = choose_slot(provider, selected_date, preferred_starts)
    if decision.selected_slot is None:
        return decision, None
    try:
        reservation_id = provider.book(selected_date, decision.selected_slot)
    except ProviderError:
        raise
    return BookingDecision(
        decision.selected_slot, "confirmed", "provider confirmed booking"
    ), reservation_id

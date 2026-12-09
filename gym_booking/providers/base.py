from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class ProviderSlot:
    provider_slot_id: str
    resource_id: str
    start: str
    end: str
    capacity: int
    reserved: int
    can_book: bool
    waiting_list: bool

    @property
    def available_spots(self) -> int:
        return max(self.capacity - self.reserved, 0)


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, kind: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


class GymProvider(Protocol):
    def authenticate(self, email: str, password: str) -> None: ...

    def list_slots(self, selected_date: date) -> list[ProviderSlot]: ...

    def book(self, selected_date: date, slot: ProviderSlot) -> str: ...

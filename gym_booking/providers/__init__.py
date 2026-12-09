"""Gym provider integrations."""

from .base import ProviderError, ProviderSlot
from .better_campus import BetterCampusProvider, SportAllocation, parse_allocations, parse_slots

__all__ = [
    "BetterCampusProvider",
    "ProviderError",
    "ProviderSlot",
    "SportAllocation",
    "parse_allocations",
    "parse_slots",
]

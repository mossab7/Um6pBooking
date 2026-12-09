import json
from datetime import UTC, datetime

from gym_booking.db import Database
from gym_booking.providers.base import ProviderSlot
from gym_booking.worker import BookingWorker


class FakeProvider:
    def __init__(self):
        self.booked = 0
        self.listed = 0

    def list_slots(self, selected_date):
        self.listed += 1
        return [ProviderSlot("slot", "resource", "18:00", "19:00", 10, 9, True, False)]

    def book(self, selected_date, slot):
        self.booked += 1
        return "provider-reservation"


class UnavailableProvider(FakeProvider):
    def list_slots(self, selected_date):
        self.listed += 1
        return []


class FullProvider(FakeProvider):
    def list_slots(self, selected_date):
        self.listed += 1
        return [ProviderSlot("full", "resource", "18:00", "19:00", 10, 10, True, False)]


def test_worker_restarts_from_persisted_intent_and_is_idempotent(tmp_path) -> None:
    database = Database(str(tmp_path / "worker.sqlite3"))
    database.initialize()
    user = database.create_user("a@b.test", "hash")
    schedule = json.dumps(
        {"selected_date": "2026-12-07", "preferred_starts": ["18:00"], "timezone": "UTC"}
    )
    intent = database.create_booking_intent(user["id"], "fixture", "s", "a", schedule, 60, 2, None)
    provider = FakeProvider()
    worker = BookingWorker(database, lambda user_id, name: provider, dry_run=False)
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert worker.run_once(now) == 1
    assert provider.booked == 1
    assert len(database.list_reservations(user["id"])) == 1
    assert database.list_due_intents(now) == []
    database.reschedule_intent(intent["id"], now.isoformat(), True)
    assert worker.run_once(now) == 1
    assert provider.booked == 1
    assert len(database.list_reservations(user["id"])) == 1


def test_worker_obeys_pause_and_records_dry_run(tmp_path):
    database = Database(str(tmp_path / "paused.sqlite3"))
    database.initialize()
    user = database.create_user("paused@example.test", "hash")
    schedule = json.dumps(
        {"selected_date": "2026-12-07", "preferred_starts": ["18:00"], "timezone": "UTC"}
    )
    intent = database.create_booking_intent(user["id"], "fixture", "s", "a", schedule, 10, 2, None)
    provider = FakeProvider()
    worker = BookingWorker(database, lambda *args: provider, dry_run=True)
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    database.set_pause(user["id"], None)
    worker.run_once(now)
    assert database.attempt_count(intent["id"]) == 0
    assert database.list_reservations(user["id"]) == []
    database.clear_pause(user["id"])
    worker.run_once(now)
    assert database.attempt_count(intent["id"]) == 1
    assert provider.booked == 0
    assert (
        database.monitoring_activity(user["id"], intent["id"])["last_check"]["status"] == "dry_run"
    )


def test_future_intent_waits_for_booking_window_without_provider_request(tmp_path) -> None:
    database = Database(str(tmp_path / "window.sqlite3"))
    database.initialize()
    user = database.create_user("future@example.test", "hash")
    schedule = json.dumps(
        {
            "selected_date": "2026-12-23",
            "preferred_starts": ["18:00"],
            "timezone": "Africa/Casablanca",
        }
    )
    intent = database.create_booking_intent(user["id"], "fixture", "s", "a", schedule, 10, 3, None)
    provider = FakeProvider()
    worker = BookingWorker(database, lambda user_id, name: provider, dry_run=True)
    now = datetime(2026, 12, 8, 12, tzinfo=UTC)

    assert worker.run_once(now) == 1
    assert provider.listed == 0
    assert database.attempt_count(intent["id"]) == 0
    persisted = database.list_booking_intents(user["id"])[0]
    assert json.loads(persisted["schedule_json"])["booking_state"] == "waiting_to_open"
    assert json.loads(persisted["schedule_json"])["opening_date"] == "2026-12-09"
    assert persisted["next_run_at"].startswith("2026-12-08T23:05")


def test_scheduled_booking_notifies_once_when_no_slot_or_alternative_is_available(tmp_path) -> None:
    database = Database(str(tmp_path / "scheduled-error.sqlite3"))
    database.initialize()
    user = database.create_user("unavailable@example.test", "hash")
    schedule = json.dumps(
        {
            "selected_date": "2026-12-07",
            "preferred_starts": ["18:00", "20:00"],
            "timezone": "UTC",
        }
    )
    intent = database.create_booking_intent(user["id"], "fixture", "s", "a", schedule, 10, 0, None)
    provider = UnavailableProvider()
    worker = BookingWorker(database, lambda user_id, name: provider, dry_run=False)
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)

    worker.run_once(now)
    assert database.list_notifications(user["id"])[0]["type"] == "scheduled_booking_error"
    assert (
        "no longer exposes the requested session time"
        in database.list_notifications(user["id"])[0]["message"]
    )
    database.reschedule_intent(intent["id"], now.isoformat(), True)
    worker.run_once(now)
    assert len(database.list_notifications(user["id"])) == 1


def test_full_slot_keeps_retrying_without_error_notification(tmp_path) -> None:
    database = Database(str(tmp_path / "full.sqlite3"))
    database.initialize()
    user = database.create_user("full@example.test", "hash")
    intent = database.create_booking_intent(
        user["id"],
        "fixture",
        "s",
        "a",
        json.dumps(
            {
                "selected_date": "2026-12-07",
                "preferred_starts": ["18:00"],
                "timezone": "UTC",
            }
        ),
        10,
        0,
        None,
    )
    provider = FullProvider()
    worker = BookingWorker(database, lambda user_id, name: provider, dry_run=False)
    now = datetime(2026, 12, 7, 12, tzinfo=UTC)
    worker.run_once(now)
    assert database.list_notifications(user["id"]) == []
    assert database.attempt_count(intent["id"]) == 1
    assert database.list_due_intents(now) == []

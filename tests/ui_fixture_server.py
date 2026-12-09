"""Isolated, explicitly simulated UI fixture server. Never contacts the gym."""

import tempfile
from datetime import date, timedelta

import uvicorn
from cryptography.fernet import Fernet

from gym_booking.app import create_app
from gym_booking.config import Settings
from gym_booking.providers import BetterCampusProvider, SportAllocation
from gym_booking.providers.base import ProviderSlot
from gym_booking.security import encrypt_secret, hash_password


def slots(self, selected_date):
    return [
        ProviderSlot(str(i), "fixture", start, end, 20, 20 if i == 2 else 12, True, False)
        for i, (start, end) in enumerate(
            [
                ("08:00", "10:00"),
                ("10:00", "12:00"),
                ("12:00", "14:00"),
                ("14:00", "16:00"),
                ("16:00", "18:00"),
                ("18:00", "20:00"),
                ("20:00", "22:00"),
            ]
        )
    ]


def definitions(self, selected_date):
    return [{"start": s.start, "end": s.end} for s in slots(self, selected_date)]


def allocations(self):
    return [SportAllocation("1370", "8", "Strength training & Cardio", 90, 70, "Fixture")]


def no_booking(*args, **kwargs):
    raise AssertionError("Fixture server must never make provider bookings")


def authenticate(self, email, password):
    self.cookie = "fixture-session"


BetterCampusProvider.authenticate = authenticate
BetterCampusProvider._request = no_booking
BetterCampusProvider.list_slots = slots
BetterCampusProvider.session_definitions = definitions
BetterCampusProvider.list_allocations = allocations
BetterCampusProvider.book = no_booking
fixture_dir = tempfile.TemporaryDirectory(prefix="booking-ui-")
key = Fernet.generate_key().decode()
app = create_app(
    Settings(
        database_path=fixture_dir.name + "/test.sqlite3",
        encryption_key=key,
        campus_auth_enabled=False,
        dry_run=True,
    )
)
db = app.state.database
db.initialize()
user = db.create_user("fixture@example.test", hash_password("fixture-password"))
db.save_gym_account(
    user["id"],
    "better-campus",
    encrypt_secret("fixture@example.test", key),
    encrypt_secret("fixture-password", key),
)
with db.connection() as connection:
    connection.execute("UPDATE users SET role='admin' WHERE id=?", (user["id"],))
for i in range(3):
    db.record_reservation(
        user["id"],
        None,
        "better-campus",
        "fixture-" + str(i),
        (date.today() + timedelta(days=i + 1)).isoformat(),
        "18:00",
        "20:00",
        "confirmed",
    )

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8766)

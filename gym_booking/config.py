from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_local_env() -> None:
    """Load the project's local .env without overriding explicit environment values.

    The local development server is commonly started directly with uvicorn, rather
    than through Docker Compose.  In that case no dotenv loader is involved, so
    encrypted credentials were reported as unconfigured even though the key was
    present in the project's .env file.  Keep this small and dependency-free, and
    never print or otherwise expose the values it loads.
    """
    env_path = Path(__file__).resolve().parent.parent / ".env"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name or not name.replace("_", "a").isalnum() or name[0].isdigit():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(name, value)


_load_local_env()


@dataclass(frozen=True)
class Settings:
    platform_name: str = os.environ.get("GYM_BOOKING_PLATFORM_NAME", "Booking")
    database_path: str = os.environ.get("GYM_BOOKING_DATABASE", "data/gym_booking.sqlite3")
    database_url: str | None = os.environ.get("GYM_BOOKING_DATABASE_URL") or None
    session_ttl_seconds: int = int(os.environ.get("GYM_BOOKING_SESSION_TTL_SECONDS", "86400"))
    registration_enabled: bool = os.environ.get(
        "GYM_BOOKING_REGISTRATION_ENABLED", "false"
    ).lower() in {"1", "true", "yes", "on"}
    timezone: str = os.environ.get("GYM_BOOKING_TIMEZONE", "Africa/Casablanca")
    dry_run: bool = os.environ.get("GYM_BOOKING_DRY_RUN", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    encryption_key: str | None = os.environ.get("GYM_BOOKING_ENCRYPTION_KEY")
    telegram_bot_token: str | None = os.environ.get("TELEGRAM_BOT_TOKEN")
    admin_email: str | None = os.environ.get("GYM_BOOKING_ADMIN_EMAIL")
    campus_auth_enabled: bool = os.environ.get(
        "GYM_BOOKING_CAMPUS_AUTH_ENABLED", "true"
    ).lower() in {"1", "true", "yes", "on"}
    worker_interval_seconds: int = max(
        1, int(os.environ.get("GYM_BOOKING_WORKER_INTERVAL_SECONDS", "2"))
    )

# Gym Booking Automation

This local FastAPI application provides authenticated, user-scoped gym account storage,
availability checks, explicit manual booking, durable one-time/weekly booking intents,
and the original conservative Better Campus watcher.

## Local run

```bash
cp .env.example .env
uv sync
uv run uvicorn gym_booking.app:create_app --factory --reload
```

Generate and store an encryption key before saving gym credentials:

```bash
uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Open `http://127.0.0.1:8000/`. `/health` is liveness and `/ready` checks the database.
The API defaults to `GYM_BOOKING_DRY_RUN=true`; change
that only when you explicitly intend to submit provider bookings. No credentials or
cookies are logged or returned by the API.

## Docker

```bash
cp .env.example .env
# Set GYM_BOOKING_ENCRYPTION_KEY in .env
docker compose up --build
```

The compose deployment starts the API and one durable background worker using
the shared persistent volume. For local development, run the worker beside
the API when testing automated intents:

```bash
uv run python -m gym_booking.runner
```

The web shell is installable as a local PWA. It caches only static shell
assets; `/api/*` requests are never served from the cache, so stale
availability cannot be presented as current data.

The provider adapter is fixture-tested, but live provider behavior still depends on
valid campus credentials and any provider-side policy or rate limits.

Telegram bot commands are configured for the local bot through `TELEGRAM_BOT_TOKEN`.
The current application exposes the transport and notification foundation, but the
account-linking and command worker still need to be enabled before the bot can
operate as a live control surface.

For the adapted PostgreSQL/Caddy deployment, see [`deployment/README.md`](deployment/README.md).
The preserved watcher remains available with `uv run python better_campus_booking.py --help`.

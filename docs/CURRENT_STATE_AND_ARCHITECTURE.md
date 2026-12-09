# Gym Booking Platform — Current State and Architecture

**Repository:** `/home/blackstar/work/gymBooking`  
**Primary stack:** Python 3.11, FastAPI, SQLite or PostgreSQL, Docker Compose, static browser UI  
**Default timezone:** `Africa/Casablanca`  
**Current verification date:** 2026-12-09

## Executive summary

The project is a local, user-scoped booking automation platform for Better Campus
Sports Department services. It currently provides:

- authenticated web/API access;
- encrypted storage for Better Campus credentials and session cookies;
- availability lookup for configured sports allocations;
- explicit manual booking endpoints;
- one-time and recurring booking plans;
- durable monitoring and retry intents;
- a centralized background worker;
- reservation history and automation pause controls;
- a responsive PWA-style web shell;
- a read-only overnight booking-window investigation script.

The implementation is functional and fixture-tested, but live provider behavior
is only partially verified. The latest live login attempt used by the probe was
rejected by Better Campus with an authentication error. No booking or cancellation
was performed during that investigation.

## System architecture

```text
Browser / PWA UI                 Telegram adapter
       |                                |
       +---------- FastAPI API ----------+
                         |
             authentication and authorization
                         |
              booking orchestration layer
                  /       |        \
                 /        |         \
       Better Campus   durable DB   notifications
          provider        |             |
          adapter      scheduler      Telegram
                         |
                   background worker
```

The application is a modular monolith. Provider-specific HTTP and parsing stay
inside the provider adapter. API handlers do not directly construct provider
requests; they call application services and persist durable state.

## Main components

### FastAPI application

`gym_booking/app.py` contains the application factory, API models, authentication
dependencies, authorization checks, and application endpoints.

Important endpoint groups:

| Area | Endpoints |
|---|---|
| Health | `/health`, `/ready` |
| Authentication | `/api/auth/register`, `/api/auth/login`, `/api/auth/me` |
| Gym account | `/api/gym-account` |
| Sports and availability | `/api/sports`, `/api/availability`, `/api/session-definitions` |
| Manual booking | `/api/bookings` |
| Recurring plans | `/api/booking-plans`, preview, status, duplicate, delete |
| Monitoring | `/api/monitoring`, cancellation |
| Generic intents | `/api/booking-intents`, pause, resume |
| Reservations | `/api/reservations` |
| Notifications | `/api/notifications` |
| Global automation pause | `/api/automation/pause` |

The static UI is served by the same FastAPI process. The browser shell is in
`web/index.html`, with PWA assets in `web/manifest.webmanifest` and `web/sw.js`.

### Better Campus provider adapter

Implemented in:

- `gym_booking/providers/base.py`
- `gym_booking/providers/better_campus.py`

The adapter currently supports:

1. Login through `POST /api/login` with JSON email/password.
2. Session-cookie reuse.
3. Sport/allocation discovery from `/services/1370` with known allocation fallback.
4. Availability reads through:

   ```text
   GET /services/{service_id}/{allowance_id}?date=YYYY-MM-DD
   ```

5. Parsing slot fields:

   ```text
   id, resource, start, end, capacity, reserved, canBook, waitingList
   ```

6. Booking through `POST /api/appointment` when dry-run is disabled.
7. Reservation refresh and provider cancellation helpers exist, but live provider
   behavior for those operations remains externally unverified.

The adapter classifies authentication failures, HTTP 429 rate limits, server
failures, network errors, malformed responses, and booking rejection responses.
The normal HTTP timeout is 20 seconds.

### Orchestration

`gym_booking/orchestration.py` chooses the first preferred start time that is
present, bookable, and has available capacity. It does not mutate provider state
until the caller explicitly invokes the provider booking method.

### Eligibility and booking window

`gym_booking/eligibility.py` currently models the gym as:

- a 14-calendar-day inclusive horizon;
- Monday through Saturday bookable;
- Sunday excluded;
- target date entering the window at `target_date - 14 days`;
- conservative first check at `00:05 Africa/Casablanca`.

The `00:05` time is explicitly an application estimate, not a verified Better
Campus opening timestamp. Captured provider responses and supplied HAR files did
not expose an opening timestamp, provider timezone metadata, or `Retry-After`
booking-window metadata.

### Durable scheduler and worker

The scheduler data model is in `gym_booking/scheduler.py`; execution is in
`gym_booking/worker.py` and `gym_booking/runner.py`.

The worker process:

1. wakes periodically;
2. expands active indefinite plans into a bounded rolling horizon;
3. selects database intents whose `next_run_at` is due;
4. rechecks eligibility;
5. polls availability;
6. records attempts and failures;
7. retries unavailable sessions;
8. records successful or dry-run reservations;
9. advances recurring schedules.

The default runner wake-up interval is controlled by:

```text
GYM_BOOKING_WORKER_INTERVAL_SECONDS=2
```

Individual intent retry intervals default to 60 seconds and have a minimum of 10
seconds. Provider errors use exponential retry multipliers up to 16×. Full-slot
availability retries use the configured interval without exponential backoff.

The current worker processes due intents sequentially. There is no distributed
claim/lease, worker pool, provider-wide concurrency limiter, or real-time
availability subscription.

### Recurring plans

`gym_booking/plans.py` validates and previews:

- selected weeks;
- date ranges;
- indefinite recurring plans;
- weekly preferred start times;
- ordered alternatives;
- excluded dates and weeks;
- overrides;
- monitoring and replacement flags.

Plan occurrences are materialized lazily into date-specific booking intents. A
bounded rolling horizon is used rather than generating an unlimited number of
future rows.

### Persistence

`gym_booking/db.py` provides the persistence abstraction.

SQLite is the default. PostgreSQL is selected through `GYM_BOOKING_DATABASE_URL`.
The schema includes:

- `users`;
- `sessions`;
- `gym_accounts`;
- `booking_plans`;
- `booking_intents`;
- `booking_attempts`;
- `reservations`;
- `automation_pauses`.

Important constraints include:

- unique user email;
- one gym account per user;
- unique reservation by user, provider, date, and start time;
- unique attempt number per intent;
- user-scoped foreign keys and queries.

The current schema keeps booking attempts. There is no general retention or
archival job yet, so high-frequency monitoring over long periods can grow the
database.

### Security

`gym_booking/security.py` provides:

- scrypt password hashing;
- random opaque session tokens;
- hashed session-token persistence;
- Fernet encryption/decryption for provider credentials and cookies.

The required secret is:

```text
GYM_BOOKING_ENCRYPTION_KEY
```

It must be a generated Fernet key and must not be committed or logged. Dry-run is
enabled by default through `GYM_BOOKING_DRY_RUN=true`.

Every authenticated resource query is intended to be user-scoped. Administration
endpoints require the configured administrator identity.

### Telegram

`gym_booking/telegram.py` currently contains secure expiring link-token primitives
and a fake transport used by tests. A real Telegram Bot API webhook or polling
loop is not enabled by default and requires external bot configuration before it
can be considered operational.

### Booking-window probe

The standalone investigation tool is:

```text
scripts/probe_booking_window.py
```

It reuses the provider adapter, authenticates once, performs read-only
availability requests, handles 429/Retry-After/backoff, and writes observations
immediately to JSONL and CSV. It also creates a summary containing uncertainty
intervals for:

- first session visibility;
- first `canBook=true` observation;
- first available-capacity observation.

Tests are in `tests/test_probe_booking_window.py`.

## Deployment modes

### Local SQLite deployment

The root `compose.yaml` runs:

- `gym-booking` API;
- `gym-booking-worker`;
- optional PostgreSQL profile;
- persistent Docker volumes.

This is appropriate for development or a small private deployment.

### PostgreSQL/Caddy deployment

`deployment/compose.yaml` runs:

- PostgreSQL;
- API;
- one durable worker;
- Caddy reverse proxy for HTTP/HTTPS;
- persistent PostgreSQL and Caddy volumes.

The deployment requires a domain, TLS configuration, database password, Fernet
key, and explicit production environment configuration. It is not evidence that
the platform has been publicly deployed.

## Configuration defaults

The main defaults are defined in `gym_booking/config.py` and `.env.example`:

```text
GYM_BOOKING_DATABASE=data/gym_booking.sqlite3
GYM_BOOKING_TIMEZONE=Africa/Casablanca
GYM_BOOKING_DRY_RUN=true
GYM_BOOKING_WORKER_INTERVAL_SECONDS=2
GYM_BOOKING_REGISTRATION_ENABLED=false
GYM_BOOKING_CAMPUS_AUTH_ENABLED=true
GYM_BOOKING_SESSION_TTL_SECONDS=86400
```

The adapted deployment file currently supplies a 10-second worker interval unless
overridden in its production environment file.

## Verification status

The project currently has automated coverage for provider parsing, API behavior,
eligibility, plans, scheduler serialization, worker behavior, security, admin
behavior, Telegram token primitives, UI repairs, the booking-window probe, and
advance booking intents.

## Advance booking intents

Future one-time requests use the existing `booking_intents` table and worker;
there is no second scheduler. `POST /api/scheduled-bookings` accepts a target
date beyond the provider horizon, stores it as `waiting_to_open`, calculates an
estimated opening date (`target - horizon_days`), and schedules the next worker
run at the policy's conservative opening check. On that run the worker re-evaluates
eligibility before making any provider request. Once eligible, it uses the normal
ordered preferred/alternative slot selection, retry interval, attempt limit,
reservation uniqueness constraint, and restart-safe `next_run_at` state.

The dashboard's My Bookings view shows the target date, opening estimate and live
countdown, and provides edit/cancel actions. The Book view also provides a
single normal booking flow for any future date: it loads session definitions from
the last in-window date and treats them as selectable templates. The selected
time is saved as a scheduled intent. The equivalent update and cancellation endpoints are
`PUT /api/scheduled-bookings/{id}` and `POST /api/scheduled-bookings/{id}/cancel`.

When the target date opens, a full slot is a normal waiting/retry condition and
does not generate an error notification. A notification is generated only when
the provider no longer returns any requested session time, which can indicate a
holiday, rest day, or schedule change.

Latest repository verification:

```text
49 tests passed
ruff checks passed
```

The full test run has one unrelated Starlette/httpx deprecation warning.

## Known limitations and external blockers

1. Better Campus’s exact booking-window opening time is not verified.
2. Better Campus real-time availability events were not found; availability is polled.
3. Current worker execution is sequential and lacks distributed claiming.
4. Provider-side rate limits are only partially observable; `Retry-After` support
   exists in the investigation probe but not fully in the main provider retry path.
5. Live authentication depends on valid Better Campus gym credentials. A recent
   probe login was rejected with an authentication error; no mutation was attempted.
6. Real Telegram delivery is not enabled by default.
7. PostgreSQL migration/export from an existing SQLite database is not automated.
8. Attempt-history retention is not implemented.
9. Public production readiness still requires HTTPS, secret management, backup
   restore testing, monitoring, and an authorized live integration test.

## Useful commands

Run the application locally:

```bash
uv sync
uv run uvicorn gym_booking.app:create_app --factory --reload
```

Run the worker separately:

```bash
uv run python -m gym_booking.runner
```

Run all tests:

```bash
uv run pytest -q
uv run ruff check .
```

Start the local Compose deployment:

```bash
docker compose up --build
```

Run the read-only booking-window probe:

```bash
uv run python scripts/probe_booking_window.py --help
```

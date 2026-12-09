# Architecture

## Verified external behavior

The original script was verified against the supplied HAR and frontend code:

- Availability is rendered by `GET /services/{service_id}/{allowance_id}?date=YYYY-MM-DD`.
- Slot records contain `id`, `resource`, `start`, `end`, `capacity`, `reserved`,
  `canBook` and `waitingList`.
- Booking uses `POST /api/appointment` as multipart form data:
  `x291=slot.resource`, `x322=date`, `x454=date`, `x242=slot.id`.
- A captured booking returned `{"success":true,"message":"Appointment added"}`.
- Login uses `POST /api/login` with JSON email/password and an authenticated
  session cookie.
- Cancellation, reservation listing, opening rules and account limits are not
  yet sufficiently verified and remain unsupported until observed safely.

## Target modular monolith

```text
Web UI / Telegram adapter
          |
      REST + command handlers
          |
  booking orchestration service
      /       |        \
 gym adapter  scheduler  notifications
      |          |           |
 Better Campus  durable DB  Telegram
```

The gym adapter owns provider-specific HTTP, session renewal, parsing and
error classification. The orchestration service owns idempotency, user
authorization, state transitions, retries and reconciliation. No handler or
bot command may call the provider directly.

## Security boundaries

- Application passwords are hashed with a memory-hard password hash.
- Gym credentials are encrypted at rest when `GYM_BOOKING_ENCRYPTION_KEY` is configured;
  plaintext values are never returned by APIs or administrators.
- Sessions are opaque random tokens stored only as hashes.
- Every resource query is scoped by authenticated user ID.
- Dry-run is the default for provider mutations.
- Provider payloads and responses are untrusted data.
- No CAPTCHA, access-control or booking-policy bypass is permitted.

## Initial data model

The persistent schema includes users, sessions, encrypted gym accounts,
booking plans, schedules, booking intents, attempts, reservations and automation
pauses with user-scoped foreign keys and uniqueness constraints. A booking plan
stores a bounded weekly template, ordered daily alternatives, selected/excluded
weeks, excluded dates and week overrides as validated JSON. Preview generation is
lazy; activating a plan materializes a bounded set of date-specific booking
intents, and reactivation is idempotent for already materialized dates. Full-slot
monitoring uses the same durable intent engine with `kind=monitoring`, a ten-second
normal interval, ownership-scoped cancellation and expiry once the session date
has passed.

## Explicit limitations

The current provider does not expose verified cancellation, reservation-list,
opening-rule or account-limit contracts in the captured evidence. Those
features remain blocked until the provider behavior is safely verified.
## Current application boundary

The FastAPI application uses SQLite by default, or PostgreSQL when
`GYM_BOOKING_DATABASE_URL` is configured, with per-user authorization on every account,
intent, reservation, and automation endpoint. Campus credentials are encrypted with
Fernet before persistence and are never serialized in API responses. The Better Campus
adapter is isolated behind `GymProvider`; its network transport is injectable so tests
cover provider success, malformed responses, authentication failures, rate limits, and
server/network retryability without making live requests.

`BookingWorker.run_once()` is a restart-safe, bounded worker primitive. The
`gym_booking.runner` entry point owns the centralized polling loop, reads due intents
from the configured database, chooses the first available preferred slot, records
attempts and reservations idempotently, and applies exponential retry delays. The
compose deployment runs exactly one worker process against the shared persistent
volume/database.

The web UI is served by the same FastAPI process for local deployment. It uses a
dark responsive shell with real dashboard, planner, availability and reservation
views, and is installable as a PWA with API requests excluded from offline caching.
The monitoring/activity/settings views currently expose their supported backend
boundary explicitly rather than presenting fabricated metrics. Telegram
currently provides secure expiring link-token and fake transport primitives for
controlled tests; a real Bot API webhook/poller is intentionally not enabled by
default and still needs external bot configuration.

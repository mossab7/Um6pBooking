# Implementation roadmap

## Phase 1 — foundation (current)

- [x] Preserve the standalone watcher and dry-run behavior.
- [x] Record verified provider request/response contracts.
- [x] Add local project metadata and environment placeholders.
- [x] Add persistent user registration/login/session tests.
- [x] Add a local health endpoint and SQLite persistence foundation.
- [x] Add reusable provider adapter interface and fixture-backed orchestration boundary.

Acceptance: the API starts locally, health is observable, authentication is
hashed and user-scoped, and no test performs a real provider mutation.

## Phase 2 — provider and manual booking

- [x] Gym account configuration with encrypted credentials/session material.
- [x] Availability, manual booking, reservation persistence and verified provider errors.
- [x] Idempotent reservation recording and reconciliation-safe duplicate prevention.

Acceptance: controlled provider fixtures cover success, auth expiry, timeout,
rate limit, malformed response and uncertain booking outcomes.

## Phase 3 — scheduling

- [x] Weekly and one-time booking intents.
- [x] Alternative slots, opening-time configuration and bounded monitoring.
- [x] Persistent Booking Planner model with weekly templates, ordered alternatives,
  selected weeks, exclusions, overrides, previews and duplicate/activate/pause flows.
- [x] Persistent monitoring jobs exposed through authenticated create/list/cancel APIs;
  full-slot retries use the durable worker intent engine and expire after the session date.
- [x] Durable jobs, restart recovery, pause/resume, duplicate prevention and
  timezone-aware execution.

Acceptance: deterministic clock and restart/idempotency tests pass against a
disposable database and fixture provider. A production process supervisor or
external timer still needs to invoke `BookingWorker.run_once`.

## Phase 4 — Telegram

- [x] Single-use hashed linking-token primitives and a fake transport for
  isolated notification tests.
- [ ] Live bot linking, commands and delivery outbox require an operator bot
  token and deployment-specific Telegram process.

Acceptance: fake Telegram transport tests prove user isolation and notification
 failures do not repeat bookings.

## Phase 5 — web UI

- [x] Dashboard, account setup, availability, reservations and schedule controls.
- [x] Responsive accessible dark design system with Booking Planner navigation.
- [x] Dedicated active-monitoring, activity and settings data views.

Acceptance: browser tests cover the main workflow and cross-user denial.

## Phase 6 — hardening and deployment

- [x] Admin controls, security headers, readiness, PostgreSQL schema support,
  durable worker entry point, PWA shell and adapted Compose/Caddy templates.
- [ ] Operator-managed rate limits, audit/metrics export, backup/restore drill,
  live provider permissions and public deployment approval.

Acceptance: full unit/integration/E2E suite passes; all unsupported provider
 capabilities are documented rather than claimed.

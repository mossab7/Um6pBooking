# Booking window evidence and policy

## Verified locally

The application now uses a resource policy with these gym defaults:

- timezone: `Africa/Casablanca`
- booking horizon: 14 calendar days
- inclusive dates: local today through local today + 14 days
- allowed weekdays: Monday–Saturday
- Sunday: excluded
- opening date: target date minus 14 calendar days

The calculation is date-based, not a 336-hour duration. The policy is timezone-aware and therefore handles month/year boundaries, leap years and Morocco timezone transitions using `zoneinfo`.

## Provider investigation

The Better Campus adapter and the supplied HAR/fixture evidence expose the service URL, session definitions, slot capacity and booking fields. They do not expose a documented booking-window opening timestamp, provider timezone metadata, `Retry-After` metadata, or a distinct outside-window error that can be verified without making real provider requests.

Therefore the exact opening hour remains unverified. The local policy uses a configurable conservative first eligibility check at `00:05` Africa/Casablanca on the opening date. This is explicitly an estimate, not a claim that Better Campus opens at midnight. If a future authorized read-only response establishes another opening time, configure the policy rather than changing date arithmetic.

## Runtime behavior

Concrete intents can be created for future recurring occurrences, but their `next_run_at` and persisted schedule state are independent of persistence:

- `waiting_to_open`: no provider factory, authentication, availability request, retry, or attempt budget is used;
- `monitoring`: the occurrence is inside the booking window and normal retry/backoff rules apply;
- `scheduled`: the intent is waiting for its next concrete occurrence.

Manual availability, manual booking, and manual monitoring APIs reject past dates, Sundays, and dates outside the current window before loading provider credentials or making provider requests. The worker rechecks the policy immediately before provider access and removes same-day session times that have already started.

Existing records are not deleted or reset. Intents created before this policy are reconciled lazily on their next due worker pass: their schedule metadata and `next_run_at` are corrected before any provider request. This is idempotent and preserves attempt history; no destructive database migration is required.

No real gym requests, bookings, cancellations, or provider experiments were performed during this correction.

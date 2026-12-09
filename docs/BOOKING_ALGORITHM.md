# Booking and Planning Algorithm

This document describes the algorithm currently implemented by the local
GymBooking application. It explains what happens when a user
creates a four-week plan, how the platform chooses a session, how retries work,
and where the external gym provider and local worker fit into the process.

The application never invents availability. A booking is made only when the
provider adapter reports that a requested session is bookable and has at least
one free place.

## Main components

```text
Browser UI
   |
   | create/activate plan, or create monitoring intent
   v
FastAPI application
   |
   | validates input and stores encrypted credentials
   | expands plans into durable booking intents
   v
SQLite database
   |
   | due intents are read by the worker
   v
BookingWorker.run_once()
   |
   | authenticate -> retrieve availability -> choose first available preference
   v
BetterCampusProvider
   |
   | book only when dry-run is disabled
   v
Gym provider
```

The worker is deliberately separate from the web request. Creating or
activating a plan stores durable work; it does not depend on the browser staying
open.

## Plan creation

The planner collects:

- a start date;
- a finite duration, such as four weeks, or an indefinite mode;
- the selected weekdays;
- an ordered list of preferred session starts for each weekday;
- skipped weeks and excluded dates;
- optional week/date overrides;
- whether monitoring or replacement is enabled in the saved plan metadata.

The API validates the plan before storing it:

1. The name and recurrence mode are checked.
2. Dates must be ISO calendar dates (`YYYY-MM-DD`).
3. The date range cannot be reversed and cannot exceed 366 days.
4. Times must be valid `HH:MM` values.
5. Preferred times are de-duplicated while preserving their order.
6. Weekday templates, excluded weeks, excluded dates and overrides are bounded.
7. At least one preferred session must exist in the template or overrides.

The plan is initially saved as `draft`. The preview algorithm expands the
recurrence into concrete calendar occurrences, applying exclusions and
overrides. The preview is bounded to eight weeks for indefinite plans, with a
maximum of 52 weeks if a larger horizon is requested internally.

## What happens for a four-week plan

Assume the user selects:

```text
Start: next Monday, 2026-12-14
Duration: 4 weeks
Monday:    18:00, 20:00
Wednesday: 16:00
Friday:    18:00, 20:00
Week 3: skipped
```

The planner expands this into concrete occurrences. In simplified form:

```text
2026-12-14 Monday    [18:00, 20:00]
2026-12-16 Wednesday [16:00]
2026-12-18 Friday    [18:00, 20:00]
2026-12-21 Monday    [18:00, 20:00]
2026-12-23 Wednesday [16:00]
2026-12-25 Friday    [18:00, 20:00]
2027-01-04 Monday    [18:00, 20:00]
2027-01-06 Wednesday [16:00]
2027-01-08 Friday    [18:00, 20:00]
```

The dates in week 3 are omitted because that week is skipped. Each occurrence
becomes one durable booking intent when the plan is activated. Therefore, the
example produces one intent for each listed date, not one vague request that
must be reconstructed later.

Each generated intent stores:

```json
{
  "selected_date": "2026-12-14",
  "preferred_starts": ["18:00", "20:00"],
  "timezone": "Africa/Casablanca"
}
```

The plan activation endpoint uses the plan preview, avoids duplicate dates,
and creates intents with the Better Campus service and allowance identifiers.
The default interval is 10 seconds and `max_attempts=0` currently means no
attempt-count limit; the intent stops when the date expires or a booking
succeeds.

## Worker algorithm

The worker is invoked periodically by the local process. One invocation calls
`run_once()` and processes every enabled intent whose `next_run_at` is missing
or due.

For each due intent:

1. Check the account-wide automation pause.
   - If automation is paused, leave the intent unchanged for a later run.
2. Calculate the attempt number from the persisted attempt records.
3. Stop and disable the intent if its configured maximum attempt count has
   been exceeded.
4. Parse the stored schedule and calculate its target date in the schedule's
   timezone.
5. Disable and mark the intent `expired` if its target date has passed.
6. Check for an existing pending, confirmed or uncertain reservation for the
   same user, provider and date. This prevents duplicate booking attempts.
7. Load and decrypt the user's gym credentials.
8. Reuse the stored provider session when possible. If it is missing or
   invalid, authenticate once and persist the new encrypted session cookie.
9. Retrieve the provider's session list for the target date.
10. Compare sessions against `preferred_starts` in their stored order.
11. Select the first session where `can_book` is true and
    `available_spots > 0`.
12. If no preferred session is available, record a waiting attempt and schedule
    another check.
13. If a session is selected:
    - in dry-run mode, record a pending reservation with provider ID `dry-run`;
    - otherwise, submit the provider booking request and record the returned
      provider reservation ID;
    - record the attempt as `dry_run` or `confirmed`;
    - disable the one-time intent after success.
14. If the provider returns an error, record the error kind and message, then
    schedule a retry.

The essential decision logic is:

```python
for preferred_start in preferred_starts:
    slot = provider_slots_by_start.get(preferred_start)
    if slot and slot.can_book and slot.available_spots > 0:
        return slot
return None
```

Alternatives are therefore ordered. A later alternative is used only when all
earlier preferred times are unavailable.

## Retry behavior

There are two retry paths:

- Availability exhaustion: retry after the configured interval.
- Provider/network failure: retry with bounded exponential backoff.

For an interval of 10 seconds, provider failures use approximately:

```text
10s, 20s, 40s, 80s, 160s, 160s, ...
```

The backoff multiplier is capped at 16. Availability exhaustion does not use
the exponential multiplier. A nonzero `max_attempts` disables the intent once
that limit is reached. A zero `max_attempts` is currently unlimited and is
bounded by the target date expiring or a successful booking.

The retry state is persisted in SQLite (`next_run_at`, `enabled`, and
`booking_attempts`), so restarting the worker does not lose the schedule or
the attempt history.

## Monitoring a full session

When a user selects a full session and confirms monitoring, the application
creates a `kind="monitoring"` booking intent for that date and time. Monitoring
uses the same worker path as plan bookings:

```text
full session selected
    -> monitoring intent stored
    -> worker checks availability every 10 seconds
    -> preferred time becomes bookable
    -> booking is submitted (or simulated in dry-run)
    -> intent is disabled after success
```

Duplicate monitoring requests for the same date and start time are rejected
while an existing monitoring intent is enabled. A user can cancel monitoring,
which disables the intent without deleting its history.

## Pause, resume and restart behavior

The account-wide pause is stored in the database. While it exists, the worker
does not consume attempts or reschedule intents. Resume removes the pause row.

Plan pause/archive disables its generated intents. Activating a plan again
re-expands its preview while avoiding duplicate occurrence dates already linked
to that plan. Draft or paused plans can be edited; active plans must be paused
before editing.

The database is the source of truth after a process restart. To preserve
encrypted gym credentials, the same `GYM_BOOKING_ENCRYPTION_KEY` must be used
after every restart. If the key changes, the UI reports that the account must
be reconnected instead of misreporting the problem as a date-format error.

## Dry-run safety

The default configuration is dry-run mode. In dry-run mode:

- provider availability can still be checked;
- the provider booking mutation is not submitted;
- a local reservation is recorded as `pending`;
- the attempt is recorded as `dry_run`.

Real provider booking requires explicitly disabling dry-run mode and supplying
valid gym credentials. Automated tests use fixture providers and never create
or cancel real gym reservations.

## Current implementation boundaries

The following behavior is intentionally explicit:

- A separate worker process/timer must call `BookingWorker.run_once()`;
  the API does not silently run a background scheduler inside the web server.
- Provider availability and authentication depend on Better Campus responses,
  valid credentials, active sessions and provider rate limits.
- `monitoring_enabled` and `replacement_enabled` are stored as plan metadata;
  occurrence intents are created from the plan, but provider-specific
  replacement behavior is not implemented by the current worker.
- Notification records are local database records generated by reservation and
  plan status changes. Telegram delivery is not currently connected to a live
  Telegram bot.
- Cancellation of a provider-side gym reservation is not implemented by the
  current provider adapter; the UI does not claim that it can cancel one.

## Relevant source files

- `gym_booking/plans.py` — validation, recurrence expansion, exclusions and overrides.
- `gym_booking/app.py` — plan, monitoring, availability and reservation API endpoints.
- `gym_booking/worker.py` — durable execution, retry, idempotency and dry-run behavior.
- `gym_booking/orchestration.py` — ordered preferred-slot selection.
- `gym_booking/scheduler.py` — timezone-aware date and schedule parsing.
- `gym_booking/db.py` — durable plans, intents, attempts, reservations and pauses.
- `gym_booking/providers/better_campus.py` — provider authentication, availability parsing and booking requests.

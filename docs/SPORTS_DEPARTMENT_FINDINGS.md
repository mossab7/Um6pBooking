# Better Campus Sports Department Findings

Audited against the live Sports Department page on 2026-12-08. The provider is
not a gym-only service: Sports Department `1370` exposes 41 separate
allocations. Each allocation uses the same date page and booking protocol, but
has its own allowance ID, capacity, duration, schedule, and availability.

## Live allocation catalog

| Allowance | Activity |
| ---: | --- |
| 1 | Basketball |
| 8 | Strength training & Cardio |
| 10 | Body Pump |
| 11 | Taekwondo |
| 12 | RPM |
| 14 | Grit |
| 15 | Thai Boxing |
| 16 | Yoga |
| 19 | Step |
| 20 | Functional Training |
| 21 | Swimming |
| 23 | Swimming Class |
| 24 | Men's Swimming |
| 25 | Men's Swimming Class |
| 28 | Aquagym |
| 30 | Football F1 |
| 32 | Football F3 |
| 33 | Football F4 |
| 34 | Volleyball |
| 35 | Tennis |
| 60 | HIIT |
| 61 | Spinning |
| 64 | Crossfit |
| 78 | Water-polo class |
| 105 | Archery classes |
| 106 | Ping Pong |
| 107 | Indoor Basketball |
| 111 | Padel P1 |
| 112 | Padel P2 |
| 113 | Tennis T1 |
| 114 | Tennis T2 |
| 115 | Tennis T3 |
| 116 | Tennis T4 |
| 117 | Basketball |
| 118 | Total Abdos |
| 119 | TBC |
| 120 | Freestyle |
| 123 | Squash |
| 138 | Padel P3, Campus 2 |
| 139 | Padel P4, Campus 2 |
| 140 | Basketball, Campus 2 |

The service ID is `1370`; the allowance ID selects the activity. The provider
adapter now discovers this catalog from `/services/1370` instead of assuming
allowance `8`.

## Confirmed request protocol

- Availability: `GET /services/1370/{allowance_id}?date=YYYY-MM-DD`.
- Booking: `POST /api/appointment` using multipart fields `x291` (resource),
  `x322` and `x454` (date), and `x242` (slot ID).
- Cancellation: `POST /api/appointment/changestatus?x291={appointment_id}&x242=3`.
- Provider reservation refresh: `DELETE /api/appointment/list`.

The application now passes the selected service and allowance through
availability, session-definition, booking, and monitoring requests. The web
booking screen loads the live allocation catalog and allows monitoring a full
slot for any listed sport.

## Booking-window and schedule observations

- The site displays today through today + 14 calendar days, inclusive.
- A direct URL beyond the window does not expose a new date; it renders the
  current/default slot data while the date selector still ends at today + 14.
- Sunday was visible in the date selector but returned no slots for the tested
  strength/cardio allocation. Sunday availability is therefore service-
  specific and is now learned from the provider response rather than being
  globally rejected by the application.
- A full slot is displayed as `capacity/capacity` and `Waiting List`; it is not
  a normal available booking.

## Per-allocation schedule behavior

The built-in browser was used to compare Basketball (`allowance=1`) and Padel
P1 (`allowance=111`) on 15 December 2026. Both exposed the same 15-day date
window, but their slot schedules were not interchangeable:

- Basketball exposed one-hour slots from 08:00 through 16:00, with future
  slots marked `Available` when capacity remained.
- Padel P1 exposed one-hour slots from 08:00 through 16:00 as `Available`,
  then 17:00 through 22:00 as `Break`/not bookable.

The local application must query availability after every sport and date
change. It must not reuse the default gym schedule or infer availability from
duration/capacity alone. The provider receives the selected `service_id` and
`allowance_id` for availability, planning, booking, and monitoring; the UI
date strip now includes Sunday so provider-defined Sunday availability is not
discarded.

An allocation/date combination with no sessions is a valid empty result, not a
provider failure. The adapter now returns an empty slot list for that case and
only retries/reports malformed data when the response also lacks the expected
allocation-page marker.

## Controlled booking and cancellation verification

With explicit authorization, Basketball (`1370/1`) was booked through the
live browser for Tuesday 15 December 2026 at 08:00. The provider changed the
slot from `0/1 reserved Available` to `1/1 reserved Reserved`. The reservation
was then opened under the provider's Upcoming view and canceled; it changed
to `canceled` and no longer appeared as an active upcoming reservation.

No credentials, cookies, or opaque provider IDs are stored in this document.

## Local catalog fallback diagnosis

The local browser initially showed the default sport because `/api/sports`
could not decrypt the stored gym account: the server was running without a
persistent `GYM_BOOKING_ENCRYPTION_KEY`. The selector fallback prevents an
infinite loading state, but it is not a substitute for the live catalog.
Configure a stable encryption key and reconnect the gym account; then the
local `/api/sports` request will return all 41 allocations and each selected
sport will use its own provider response.

## Remaining limitation

Better Campus' booking response only returns a success message, not a stable
appointment identifier. The adapter now implements the verified cancellation
request shape, but end-to-end cancellation from this application's local
reservation record still requires synchronizing the provider's reservation list
and storing the provider appointment ID. No cancellation request is issued by
the scheduler without that identifier.

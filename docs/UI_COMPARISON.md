# UI kit comparison report

The refreshed screenshots in `/screenshots` were captured from the local
fixture deployment at 1440×1000 using the supplied neutral Booking mark. The
fixture is isolated and does not contact Better Campus.

Additional responsive captures are in `/screenshots/responsive` at 1920, 1440,
768, 390 and 360 CSS pixels. The 390px booking render was checked for
horizontal overflow and returned false; the mobile navigation is a compact
drawer opened from the header control.

| Screen | Reference alignment | Verification |
| --- | --- | --- |
| Dashboard | Compact two-column focus area, dark panels, crimson active states | Rendered and captured |
| Simple Reservation | Shared day cards, slot grid, selected-session panel | Rendered and captured; live browser showed Mon–Sat and provider states |
| Booking Planner | Shared day selector, ordered time selection, weekly summary | Rendered and captured |
| My Bookings / Monitoring / Plans | Shared tabs, compact status rows and responsive cards | Rendered and captured |
| Settings / Notifications / Administration | Shared shell, dialogs, status feedback and authorized admin view | Rendered and captured |

The kit's mockup dates, capacities and institutional mark were not copied as
runtime data. Availability remains provider-derived, and the UI labels cached
catalog data when a live catalog request is unavailable.

## External limitations

- The supplied `/home/blackstar/work/um6p-booking-kit` instructions and
  `um6p-booking-ui` skill were read and applied. The repository keeps the
  neutral fallback asset because the kit records no approved official mark.
- No authorization was supplied for an official UM6P logo, so the generic
  supplied booking mark remains in use.
- PostgreSQL requires a configured service; SQLite remains the default and is
  preserved. The adapted production Compose template is in `/deployment`.
- Telegram transport credentials are still an external deployment dependency.

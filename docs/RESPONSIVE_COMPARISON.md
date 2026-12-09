# Responsive UI verification

The local application was rendered in the built-in browser after the responsive redesign.

## Reference comparison

- The shell now uses the supplied crimson token foundation instead of the previous green brand treatment.
- `booking-mark.svg`, `sidebar-wave.svg`, and `header-accent.svg` are served by the application and rendered in the shell.
- The planner preserves the selected reference hierarchy: six weekday tabs, shared session cards, weekly summary, plan start, repeat duration, included weeks, advanced settings, and activation summary.
- Simple Reservation and Booking Planner share the day-card and session-card language; only Simple Reservation displays live availability states.
- At mobile widths the sidebar becomes a horizontally scrollable navigation bar, cards become one column, session grids reduce to two then one column, and the planner summary moves below the selection area.

## Browser sizes exercised

The app was reloaded at each of these viewport widths without a page error:

`320, 360, 390, 480, 600, 768, 900, 1024, 1152, 1280, 1440, 1920, 2560`

Representative screenshots were inspected at 320px, 390px, 768px and 1440px. The narrow layouts had no visible horizontal page overflow; the navigation intentionally remains horizontally scrollable so all destinations remain reachable. The desktop preview was restored to 1440×900 after the sweep.

## Known external limitation

The current local provider session returned `422 date must use YYYY-MM-DD` while loading live gym sessions. The UI reports provider availability as unknown and does not invent recurring session times. This is an integration/session-data issue, not a responsive rendering failure.

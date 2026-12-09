# Design specification

## Identity and shell
Dark near-black canvas, charcoal panels, restrained crimson brand accents, white type, muted secondary text. Success green is semantic only. Use CSS tokens, Inter/system sans, 14px body, 28–32px page title, 18–20px section title. Desktop sidebar ~232px, header ~64px, content padding 24px. Compact 8–12px card radii and subtle 1px borders. Use the provided generic booking mark and sidebar wave; do not copy a university logo from the mockup. Mobile: compact header and drawer or bottom navigation, no page overflow.

Navigation: Dashboard, Simple Reservation, Booking Planner, My Reservations, Active Monitoring, Booking Plans, Notifications, Settings, authorized Administration. Preserve existing routes and useful features. Resource names and restrictions must be configurable, not global gym assumptions.

## Shared day and slot components
Both booking flows use identical day cards, slot cards, grid spacing, type and selected styling. Gym exposes Mon–Sat only. Desktop six day cards in one row, mobile accessible compact layout. Active day is crimson; selected recurring days show checkmarks independent of active day. Use actual provider-supported times per day. Never infer future availability from current availability.

## Simple Reservation
Display actual dates and week navigation, live status (available, full, not open, unknown, monitoring, booked). Available-only filter off by default; when on, show only confirmed available slots. Select one slot, confirm booking; full slot offers monitoring confirmation. Show actual selected date/time and booking outcome, not simulated confirmation. Reference crop 01 and mobile 06.

## Booking Planner
Same six-day selector and slot grid, no availability badges or live availability gating. Preserve selections across tabs; multiple selections on a day form ordered alternatives, with reorder and remove controls. First choice preferred, next alternatives; one reservation per day. Compact weekly summary of selected days with preferred times and alternatives. Start this week, next week or custom date (calendar only when needed). Repeat positive integer weeks, presets 2/4/8/12, or indefinite; compute finite end date. Clickable week cards show date range, inclusion, planned count and override marker; support bulk selection and incremental loading for long plans. Skips do not extend duration. Advanced section retains overrides, exclusions, notification settings, optional explicitly authorized safe replacement. Activate directly via confirmation dialog, no wizard. Summary reflects actual eligible occurrences, including partial weeks and exceptions. Reference crop 02.

## Other screens
Dashboard: compact live stats, upcoming reservation list, quick actions; optional supplied abstract header accent. Confirmation: only after verified result, with reservation details and navigation. Calendar: date selection for custom fields; disable invalid dates as appropriate, use backend timezone and resource rules. All existing pages (auth, settings, monitoring, plans, notifications, admin, activity) use same tokens and components. Avoid fake metrics or nonfunctional controls.

## Assets
`booking-mark.svg` generic calendar check mark; `sidebar-wave.svg` decorative bottom sidebar graphic; `header-accent.svg` optional banner decoration. Mark decorative backgrounds aria-hidden; give the application identity accessible text. Use existing icon library or Lucide if already installed. No official mark or campus photograph is supplied.

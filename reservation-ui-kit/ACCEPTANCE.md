# Acceptance checklist

## Visual
- [ ] Selected reference is the primary design direction; dark/crimson across all existing screens.
- [ ] Generic configurable brand; supplied generic mark and decorative wave; no unauthorized institutional logo.
- [ ] Shared shell, components, dialogs, typography and tokens; no leftover green brand accents.
- [ ] Desktop/mobile render inspection at specified sizes; no overflow, inaccessible or placeholder controls.
- [ ] Keyboard operation, focus, semantic status labels, contrast and touch targets verified.

## Reservation and planner
- [ ] Same day/slot components and visual layout in both modes; gym Mon–Sat only.
- [ ] Simple Reservation shows real dates, actual availability and working available-only filter.
- [ ] Full slot monitoring requires confirmation; no fictitious success.
- [ ] Planner shows valid recurring session times with no availability labels or availability gating.
- [ ] Selections persist across days; checkmarks; ordered alternatives and reordering; one booking/day.
- [ ] Weekly summary, start options, valid duration, indefinite recurrence, actual week cards, bulk and skip.
- [ ] Accurate partial-week/override/exclusion counts; skip does not extend plan; confirmation before activation.
- [ ] Existing plan editing/duplication and advanced settings retained.

## Regression and delivery
- [ ] Auth, ownership, existing data, scheduling, Telegram, monitoring, cancellation, restart recovery, dry-run, safe opt-in replacement and real-time behavior preserved.
- [ ] Provider polling normally 10 seconds, respects rate limits; no real booking in automated tests.
- [ ] Existing/new tests and applicable checks pass; actual commands and results documented.
- [ ] Screenshot comparison and remaining limitations documented; focused commits, no unauthorized push.

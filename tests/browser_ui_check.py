"""Run against tests.ui_fixture_server ONLY, never a real account."""

from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "screenshots" / "correction-after"
OUT.mkdir(parents=True, exist_ok=True)
WIDTHS = [320, 360, 390, 600, 768, 900, 1024, 1180, 1280, 1440, 1920, 2560]
PAGES = ["home", "book", "bookings", "plans"]

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto("http://127.0.0.1:8766/")
    page.locator("#email").fill("fixture@example.test")
    page.locator("#password").fill("fixture-password")
    page.locator("#login").click()
    page.locator("#app").wait_for(state="visible")
    page.evaluate("document.querySelector('.sidebar').classList.add('menu-open')")
    page.locator('[data-page="book"]').click()
    page.locator('[data-book-tab="recurring"]').click()
    page.locator('[data-plan-time="18:00"]').click()
    page.locator('[data-plan-time="20:00"]').click()
    page.locator('[data-plan-day="2"]').click()
    page.locator('[data-plan-time="16:00"]').click()
    page.locator('[data-week="1"]').click()
    assert page.locator("#planned-visits").inner_text() == "6"
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate('plannerSelections[0].join(",")') == "18:00,20:00"
        assert page.evaluate("skippedWeeks.has(1)")
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.screenshot(path=str(OUT / "planner-ordered-alternatives.png"), full_page=True)
    page.on("dialog", lambda d: d.accept())
    page.locator("#activate-plan").click()
    page.locator("#confirm-action").wait_for()
    page.set_viewport_size({"width": 390, "height": 380})
    page.screenshot(path=str(OUT / "confirmation-mobile.png"), full_page=True)
    page.locator("#confirm-action").click()
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.locator("#planner-status", has_text="activated").wait_for()
    page.locator('[data-page="book"]').click()
    page.locator('[data-book-tab="single"]').click()
    page.locator('[data-slot="2"]').click()
    page.locator("#book-now").click()
    page.locator("#confirm-action").click()
    page.locator("#booking-result", has_text="Monitoring created").wait_for()
    page.locator('[data-slot="5"]').click()
    page.locator("#book-now").click()
    page.locator("#confirm-action").click()
    page.locator("#booking-result", has_text="Dry run").wait_for()
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        for name in PAGES:
            if not page.locator(f'[data-page="{name}"]').is_visible():
                page.locator(".sidebar-collapse").evaluate("el => el.click()")
            page.locator(f'[data-page="{name}"]').click()
            page.wait_for_load_state("networkidle")
            if name == "book":
                page.locator('[data-slot="0"]').wait_for()
            overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth")
            assert not overflow, f"Page overflow: {name} at {width}"
            if width in (390, 1180, 1440):
                page.screenshot(path=str(OUT / f"{name}-{width}.png"), full_page=True)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator("#notifications-button").click()
    page.locator("#read-all").click()
    page.locator("#unread-only").check()
    page.get_by_text("You are all caught up.").wait_for()
    page.locator('[data-page="plans"]').click()
    page.locator("[data-state]").first.click()
    page.locator("#confirm-action").click()
    page.locator("[data-edit]").first.wait_for()
    page.screenshot(path=str(OUT / "paused-plan-controls.png"), full_page=True)
    page.locator("[data-edit]").first.click()
    page.locator("#weeks-input").fill("2")
    page.locator("#weeks-input").dispatch_event("change")
    page.locator("#activate-plan").click()
    page.locator("#confirm-action").click()
    page.locator("#planner-status", has_text="activated").wait_for()
    assert not errors, errors
    # Isolated empty-state responses; never applied to the live application.
    for endpoint, key in [
        ("reservations", "reservations"),
        ("booking-plans", "plans"),
        ("monitoring", "monitoring"),
        ("notifications", "notifications"),
    ]:
        page.route(
            "**/api/" + endpoint,
            lambda route, request, key=key: route.fulfill(json={key: []}),
        )
    for name in ["home", "bookings", "plans"]:
        page.locator(f'[data-page="{name}"]').click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(100)
        page.screenshot(path=str(OUT / f"{name}-empty.png"), full_page=True)
    assert not errors, errors
    print(
        f"PASS: {len(PAGES)} pages × {len(WIDTHS)} widths; "
        "planner state, activation, monitoring, dry run; no console errors"
    )
    browser.close()

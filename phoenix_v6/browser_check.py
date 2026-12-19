"""Run against a dedicated local offline server and Redis. Exercises actual Chrome and worker processes."""

import os

from playwright.sync_api import expect, sync_playwright

origin = os.getenv("PUBLIC_ORIGIN", "http://127.0.0.1:8060")
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(origin)
    page.get_by_role("button", name="Continue as Guest").click()
    page.locator('a[href="/v6"]').first.click()
    try:
        for fault in os.getenv(
            "CHECK_FAULTS",
            "api view database dependency freeze pause block delay conflict",
        ).split():
            page.locator("#start").click()
            button = page.locator('[data-id="' + fault + '"]')
            expect(button).to_be_enabled(timeout=20000)
            with page.expect_popup() as popup:
                page.locator("#shop").click()
            assert (
                page.request.get(origin + "/v6/qr")
                .headers["content-type"]
                .startswith("image/svg")
            )
            fan = popup.value
            fan.locator("#pay").click()
            expect(fan.locator("#ticket")).to_have_text("Available")
            fan.locator("#pay").click()
            expect(fan.locator("#notice")).to_contain_text("Duplicate rejected")
            fan.close()
            button.click()
            import re

            expect(page.locator("#status")).to_have_text(
                re.compile("^(Resolved|Escalated)$"), timeout=45000
            )
            data = page.request.get(origin + "/v6/state").json()
            assert data["duplicatesBlocked"] == 1
            assert fault == "blind" or data["reveal"] == fault
            fault = data["reveal"]
            expected = "Escalated" if fault == "conflict" else "Resolved"
            assert data["status"] == expected
            assert data["fresh"] == (0 if fault == "conflict" else 3)
            assert len(data["evidence"]) == (1 if fault == "conflict" else 3)
            assert data["backlog"] == (1 if fault == "conflict" else 0)
            print(fault, data["case"], expected, flush=True)
            page.locator("#close").click()
            expect(page.locator("#start")).to_be_visible()
        assert not errors, errors
    except Exception:
        print(page.locator("body").inner_text()[-1200:])
        raise
    finally:
        browser.close()

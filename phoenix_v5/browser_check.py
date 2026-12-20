"""Run against a local offline v5 server with python -m phoenix_v5.browser_check."""
import os
import json
from playwright.sync_api import sync_playwright, expect

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(os.getenv("PUBLIC_ORIGIN", "http://127.0.0.1:8055"))
    page.get_by_role("button", name="Continue as Guest").click()
    page.locator('a[href="/v5"]').first.click()
    page.wait_for_load_state("networkidle")
    page.locator("#challenge button").click()
    page.locator("#replay").click(timeout=15000)
    expect(page.locator("#retryResult")).to_contain_text("duplicate rejected")
    expect(page.locator("#phase")).to_contain_text("RESOLVED", timeout=90000)
    page.locator("#compare").click()
    expect(page.locator("#scores")).to_contain_text("NOT DETECTED", timeout=15000)
    expect(page.locator("#scores")).to_contain_text("VERIFIED")
    print(page.locator("#scores").inner_text())
    with page.expect_download() as download:
        page.locator("#download").click()
    receipt = json.loads(download.value.path().read_bytes())
    assert receipt["report"]["auditValid"] and receipt["payments"]["prevented"] == 1
    assert receipt["impact"]["restored"] == 4
    expect(page.get_by_role("link", name="Concert sandbox")).to_have_attribute("href", "/v6")
    page.get_by_role("link", name="Console", exact=True).click()
    expect(page.locator("body")).to_contain_text("Phoenix", ignore_case=True)
    assert not errors, errors
    browser.close()
    print("V5 browser check passed")

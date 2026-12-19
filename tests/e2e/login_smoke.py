"""Verify login on a dedicated server. Password is read from the process environment."""
import os

from playwright.sync_api import expect, sync_playwright


def run():
    origin = os.environ["PUBLIC_ORIGIN"]
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.goto(origin+"/v6")
        expect(page).to_have_url(origin+"/")
        page.locator("#presenterId").fill("wrong-account")
        page.locator("#key").fill("wrong-password")
        page.get_by_role("button", name="Sign in as presenter").click()
        expect(page.get_by_role("alert")).to_contain_text("Access denied")
        page.locator("#presenterId").fill(os.environ["PRESENTER_ID"])
        page.locator("#key").fill(os.environ["PRESENTER_SECRET"])
        page.get_by_role("button", name="Sign in as presenter").click()
        expect(page.get_by_role("button", name="Sign out")).to_be_visible(timeout=15000)
        assert page.request.get(origin+"/api/session").json()["presenter"]
        page.get_by_role("button", name="Sign out").click()
        expect(page.locator("#presenterId")).to_be_visible()
        assert page.request.get(origin+"/api/session").status == 401
        page.get_by_role("button", name="Continue as Guest").click()
        expect(page.locator('a[href="/v6"]').first).to_be_visible(timeout=15000)
        assert not page.request.get(origin+"/api/session").json()["presenter"]
        print("Presenter, guest, logout and lab gate passed")
        browser.close()


if __name__ == "__main__":
    run()

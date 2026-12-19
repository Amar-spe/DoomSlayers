"""Run from the repository root after building frontend. Requires Playwright and Chrome."""
import os
import socket
import tempfile
import threading
import time

import uvicorn
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright
from backend.main import app


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 8000))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        os.environ.update(PHOENIX_SESSION_DB=tmp + "/session.sqlite",
                          PHOENIX_SIM_DB=tmp + "/engine.sqlite")
        os.environ.pop("PUBLIC_ORIGIN", None)
        app.mount("/", StaticFiles(directory="frontend/dist", html=True))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.1)
            assert server.started
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(origin)
                page.get_by_text("Simulation environment ready", exact=True).wait_for()
                page.get_by_role("button", name="Continue as Guest").click()
                page.get_by_role("button", name="Start simulation").click()
                page.get_by_label("Service", exact=True).select_option("food")
                page.get_by_role("button", name="Start run").click()
                page.get_by_role("heading", name="RESOLVED", exact=True).wait_for(timeout=90000)
                page.get_by_text("Independent verification · PASS").wait_for()
                page.get_by_text("Fresh operations · 3 / 3 completed").wait_for()
                assert not errors, errors
                print("Food delivery browser smoke passed")
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()

"""Observe the website and worker, then authorize only evidence-matched repairs."""

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from playwright.sync_api import sync_playwright

from phoenix_v5.witness import scrape

from .sandbox import Concert

FAULTS = (
    "pause",
    "block",
    "freeze",
    "delay",
    "conflict",
    "api",
    "view",
    "database",
    "dependency",
)
ACTIONS = (
    "restartWorker",
    "resumeQueue",
    "refreshCache",
    "restoreLatency",
    "restoreStatus",
    "restoreView",
    "resumeWrites",
    "restoreIssuer",
    "escalate",
)


def provider_call(func, *args):
    # Playwright's synchronous driver owns the monitor thread's event loop.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(func(*args))).result()


def policy(facts):
    if not facts["paymentConfirmed"]:
        return "escalate"
    if facts.get("apiError"):
        return "restoreStatus"
    if facts.get("writeDeferred") and facts["backlog"]:
        return "resumeWrites"
    if facts.get("issuerUnavailable") and facts["backlog"]:
        return "restoreIssuer"
    if facts.get("cacheReady") and not facts["visible"] and facts["issued"]:
        return "restoreView"
    if facts["responseSlow"]:
        return "restoreLatency"
    if facts["issued"] and not facts["visible"]:
        return "refreshCache"
    if facts["backlog"] and not facts["issued"]:
        return "resumeQueue" if facts["heartbeat"] else "restartWorker"
    return "escalate"


async def propose(facts):
    model = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    if not re.fullmatch(r"gemini-[a-zA-Z0-9]+(?:[.-][a-zA-Z0-9]+)*", model):
        raise ValueError("model")
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ValueError("Missing Gemini key")
    prompt = (
        "Pick exactly one command. Missing payment evidence requires escalate. "
        "API error: restoreStatus. Write deferred: resumeWrites. Issuer unavailable: restoreIssuer. "
        "Ready cache but invisible ticket: restoreView. Slow response: restoreLatency. Issued but invisible: refreshCache. "
        "Backlog with stopped worker: restartWorker. With healthy worker: resumeQueue. "
        "Otherwise escalate. Facts " + json.dumps(facts)
    )
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        response = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + model
            + ":generateContent",
            headers={"x-goog-api-key": key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0},
            },
        )
        response.raise_for_status()
        candidates = response.json().get("candidates")
        if not candidates:
            raise ValueError("No Gemini candidates")
        parts = candidates[0].get("content", {}).get("parts", [])
        command = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if not command:
            raise ValueError("No Gemini command")
        return command


class Lab(Concert):
    def __init__(self, origin, ai=False, external=False):
        super().__init__(secrets.token_hex(16))
        self.origin, self.ai, self.external = origin, ai, external
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.events, self.evidence, self.proofs = [], [], {}
        self.state, self.hidden = "Starting", None
        self.fresh = self.probes = self.retries = 0
        self.started = time.monotonic()
        self.worker = None
        self.synthetic = set()
        self.case = None
        self.canInject = False
        self.start()
        self.thread = threading.Thread(target=self.monitor, daemon=True)
        self.thread.start()

    def event(self, text):
        with self.lock:
            self.events.append(
                {"seconds": round(time.monotonic() - self.started, 1), "text": text}
            )

    def launch(self):
        if self.worker is None or self.worker.poll() is not None:
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in (
                    "PATH",
                    "SYSTEMROOT",
                    "TEMP",
                    "TMP",
                    "WINDIR",
                    "PHOENIX_TICKET_DB",
                    "PHOENIX_REDIS_PORT",
                    "HOME",
                    "USERPROFILE",
                )
            }
            self.worker = subprocess.Popen(
                [sys.executable, "-m", "phoenix_v6.sandbox", self.room],
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    def _stop_worker(self, timeout):
        if self.worker is not None and self.worker.poll() is None:
            self.worker.terminate()
            try:
                self.worker.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.worker.kill()
                self.worker.wait()

    def inject(self, fault):
        with self.lock:
            if not self.canInject or self.hidden or self.stop.is_set():
                raise ValueError("Start a new session or wait for a healthy probe")
            if fault == "blind":
                fault = secrets.choice(FAULTS)
            if fault not in FAULTS:
                raise ValueError("Unknown fault")
            if fault == "pause":
                self._stop_worker(4)
            else:
                control = {
                    "block": "blocked",
                    "freeze": "freeze",
                    "delay": "delay",
                    "conflict": "conflict",
                    "api": "apiError",
                    "view": "hide",
                    "database": "hold",
                    "dependency": "offline",
                }[fault]
                self.r.set(self.key + control, 1, ex=1800)
            self.hidden = fault
            self.canInject = False
            self.state = "Observing"
            self.event("Judge applied a fault. Waiting for customer observations.")

    def checkout(self, ref):
        with self.lock:
            added = self.book(ref)
            if not added:
                self.retries += 1
                self.event("Duplicate checkout rejected · ₹0 added")
            return added

    def facts(self, ref, visible, slow, api_error=False):
        row = self.order(ref)
        if not row:
            raise ValueError("Unknown booking reference")
        return {
            "paymentConfirmed": bool(
                row["paid"] and self.r.get(self.key + "payment:" + ref)
            ),
            "issued": bool(row["issued"]),
            "visible": visible,
            "responseSlow": slow,
            "apiError": api_error,
            "writeDeferred": bool(self.r.exists(self.key + "writeError")),
            "issuerUnavailable": bool(self.r.exists(self.key + "dependencyError")),
            "cacheReady": self.cached(ref),
            "heartbeat": bool(self.r.exists(self.key + "heartbeat")),
            "backlog": self.pending(),
        }

    def observe(self, ref, purpose, country=None):
        from .routes import proof

        view = proof(self, ref)
        if purpose != "Before" and (
            view.ticket != "Available" or view.payment != "Paid"
        ):
            raise ValueError("incomplete")
        if self.external:
            self.proofs[view.token] = (view, ref)
            try:
                self.event("Olostep requested · " + purpose)
                receipt = provider_call(scrape, view, country, 120)
                if any(
                    e.get("receiptId") == receipt["receiptId"] for e in self.evidence
                ):
                    raise ValueError("Repeated Olostep receipt")
            except (httpx.TimeoutException, TimeoutError):
                self.event("Olostep failed · timed out waiting for " + purpose + " evidence")
                raise
            except httpx.HTTPStatusError as exc:
                self.event("Olostep failed · HTTP " + str(exc.response.status_code))
                raise
            finally:
                self.proofs.pop(view.token, None)
            source = "Olostep"
        else:
            receipt = {
                "reference": view.reference,
                "ticket": view.ticket,
                "payment": view.payment,
            }
            source = "Local"
        self.evidence.append(dict(source=source, purpose=purpose, **receipt))
        self.event(source + " · " + purpose + " · " + view.ticket)

    def repair(self, action):
        if action == "restartWorker":
            self.launch()
        elif action == "resumeQueue":
            self.r.delete(self.key + "blocked")
        elif action == "restoreLatency":
            self.r.delete(self.key + "delay")
        elif action in (
            "restoreStatus",
            "restoreView",
            "resumeWrites",
            "restoreIssuer",
        ):
            control = {
                "restoreStatus": "apiError",
                "restoreView": "hide",
                "resumeWrites": "hold",
                "restoreIssuer": "offline",
            }[action]
            self.r.delete(self.key + control)
        elif action == "refreshCache":
            with self.lock:
                self.r.delete(self.key + "freeze")
                for row in self.rows():
                    if row["issued"] and row["paid"]:
                        self.r.set(self.key + row["id"], "Available", ex=3600)
        else:
            raise ValueError("Unknown action")

    def journey(self, page):
        page.goto(
            self.origin + "/v6/shop/" + self.room + "?probe=" + secrets.token_hex(6),
            timeout=10000,
        )
        page.locator("#pay").click()
        page.locator("#ref").wait_for(state="visible", timeout=10000)
        ref = page.locator("#ref").inner_text()
        self.synthetic.add(ref)
        self.probes += 1
        self.event(
            "Browser probe " + str(self.probes) + " · sandbox checkout " + ref[:8]
        )
        return ref, self.read(page)

    def read(self, page):
        page.locator("#latency").wait_for(state="visible", timeout=10000)
        limit = time.monotonic() + 3
        while time.monotonic() < limit and not self.stop.is_set():
            if page.locator("#ticket").inner_text() == "Available":
                break
            self.stop.wait(0.2)
        txt = page.locator("#latency").inner_text().strip()
        return self.facts(
            page.locator("#ref").inner_text(),
            page.locator("#ticket").inner_text() == "Available",
            (int(txt) if txt.isdigit() else 0) >= 1800,
            page.locator("#ticket").inner_text() == "Service unavailable",
        )

    @staticmethod
    def passed(f):
        return (
            f["visible"]
            and f["issued"]
            and f["paymentConfirmed"]
            and not f["responseSlow"]
        )

    def recover(self, page, ref, facts):
        self.state = "Investigating"
        self.case = {"reference": ref, "observations": facts}
        self.event(
            "Journey failed · "
            + ("ticket issued" if facts["issued"] else "ticket missing in ledger")
            + " · "
            + ("visible to customer" if facts["visible"] else "hidden from customer")
            + " · "
            + str(facts["backlog"])
            + " unfinished jobs"
        )
        if facts["responseSlow"]:
            self.event("Status request exceeded the 1.8 second deadline")
        if not facts["paymentConfirmed"]:
            self.event(
                "The payment confirmation is missing. Hold delivery for reconciliation."
            )
        self.observe(ref, "Before")
        expected = policy(facts)
        action = expected
        if self.ai:
            self.event("Gemini requested · measured booking facts")
            try:
                action = provider_call(propose, facts)
            except httpx.HTTPStatusError as exc:
                self.event("Gemini failed · HTTP " + str(exc.response.status_code))
                raise
        self.case["proposal"] = action if action in ACTIONS else "rejected"
        self.event(
            ("Gemini" if self.ai else "Local rules")
            + " proposed "
            + self.case["proposal"]
        )
        current = self.facts(
            ref, facts["visible"], facts["responseSlow"], facts["apiError"]
        )
        if (
            action != expected
            or action != policy(current)
            or action == "escalate"
            or self.stop.is_set()
        ):
            self.state = "Escalated"
            self.event(
                "No safe matching action. Review transaction evidence. No payment replay."
            )
            return
        self.repair(action)
        self.event("Policy approved and executed " + action)
        self.state = "Verifying"
        self.stop.wait(1)
        page.reload()
        if not self.passed(self.read(page)):
            raise ValueError("Original booking failed")
        self.observe(ref, "After")
        for i in range(3):
            if self.stop.wait(0.7):
                return
            fresh, check = self.journey(page)
            if not self.passed(check):
                raise ValueError("Fresh booking failed")
            self.fresh += 1
        self.observe(fresh, "Fresh")
        region = os.getenv("V5_SECOND_COUNTRY", "")
        if self.external and re.fullmatch("[A-Z]{2}", region):
            self.observe(fresh, "Regional", region)
        with self.lock:
            if self.pending() or any(
                not r["issued"]
                or not self.cached(r["id"])
                or not self.r.exists(self.key + "payment:" + r["id"])
                for r in self.rows()
            ):
                raise ValueError("Unresolved orders")
            self.state = "Resolved"
            self.event("Original bookings and three fresh journeys verified")

    def monitor(self):
        try:
            self.launch()
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    channel=os.getenv("PHOENIX_BROWSER", "chrome"), headless=True
                )
                page = browser.new_page()
                while not self.stop.is_set() and time.monotonic() - self.started < 1200:
                    self.dispatch()
                    ref, facts = self.journey(page)
                    if not self.passed(facts):
                        self.recover(page, ref, facts)
                        return
                    self.state = "Monitoring"
                    self.canInject = self.hidden is None
                    self.event("Browser received a paid ticket")
                    self.stop.wait(5)
                self.state = "Expired"
        except Exception as exc:  # noqa: BLE001 - fail closed at the monitor thread boundary
            self.state = "Incomplete"
            self.event(
                "Verification stopped · "
                + type(exc).__name__
                + " · check worker, browser and provider settings"
            )
        finally:
            self.canInject = False

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)
        self._stop_worker(5)
        self.r.delete(self.key + "open")

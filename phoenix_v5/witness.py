"""Customer view shared by the local evidence cards and ephemeral Olostep pages."""
import asyncio
from dataclasses import dataclass, field
import html
import json
import logging
import os
import re
from secrets import compare_digest, token_urlsafe
from time import monotonic
from urllib.parse import urlsplit

import httpx

from backend.db import digest, one
from backend.engine.live import Proofs, finish, reserve, settings


def ticket(db, run, op):
    record = one(db, """SELECT o.id,p.body,EXISTS(SELECT 1 FROM effects e WHERE e.op=o.id
                 AND e.stage='checkout') paid FROM operations o LEFT JOIN projections p ON p.op=o.id
                 WHERE o.run=? AND o.id=?""", run, op)
    if not record:
        raise KeyError("Unknown booking")
    view = json.loads(record["body"] or "{}")
    delivered = (view.get("status") == "complete" and view.get("ref") == op
                 and view.get("ticket") == "ticket."+op)
    return dict(payment="Paid" if record["paid"] else "Pending",
                ticket="Available" if delivered else "Processing", reference=op[:8])


@dataclass(frozen=True)
class Page:
    payment: str
    ticket: str
    reference: str
    marker: str
    token: str = field(default_factory=lambda: token_urlsafe(32), repr=False)
    expires: float = field(default_factory=lambda: monotonic()+60)

    def render(self, token):
        if monotonic() >= self.expires or not compare_digest(token, self.token):
            raise KeyError("Expired")
        return f"""<!doctype html><meta name="robots" content="noindex"><title>Concert booking</title>
        <style>body{{background:#101820;color:white;font:22px system-ui;padding:8%}}
        main{{max-width:620px;border:1px solid #456;border-radius:22px;padding:40px}}
        small{{color:#fc9;font:13px monospace;overflow-wrap:anywhere}}</style>
        <main><small>PHOENIX / SYNTHETIC TICKET</small><h1>Midnight Sessions</h1>
        <p>Booking {html.escape(self.reference)}</p><p>Payment {html.escape(self.payment)}</p>
        <p>Ticket {html.escape(self.ticket)}</p><small>{html.escape(self.marker)}</small></main>"""


async def scrape(page, country=None, budget=10):
    """Only contact the fixed API. Never follow links returned by a provider."""
    origin = os.environ["PHOENIX_PROOF_ORIGIN"]
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path or parsed.query or parsed.fragment or parsed.port not in (None, 443)):
        raise ValueError("Expected configured HTTPS origin")
    key = os.environ["OLOSTEP_API_KEY"]
    body = dict(url_to_scrape=origin+"/proof/"+page.token, formats=["markdown", "screenshot"])
    if country:
        body["country"] = country
    start = monotonic()
    async with asyncio.timeout(budget), httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=httpx.Timeout(budget - 1, connect=8)) as client:
        async with client.stream("POST", "https://api.olostep.com/v1/scrapes",
                headers={"Authorization": "Bearer "+key}, json=body) as response:
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw)+len(chunk) > 262144:
                    raise ValueError("Oversized reply")
                raw.extend(chunk)
    data = json.loads(raw)
    receipt, result = data["id"], data["result"]
    text = " ".join(result["markdown_content"].split())
    if (monotonic() >= page.expires or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", receipt)
            or page.token in receipt or receipt == key or page.marker not in text
            or re.findall(r"Booking ([0-9a-f]{8})", text) != [page.reference]
            or re.findall(r"Payment (Paid|Pending)", text) != [page.payment]
            or re.findall(r"Ticket (Processing|Available)", text) != [page.ticket]):
        raise ValueError("Customer evidence mismatch")
    shot = result.get("screenshot_hosted_url") or ""
    parsed = urlsplit(shot)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or len(shot)>2048
            or page.token in shot or key in shot or not parsed.hostname.endswith(".olostep.com")):
        shot = ""
    return dict(receiptId=receipt, latencyMs=int((monotonic()-start)*1000), bytes=len(raw),
                ticket=page.ticket, payment=page.payment, reference=page.reference,
                screenshot=shot, country=country or "default")


class CustomerProofs(Proofs):
    async def observe(self, store, row, operation, purpose):
        with store.engine.connect() as db:
            if not one(db, "SELECT 1 FROM lab WHERE run=?", row["id"]):
                return await super().observe(store, row, operation, purpose)
            view = ticket(db, row["id"], operation)
        if purpose != "DIAGNOSIS" and (view["ticket"] != "Available" or view["payment"] != "Paid"):
            raise ValueError("Unfulfilled booking")
        await self.capture(store, row, operation, purpose, view)
        region = os.getenv("V5_SECOND_COUNTRY", "")
        if purpose == "FRESH_JOURNEY" and re.fullmatch("[A-Z]{2}", region):
            await self.capture(store, row, operation, "REGIONAL", view, region)

    async def capture(self, store, row, operation, purpose, view, country=None):
        reserve(store, row, purpose)
        marker = "PHX"+digest([row["id"], operation, row["revision"], purpose, view, token_urlsafe()])
        page = Page(**view, marker=marker)
        self.pages[page.token] = page
        receipt = None
        try:
            receipt = await scrape(page, country)
        except (ValueError, TimeoutError, KeyError, TypeError, AttributeError, httpx.HTTPError) as exc:
            logging.getLogger(__name__).warning("%s", type(exc).__name__)
        finally:
            self.pages.pop(page.token, None)
        finish(store, row, purpose, bool(receipt), receipt)
        if not receipt:
            raise ValueError("External evidence unavailable")


def history(db, row):
    run = row["id"]
    if settings(db, run)["external"] == "LIVE":
        return [dict(source="Olostep", purpose=c.purpose, status=c.state,
                     **(json.loads(c.receipt) if c.receipt else {}))
                for c in db.exec_driver_sql("""SELECT * FROM live_calls WHERE run=?
                        AND provider='olostep' ORDER BY rowid""", (run,))]
    result = []
    before = one(db, "SELECT * FROM witness WHERE run=?", run)
    if before:
        result.append(dict(source="Local snapshot", purpose="DIAGNOSIS",
                           reference=before["op"][:8], payment=before["payment"], ticket=before["ticket"]))
        current = ticket(db, run, before["op"])
        if current["ticket"] == "Available":
            result.append(dict(source="Local snapshot", purpose="POST_REPAIR", **current))
    fresh = one(db, "SELECT id FROM operations WHERE run=? AND cohort='fresh' ORDER BY rowid DESC LIMIT 1", run)
    if fresh:
        result.append(dict(source="Local snapshot", purpose="FRESH_JOURNEY", **ticket(db, run, fresh["id"])))
    return result


def install(engine):
    engine.runtime.proofs = CustomerProofs()
    planner = engine.runtime.planner
    with engine.store.write() as db:
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS witness(
            run TEXT PRIMARY KEY, op TEXT, payment TEXT, ticket TEXT)""")

    async def capture_before(inp):
        with engine.store.write() as db:
            op = one(db, """SELECT o.id FROM operations o JOIN lab l ON l.run=o.run
                     LEFT JOIN projections p ON p.op=o.id WHERE o.run=? AND o.cohort='original'
                     ORDER BY (p.body IS NULL) DESC,o.rowid LIMIT 1""", inp.run_id)
            if op:
                view = ticket(db, inp.run_id, op["id"])
                db.exec_driver_sql("INSERT OR IGNORE INTO witness VALUES(?,?,?,?)",
                                   (inp.run_id, op["id"], view["payment"], view["ticket"]))
        return await planner(inp)

    engine.runtime.planner = capture_before

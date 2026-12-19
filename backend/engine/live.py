"""Opt-in provider calls. Commit reservations before I/O, never retry unknown outcomes."""
import json
import os
import re
from time import time

import httpx

from backend.db import audit, one, scoped
from backend.integrations.olostep import ProofClient, snapshot


def capabilities(presenter):
    enabled = presenter and os.getenv("PHOENIX_LIVE") == "1"
    origin = os.getenv("PHOENIX_PROOF_ORIGIN", "")
    valid = bool(re.fullmatch(r"https://(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}", origin))
    return dict(gemini=bool(enabled and os.getenv("GEMINI_API_KEY")),
                olostep=bool(enabled and valid and os.getenv("OLOSTEP_API_KEY")))


def permitted(presenter, request):
    caps = capabilities(presenter)
    return ((request.planner_mode == "FIXTURE" or caps["gemini"])
            and (request.external_mode == "OFF" or
                 request.external_mode == "LIVE" and caps["olostep"]))


def settings(db, run):
    return one(db, "SELECT * FROM live_runs WHERE run=?", run) or {
        "planner": "FIXTURE", "external": "OFF", "verified": 0, "affected": None}


def calls(db, run, provider):
    return one(db, "SELECT count(*) n FROM live_calls WHERE run=? AND provider=?", run, provider)["n"]


def reserve(store, row, purpose):
    provider = "gemini" if purpose == "PLAN" else "olostep"
    run = row["id"]
    now = int(time())
    with store.write() as db:
        current = scoped(db, row["room"], run)
        mode = settings(db, run)
        enabled = mode["planner"] == "LLM" if provider == "gemini" else mode["external"] == "LIVE"
        if not enabled or not capabilities(True)[provider]:
            raise PermissionError("Live provider disabled")
        if (current["revision"] != row["revision"] or current["mode"] != "NORMAL"
                or not current["active"] or current["epoch"] != row["epoch"]):
            raise ValueError("Stale provider step")
        if one(db, "SELECT 1 FROM live_calls WHERE run=? AND revision=? AND purpose=?",
               run, row["revision"], purpose):
            raise ValueError("Already attempted")
        usage = one(db, """SELECT count(*) total, sum(r.room=?) local FROM live_calls c
                    JOIN runs r ON r.id=c.run WHERE c.provider=? AND c.started>?""",
                    row["room"], provider, now-3600)
        if (usage["total"] >= 60 or (usage["local"] or 0) >= 12 or
                calls(db, run, provider) >= (8 if provider == "gemini" else 4)):
            raise PermissionError("Provider budget exhausted")
        if one(db, """SELECT count(*) n FROM live_calls WHERE provider=? AND state='FAILED'
                      AND started>?""", provider, now-60)["n"] >= 3:
            raise PermissionError("Provider cooling down")
        db.exec_driver_sql("INSERT INTO live_calls VALUES(?,?,?,?,?,'RESERVED',NULL)",
                           (run, row["revision"], purpose, provider, now))
        audit(db, run, "reserved", purpose)
        return calls(db, run, provider)


def finish(store, row, purpose, success, receipt=None):
    with store.write() as db:
        current = scoped(db, row["room"], row["id"])
        valid = (current["active"] and current["mode"] == "NORMAL"
                 and current["revision"] == row["revision"] and current["epoch"] == row["epoch"])
        state = "STALE" if not valid else "FINISHED" if success else "FAILED"
        changed = db.exec_driver_sql("""UPDATE live_calls SET state=?,receipt=? WHERE run=?
                     AND revision=? AND purpose=? AND state='RESERVED'""",
                     (state, json.dumps(receipt) if receipt and valid else None, row["id"],
                      row["revision"], purpose)).rowcount
        if changed != 1:
            raise ValueError("Duplicate provider result")
        audit(db, row["id"], state.lower(), purpose)
    if not valid:
        raise ValueError("Stale provider result")


class Proofs:
    """Single-worker ephemeral pages. Never serve customer identifiers or raw inputs."""
    def __init__(self):
        self.pages = {}

    async def observe(self, store, row, operation, purpose):
        reserve(store, row, purpose)
        receipt = None
        try:
            proof = snapshot(store, row["room"], row["id"], operation)
            self.pages[proof.token] = proof
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
                    provider = ProofClient(os.environ["PHOENIX_PROOF_ORIGIN"], client)
                    receipt = await provider.observe(proof, presenter=True, reserved=True)
            finally:
                self.pages.pop(proof.token, None)
        except (ValueError, PermissionError, KeyError, httpx.HTTPError, TimeoutError):
            receipt = None
        finish(store, row, purpose, bool(receipt), receipt)
        if not receipt:
            raise ValueError("External proof unavailable")

    async def diagnose(self, store, row):
        from backend.engine.monitor import overdue
        with store.engine.connect() as db:
            affected = overdue(db, row)
        if not affected:
            raise ValueError("No affected operation")
        await self.observe(store, row, affected[0], "DIAGNOSIS")
        with store.write() as db:
            db.exec_driver_sql("UPDATE live_runs SET affected=? WHERE run=?", (affected[0], row["id"]))

    async def close(self, store, row):
        from backend.verification import verify
        run = row["id"]
        with store.engine.connect() as db:
            affected = settings(db, run)["affected"]
        result = verify(store, row["room"], run)
        if (not affected or result.status == "FAIL" or result.remaining_operation_ids or len(result.fresh) != 3
                or not result.unaffected_check_passed or result.duplicate_count):
            raise ValueError("Incomplete internal evidence")
        await self.observe(store, row, affected, "POST_REPAIR")
        await self.observe(store, row, result.fresh[-1].operation_id, "FRESH_JOURNEY")
        with store.write() as db:
            current = scoped(db, row["room"], run)
            if (current["revision"] != row["revision"] or current["mode"] != "NORMAL"
                    or current["status"] != "WATCHING" or current["watch"] < 2):
                raise ValueError("Stale verification")
            db.exec_driver_sql("UPDATE live_runs SET verified=1 WHERE run=?", (run,))
            db.exec_driver_sql("UPDATE runs SET status='RESOLVED',active=0,revision=revision+1 WHERE id=?", (run,))
            audit(db, run, "verified", "external")

"""Synthetic stage semantics. No external payment, shipping or notification calls."""
from backend.db import one

ARTIFACTS = {
    "checkout": "payment", "issue-ticket": "ticket", "reserve-inventory": "debit",
    "create-shipment": "shipment", "notify-restaurant": "notification",
    "assign-delivery": "assignment",
}


def effect(db, run, op, stage):
    if stage == "reserve-inventory":
        used = one(db, """SELECT count(*) n FROM effects e JOIN operations o ON o.id=e.op
                   WHERE o.run=? AND e.stage=?""", run, stage)["n"]
        if used >= 32:
            raise ValueError("Synthetic inventory exhausted")
    return f"{ARTIFACTS.get(stage, stage)}.{op}"


def projection(payload, op, effects):
    body = dict(payload, ref=op, status="complete")
    for value in effects:
        name = value.split(".", 1)[0]
        if name in {"shipment", "assignment", "ticket"}:
            body[name] = value
    return body

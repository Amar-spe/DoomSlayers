"""Independent checks against the durable effect ledger and actual customer view."""
import json

from backend.contracts import OperationRequest
from backend.engine.live import settings
from backend.contracts.runtime import InvariantCheck, OperationCheck, VerificationResult
from backend.db import audit, digest, enqueue, flow, one, scoped, uid


def check(db, op, workflow):
    effects = db.exec_driver_sql("SELECT stage,tick,value FROM effects WHERE op=? ORDER BY rowid",
                                 (op["id"],)).all()
    stages = [e.stage for e in effects]
    ordered = stages == workflow.stage_ids and all(
        a.tick < b.tick for a, b in zip(effects, effects[1:]))
    unique = len(set(stages)) == len(stages) and set(stages) == set(workflow.stage_ids)
    processed = db.exec_driver_sql("SELECT stage FROM jobs WHERE op=? AND processed",
                                   (op["id"],)).scalars().all()
    valid = set(processed) == set(workflow.stage_ids)
    expected = dict(json.loads(op["payload"]), ref=op["id"], status="complete")
    artifacts = {"checkout": "payment", "reserve-inventory": "debit", "issue-ticket": "ticket",
                 "create-shipment": "shipment", "assign-delivery": "assignment",
                 "notify-restaurant": "notification"}
    for e in effects:
        name = artifacts.get(e.stage, e.stage)
        valid &= e.value == f"{name}.{op['id']}"
        if name in {"shipment", "assignment", "ticket"}:
            expected[name] = e.value
    if "reserve-inventory" in stages:
        valid &= one(db, """SELECT count(*) n FROM effects e JOIN operations o ON e.op=o.id
                         WHERE run=? AND stage='reserve-inventory'""", op["run"])["n"] <= 32
    view = one(db, "SELECT body FROM projections WHERE op=?", op["id"])
    try:
        visible = bool(view) and json.loads(view["body"]) == expected
    except ValueError:
        visible = False
    ref = digest([op["id"], [list(e) for e in effects], processed, view["body"] if view else None])
    checks = {"orderedEffects": ordered, "exactlyOnce": unique,
              "artifacts": valid, "visibleProjection": visible}
    return OperationCheck(operation_id=op["id"], accepted=True, completed=all(checks.values()),
                          effects_exactly_once=unique, projection_complete=visible, evidence_ids=[ref],
                          invariants=[InvariantCheck(invariant_id=k, passed=v, evidence_ids=[ref])
                                      for k, v in checks.items()])


def evaluate(db, row, browse):
    workflow = flow(row)
    ops = db.exec_driver_sql("SELECT * FROM operations WHERE run=? ORDER BY rowid",
                             (row["id"],)).mappings().all()
    original, fresh, remaining = [], [], []
    terminal = False
    for op in ops:
        result = check(db, op, workflow)
        (fresh if op["cohort"] == "fresh" else original).append(result)
        if not result.completed:
            remaining.append(op["id"])
            terminal |= (not one(db, "SELECT 1 FROM jobs WHERE op=? AND NOT processed", op["id"])
                         or (op["cohort"] == "fresh" and row["tick"]-op["accepted"] >= workflow.deadline_ticks))
    duplicates = one(db, """SELECT count(*) n FROM (SELECT e.op,e.stage FROM effects e
                     JOIN operations o ON e.op=o.id WHERE o.run=? GROUP BY e.op,e.stage
                     HAVING count(*)>1)""", row["id"])["n"]
    unhealthy = one(db, "SELECT 1 FROM components WHERE run=? AND (stopped OR blocked)", row["id"])
    passed = bool(original) and not remaining and len(fresh) == 3 and not unhealthy
    status = "INCONCLUSIVE"
    if not browse or duplicates or terminal or row["status"] in {"PARTIAL", "ESCALATED"}:
        status = "FAIL"
    elif passed and row["watch"] >= 2 and row["status"] == "RESOLVED":
        status = "PASS"
    mode = settings(db, row["id"])
    external = "NOT_REQUESTED"
    if mode["external"] == "LIVE":
        external = "VERIFIED" if mode["verified"] else "INCOMPLETE"
        if status == "PASS" and not mode["verified"]:
            status = "INCONCLUSIVE"
    return VerificationResult(run_id=row["id"], revision=row["revision"], status=status,
                              original=original, fresh=fresh, duplicate_count=duplicates,
                              remaining_operation_ids=remaining, unaffected_check_passed=browse,
                              external_status=external,
                              evidence_ids=[r.evidence_ids[0] for r in original+fresh][:32])


def verify(store, room, run):
    catalog = store.services(room)
    with store.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        row = scoped(db, room, run)
        return evaluate(db, row, any(s.service_id != row["service"] and s.workflows for s in catalog))


def progress(store, room, run):
    """Called after a tick. Persist each transition once, even after restart."""
    catalog = store.services(room)
    with store.write() as db:
        row = scoped(db, room, run)
        if row["mode"] != "NORMAL" or row["status"] not in {"VERIFYING", "WATCHING"}:
            return row["status"]
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS verification_ticks(
                           run TEXT, tick INTEGER, PRIMARY KEY(run,tick))""")
        if not db.exec_driver_sql("INSERT OR IGNORE INTO verification_ticks VALUES(?,?)",
                                  (run, row["tick"])).rowcount:
            return row["status"]
        result = evaluate(db, row, any(s.service_id != row["service"] and s.workflows for s in catalog))
        watch, status = row["watch"], row["status"]
        unhealthy = one(db, "SELECT 1 FROM components WHERE run=? AND (stopped OR blocked)", run)
        if unhealthy:
            status = "DETECTED" if row["repairs"] < 2 and row["tick"] < 30 else "ESCALATED"
            watch = 0
            db.exec_driver_sql("UPDATE operations SET cohort='original' WHERE run=? AND cohort='fresh'", (run,))
        elif result.status == "FAIL" or not result.original:
            status = "PARTIAL"
        elif not result.remaining_operation_ids:
            if len(result.fresh) < 3:
                workflow = flow(row)
                request = OperationRequest(run_id=run, expected_revision=row["revision"],
                                           service_id=row["service"], workflow_id=row["workflow"],
                                           request_key=uid(), input={k: uid() for k in workflow.input_fields})
                enqueue(db, row, request, "fresh")
            elif status == "VERIFYING":
                status = "WATCHING"
            else:
                watch += 1
                if watch >= 2 and settings(db, run)["external"] != "LIVE":
                    status = "RESOLVED"
        if row["tick"] >= 30 and status != "RESOLVED" and not (status == "WATCHING" and watch >= 2):
            status = "PARTIAL"
        active = status not in {"RESOLVED", "PARTIAL", "ESCALATED"}
        db.exec_driver_sql("UPDATE runs SET status=?,watch=?,active=?,revision=revision+1 WHERE id=?",
                           (status, watch, active, run))
        audit(db, run, "verification", json.dumps([status, result.evidence_ids]))
        return status

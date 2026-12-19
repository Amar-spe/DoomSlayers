"""Bounded paired offline trials. No network, provider keys or live database access."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from backend.contracts import Decision
from backend.contracts.runtime import PolicyVerdict
from backend.db import Store, uid
from backend.engine.pipeline import advance, seed
from backend.engine.recovery import execute, propose
from backend.sim.fixtures import inject
from backend.verification import progress, verify


async def measured_plan(inp):
    """Offline comparison strategy, limited to independently measurable predicates."""
    observations = inp.observations
    command = {"name": "escalate", "reason": "Insufficient evidence"}
    if len(observations) == 2:
        a, b = observations
        name = None
        if a.kind == "health" and b.kind == "queue" and b.facts["depth"]:
            if not a.facts["available"] and b.facts["paused"] and not b.facts["blocked"]:
                name = "resumeWorker"
            elif a.facts["available"] and b.facts["blocked"]:
                name = "unblockQueue"
        if a.kind == "effects" and a.facts["committed"] and not b.facts["complete"]:
            name = "refreshProjection"
        if any(t.name == name and not t.read_only for t in inp.available_tools):
            command = {"name": name, "target": a.target}
    return Decision(step_id=uid(), run_id=inp.run_id, service_id=inp.service.service_id,
                    expected_revision=inp.revision, expected_control_epoch=inp.control_epoch,
                    hypotheses=[], command=command, evidence_ids=[o.evidence_id for o in observations],
                    reason="Offline observed state")


def _isolated_policy(d, context):
    if d.command.name == "escalate":
        return PolicyVerdict(allowed=True, requires_approval=False, risk="LOW",
                             code="ALLOW", reason="Isolated escalation")
    rule = next(r for r in context.capabilities if r.command_name == d.command.name)
    allowed = (rule.risk == "LOW" or context.approval is not None) and context.control_mode == "NORMAL"
    return PolicyVerdict(allowed=allowed, requires_approval=not allowed, risk=rule.risk,
                         code="offline", reason="Isolated trial only")


async def _trial(path, run, baseline):
    store = Store(path)
    try:
        detected = None
        attempts = 0
        for _ in range(30):
            tick = advance(store, "trial", run)
            row = store.read("trial", run)
            if row["status"] in {"VERIFYING", "WATCHING"}:
                status = progress(store, "trial", run)
                if status in {"RESOLVED", "PARTIAL", "ESCALATED"}:
                    break
                if status != "DETECTED":
                    continue
            if baseline:
                with store.engine.connect() as db:
                    failed = db.exec_driver_sql(
                        "SELECT id FROM components WHERE run=? AND heartbeat<?", (run, tick)).scalar()
                if not failed:
                    continue
                with store.write() as db:
                    db.exec_driver_sql("UPDATE runs SET status='DETECTED' WHERE id=?", (run,))
            elif row["status"] != "DETECTED":
                continue
            if detected is None:
                detected = tick
            if tick >= 30 or attempts >= 2:
                break
            decision = await propose(store, "trial", run, measured_plan)
            if baseline and (decision.command.name != "resumeWorker"
                             or decision.command.target.component_id != failed):
                break
            attempts += int(decision.command.name != "escalate")
            if execute(store, "trial", run, decision, _isolated_policy) != "VERIFYING":
                break
        result = verify(store, "trial", run)
        passed = result.status == "PASS"
        return dict(detectedTick=detected, recoveryTicks=tick-detected if passed else None,
                    verified=passed, duplicates=result.duplicate_count, attempts=attempts,
                    unresolved=len(result.remaining_operation_ids), ticks=tick,
                    outcome="VERIFIED" if passed else "NOT_DETECTED" if detected is None else "UNRESOLVED")
    finally:
        store.engine.dispose()


async def compare(service, scenario, seed_value=0, *, directory=None):
    with TemporaryDirectory(dir=directory) as tmp:
        base = Path(tmp) / "initial.sqlite"
        store = Store(base)
        try:
            item = next((s for s in store.services("trial") if s.service_id == service), None)
            if not item:
                raise ValueError("Unknown service")
            run = store.start("trial", item, item.workflows[0].workflow_id)
            seed(store, "trial", run)
            inject(store, "trial", run, scenario, seed_value)
        finally:
            store.engine.dispose()
        report = {"mode": "OFFLINE", "serviceId": service, "strategy": "measured-fixture"}
        for name in ("baseline", "candidate"):
            path = Path(tmp) / f"{name}.sqlite"
            source = sqlite3.connect(base)
            target = sqlite3.connect(path)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            report[name] = await _trial(path, run, name == "baseline")
        return report


def reports(store, room):
    import json
    with store.engine.connect() as db:
        results = db.exec_driver_sql("""SELECT result FROM benchmarks WHERE room=?
                                     ORDER BY rowid DESC LIMIT 8""", (room,)).scalars()
        return [json.loads(value) for value in results]


async def record(store, room, key, service, scenario, seed_value=0, *, directory=None):
    """Run one bounded offline comparison. Only its measured summary enters the room."""
    import json
    from backend.db import digest, one
    from backend.sim.fixtures import SCENARIOS

    if (scenario not in SCENARIOS or type(key) is not str or not 1 <= len(key) <= 96
            or type(seed_value) is not int or not 0 <= seed_value <= 2**31-1):
        raise ValueError("Invalid trial")
    fingerprint = digest([service, scenario, seed_value])
    with store.engine.connect() as db:
        prior = one(db, "SELECT * FROM benchmarks WHERE room=? AND request_key=?", room, key)
        if prior:
            if prior["body_hash"] != fingerprint:
                raise ValueError("Benchmark conflict")
            return json.loads(prior["result"])
    result = await compare(service, scenario, seed_value, directory=directory)
    result["scenarioId"] = scenario
    with store.write() as db:
        db.exec_driver_sql("INSERT OR IGNORE INTO benchmarks VALUES(?,?,?,?)",
                           (room, key, fingerprint, json.dumps(result)))
        row = one(db, "SELECT * FROM benchmarks WHERE room=? AND request_key=?", room, key)
        if row["body_hash"] != fingerprint:
            raise ValueError("Benchmark conflict")
        db.exec_driver_sql("""DELETE FROM benchmarks WHERE room=? AND rowid NOT IN
                           (SELECT rowid FROM benchmarks WHERE room=? ORDER BY rowid DESC LIMIT 8)""",
                           (room, room))
        return json.loads(row["result"])

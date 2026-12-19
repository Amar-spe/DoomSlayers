"""Read measured facts from a consistent SQLite snapshot."""
from datetime import datetime, timezone

from backend.contracts import DiagnosticCommand, Target
from backend.contracts.runtime import Observation, ServiceDescriptor
from backend.db import digest, flow, one, scoped


def inspect(db, row, command):
    t = command.target
    run, tick = row["id"], row["tick"]
    if t.service_id != row["service"] or t.workflow_id != row["workflow"]:
        raise ValueError("Wrong scope")
    workflow = flow(row)
    service = ServiceDescriptor.model_validate_json(row["descriptor"])
    if command.name in {"readOperation", "readProjection", "compareEffects"}:
        if not t.operation_id or t != Target(service_id=row["service"], workflow_id=row["workflow"],
                                              operation_id=t.operation_id):
            raise ValueError("Invalid operation target")
        op = one(db, """SELECT o.accepted,p.body FROM operations o LEFT JOIN projections p ON o.id=p.op
                 WHERE o.id=? AND o.run=?""", t.operation_id, run)
        if not op:
            raise ValueError("Unknown operation")
        actual = db.exec_driver_sql("SELECT stage FROM effects WHERE op=? ORDER BY rowid",
                                    (t.operation_id,)).scalars().all()
        complete = actual == workflow.stage_ids
        data = {
            "readOperation": ("operation", dict(accepted=True, completed=complete and bool(op["body"]),
                                                 ageTicks=tick-op["accepted"])),
            "readProjection": ("projection", dict(complete=bool(op["body"]))),
            "compareEffects": ("effects", dict(committed=complete, exactlyOnce=complete,
                                               duplicateCount=len(actual)-len(set(actual)))),
        }
    else:
        ids = [c.component_id for c in service.components]
        if t.component_id not in ids or t != Target(service_id=row["service"], workflow_id=row["workflow"],
                                                     component_id=t.component_id, queue_id=t.component_id):
            raise ValueError("Unknown endpoint or queue")
        index = ids.index(t.component_id)
        component = one(db, "SELECT * FROM components WHERE run=? AND id=?", run, t.component_id)
        stage = workflow.stage_ids[index]
        jobs = one(db, """SELECT count(*) n,min(due) oldest FROM jobs j JOIN operations o ON j.op=o.id
                   WHERE o.run=? AND stage=? AND NOT processed""", run, stage)
        count = one(db, """SELECT count(*) n FROM effects e JOIN operations o ON e.op=o.id
                    WHERE o.run=? AND stage=?""", run, stage)["n"]
        latest = one(db, "SELECT kind FROM events WHERE run=? ORDER BY seq DESC LIMIT 1", run)
        deps = service.components[index].dependencies
        available = all(not one(db, "SELECT stopped FROM components WHERE run=? AND id=?", run, d)["stopped"]
                        for d in deps)
        health = dict(available=not component["stopped"], heartbeat=component["heartbeat"])
        data = {
            "inspectHealth": ("health", health), "probeEndpoint": ("health", health),
            "inspectQueue": ("queue", dict(depth=jobs["n"], paused=bool(component["stopped"]),
                                           blocked=bool(component["blocked"]),
                                           oldestAge=max(0, tick-(jobs["oldest"] or tick)))),
            "readLogs": ("logs", dict(code=latest["kind"] if latest else "none")),
            "readMetrics": ("metrics", dict(completions=count, heartbeat=component["heartbeat"])),
            "inspectDependencies": ("dependencies", dict(available=available)),
        }
    kind, facts = data[command.name]
    return Observation(evidence_id=digest([run, row["revision"], kind, t.model_dump(), facts]),
                       run_id=run, service_id=row["service"], target=t, kind=kind,
                       observed_revision=row["revision"], scope_version=row["revision"], tick=tick,
                       observed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       source_mode="SIMULATION", facts=facts)


def diagnose(store, room, run, command: DiagnosticCommand):
    command = DiagnosticCommand.model_validate(command.model_dump())
    with store.write() as db:
        row = scoped(db, room, run)
        if row["diagnostics"] >= 12 or row["mode"] == "STOP" or not row["active"]:
            raise ValueError("Diagnostic disabled")
        result = inspect(db, row, command)
        db.exec_driver_sql("UPDATE runs SET diagnostics=diagnostics+1 WHERE id=?", (run,))
        return result


def overdue(db, row):
    workflow = flow(row)
    return db.exec_driver_sql("""SELECT o.id FROM operations o LEFT JOIN projections p ON p.op=o.id
        WHERE o.run=? AND ?-o.accepted>=? AND (p.op IS NULL OR
        (SELECT count(*) FROM effects e WHERE e.op=o.id)<>?) ORDER BY o.rowid""",
        (row["id"], row["tick"], workflow.deadline_ticks, len(workflow.stage_ids))).scalars().all()

"""One deterministic simulation tick per transaction, one job per stage."""
import json

from backend.sim.fixtures import perturb
from backend.engine.monitor import overdue
from backend.adapters.effects import effect, projection
from backend.contracts import OperationRequest
from backend.contracts.runtime import ServiceDescriptor
from backend.db import audit, enqueue, flow, one, scoped


def seed(store, room, run, count=4):
    if type(count) is not int or not 1 <= count <= 4:
        raise ValueError("Expected one to four operations")
    with store.write() as db:
        row = scoped(db, room, run)
        workflow = flow(row)
        if one(db, "SELECT 1 FROM operations WHERE run=?", run):
            raise ValueError("Already seeded")
        ids = []
        for i in range(count):
            request = OperationRequest(
                run_id=run, expected_revision=row["revision"]+i, service_id=row["service"],
                workflow_id=row["workflow"], request_key=f"seed.{i}",
                input={field: f"sample-{i}" for field in workflow.input_fields},
            )
            ids.append(enqueue(db, scoped(db, room, run), request, "original"))
        return ids


def project(db, op, stages):
    values = db.exec_driver_sql("SELECT value FROM effects WHERE op=? ORDER BY rowid",
                                (op,)).scalars().all()
    if len(values) != len(stages):
        return False
    payload = json.loads(one(db, "SELECT payload FROM operations WHERE id=?", op)["payload"])
    db.exec_driver_sql("""INSERT INTO projections VALUES(?,?)
                       ON CONFLICT(op) DO UPDATE SET body=excluded.body""",
                       (op, json.dumps(projection(payload, op, values))))
    return True


def process(db, row, op, stages, index, tick):
    stage = stages[index]
    if not one(db, "SELECT 1 FROM effects WHERE op=? AND stage=?", op, stage):
        value = effect(db, row["id"], op, stage)
        db.exec_driver_sql("INSERT INTO effects VALUES(?,?,?,?)", (op, stage, tick, value))
    db.exec_driver_sql("UPDATE jobs SET processed=1 WHERE op=? AND stage=?", (op, stage))
    if index + 1 < len(stages):
        db.exec_driver_sql("""INSERT INTO jobs(op,stage,due) VALUES(?,?,?)
                           ON CONFLICT(op,stage) DO NOTHING""", (op, stages[index+1], tick+1))
    else:
        project(db, op, stages)
    audit(db, row["id"], "processed", f"{op}.{stage}")


def advance(store, room, run, *, token=None, now=None):
    with store.write() as db:
        row = scoped(db, room, run)
        if row["token"] != token or (token and (now is None or row["expires"] <= now)):
            raise ValueError("Invalid lease")
        if not row["active"] or row["mode"] != "NORMAL" or row["status"] == "AWAITING_APPROVAL":
            raise ValueError("Inactive run")
        tick = row["tick"] + 1
        if tick > 30:
            raise ValueError("Tick budget exhausted")
        stages = flow(row).stage_ids
        components = ServiceDescriptor.model_validate_json(row["descriptor"]).components
        perturb(db, row, components[0].component_id)
        db.exec_driver_sql("UPDATE components SET heartbeat=? WHERE run=? AND NOT stopped",
                           (tick, run))
        for index, stage in enumerate(stages):
            component = components[index].component_id
            job = one(db, """SELECT j.op FROM jobs j JOIN operations o ON o.id=j.op
                      JOIN components c ON c.run=o.run WHERE o.run=? AND c.id=?
                      AND NOT c.stopped AND NOT c.blocked AND j.stage=? AND NOT j.processed
                      AND j.due<=? ORDER BY j.due,j.rowid LIMIT 1""", run, component, stage, tick)
            if job:
                process(db, row, job["op"], stages, index, tick)
        db.exec_driver_sql("""UPDATE runs SET tick=?,revision=revision+1,token=NULL,expires=NULL
                           WHERE id=?""", (tick, run))
        perturb(db, row, components[0].component_id)
        if row["status"] == "HEALTHY" and overdue(db, scoped(db, room, run)):
            db.exec_driver_sql("UPDATE runs SET status='DETECTED' WHERE id=?", (run,))
            audit(db, run, "detected", str(tick))
        return tick


def customer_view(store, room, run, op):
    with store.engine.connect() as db:
        scoped(db, room, run)
        found = one(db, """SELECT p.body FROM operations o LEFT JOIN projections p ON p.op=o.id
                    WHERE o.run=? AND o.id=?""", run, op)
        if not found:
            raise KeyError("Unknown operation")
        return json.loads(found["body"]) if found["body"] else None

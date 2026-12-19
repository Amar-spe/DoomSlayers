"""Private synthetic fault controls. Never export scenario or seed to observations."""
from random import Random

from backend.contracts.runtime import ServiceDescriptor
from backend.db import scoped

SCENARIOS = ("normal", "delayed", "workerStopped", "queueBlocked", "staleProjection",
             "missingEffect", "restrictedRepair", "unrecoverable", "recurrence")


def inject(store, room, run, scenario, seed=0):
    if scenario == "blind":
        scenario = Random(seed).choice(SCENARIOS[1:])
    if scenario not in SCENARIOS:
        raise ValueError("Unsupported fixture")
    with store.write() as db:
        row = scoped(db, room, run)
        if row["tick"] or row["mode"] != "NORMAL":
            raise ValueError("Fixtures only at startup")
        component = ServiceDescriptor.model_validate_json(row["descriptor"]).components[0].component_id
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS private_fixture(
            run TEXT PRIMARY KEY, fault TEXT NOT NULL, fired INTEGER DEFAULT 0)""")
        db.exec_driver_sql("INSERT INTO private_fixture(run,fault) VALUES(?,?)", (run, scenario))
        if scenario == "delayed":
            db.exec_driver_sql("UPDATE jobs SET due=due+1 WHERE op IN (SELECT id FROM operations WHERE run=?)",
                               (run,))
        if scenario in {"workerStopped", "restrictedRepair", "recurrence", "unrecoverable", "queueBlocked"}:
            db.exec_driver_sql("UPDATE components SET stopped=?,blocked=? WHERE run=? AND id=?",
                               (int(scenario != "queueBlocked"), int(scenario == "queueBlocked"),
                                run, component))
        if scenario == "restrictedRepair":
            db.exec_driver_sql("UPDATE components SET restricted=1 WHERE run=? AND id=?", (run, component))
        db.exec_driver_sql("UPDATE runs SET revision=revision+1 WHERE id=?", (run,))


def perturb(db, row, component):
    if not db.exec_driver_sql("SELECT 1 FROM sqlite_master WHERE name='private_fixture'").first():
        return
    entry = db.exec_driver_sql("SELECT fault,fired FROM private_fixture WHERE run=?", (row["id"],)).first()
    if not entry or entry.fired:
        return
    run = row["id"]
    if entry.fault == "unrecoverable" or (entry.fault == "recurrence" and row["status"] == "WATCHING"):
        db.exec_driver_sql("UPDATE components SET stopped=1 WHERE run=? AND id=?", (run, component))
        if entry.fault == "recurrence":
            db.exec_driver_sql("UPDATE private_fixture SET fired=1 WHERE run=?", (run,))
    if entry.fault in {"staleProjection", "missingEffect"}:
        op = db.exec_driver_sql("""SELECT o.id FROM operations o JOIN projections p ON o.id=p.op
                                WHERE o.run=? ORDER BY o.rowid LIMIT 1""", (run,)).scalar()
        if op:
            if entry.fault == "staleProjection":
                db.exec_driver_sql("DELETE FROM projections WHERE op=?", (op,))
            else:
                db.exec_driver_sql("DELETE FROM effects WHERE rowid=(SELECT min(rowid) FROM effects WHERE op=?)",
                                   (op,))
            db.exec_driver_sql("UPDATE private_fixture SET fired=1 WHERE run=?", (run,))

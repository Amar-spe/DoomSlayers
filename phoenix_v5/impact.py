"""Only original, paid, overdue orders count toward business impact."""
from backend.engine.live import settings
from backend.verification import evaluate


def install(store):
    with store.write() as db:
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS lab_impact(
            op TEXT PRIMARY KEY, run TEXT, detected INTEGER, amount INTEGER)""")
        db.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS lab_detect AFTER INSERT ON events
            WHEN NEW.kind='detected' BEGIN
            INSERT OR IGNORE INTO lab_impact
            SELECT o.id,o.run,r.tick,p.amount FROM operations o JOIN runs r ON r.id=o.run
            JOIN lab_payments p ON o.id=p.op LEFT JOIN projections v ON v.op=o.id
            WHERE o.run=NEW.run AND o.cohort='original' AND
            r.tick-o.accepted>=json_extract(r.descriptor,'$.workflows[0].deadline_ticks')
            AND (v.op IS NULL OR (SELECT count(*) FROM effects WHERE op=o.id) <
                json_array_length(r.descriptor,'$.workflows[0].stage_ids'));
            END""")


def metrics(db, row, orders, catalog):
    affected = db.exec_driver_sql("SELECT * FROM lab_impact WHERE run=?",
                                   (row["id"],)).mappings().all()
    ghosts = [o for o in orders if o["status"] == "GHOST"]
    delivered = {o["id"] for o in orders if o["status"] == "DELIVERED"}
    restored = [o for o in affected if o["op"] in delivered]
    start = min((o["detected"] for o in affected), default=None)
    result = evaluate(db, row, any(s.service_id != row["service"] and s.workflows for s in catalog))
    mode = settings(db, row["id"])
    return dict(affected=len(affected), atRisk=sum(o["price"] for o in ghosts),
                initialValue=sum(o["amount"] for o in affected),
                oldest=max((o["age"] for o in ghosts), default=0), restored=len(restored),
                restoredValue=sum(o["amount"] for o in restored), detectedTick=start,
                recoveryTicks=row["tick"]-start if result.status == "PASS" and start is not None else None,
                fresh=sum(c.completed for c in result.fresh), watch=row["watch"],
                verification=result.status, external=result.external_status, planner=mode["planner"],
                repairs=row["repairs"], duplicates=result.duplicate_count)

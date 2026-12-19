"""Independent payment journal for synthetic lab orders. No payment network."""
from sqlalchemy.exc import IntegrityError

from backend.db import audit, one


def install(store):
    with store.write() as db:
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS lab_payments(
            op TEXT PRIMARY KEY REFERENCES operations(id), amount INTEGER, tick INTEGER)""")
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS lab_rejections(
            run TEXT REFERENCES runs(id), request_key TEXT, op TEXT,
            PRIMARY KEY(run,request_key))""")
        db.exec_driver_sql("""INSERT OR IGNORE INTO lab_payments
            SELECT e.op,l.price,e.tick FROM effects e JOIN operations o ON o.id=e.op
            JOIN lab l ON l.run=o.run WHERE e.stage='checkout' AND o.cohort='original' AND o.request_key IN ('seed.0','seed.1','seed.2','seed.3')""")
        db.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS lab_no_recharge BEFORE INSERT ON effects
            WHEN NEW.stage='checkout' AND EXISTS (SELECT 1 FROM lab_payments WHERE op=NEW.op)
            BEGIN SELECT RAISE(ABORT,'payment already captured'); END""")
        db.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS lab_payment AFTER INSERT ON effects
            WHEN NEW.stage='checkout' BEGIN
            INSERT INTO lab_payments SELECT NEW.op,l.price,NEW.tick FROM operations o
            JOIN lab l ON l.run=o.run WHERE o.id=NEW.op AND o.cohort='original' AND o.request_key IN ('seed.0','seed.1','seed.2','seed.3'); END""")


def retry(db, row, key):
    prior = one(db, "SELECT op FROM lab_rejections WHERE run=? AND request_key=?", row["id"], key)
    if prior:
        return prior["op"]
    op = one(db, """SELECT p.op FROM lab_payments p JOIN operations o ON p.op=o.id
             WHERE o.run=? ORDER BY o.rowid LIMIT 1""", row["id"])
    if not op or row["mode"] != "NORMAL":
        raise ValueError("No eligible captured payment")
    if one(db, "SELECT count(*) n FROM lab_rejections WHERE run=?", row["id"])["n"] >= 8:
        raise ValueError("Replay demonstration limit reached")
    # Even if the guard is accidentally removed, the savepoint can never commit.
    try:
        with db.begin_nested():
            db.exec_driver_sql("INSERT INTO effects VALUES(?,?,?,?)",
                               (op["op"], "checkout", row["tick"], "simulation.retry"))
            raise RuntimeError("Missing payment guard")
    except IntegrityError as exc:
        if "payment already captured" not in str(exc.orig):
            raise
    db.exec_driver_sql("INSERT INTO lab_rejections VALUES(?,?,?)", (row["id"], key, op["op"]))
    audit(db, row["id"], "duplicateBlocked", op["op"])
    return op["op"]


def summary(db, run):
    totals = one(db, """SELECT count(*) n,coalesce(sum(p.amount),0) amount FROM lab_payments p
                 JOIN operations o ON p.op=o.id WHERE o.run=?""", run)
    rejected = one(db, "SELECT count(*) n FROM lab_rejections WHERE run=?", run)["n"]
    return dict(charges=totals["n"], amount=totals["amount"], prevented=rejected)

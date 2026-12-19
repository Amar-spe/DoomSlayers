"""File-backed simulation storage. Each write owns one short SQLite transaction."""
from contextlib import contextmanager
from threading import local
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy import URL, create_engine, event
from sqlalchemy.pool import NullPool

from backend.contracts import OperationRequest
from backend.contracts.runtime import ServiceDescriptor
from backend.registry import validate


def uid():
    return uuid4().hex


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS benchmarks(
 room TEXT, request_key TEXT, body_hash TEXT, result TEXT, PRIMARY KEY(room,request_key)
);
CREATE TABLE IF NOT EXISTS controls(room TEXT PRIMARY KEY, mode TEXT, epoch INTEGER);
CREATE TABLE IF NOT EXISTS requests(room TEXT, key TEXT, body_hash TEXT, response TEXT, PRIMARY KEY(room,key));
CREATE TABLE IF NOT EXISTS pending(run TEXT PRIMARY KEY, decision TEXT);
CREATE TABLE IF NOT EXISTS runs(
 id TEXT PRIMARY KEY, room TEXT NOT NULL, service TEXT NOT NULL, descriptor TEXT NOT NULL,
 workflow TEXT NOT NULL, revision INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0,
 mode TEXT DEFAULT 'NORMAL', status TEXT DEFAULT 'HEALTHY', tick INTEGER DEFAULT 0,
 active INTEGER DEFAULT 1, due INTEGER DEFAULT 0, token TEXT, expires INTEGER,
 repairs INTEGER DEFAULT 0, diagnostics INTEGER DEFAULT 0, watch INTEGER DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS active_service ON runs(room,service) WHERE active=1;
CREATE TABLE IF NOT EXISTS live_runs(
 run TEXT PRIMARY KEY REFERENCES runs(id), planner TEXT NOT NULL, external TEXT NOT NULL,
 affected TEXT, verified INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS live_calls(
 run TEXT REFERENCES runs(id), revision INTEGER, purpose TEXT, provider TEXT,
 started INTEGER, state TEXT NOT NULL, receipt TEXT, PRIMARY KEY(run,revision,purpose)
);
CREATE INDEX IF NOT EXISTS live_quota ON live_calls(provider,started);
CREATE TABLE IF NOT EXISTS operations(
 id TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), request_key TEXT NOT NULL,
 body_hash TEXT NOT NULL, payload TEXT NOT NULL, accepted INTEGER NOT NULL,
 cohort TEXT NOT NULL, UNIQUE(run,request_key)
);
CREATE TABLE IF NOT EXISTS jobs(
 op TEXT REFERENCES operations(id), stage TEXT, due INTEGER NOT NULL,
 processed INTEGER DEFAULT 0, PRIMARY KEY(op,stage)
);
CREATE TABLE IF NOT EXISTS effects(
 op TEXT, stage TEXT, tick INTEGER NOT NULL, value TEXT NOT NULL,
 PRIMARY KEY(op,stage), FOREIGN KEY(op,stage) REFERENCES jobs(op,stage)
);
CREATE TABLE IF NOT EXISTS projections(
 op TEXT PRIMARY KEY REFERENCES operations(id), body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS components(
 run TEXT REFERENCES runs(id), id TEXT, stopped INTEGER DEFAULT 0,
 blocked INTEGER DEFAULT 0, heartbeat INTEGER DEFAULT 0, PRIMARY KEY(run,id)
);
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY, run TEXT REFERENCES runs(id), kind TEXT NOT NULL,
 detail TEXT NOT NULL, previous TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts(
 run TEXT REFERENCES runs(id), step TEXT, provider TEXT NOT NULL, token TEXT NOT NULL,
 state TEXT DEFAULT 'RESERVED', PRIMARY KEY(run,step)
);
CREATE TABLE IF NOT EXISTS approvals(
 id TEXT PRIMARY KEY, run TEXT REFERENCES runs(id), fingerprint TEXT NOT NULL,
 revision INTEGER NOT NULL, epoch INTEGER NOT NULL, expires INTEGER NOT NULL,
 status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions(
 run TEXT REFERENCES runs(id), step TEXT, result TEXT NOT NULL, PRIMARY KEY(run,step)
);
CREATE TABLE IF NOT EXISTS registrations(
 room TEXT, request_key TEXT, body_hash TEXT NOT NULL, descriptor TEXT NOT NULL,
 version INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(room,request_key)
)
"""


def one(db, sql, *params):
    return db.exec_driver_sql(sql, params).mappings().first()


def audit(db, run, kind, detail):
    row = one(db, "SELECT hash FROM events WHERE run=? ORDER BY seq DESC LIMIT 1", run)
    previous = row["hash"] if row else ""
    db.exec_driver_sql("INSERT INTO events(run,kind,detail,previous,hash) VALUES(?,?,?,?,?)",
                       (run, kind, detail, previous, digest([run, kind, detail, previous])))


def scoped(db, room, run):
    row = one(db, "SELECT * FROM runs WHERE room=? AND id=?", room, run)
    if not row:
        raise KeyError("Unknown run")
    return row


def flow(row):
    service = ServiceDescriptor.model_validate_json(row["descriptor"])
    return next(w for w in service.workflows if w.workflow_id == row["workflow"])


def enqueue(db, row, request, cohort):
    if request.service_id != row["service"] or request.workflow_id != row["workflow"]:
        raise ValueError("Foreign workflow")
    fingerprint = digest(request.input)
    prior = one(db, "SELECT * FROM operations WHERE run=? AND request_key=?",
                row["id"], request.request_key)
    if prior:
        if prior["body_hash"] != fingerprint:
            raise ValueError("Request conflict")
        return prior["id"]
    if (row["status"] == "AWAITING_APPROVAL" or not row["active"]
            or row["mode"] != "NORMAL" or row["revision"] != request.expected_revision):
        raise ValueError("Inactive or stale request")
    if one(db, "SELECT count(*) n FROM operations WHERE run=?", row["id"])["n"] >= 32:
        raise ValueError("Run operation limit reached")
    workflow = flow(row)
    if set(request.input) != set(workflow.input_fields):
        raise ValueError("Invalid input fields")
    op = uid()
    db.exec_driver_sql("INSERT INTO operations VALUES(?,?,?,?,?,?,?)",
                       (op, row["id"], request.request_key, fingerprint,
                        json.dumps(request.input), row["tick"], cohort))
    db.exec_driver_sql("INSERT INTO jobs(op,stage,due) VALUES(?,?,?)",
                       (op, workflow.stage_ids[0], row["tick"] + 1))
    db.exec_driver_sql("UPDATE runs SET revision=revision+1 WHERE id=?", (row["id"],))
    audit(db, row["id"], "accepted", op)
    return op


class Store:
    def __init__(self, path):
        self._transaction = local()
        self.engine = create_engine(URL.create("sqlite", database=str(Path(path).resolve())),
                                    poolclass=NullPool)

        @event.listens_for(self.engine, "connect")
        def configure(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")

        with self.engine.connect() as db:
            if db.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() != "wal":
                raise RuntimeError("WAL unavailable")
        with self.write() as db:
            if db.exec_driver_sql("PRAGMA user_version").scalar() not in (0, 1, 2):
                raise RuntimeError("Unsupported database version")
            db.exec_driver_sql("PRAGMA user_version=2")
            for statement in SCHEMA.split(";"):
                db.exec_driver_sql(statement)
            if "restricted" not in {r[1] for r in db.exec_driver_sql("PRAGMA table_info(components)")}:
                db.exec_driver_sql("ALTER TABLE components ADD COLUMN restricted INTEGER DEFAULT 0")

    @contextmanager
    def write(self):
        # Synchronous nested commands share one transaction. Never await inside this block.
        current = getattr(self._transaction, "connection", None)
        if current is not None:
            with current.begin_nested():
                yield current
            return
        with self.engine.connect() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            self._transaction.connection = db
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                self._transaction.connection = None

    def start(self, room, descriptor, workflow):
        descriptor = validate(descriptor)
        if descriptor not in self.services(room):
            raise ValueError("Unregistered service in room")
        if workflow not in {w.workflow_id for w in descriptor.workflows}:
            raise ValueError("Unknown workflow")
        run = uid()
        with self.write() as db:
            active = db.exec_driver_sql("SELECT service FROM runs WHERE room=? AND active=1",
                                        (room,)).scalars().all()
            if len(active) >= 2 or descriptor.service_id in active:
                raise ValueError("Room or service busy")
            db.exec_driver_sql("INSERT INTO runs(id,room,service,descriptor,workflow) VALUES(?,?,?,?,?)",
                               (run, room, descriptor.service_id, descriptor.model_dump_json(), workflow))
            for component in descriptor.components:
                db.exec_driver_sql("INSERT INTO components(run,id) VALUES(?,?)",
                                   (run, component.component_id))
            audit(db, run, "started", workflow)
        return run

    def read(self, room, run):
        with self.engine.connect() as db:
            return dict(scoped(db, room, run))

    def submit(self, room, request: OperationRequest):
        request = OperationRequest.model_validate(request.model_dump())
        with self.write() as db:
            return enqueue(db, scoped(db, room, request.run_id), request, "original")

    def claim(self, now, ttl=5):
        """Time in integer seconds. An expired attempt remains charged."""
        if ttl <= 0:
            raise ValueError("Invalid lease")
        with self.write() as db:
            expired = db.exec_driver_sql("""SELECT a.id, a.run FROM approvals a JOIN runs r
                      ON r.id=a.run WHERE a.status='PENDING' AND a.expires<=? AND r.active
                      AND r.status='AWAITING_APPROVAL' LIMIT 8""", (now,)).all()
            for item in expired:
                db.exec_driver_sql("UPDATE approvals SET status='EXPIRED' WHERE id=?", (item.id,))
                db.exec_driver_sql("UPDATE runs SET active=0,status='ESCALATED' WHERE id=?", (item.run,))
                audit(db, item.run, "expired", item.id)
            row = one(db, """SELECT * FROM runs WHERE active AND mode='NORMAL' AND status != 'AWAITING_APPROVAL'
                      AND due<=? AND (token IS NULL OR expires<=?) ORDER BY due,rowid LIMIT 1""",
                      now, now)
            if not row:
                return None
            token = uid()
            db.exec_driver_sql("""UPDATE attempts SET state='UNKNOWN'
                               WHERE run=? AND state='RESERVED'""", (row["id"],))
            db.exec_driver_sql("UPDATE runs SET token=?,expires=?,due=? WHERE id=?",
                               (token, now+ttl, now+1, row["id"]))
            return row["room"], row["id"], token

    def reserve(self, room, run, token, step, provider, now):
        limit = {"model": 8, "external": 4}[provider]
        with self.write() as db:
            row = scoped(db, room, run)
            if not token or row["token"] != token or row["expires"] <= now or row["mode"] != "NORMAL" or not row["active"]:
                raise ValueError("Invalid lease")
            count = one(db, "SELECT count(*) n FROM attempts WHERE run=? AND provider=?", run, provider)
            if count["n"] >= limit or one(db, "SELECT 1 FROM attempts WHERE run=? AND step=?", run, step):
                raise ValueError("Attempt already consumed or exhausted")
            db.exec_driver_sql("INSERT INTO attempts(run,step,provider,token) VALUES(?,?,?,?)",
                               (run, step, provider, token))
            audit(db, run, "reserved", step)

    def register(self, room, body):
        from backend.registry import Registry
        item = Registry().register(room, body)
        fingerprint = digest(body)
        with self.write() as db:
            old = one(db, "SELECT * FROM registrations WHERE room=? AND request_key=?",
                      room, body["requestKey"])
            if old:
                if old["body_hash"] != fingerprint:
                    raise ValueError("Request conflict")
                return ServiceDescriptor.model_validate_json(old["descriptor"]), old["version"]
            if one(db, "SELECT count(*) n FROM registrations WHERE room=?", room)["n"] >= 5:
                raise ValueError("Room full")
            db.exec_driver_sql("""INSERT INTO registrations(room,request_key,body_hash,descriptor)
                               VALUES(?,?,?,?)""",
                               (room, body["requestKey"], fingerprint, item.model_dump_json()))
            return item, 1

    def services(self, room):
        from backend.registry import Registry
        with self.engine.connect() as db:
            rows = db.exec_driver_sql("SELECT descriptor FROM registrations WHERE room=?", (room,))
            return Registry().list(room) + [ServiceDescriptor.model_validate_json(r[0]) for r in rows]

    def finish_attempt(self, room, run, token, step, revision, epoch, now):
        with self.write() as db:
            row = scoped(db, room, run)
            if (not token or row["token"] != token or row["expires"] <= now
                    or row["mode"] != "NORMAL" or not row["active"]
                    or row["revision"] != revision or row["epoch"] != epoch):
                raise ValueError("Stale result")
            changed = db.exec_driver_sql("""UPDATE attempts SET state='FINISHED'
                        WHERE run=? AND token=? AND step=? AND state='RESERVED'""",
                        (run, token, step)).rowcount
            if not changed:
                raise ValueError("Unknown or completed attempt")
            audit(db, run, "finished", step)

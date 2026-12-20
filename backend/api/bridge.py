"""Single-worker integration for Parth's simulation and Amar's session API."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
import secrets
from time import time

from fastapi import HTTPException

from backend.adapters import BUILTINS, TEMPLATES
from backend.contracts.runtime import ServiceDescriptor
from backend.contracts import Decision
from backend.db import Store, digest, one, scoped
from backend.engine import recovery, pipeline
from backend.engine.scheduler import scheduler
from backend.sim.fixtures import SCENARIOS, inject


class Bridge:
    def __init__(self, path):
        self.store = Store(path)
        self.lock = asyncio.Lock()
        with self.store.write() as db:
            db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS api_runs(
                room TEXT, key TEXT, hash TEXT, run TEXT UNIQUE, proposal TEXT,
                PRIMARY KEY(room,key))""")

    def snapshot(self, room, selected=None):
        with self.store.engine.connect() as db:
            rows = db.exec_driver_sql(
                """SELECT id,service,status,json_extract(descriptor,'$.display_name') AS displayName
                   FROM runs WHERE room=? ORDER BY rowid DESC LIMIT 20""",
                (room,)).mappings().all()
            if selected and not rows:
                raise KeyError("Unknown run")
            if not rows:
                return {"runs": [], "mode": "NORMAL", "controlEpoch": 0}
            run = selected or rows[0]["id"]
            row = scoped(db, room, run)
            events = db.exec_driver_sql(
                "SELECT seq,kind,detail FROM events WHERE run=? ORDER BY seq DESC LIMIT 60",
                (run,)).mappings().all()
            ops = db.exec_driver_sql("""SELECT o.id, p.body,
                (SELECT count(*) FROM effects WHERE op=o.id) AS effects
                FROM operations o LEFT JOIN projections p ON o.id=p.op
                WHERE o.run=? ORDER BY o.rowid DESC LIMIT 32""", (run,)).mappings()
            result = dict(runId=run, serviceId=row["service"], workflowId=row["workflow"],
                          revision=row["revision"], tick=row["tick"], status=row["status"],
                          mode=row["mode"], controlEpoch=row["epoch"], plannerMode="FIXTURE",
                          externalMode="OFF", runs=[dict(r) for r in rows],
                          events=[dict(e) for e in events],
                          operations=[dict(operationId=o["id"], effects=o["effects"],
                                           projection=json.loads(o["body"]) if o["body"] else None)
                                      for o in ops])
            result["runService"] = ServiceDescriptor.model_validate_json(row["descriptor"]).model_dump(by_alias=True)
            proposal = one(db, "SELECT proposal FROM api_runs WHERE run=?", run)
            if proposal and proposal["proposal"]:
                result["decision"] = json.loads(proposal["proposal"])
            a = one(db, "SELECT * FROM approvals WHERE run=? AND status='PENDING'", run)
            if a:
                result["approval"] = dict(approvalId=a["id"], actionFingerprint=a["fingerprint"],
                    runId=run, serviceId=row["service"], expectedRevision=a["revision"],
                    expectedControlEpoch=a["epoch"], status=a["status"], expires=a["expires"])
            return result

    async def tick(self, room, run, token):
        async with self.lock:
            row = self.store.read(room, run)
            if row["tick"] >= 30:
                return
            pipeline.advance(self.store, room, run, token=token, now=int(time()))
            if self.store.read(room, run)["status"] == "DETECTED":
                d = await recovery.propose(self.store, room, run)
                if d.command.name == "wait":
                    d = Decision(**(d.model_dump() | {"command": {
                        "name": "escalate", "reason": "No supported repair for observed evidence"}}))
                with self.store.write() as db:
                    db.exec_driver_sql("UPDATE api_runs SET proposal=? WHERE run=?",
                                       (d.model_dump_json(by_alias=True), run))
                recovery.execute(self.store, room, run, d)

    async def dispatch(self, current, action, data):
        async with self.lock:
            try:
                return self.route(current.room, action, data)
            except (KeyError, ValueError, PermissionError):
                raise HTTPException(409, "Unknown, invalid or stale simulation request") from None

    def route(self, room, action, data):
        store = self.store
        if action == "services":
            builtins = {item[0] for item in BUILTINS}
            return [dict(s.model_dump(by_alias=True), removable=s.service_id not in builtins)
                    for s in store.services(room)]
        if action == "remove_service":
            with store.write() as db:
                registration = one(db, """SELECT request_key FROM registrations
                    WHERE room=? AND json_extract(descriptor,'$.service_id')=?""", room, data)
                if not registration:
                    raise HTTPException(404, "Custom service not found")
                if one(db, "SELECT 1 FROM runs WHERE room=? AND service=? AND active=1", room, data):
                    raise HTTPException(409, "Service has an active run")
                db.exec_driver_sql("DELETE FROM registrations WHERE room=? AND request_key=?", (room, registration["request_key"]))
            return {"removed": data}
        if action == "templates":
            return TEMPLATES
        if action == "register":
            service, version = store.register(room, data)
            return {"service": service.model_dump(by_alias=True), "revision": version}
        if action == "start":
            if data.scenario_id not in (*SCENARIOS, "blind") or data.external_mode != "OFF":
                raise ValueError()
            with store.engine.connect() as db:
                prior = one(db, "SELECT * FROM api_runs WHERE room=? AND key=?", room, data.request_key)
            key = digest(data.model_dump())
            if prior:
                if prior["hash"] != key:
                    raise ValueError()
                return self.snapshot(room, prior["run"])
            services = {s.service_id: s for s in store.services(room)}
            run = store.start(room, services[data.service_id], data.workflow_id)
            pipeline.seed(store, room, run)
            inject(store, room, run, data.scenario_id, secrets.randbits(32))
            with store.write() as db:
                db.exec_driver_sql("INSERT INTO api_runs VALUES(?,?,?,?,NULL)",
                                   (room, data.request_key, key, run))
            return self.snapshot(room, run)
        if action in ("state", "report"):
            return self.snapshot(room, data)
        if action == "operation":
            with store.engine.connect() as db:
                item = one(db, """SELECT o.id, o.run, o.accepted, p.body FROM operations o
                    JOIN runs r ON r.id=o.run LEFT JOIN projections p ON p.op=o.id
                    WHERE r.room=? AND o.id=?""", room, data)
                if not item:
                    raise KeyError("Unknown operation")
                effects = db.exec_driver_sql(
                    "SELECT stage, tick FROM effects WHERE op=? ORDER BY tick", (data,)
                ).mappings()
                return dict(operationId=data, runId=item["run"], acceptedTick=item["accepted"],
                            effects=[dict(e) for e in effects],
                            projection=json.loads(item["body"]) if item["body"] else None)
        if action == "incidents":
            with store.engine.connect() as db:
                rows = db.exec_driver_sql("""SELECT id, service, status, tick, repairs FROM runs
                    WHERE room=? ORDER BY rowid DESC LIMIT 20""", (room,)).mappings()
                return [dict(runId=r["id"], serviceId=r["service"], status=r["status"],
                             tick=r["tick"], repairs=r["repairs"]) for r in rows]
        if action == "operations":
            if store.read(room, data.run_id)["status"] != "HEALTHY":
                raise ValueError()
            return {"operationId": store.submit(room, data)}
        if action == "control" and data is None:
            return self.snapshot(room)
        if action in ("control", "approve"):
            if not data.get("run_id"):
                raise ValueError("Select a specific run")
            snap = self.snapshot(room, data["run_id"])
            run = snap["runId"]
            if snap["controlEpoch"] != data["expected_control_epoch"]:
                raise ValueError()
            if action == "control":
                recovery.control(store, room, run, data["mode"])
            else:
                if (snap["approval"]["approvalId"] != data["approval_id"]
                        or snap["revision"] != data["expected_revision"]
                        or snap["serviceId"] != data["service_id"]):
                    raise ValueError()
                d = Decision.model_validate(snap["decision"])
                allow = data["decision"] == "APPROVE"
                recovery.approval(store, room, run, d, operator=True, allow=allow)
                if allow:
                    recovery.execute(store, room, run, d)
            return self.snapshot(room, run)
        raise HTTPException(503, "Feature unavailable")


@asynccontextmanager
async def lifespan(app):
    bridge = Bridge(os.getenv("PHOENIX_SIM_DB", "phoenix_sim.sqlite"))
    app.state.engine = bridge
    runner = scheduler(bridge.store, bridge.tick)
    runner.start()
    try:
        yield
    finally:
        runner.shutdown(wait=False)
        del app.state.engine
        bridge.store.engine.dispose()

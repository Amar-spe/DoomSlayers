"""Offline application bridge for the authenticated API dispatch port."""
import asyncio
import json
from time import time
from secrets import randbits

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from backend.adapters import TEMPLATES
from backend.contracts import Decision
from backend.db import audit, digest, one, scoped
from backend.engine.pipeline import advance, customer_view, seed
from backend.engine.recovery import approval, control, execute, propose
from backend.engine.scheduler import scheduler
from backend.engine.live import Proofs, permitted, settings
from backend.sim.fixtures import inject
from backend.verification import evaluate, progress


def latch(db, room):
    row = one(db, "SELECT * FROM controls WHERE room=?", room)
    return dict(mode=row["mode"], controlEpoch=row["epoch"]) if row else dict(mode="NORMAL", controlEpoch=0)


def audit_valid(db, run):
    previous = ""
    for event in db.exec_driver_sql("SELECT * FROM events WHERE run=? ORDER BY seq", (run,)).mappings():
        if previous != event["previous"] or event["hash"] != digest(
                [run, event["kind"], event["detail"], previous]):
            return False
        previous = event["hash"]
    return bool(previous)


class Engine:
    def __init__(self, store, *, authorize=None, planner=None, clock=time):
        self.store = store
        self.authorize = authorize
        self.planner = planner
        self.clock = clock
        self.proofs = Proofs()
        self.scheduler = scheduler(store, self.step, clock)

    async def dispatch(self, session, action, data):
        try:
            if action == "start" and not permitted(getattr(session, "presenter", False), data):
                raise PermissionError("Provider disabled")
            return await asyncio.to_thread(self._dispatch, session.room, action, data)
        except SQLAlchemyError:
            raise HTTPException(503, "Storage unavailable") from None
        except KeyError:
            raise HTTPException(404, "Unknown resource") from None
        except PermissionError:
            raise HTTPException(403, "Access denied") from None
        except ValueError:
            raise HTTPException(409, "Invalid or stale request") from None

    def _dispatch(self, room, action, data):
        if action == "services":
            return [s.model_dump(by_alias=True) for s in self.store.services(room)]
        if action == "templates":
            return [dict(templateId=k, allowedStages=list(v)) for k, v in TEMPLATES.items()]
        if action == "register":
            item, version = self.store.register(room, data)
            return dict(service=item.model_dump(by_alias=True), descriptorVersion=version)
        if action == "benchmarks":
            from backend.benchmark import reports
            return reports(self.store, room)
        if action == "operations":
            return dict(operationId=self.store.submit(room, data))
        if action in {"start", "approve"} or (action == "control" and data is not None):
            with self.store.write() as db:
                return self._change(db, room, action, data)
        with self.store.engine.connect() as db:
            db.exec_driver_sql("BEGIN")
            if action == "control":
                return latch(db, room)
            if action == "operation":
                op = one(db, """SELECT o.run FROM operations o JOIN runs r ON r.id=o.run
                         WHERE r.room=? AND o.id=?""", room, data)
                if not op:
                    raise KeyError(data)
                return dict(operationId=data, projection=customer_view(self.store, room, op["run"], data))
            if action == "incidents":
                return [dict(runId=r.id, serviceId=r.service, status=r.status) for r in db.exec_driver_sql(
                    "SELECT id,service,status FROM runs WHERE room=? ORDER BY rowid DESC LIMIT 32", (room,))]
            if action == "resilience":
                return dict(liveEnabled=False, control=latch(db, room))
            if action not in {"state", "report"}:
                raise PermissionError("Unsupported action")
            row = scoped(db, room, data) if data else one(db, """SELECT * FROM runs WHERE room=?
                      ORDER BY (status='AWAITING_APPROVAL') DESC,active DESC,rowid DESC LIMIT 1""", room)
            if not row:
                return {}
            run = row["id"]
            browse = any(s.service_id != row["service"] for s in self.store.services(room))
            mode = settings(db, run)
            state = dict(runId=run, serviceId=row["service"], revision=row["revision"],
                         status=row["status"], tick=row["tick"], plannerMode=mode["planner"], externalMode=mode["external"],
                         verification=evaluate(db, row, browse).model_dump(by_alias=True),
                         eventSeq=one(db, "SELECT max(seq) n FROM events WHERE run=?", run)["n"])
            pending = one(db, "SELECT * FROM approvals WHERE run=? AND status='PENDING'", run)
            if pending:
                state["approval"] = dict(approvalId=pending["id"], runId=run, serviceId=row["service"],
                    actionFingerprint=pending["fingerprint"], expectedRevision=pending["revision"],
                    expectedControlEpoch=pending["epoch"], status="PENDING")
            if action == "report":
                state["auditValid"] = audit_valid(db, run)
                state["timeline"] = [dict(eventSeq=e.seq, kind=e.kind) for e in db.exec_driver_sql(
                    "SELECT seq,kind FROM events WHERE run=? ORDER BY seq", (run,))]
            return state

    def _change(self, db, room, action, data):
        current = latch(db, room)
        epoch = current["controlEpoch"]
        if action == "approve":
            row = scoped(db, room, data["run_id"])
            pending = one(db, """SELECT p.decision FROM pending p JOIN approvals a ON a.run=p.run
                          WHERE p.run=? AND a.id=? AND a.status='PENDING'""", row["id"], data["approval_id"])
            if (not pending or data["decision"] not in {"APPROVE", "DENY"}
                    or (data["service_id"], data["expected_revision"], data["expected_control_epoch"])
                    != (row["service"], row["revision"], row["epoch"])):
                raise ValueError("Invalid approval")
            d = Decision.model_validate_json(pending["decision"])
            allow = data["decision"] == "APPROVE"
            now = int(self.clock())
            approval(self.store, room, row["id"], d, operator=True, allow=allow, now=now)
            status = execute(self.store, room, row["id"], d, self.authorize, now) if allow else "ESCALATED"
            return dict(status=status)
        body = data.model_dump() if action == "start" else data
        key = body["request_key"]
        hashed = digest([action, body])
        old = one(db, "SELECT * FROM requests WHERE room=? AND key=?", room, key)
        if old:
            if old["body_hash"] != hashed:
                raise ValueError("Request conflict")
            return json.loads(old["response"])
        if action == "control" and data.get("run_id"):
            run = data["run_id"]
            row = scoped(db, room, run)
            if row["epoch"] != data["expected_control_epoch"]:
                raise ValueError("Stale epoch")
            control(self.store, room, run, data["mode"])
            result = dict(mode=data["mode"], controlEpoch=row["epoch"]+1)
        elif action == "control":
            mode = data["mode"]
            if (data["expected_control_epoch"] != epoch or mode not in {"NORMAL", "STOP", "SAFE"}
                    or (current["mode"] == "STOP" and mode == "SAFE")):
                raise ValueError("Invalid control")
            for run in db.exec_driver_sql("SELECT id FROM runs WHERE room=? AND active", (room,)).scalars().all():
                control(self.store, room, run, mode)
            db.exec_driver_sql("INSERT OR REPLACE INTO controls VALUES(?,?,?)", (room, mode, epoch+1))
            result = latch(db, room)
        else:
            if current["mode"] != "NORMAL" or not permitted(True, data):
                raise PermissionError("Provider unavailable")
            item = next((s for s in self.store.services(room) if s.service_id == data.service_id), None)
            if not item:
                raise KeyError("Unknown service")
            run = self.store.start(room, item, data.workflow_id)
            db.exec_driver_sql("UPDATE runs SET epoch=? WHERE id=?", (epoch, run))
            if data.planner_mode == "LLM" or data.external_mode == "LIVE":
                db.exec_driver_sql("INSERT INTO live_runs(run,planner,external) VALUES(?,?,?)",
                                   (run, data.planner_mode, data.external_mode))
            seed(self.store, room, run)
            inject(self.store, room, run, data.scenario_id, randbits(32))
            result = dict(runId=run, serviceId=data.service_id, revision=scoped(db, room, run)["revision"])
        db.exec_driver_sql("INSERT INTO requests VALUES(?,?,?,?)", (room, key, hashed, json.dumps(result)))
        return result

    async def step(self, room, run, token):
        row = await asyncio.to_thread(self.store.read, room, run)
        if row["token"] != token or row["mode"] != "NORMAL":
            return
        with self.store.engine.connect() as db:
            live = settings(db, run)
        if row["status"] == "WATCHING" and row["watch"] >= 2 and live["external"] == "LIVE":
            await self._external_close(row)
            return
        if row["tick"] >= 30:
            self._stop(room, row, "budget")
            return
        if row["status"] != "DETECTED":
            await asyncio.to_thread(advance, self.store, room, run, token=token, now=int(self.clock()))
            await asyncio.to_thread(progress, self.store, room, run)
        row = await asyncio.to_thread(self.store.read, room, run)
        if not row["active"]:
            return
        if row["status"] == "WATCHING" and row["watch"] >= 2 and live["external"] == "LIVE":
            await self._external_close(row)
            return
        if row["tick"] >= 30 or row["repairs"] >= 2 and row["status"] == "DETECTED":
            self._stop(room, row, "budget")
        elif row["status"] == "DETECTED":
            try:
                if live["external"] == "LIVE":
                    await self.proofs.diagnose(self.store, row)
                d = await asyncio.wait_for(propose(self.store, room, run, self.planner), 15)
                await asyncio.to_thread(execute, self.store, room, run, d, self.authorize, int(self.clock()))
            except (ImportError, ValueError, PermissionError, TimeoutError):
                self._stop(room, row, "policyUnavailableOrRejected")

    async def _external_close(self, row):
        try:
            await self.proofs.close(self.store, row)
        except (ValueError, PermissionError, TimeoutError):
            with self.store.write() as db:
                changed = db.exec_driver_sql("""UPDATE runs SET active=0,status='PARTIAL'
                          WHERE id=? AND revision=? AND mode='NORMAL' AND status='WATCHING'""",
                          (row["id"], row["revision"])).rowcount
                if changed:
                    audit(db, row["id"], "incomplete", "external")

    def _stop(self, room, row, cause):
        with self.store.write() as db:
            now = scoped(db, room, row["id"])
            if now["revision"] != row["revision"] or now["mode"] != "NORMAL":
                return
            outstanding = one(db, """SELECT 1 FROM operations o LEFT JOIN projections p ON o.id=p.op
                              WHERE o.run=? AND p.op IS NULL""", row["id"])
            status = "HEALTHY" if row["status"] == "HEALTHY" and not outstanding else "ESCALATED"
            db.exec_driver_sql("UPDATE runs SET status=?,active=0 WHERE id=?", (status, row["id"]))
            audit(db, row["id"], "closed", cause)

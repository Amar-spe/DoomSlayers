"""Combined local factory. Requires Amar's API Bridge and policy (10cd575 or compatible).

python -m uvicorn backend.engine.offline:create_app --factory --host 127.0.0.1 --workers 1
"""
from contextlib import asynccontextmanager
import os
import json


from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from backend.benchmark import reports
from backend.db import digest, one
from backend.engine.runtime import Engine, audit_valid
from backend.engine.live import settings, permitted

from backend.verification import verify


def create_app(path=None):
    from backend.api.bridge import Bridge
    from backend.main import app
    from backend.agent.planner import plan
    from backend.policy import authorize

    class VerifiedBridge(Bridge):
        def __init__(self, database):
            super().__init__(database)
            self.runtime = Engine(self.store, authorize=authorize, planner=self.plan)
            self.scheduler = self.runtime.scheduler

        async def plan(self, inp):
            decision = await plan(inp, strict_live=inp.planner_mode == "LLM")
            with self.store.write() as db:
                db.exec_driver_sql("""UPDATE api_runs SET proposal=? WHERE run=? AND EXISTS
                    (SELECT 1 FROM runs WHERE id=? AND revision=? AND epoch=? AND mode='NORMAL')""",
                    (decision.model_dump_json(by_alias=True), inp.run_id, inp.run_id,
                     inp.revision, inp.control_epoch))
            return decision

        def snapshot(self, room, selected=None):
            result = super().snapshot(room, selected)
            if "runId" in result:
                run = result["runId"]
                result["verification"] = verify(self.store, room, run).model_dump(by_alias=True)
                with self.store.engine.connect() as db:
                    result["auditValid"] = audit_valid(db, run)
                    mode = settings(db, run)
                    result.update(plannerMode=mode["planner"], externalMode=mode["external"])
                    result["providerCalls"] = [
                        dict(provider=c.provider, purpose=c.purpose, status=c.state,
                             receipt=json.loads(c.receipt) if c.receipt else None)
                        for c in db.exec_driver_sql("""SELECT * FROM live_calls WHERE run=?
                                                    ORDER BY rowid""", (run,))]
                result["eventSeq"] = max((e["seq"] for e in result["events"]), default=0)
            return result

        async def dispatch(self, current, action, data):
            try:
                if action == "start" and not permitted(current.presenter, data):
                    raise HTTPException(403, "Provider disabled")
                if action == "resilience":
                    from backend.engine.live import capabilities
                    caps = capabilities(current.presenter)
                    return dict(liveEnabled=any(caps.values()), providers=caps,
                                maxTicks=30, maxRepairs=2, maxDiagnostics=12)
                return await super().dispatch(current, action, data)
            except SQLAlchemyError:
                raise HTTPException(503, "Storage unavailable") from None

        def route(self, room, action, data):
            if action == "start":
                with self.store.write() as db:
                    old = one(db, "SELECT * FROM api_runs WHERE room=? AND key=?", room, data.request_key)
                    hashed = digest(data.model_dump())
                    if old:
                        if old["hash"] != hashed:
                            raise ValueError("Conflicting start")
                        run = old["run"]
                    else:
                        run = self.runtime._change(db, room, action, data)["runId"]
                        db.exec_driver_sql("INSERT INTO api_runs VALUES(?,?,?,?,NULL)",
                                           (room, data.request_key, hashed, run))
                return self.snapshot(room, run)
            if action in {"approve", "control"} and data is not None:
                if not data.get("run_id"):
                    raise ValueError("Select a run")
                with self.store.write() as db:
                    self.runtime._change(db, room, action, data)
                return self.snapshot(room, data["run_id"])
            if action == "benchmarks":
                return reports(self.store, room)
            return super().route(room, action, data)

        async def tick(self, room, run, token):
            await self.runtime.step(room, run, token)

    @asynccontextmanager
    async def lifespan(application):
        bridge = VerifiedBridge(path or os.getenv("PHOENIX_SIM_DB", "phoenix_sim.sqlite"))
        application.state.engine = bridge
        runner = bridge.scheduler
        runner.start()
        try:
            yield
        finally:
            runner.shutdown(wait=False)
            del application.state.engine
            bridge.store.engine.dispose()

    if hasattr(app.state, "engine"):
        raise RuntimeError("An engine is already attached")
    # This entry point owns the one worker lifespan instead of nesting two schedulers.
    app.router.lifespan_context = lifespan
    return app

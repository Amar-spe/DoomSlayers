"""Run with one worker. V4 is mounted unchanged under the same origin."""
from contextlib import asynccontextmanager
import asyncio
import sqlite3
from tempfile import TemporaryDirectory
from contextlib import closing
from backend.benchmark import _trial
from backend.db import Store
from backend.engine.pipeline import seed
from backend.sim.fixtures import inject
import json
from fastapi.responses import JSONResponse
from backend.engine.runtime import audit_valid
from secrets import choice
from backend.db import digest
from hashlib import sha256
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from backend.api.routes import session
from backend.api.sessions import Sessions
from backend.contracts import Contract, Id, StartRequest
from backend.db import audit, one
from backend.main import Boundary, console_app
from backend.verification import check
from backend.db import flow
from backend.engine.live import permitted
from typing import Literal
from . import impact, payments, witness

ROOT = Path(__file__).parent
v4 = console_app()


@asynccontextmanager
async def lifespan(app):
    if os.getenv("V5_SIM_DB"):
        os.environ["PHOENIX_SIM_DB"] = os.environ["V5_SIM_DB"]
    app.state.sessions = v4.state.sessions = Sessions(os.getenv("V5_SESSION_DB", os.getenv("PHOENIX_SESSION_DB", "phoenix_sessions.sqlite")))
    async with v4.router.lifespan_context(v4):
        bridge = app.state.engine = v4.state.engine
        with bridge.store.write() as db:
            db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS lab(
                run TEXT PRIMARY KEY REFERENCES runs(id), scenario TEXT, price INTEGER)""")
            db.exec_driver_sql("CREATE TABLE IF NOT EXISTS lab_trials(run TEXT PRIMARY KEY REFERENCES lab(run), result TEXT)")
        payments.install(bridge.store)
        impact.install(bridge.store)
        witness.install(bridge)
        try:
            yield
        finally:
            from phoenix_v6.routes import shutdown
            await asyncio.to_thread(shutdown)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Boundary)


@app.get("/v5/assets/style.css")
def stylesheet():
    # Shared with the fan checkout, which opens without an operator session.
    return FileResponse(ROOT / "web/style.css", media_type="text/css")


@app.get("/v5/assets/lab.js")
def lab_script(req: Request):
    if not req.app.state.sessions.lookup(req.cookies.get("phoenix_session", "")):
        raise HTTPException(401, "Session required")
    return FileResponse(ROOT / "web/lab.js", media_type="text/javascript")


@app.get("/v5")
def dashboard(req: Request):
    if not req.app.state.sessions.lookup(req.cookies.get("phoenix_session", "")):
        return RedirectResponse("/")
    return FileResponse(ROOT / "web/index.html")


FAULTS = ("queueBlocked", "workerStopped", "staleProjection", "missingEffect")
FINAL = {"RESOLVED", "PARTIAL", "ESCALATED"}


def configure(db, run, scenario):
    db.exec_driver_sql("UPDATE private_fixture SET fault=? WHERE run=?", (scenario, run))
    db.exec_driver_sql("UPDATE components SET stopped=?,blocked=? WHERE run=? AND id=?",
                       (int(scenario == "workerStopped"), int(scenario == "queueBlocked"),
                        run, "ticket.issue-ticket"))


class Challenge(Contract):
    request_key: Id
    scenario: Literal["queueBlocked", "workerStopped", "staleProjection", "missingEffect", "blind"] = "queueBlocked"
    planner_mode: Literal["FIXTURE", "LLM"] = "FIXTURE"
    external_mode: Literal["OFF", "LIVE"] = "OFF"


def lab_row(db, room, run):
    row = one(db, """SELECT r.*,l.price,l.scenario FROM runs r JOIN lab l ON r.id=l.run
              WHERE r.room=? AND r.id=?""", room, run)
    if not row:
        raise HTTPException(404, "Unknown challenge")
    return row


@app.post("/v5/start")
async def start(req: Request, body: Challenge):
    user = session(req)
    req.app.state.sessions.count(user.room, "v5_start", 4)
    engine = req.app.state.engine
    hashed = digest(body.model_dump())
    key = "v5." + sha256(body.request_key.encode()).hexdigest()
    data = StartRequest(service_id="ticket", workflow_id="book", request_key=key,
                        scenario_id="normal", planner_mode=body.planner_mode, external_mode=body.external_mode)
    if not permitted(user.presenter, data):
        raise HTTPException(403, "Presenter configuration required")
    async with engine.lock:
        with engine.store.write() as db:
            previous = one(db, "SELECT * FROM api_runs WHERE room=? AND key=?", user.room, key)
            if previous:
                if previous["hash"] != hashed:
                    raise HTTPException(409, "Challenge key already used")
                return {"runId": previous["run"]}
            try:
                run = engine.runtime._change(db, user.room, "start", data)["runId"]
            except ValueError:
                raise HTTPException(409, "Finish the active ticket run first") from None
            if not one(db, "SELECT 1 FROM lab WHERE run=?", run):
                scenario = choice(FAULTS) if body.scenario == "blind" else body.scenario
                db.exec_driver_sql("INSERT INTO api_runs VALUES(?,?,?,?,NULL)", (user.room, key, hashed, run))
                db.exec_driver_sql("INSERT INTO lab VALUES(?,?,?)", (run, scenario, 5000))
                configure(db, run, scenario)
                audit(db, run, "challenge", "ticket")
    return {"runId": run}


def ledger(db, row):
    result = []
    workflow = flow(row)
    for op in db.exec_driver_sql("""SELECT o.*,p.body FROM operations o LEFT JOIN projections p
            ON p.op=o.id WHERE o.run=? AND cohort='original' AND o.request_key IN ('seed.0','seed.1','seed.2','seed.3') ORDER BY o.rowid""",
            (row["id"],)).mappings():
        paid = one(db, "SELECT tick FROM lab_payments WHERE op=?", op["id"])
        delivered = check(db, op, workflow).completed
        overdue = row["tick"]-op["accepted"] >= workflow.deadline_ticks
        status = ("DELIVERED" if delivered else "GHOST" if paid and overdue else
                  "PROCESSING" if paid else "UNPAID")
        result.append(dict(id=op["id"], paid=bool(paid), status=status,
                           age=row["tick"]-op["accepted"], price=row["price"]))
    return result


@app.get("/v5/state/{run}")
def state(req: Request, run: str):
    user = session(req)
    engine = req.app.state.engine
    with engine.store.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        row = lab_row(db, user.room, run)
        orders = ledger(db, row)
        report = None
        proposal = one(db, "SELECT proposal FROM api_runs WHERE run=?", run)
        decision = json.loads(proposal["proposal"]) if proposal and proposal["proposal"] else {}
        if row["status"] in FINAL:
            events = [dict(event) for event in db.exec_driver_sql(
                "SELECT seq,kind,hash FROM events WHERE run=? ORDER BY seq", (run,)).mappings()]
            report = dict(auditValid=audit_valid(db, run), timeline=events,
                          proposedAction=decision.get("command", {}).get("name"),
                          synthetic=True, currency="INR")
        return dict(runId=run, proposal=decision.get("command", {}).get("name"), report=report, reveal=row["scenario"] if row["status"] in FINAL else None,
                    tick=row["tick"], status=row["status"], orders=orders, evidence=witness.history(db, row),
                    payments=payments.summary(db, run), impact=impact.metrics(db, row, orders, engine.store.services(user.room)),
                    ghosts=sum(o["status"] == "GHOST" for o in orders))


@app.get("/v5/receipt/{run}")
def receipt(req: Request, run: Id):
    data = state(req, run)
    if not data["report"]:
        raise HTTPException(409, "Wait for a final outcome")
    return JSONResponse(data, headers={"Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="phoenix-{run}.json"'})


class Replay(Contract):
    request_key: Id


@app.post("/v5/replay/{run}")
def replay(req: Request, run: str, body: Replay):
    user = session(req)
    req.app.state.sessions.count(user.room, "v5_replay", 10)
    with req.app.state.engine.store.write() as db:
        row = lab_row(db, user.room, run)
        try:
            op = payments.retry(db, row, body.request_key)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return dict(blocked=True, booking=op[:8], **payments.summary(db, run))


trial_lock = asyncio.Lock()


async def compare(scenario):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "seed.sqlite"
        store = Store(path)
        service = next(s for s in store.services("trial") if s.service_id == "ticket")
        run = store.start("trial", service, "book")
        seed(store, "trial", run)
        inject(store, "trial", run, "normal")
        with store.write() as db:
            configure(db, run, scenario)
        store.engine.dispose()
        results = {}
        for name in ("heartbeat", "phoenix"):
            clone = Path(directory) / (name + ".sqlite")
            with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(clone)) as target:
                source.backup(target)
            results[name] = await _trial(clone, run, name == "heartbeat")
        return results


@app.post("/v5/benchmark/{run}")
async def benchmark(req: Request, run: str):
    user = session(req)
    req.app.state.sessions.count(user.room, "v5_benchmark", 4)
    store = req.app.state.engine.store
    async with trial_lock:
        with store.engine.connect() as db:
            row = lab_row(db, user.room, run)
            if row["status"] not in FINAL:
                raise HTTPException(409, "Finish the challenge first")
            cached = one(db, "SELECT result FROM lab_trials WHERE run=?", run)
            if cached:
                return json.loads(cached["result"])
        result = await compare(row["scenario"])
        with store.write() as db:
            db.exec_driver_sql("INSERT INTO lab_trials VALUES(?,?)", (run, json.dumps(result)))
        return result


from phoenix_v6.routes import router
app.include_router(router)
app.mount("/", v4)

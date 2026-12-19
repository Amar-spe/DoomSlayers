"""Run explicitly in the combined tree with Amar's API and policy present."""
import asyncio

from fastapi.testclient import TestClient
import pytest

from backend.api.sessions import Sessions
from backend.benchmark import measured_plan
from backend.db import Store
from backend.engine.runtime import Engine
from backend.main import app


@pytest.mark.parametrize("scenario", ["queueBlocked", "workerStopped", "restrictedRepair", "staleProjection"])
def test_http_recovery(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("APPROVER_SECRET", "test-only")
    monkeypatch.setenv("PRESENTER_SECRET", "different-test-only")
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    engine = Engine(Store(tmp_path / "engine.sqlite"),
                    planner=None if scenario == "queueBlocked" else measured_plan)
    monkeypatch.setattr(app.state, "engine", engine, raising=False)
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "sessions.sqlite"), raising=False)
    with TestClient(app, headers={"origin": "http://localhost:5173"}) as c:
        assert c.get("/api/state").status_code == 401
        assert c.post("/api/session", json={}).status_code == 200
        body = dict(serviceId="ticket", workflowId="book", scenarioId=scenario,
                    requestKey="start", plannerMode="FIXTURE", externalMode="OFF")
        assert c.post("/api/start", json=body | {"plannerMode": "LLM"}).status_code == 403
        started = c.post("/api/start", json=body)
        assert started.status_code == 200, started.text
        run = started.json()["runId"]
        for tick in range(30):
            engine.clock = lambda: tick
            lease = engine.store.claim(tick)
            if lease:
                asyncio.run(engine.step(*lease))
            if tick == 7 and scenario == "restrictedRepair":
                a = c.get("/api/state").json()["approval"]
                data = {k: v for k, v in a.items() if k not in {"status", "actionFingerprint"}}
                data.update(decision="APPROVE", credential="wrong")
                assert c.post("/api/approve", json=data).status_code == 403
                data["credential"] = "test-only"
                assert c.post("/api/approve", json=data).status_code == 200
                assert c.post("/api/approve", json=data).status_code == 409
        report = c.get("/api/report", params={"runId": run}).json()
        assert report["status"] == "RESOLVED" and report["verification"]["status"] == "PASS"
        assert report["auditValid"]
        assert c.post("/api/session", json={}).status_code == 200
        assert c.get("/api/report", params={"runId": run}).status_code == 404


def test_factory(tmp_path, monkeypatch):
    from backend.engine.offline import create_app
    monkeypatch.setattr(app.router, "lifespan_context", app.router.lifespan_context)
    monkeypatch.setattr(app.state, "engine", None, raising=False)
    application = create_app(tmp_path / "factory.db")
    with TestClient(application):
        assert application.state.engine.scheduler.running

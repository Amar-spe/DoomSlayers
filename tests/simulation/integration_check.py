"""Run explicitly in the combined tree with Amar's API and policy present."""
from time import time

from fastapi.testclient import TestClient
import pytest

from backend.api.sessions import Sessions
from backend.engine.offline import create_app
from backend.main import app


@pytest.mark.parametrize("scenario", ["queueBlocked", "workerStopped", "restrictedRepair", "staleProjection"])
def test_http_recovery(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv("APPROVER_SECRET", "test-only")
    monkeypatch.setenv("PRESENTER_SECRET", "different-test-only")
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr(app.router, "lifespan_context", app.router.lifespan_context)
    create_app(tmp_path / "engine.sqlite")
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "sessions.sqlite"), raising=False)
    with TestClient(app, headers={"origin": "http://localhost:5173"}) as c:
        engine = app.state.engine
        engine.scheduler.pause()
        assert c.get("/api/state").status_code == 401
        assert c.post("/api/session", json={}).status_code == 200
        body = dict(serviceId="ticket", workflowId="book", scenarioId=scenario,
                    requestKey="start", plannerMode="FIXTURE", externalMode="OFF")
        assert c.post("/api/start", json=body | {"plannerMode": "LLM"}).status_code == 403
        started = c.post("/api/start", json=body)
        assert started.status_code == 200, started.text
        run = started.json()["runId"]
        for tick in range(30):
            lease = engine.store.claim(int(time()) + tick)
            if lease:
                c.portal.call(engine.tick, *lease)
            if tick == 7 and scenario == "restrictedRepair":
                a = c.get("/api/state").json()["approval"]
                data = {k: v for k, v in a.items() if k in {
                    "approvalId", "runId", "serviceId", "expectedRevision", "expectedControlEpoch"}}
                data.update(decision="APPROVE", credential="wrong")
                assert c.post("/api/approve", json=data).status_code == 403
                data["credential"] = "test-only"
                assert c.post("/api/approve", json=data).status_code == 200
                assert c.post("/api/approve", json=data).status_code == 409
        report = c.get("/api/report", params={"runId": run}).json()
        assert report["status"] == "RESOLVED" and report["verification"]["status"] == "PASS"
        assert report["auditValid"]
        assert c.post("/api/session", json={}).status_code == 200
        assert c.get("/api/report", params={"runId": run}).status_code == 409


def test_factory(tmp_path, monkeypatch):
    from backend.engine.offline import create_app
    monkeypatch.setattr(app.router, "lifespan_context", app.router.lifespan_context)

    application = create_app(tmp_path / "factory.db")
    with TestClient(application):
        assert application.state.engine.scheduler.running


def test_realtime_selected_stop(tmp_path, monkeypatch):
    from time import monotonic, sleep
    monkeypatch.setenv("APPROVER_SECRET", "test-only")
    monkeypatch.setenv("PRESENTER_SECRET", "different-test-only")
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr(app.router, "lifespan_context", app.router.lifespan_context)
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "sessions.sqlite"), raising=False)
    create_app(tmp_path / "engine.sqlite")
    with TestClient(app, headers={"origin": "http://localhost:5173"}) as c:
        assert c.post("/api/session", json={}).status_code == 200
        started = []
        for service, workflow in (("ticket", "book"), ("commerce", "purchase")):
            body = dict(serviceId=service, workflowId=workflow, scenarioId="queueBlocked",
                        requestKey=service, plannerMode="FIXTURE", externalMode="OFF")
            started.append(c.post("/api/start", json=body).json()["runId"])
        stop = dict(runId=started[0], requestKey="halt", mode="STOP", expectedControlEpoch=0,
                    credential="test-only")
        first = c.post("/api/control", json=stop).json()
        assert first["mode"] == "STOP"
        assert c.post("/api/control", json=stop).json()["controlEpoch"] == 1
        deadline = monotonic()+48
        while monotonic() < deadline:
            sleep(2)
            second = c.get("/api/state", params={"runId": started[1]}).json()
            if second["status"] == "RESOLVED":
                break
        assert second["verification"]["status"] == "PASS"
        assert len(second["operations"]) == 7
        after = c.get("/api/state", params={"runId": started[0]}).json()
        assert after["mode"] == "STOP" and first["tick"] == after["tick"]
        assert after["eventSeq"] == first["eventSeq"]

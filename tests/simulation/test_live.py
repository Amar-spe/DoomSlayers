"""No paid traffic. Exercise provider transports and the actual public proof route."""
import json
from time import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.sessions import Sessions
from backend.main import app


@pytest.fixture
def live(monkeypatch, tmp_path):
    for key, value in dict(PHOENIX_SIM_DB=str(tmp_path / "simulation.sqlite"),
                           PRESENTER_SECRET="demo", PHOENIX_LIVE="1",
                           PHOENIX_PROOF_ORIGIN="https://proof.example.org",
                           OLOSTEP_API_KEY="test-only", GEMINI_API_KEY="test-only").items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "session.db"), raising=False)
    with TestClient(app, headers={"origin": "http://localhost:5173"}) as c:
        app.state.engine.scheduler.pause()
        yield c


def body():
    return dict(serviceId="ticket", workflowId="book", scenarioId="queueBlocked",
                requestKey="check", plannerMode="LLM", externalMode="LIVE")


def test_guests_and_missing_configuration(live, monkeypatch):
    assert not live.post("/api/session", json={}).json()["liveEnabled"]
    assert live.post("/api/start", json=body()).status_code == 403
    monkeypatch.delenv("PHOENIX_LIVE")
    assert not live.post("/api/session", json={"presenterId":"presenter", "credential": "demo"}).json()["liveEnabled"]
    assert live.post("/api/start", json=body()).status_code == 403


def drive(client):
    bridge = app.state.engine
    for tick in range(30):
        lease = bridge.store.claim(int(time())+tick)
        if lease:
            client.portal.call(bridge.tick, *lease)
    return client.get("/api/state").json()


@pytest.mark.parametrize("scenario,command,failure,expected", [
    ("queueBlocked", "unblockQueue", "", "RESOLVED"),
    ("workerStopped", "resumeWorker", "", "RESOLVED"),
    ("staleProjection", "refreshProjection", "", "RESOLVED"),
    ("queueBlocked", "resumeWorker", "", "ESCALATED"),
    ("queueBlocked", "unblockQueue", "marker", "PARTIAL"),
    ("queueBlocked", "unblockQueue", "401", "ESCALATED"),
    ("queueBlocked", "unblockQueue", "invalid", "ESCALATED"),
])
def test_live_recovery(live, monkeypatch, scenario, command, failure, expected):
    seen, urls = [], []
    original = httpx.AsyncClient.send

    async def send(client, request, **kw):
        if request.url.host == "proof.example.org":
            return await original(client, request, **kw)
        seen.append(request.url.host)
        if request.url.host == "generativelanguage.googleapis.com":
            assert "test-only" not in request.content.decode()
            value = "invented" if failure == "invalid" else command
            return httpx.Response(200, request=request, json={
                "candidates": [{"content": {"parts": [{"text": value}]}}]})
        assert request.url.host == "api.olostep.com"
        if failure == "401":
            return httpx.Response(401, request=request)
        url = json.loads(request.content)["url_to_scrape"]
        urls.append(url)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as page:
            result = await page.get(url)
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        marker = result.text.removeprefix("<p>").removesuffix("</p>")
        if len(urls) > 1:
            assert "COMPLETE" in marker
        if failure == "marker" and len(urls) == 3:
            marker = "stale"
        return httpx.Response(200, request=request, json={
            "id": f"receipt-{len(urls)}", "result": {"markdown_content": marker}})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert live.post("/api/session", json={"presenterId":"presenter", "credential": "demo"}).json()["liveEnabled"]
    data = body() | {"scenarioId": scenario}
    first = live.post("/api/start", json=data).json()
    assert live.post("/api/start", json=data).json()["runId"] == first["runId"]
    state = drive(live)
    assert state["status"] == expected
    assert state["plannerMode"] == "LLM" and state["externalMode"] == "LIVE"
    assert len(seen) <= 4 and seen.count("generativelanguage.googleapis.com") <= 1
    if expected == "RESOLVED":
        assert len(seen) == 4
        assert state["verification"]["externalStatus"] == "VERIFIED"
        assert state["verification"]["status"] == "PASS"
        assert state["decision"]["command"]["name"] == command
    else:
        assert state["verification"]["status"] != "PASS"
    for url in urls:
        assert url.split("/")[-1] not in json.dumps(state)
        assert live.get(httpx.URL(url).path).status_code == 404


def test_reserved_call_survives_restart_and_stop(live):
    from backend.db import Store
    from backend.engine.live import reserve, finish
    from backend.engine.recovery import control

    live.post("/api/session", json={"presenterId":"presenter", "credential": "demo"})
    run = live.post("/api/start", json=body()).json()["runId"]
    store = app.state.engine.store
    with store.engine.connect() as db:
        row = db.exec_driver_sql("SELECT * FROM runs WHERE id=?", (run,)).mappings().one()
    assert reserve(store, row, "PLAN") == 1
    reopened = Store(store.engine.url.database)
    with pytest.raises(ValueError):
        reserve(reopened, row, "PLAN")
    control(reopened, row["room"], run, "STOP")
    with pytest.raises(ValueError):
        finish(store, row, "PLAN", True)
    assert live.get("/api/state").json()["providerCalls"][0]["status"] == "STALE"


def test_budget_and_breaker(live):
    from backend.engine.live import reserve, finish

    live.post("/api/session", json={"presenterId":"presenter", "credential": "demo"})
    run = live.post("/api/start", json=body()).json()["runId"]
    store = app.state.engine.store
    with store.engine.connect() as db:
        row = dict(db.exec_driver_sql("SELECT * FROM runs WHERE id=?", (run,)).mappings().one())
    for purpose in ("DIAGNOSIS", "POST_REPAIR", "FRESH_JOURNEY"):
        reserve(store, row, purpose)
        finish(store, row, purpose, False)
    with store.write() as db:
        db.exec_driver_sql("UPDATE runs SET revision=revision+1 WHERE id=?", (run,))
    row["revision"] += 1
    with pytest.raises(PermissionError, match="cooling"):
        reserve(store, row, "DIAGNOSIS")
    with store.write() as db:
        db.exec_driver_sql("UPDATE live_calls SET started=started-120")
    assert reserve(store, row, "DIAGNOSIS") == 4
    with pytest.raises(PermissionError, match="budget"):
        reserve(store, row, "POST_REPAIR")

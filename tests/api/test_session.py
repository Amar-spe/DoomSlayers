import asyncio

import httpx
import pytest

from backend.api.sessions import Sessions
from backend.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "test.db"), raising=False)
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("PRESENTER_SECRET", "test-presenter")
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                             base_url="http://localhost:8000",
                             headers={"Origin": "http://localhost:8000"})


def test_session(api):
    async def check():
        async with api:
            assert (await api.get("/api/state")).status_code == 401
            login = await api.post("/api/session", json={})
            assert login.json()["presenter"] is False
            assert "HttpOnly" in login.headers["set-cookie"]
            assert "SameSite=strict" in login.headers["set-cookie"]
            token = api.cookies["phoenix_session"]
            assert (await api.get("/api/state")).status_code == 503
            start = dict(serviceId="a", workflowId="checkout", scenarioId="blind",
                         requestKey="k", plannerMode="LLM", externalMode="OFF")
            assert (await api.post("/api/start", json=start)).status_code == 403
            login = await api.post("/api/session", json={"presenterId":"presenter", "credential": "test-presenter"})
            assert login.json()["presenter"] is True
            assert not app.state.sessions.lookup(token)
            assert (await api.post("/api/logout")).status_code == 200
            assert (await api.get("/api/session")).status_code == 401
    asyncio.run(check())


def test_limits(api):
    async def check():
        async with api:
            url = "/api/session"
            assert (await api.post(url, json={}, headers={"Origin": "https://other.invalid"})).status_code == 403
            assert (await api.post(url, content=b"x" * 16385)).status_code == 413
            invalid = await api.post(url, json={"role": "presenter", "credential": "private"})
            assert invalid.status_code == 422 and "private" not in invalid.text
            for _ in range(5):
                assert (await api.post(url, json={"credential": "bad"})).status_code == 403
            assert (await api.post(url, json={"credential": "bad"})).status_code == 429
    asyncio.run(check())


def test_operator(api, monkeypatch):
    from unittest.mock import AsyncMock

    engine = AsyncMock()
    engine.dispatch.return_value = {"mode": "STOP", "controlEpoch": 2}
    monkeypatch.setattr(app.state, "engine", engine, raising=False)
    monkeypatch.setenv("APPROVER_SECRET", "test-operator")

    async def check():
        async with api:
            control = dict(mode="STOP", expectedControlEpoch=1, requestKey="key",
                           credential="test-presenter")
            assert (await api.post("/api/control", json=control)).status_code == 401
            await api.post("/api/session", json={})
            assert (await api.post("/api/control", json=control)).status_code == 403
            control["credential"] = "test-operator"
            assert (await api.post("/api/control", json=control | {"mode": "OFF"})).status_code == 422
            engine.dispatch.assert_not_awaited()
            assert (await api.post("/api/control", json=control)).status_code == 200
            room, action, data = engine.dispatch.await_args.args
            assert action == "control" and data["expected_control_epoch"] == 1
            assert "credential" not in data
            approval = dict(approvalId="p", runId="r", serviceId="s", expectedRevision=2,
                            expectedControlEpoch=1, decision="DENY", credential="test-operator")
            assert (await api.post("/api/approve", json=approval)).status_code == 200
            current, action, data = engine.dispatch.await_args.args
            assert current == room and action == "approve" and data["decision"] == "DENY"
            assert "credential" not in data
    asyncio.run(check())


def test_explicit_loopback_port(api, monkeypatch):
    async def check():
        async with api:
            origin = "http://127.0.0.1:8011"
            monkeypatch.setenv("PUBLIC_ORIGIN", origin)
            monkeypatch.setenv("PHOENIX_LOCAL_PORT", "8011")
            for other in ("http://127.0.0.1:8012", "http://localhost:8000", "http://example.com:8011"):
                assert (await api.post("/api/session", json={}, headers={"Origin": other})).status_code == 403
            assert (await api.post("/api/session", json={}, headers={"Origin": origin})).status_code == 200
            monkeypatch.delenv("PHOENIX_LOCAL_PORT")
            assert (await api.post("/api/session", json={}, headers={"Origin": origin})).status_code == 403
    asyncio.run(check())

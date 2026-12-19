import asyncio
from time import time

import pytest

from backend.api.bridge import Bridge
from backend.api.sessions import Session
from backend.contracts import StartRequest


@pytest.mark.parametrize("service,workflow,fault", [
    ("ticket", "book", "queueBlocked"), ("commerce", "purchase", "workerStopped"),
    ("ticket", "book", "restrictedRepair"), ("commerce", "purchase", "staleProjection")
])
def test_recovery(tmp_path, service, workflow, fault):
    async def run_case():
        bridge = Bridge(tmp_path / "sim.sqlite")
        user = Session("demo", False)
        req = StartRequest(service_id=service, workflow_id=workflow, scenario_id=fault,
                           request_key="test", planner_mode="FIXTURE", external_mode="OFF")
        start = await bridge.dispatch(user, "start", req)
        assert (await bridge.dispatch(user, "start", req))["runId"] == start["runId"]
        for step in range(17):
            lease = bridge.store.claim(int(time()) + step)
            assert lease
            await bridge.tick(*lease)
            snap = bridge.snapshot(user.room)
            if snap["status"] == "AWAITING_APPROVAL":
                a = snap["approval"]
                await bridge.dispatch(user, "approve", dict(
                    run_id=snap["runId"], approval_id=a["approvalId"], service_id=service,
                    expected_revision=snap["revision"], expected_control_epoch=0, decision="APPROVE"))
        assert snap["status"] == "VERIFYING"
        assert all(op["projection"] for op in snap["operations"])
        assert len(snap["operations"]) == 4
        assert any(e["kind"] == "repaired" for e in snap["events"])
    asyncio.run(run_case())


def test_api_lifecycle(tmp_path, monkeypatch):
    import httpx
    from backend.main import app
    from backend.api.sessions import Sessions
    monkeypatch.setenv("PHOENIX_SIM_DB", str(tmp_path / "sim.sqlite"))
    monkeypatch.setattr(app.state, "sessions", Sessions(tmp_path / "sessions.db"), raising=False)
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://localhost:8000",
                                         headers={"Origin": "http://localhost:8000"}) as client:
                assert (await client.post("/api/session", json={})).is_success
                reg = dict(templateId="transaction-pipeline", displayName="Demo",
                           config={"workflowLabel": "Demo"}, requestKey="custom")
                assert (await client.post("/api/services", json=reg)).is_success
                assert len((await client.get("/api/services")).json()) == 4
                req = dict(serviceId="ticket", workflowId="book", scenarioId="queueBlocked",
                           requestKey="start", plannerMode="FIXTURE", externalMode="OFF")
                first = (await client.post("/api/start", json=req)).json()
                assert len(first["operations"]) == 4
                await asyncio.sleep(1.6)
                state = (await client.get("/api/state")).json()
                assert state["tick"] > 0
                assert (await client.post("/api/session", json={})).is_success
                assert (await client.get("/api/state", params={"runId": first["runId"]})).status_code == 409
    asyncio.run(exercise())


def test_concurrent_control_and_operation_isolation(tmp_path):
    from fastapi import HTTPException

    async def pair():
        bridge = Bridge(tmp_path / "two.sqlite")
        user = Session("room-a", False)
        other = Session("room-b", False)
        for service, workflow in [("ticket", "book"), ("commerce", "purchase")]:
            req = StartRequest(service_id=service, workflow_id=workflow,
                               scenario_id="queueBlocked", request_key=service,
                               planner_mode="FIXTURE", external_mode="OFF")
            await bridge.dispatch(user, "start", req)
        second, first = await bridge.dispatch(user, "incidents", None)
        assert await bridge.dispatch(other, "incidents", None) == []
        original = bridge.snapshot(user.room, first["runId"])
        op = original["operations"][0]["operationId"]
        assert (await bridge.dispatch(user, "operation", op))["effects"] == []
        with pytest.raises(HTTPException):
            await bridge.dispatch(other, "operation", op)
        control = dict(run_id=first["runId"], mode="STOP", expected_control_epoch=0)
        await bridge.dispatch(user, "control", control)
        with pytest.raises(HTTPException):
            await bridge.dispatch(user, "control", control)
        for step in range(9):
            await bridge.tick(*bridge.store.claim(int(time()) + step))
        assert bridge.snapshot(user.room, first["runId"])["tick"] == 0
        assert bridge.snapshot(user.room, second["runId"])["status"] == "VERIFYING"
        await bridge.dispatch(user, "control", dict(control, mode="NORMAL", expected_control_epoch=1))
        for step in range(28):
            await bridge.tick(*bridge.store.claim(int(time()) + 10 + step))
        assert bridge.snapshot(user.room, first["runId"])["status"] == "VERIFYING"
        assert (await bridge.dispatch(user, "operation", op))["effects"]
    asyncio.run(pair())

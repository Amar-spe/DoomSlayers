import asyncio

import pytest

from backend.contracts import Decision
from backend.contracts.runtime import PolicyVerdict
from backend.db import Store, uid
from backend.engine.pipeline import advance, seed
from backend.engine.recovery import approval, control, execute, propose
from backend.sim.fixtures import inject


def setup(path, name="workerStopped"):
    store = Store(path)
    run = store.start("r", store.services("r")[0], "book")
    seed(store, "r", run, 1)
    inject(store, "r", run, name)
    for _ in range(8):
        advance(store, "r", run)
    return store, run


async def proposal(inp):
    name = "resumeWorker"
    if inp.observations[0].kind == "effects":
        name = "refreshProjection"
    elif inp.observations[1].facts["blocked"]:
        name = "unblockQueue"
    return Decision(step_id=uid(), run_id=inp.run_id, service_id=inp.service.service_id,
                    expected_revision=inp.revision, expected_control_epoch=inp.control_epoch,
                    hypotheses=[], command=dict(name=name, target=inp.observations[0].target),
                    evidence_ids=[o.evidence_id for o in inp.observations], reason="offline")


def policy(d, ctx):
    rule = next(r for r in ctx.capabilities if r.command_name == d.command.name)
    pending = rule.risk == "RESTRICTED" and ctx.approval is None
    return PolicyVerdict(allowed=not pending, requires_approval=pending, code="fixture",
                         reason="test", risk=rule.risk)


@pytest.mark.parametrize("name", ["workerStopped", "queueBlocked", "staleProjection"])
def test_gate(tmp_path, name):
    store, run = setup(tmp_path / "db", name)
    d = asyncio.run(propose(store, "r", run, proposal))
    with pytest.raises(ValueError):
        execute(store, "r", run, d.model_copy(update={"evidence_ids": []}), policy)
    with pytest.raises(KeyError):
        execute(store, "other", run, d, policy)
    assert execute(store, "r", run, d, policy) == "VERIFYING"
    with pytest.raises(ValueError):
        execute(store, "r", run, d, policy)
    assert store.read("r", run)["repairs"] == 1


def test_approval(tmp_path):
    store, run = setup(tmp_path / "db", "restrictedRepair")
    d = asyncio.run(propose(store, "r", run, proposal))
    assert execute(store, "r", run, d, policy, 0) == "AWAITING_APPROVAL"
    with pytest.raises(PermissionError):
        approval(store, "r", run, d, operator=False, allow=True, now=2)
    approval(store, "r", run, d, operator=True, allow=True, now=2)
    store = Store(tmp_path / "db")
    assert execute(store, "r", run, d, policy, 3) == "VERIFYING"
    with store.engine.connect() as db:
        assert db.exec_driver_sql("SELECT status FROM approvals").scalar() == "CONSUMED"
    with pytest.raises(ValueError):
        execute(store, "r", run, d, policy, 4)


@pytest.mark.parametrize("mode", ["STOP", "SAFE"])
def test_control(tmp_path, mode):
    store, run = setup(tmp_path / "db")
    d = asyncio.run(propose(store, "r", run, proposal))
    control(store, "r", run, mode)
    store = Store(tmp_path / "db")
    with pytest.raises(ValueError):
        execute(store, "r", run, d, policy)
    control(store, "r", run, "NORMAL")
    with pytest.raises(ValueError):
        execute(store, "r", run, d, policy)
    assert store.read("r", run)["repairs"] == 0


def test_planner(tmp_path):
    store, run = setup(tmp_path / "db", "queueBlocked")
    d = asyncio.run(propose(store, "r", run))
    assert d.command.name == "unblockQueue"
    assert execute(store, "r", run, d, policy) == "VERIFYING"

@pytest.mark.parametrize("allow", [True, False])
def test_expiry_denial_and_paused_scheduler(tmp_path, allow):
    store, run = setup(tmp_path / "db", "restrictedRepair")
    d = asyncio.run(propose(store, "r", run, proposal))
    execute(store, "r", run, d, policy, 0)
    assert store.claim(5) is None
    with pytest.raises(ValueError):
        advance(store, "r", run)
    approval(store, "r", run, d, operator=True, allow=allow, now=1)
    with pytest.raises(ValueError):
        execute(store, "r", run, d, policy, 61)
    assert store.read("r", run)["repairs"] == 0


def test_two_runs_stop_independent(tmp_path):
    store, first = setup(tmp_path / "db")
    second = store.start("r", store.services("r")[1], "purchase")
    seed(store, "r", second)
    inject(store, "r", second, "queueBlocked")
    control(store, "r", first, "STOP")
    for _ in range(8):
        advance(store, "r", second)
    d = asyncio.run(propose(store, "r", second))
    assert execute(store, "r", second, d, policy) == "VERIFYING"
    assert store.read("r", first)["mode"] == "STOP"

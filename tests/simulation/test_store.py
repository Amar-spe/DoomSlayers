from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.exc import OperationalError

from backend.contracts import OperationRequest
from backend.db import Store, one
from backend.registry import Registry


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "simulation.sqlite"
    store = Store(path)
    run = store.start("room", Registry().get("room", "ticket"), "book")
    request = OperationRequest(run_id=run, expected_revision=0, service_id="ticket",
                               workflow_id="book", request_key="order", input={"event": "A"})
    return store, path, request


def test_atomic_restart_and_concurrency(state):
    store, path, req = state
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: store.submit("room", req), range(8)))
    assert len(set(results)) == 1
    reopened = Store(path)
    assert reopened.submit("room", req) == results[0]
    with reopened.engine.connect() as db:
        for table in ("operations", "jobs"):
            assert db.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar() == 1
        assert db.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert db.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    with pytest.raises(ValueError):
        reopened.submit("room", req.model_copy(update={"input": {"event": "B"}}))
    with pytest.raises(KeyError):
        reopened.submit("other", req)


def test_rollback_on_job_failure(state):
    store, _, req = state
    with store.write() as db:
        db.exec_driver_sql("DROP TABLE jobs")
    with pytest.raises(OperationalError):
        store.submit("room", req)
    with store.engine.connect() as db:
        assert not one(db, "SELECT * FROM operations")
    assert store.read("room", req.run_id)["revision"] == 0


def test_leases_and_unknown_outcome(state):
    store, path, req = state
    lease = store.claim(1)
    assert lease[:2] == ("room", req.run_id)
    store.reserve(*lease, "step", "model", 2)
    restarted = Store(path)
    assert restarted.claim(5) is None
    replacement = restarted.claim(6)
    assert replacement != lease
    with pytest.raises(ValueError):
        restarted.reserve(*lease, "other", "model", 6)
    with pytest.raises(ValueError):
        restarted.reserve(*replacement, "step", "model", 6)
    with restarted.engine.connect() as db:
        assert one(db, "SELECT state FROM attempts")["state"] == "UNKNOWN"


def test_room_limits_and_fair_poll(state):
    store, _, req = state
    registry = Registry()
    with pytest.raises(ValueError):
        store.start("room", registry.get("room", "ticket"), "book")
    second = store.start("room", registry.get("room", "food"), "place-meal")
    with pytest.raises(ValueError):
        store.start("room", registry.get("room", "commerce"), "purchase")
    assert store.claim(0)[1] == req.run_id
    assert store.claim(0)[1] == second
    assert store.claim(0) is None


def test_no_fallback(tmp_path):
    with pytest.raises(OperationalError):
        Store(tmp_path / "missing" / "state.sqlite")

def test_persisted_registration(state):
    store, path, _ = state
    body = dict(templateId="transaction-pipeline", requestKey="service",
                displayName="Orders", config={"workflowLabel": "Ship"})
    item, version = store.register("room", body)
    restarted = Store(path)
    assert restarted.register("room", body) == (item, version)
    assert item in restarted.services("room")
    assert item not in restarted.services("other")
    with pytest.raises(ValueError):
        restarted.register("room", body | {"displayName": "Changed"})


def test_late_and_duplicate_results(state):
    store, _, req = state
    lease = store.claim(0)
    store.reserve(*lease, "first", "model", 0)
    store.finish_attempt(*lease, "first", 0, 0, 1)
    with pytest.raises(ValueError):
        store.finish_attempt(*lease, "first", 0, 0, 1)
    store.reserve(*lease, "second", "model", 1)
    store.submit("room", req)
    with pytest.raises(ValueError):
        store.finish_attempt(*lease, "second", 0, 0, 2)
    with pytest.raises(ValueError):
        store.finish_attempt(*lease, "second", 1, 0, 5)

def test_foreign_descriptor_denied(state):
    store, _, _ = state
    item, _ = store.register("room", dict(templateId="asynchronous-processing",
                            requestKey="key", displayName="File", config={"workflowLabel": "Run"}))
    with pytest.raises(ValueError):
        store.start("other", item, item.workflows[0].workflow_id)

def test_bounded_scheduler(state):
    import asyncio
    from backend.engine.scheduler import scheduler
    store, _, req = state
    seen = []

    async def advance(*lease):
        seen.append(lease)

    job = scheduler(store, advance, lambda: 3).get_job("phoenix-poll")
    assert job.max_instances == 1 and job.coalesce
    asyncio.run(job.func())
    assert len(seen) == 1 and seen[0][1] == req.run_id

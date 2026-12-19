import asyncio

import pytest

from backend.contracts.runtime import PolicyVerdict
from backend.db import Store
from backend.engine.pipeline import advance, seed
from backend.engine.recovery import execute, propose
from backend.sim.fixtures import inject
from backend.verification import progress, verify


def repaired(path, index=0, scenario="queueBlocked"):
    store = Store(path)
    item = store.services("r")[index]
    run = store.start("r", item, item.workflows[0].workflow_id)
    ops = seed(store, "r", run)
    inject(store, "r", run, scenario)
    for _ in range(8):
        advance(store, "r", run)
    if scenario == "queueBlocked":
        d = asyncio.run(propose(store, "r", run))
        execute(store, "r", run, d, lambda *_: PolicyVerdict(
            allowed=True, requires_approval=False, risk="LOW", code="ok", reason="test"))
    else:
        with store.write() as db:
            db.exec_driver_sql("UPDATE components SET stopped=0")
            db.exec_driver_sql("UPDATE runs SET status='VERIFYING',repairs=1")
    return store, run, ops


@pytest.mark.parametrize("index", [0, 1, 2])
def test_sequential_verification_restart(tmp_path, index):
    path = tmp_path / "verification.db"
    store, run, ops = repaired(path, index)
    assert verify(store, "r", run).status == "INCONCLUSIVE"
    for _ in range(22):
        advance(store, "r", run)
        status = progress(store, "r", run)
        assert progress(store, "r", run) == status
        if status == "RESOLVED":
            break
        if len(verify(store, "r", run).fresh) == 1:
            store = Store(path)
    result = verify(store, "r", run)
    assert result.status == "PASS"
    assert len(result.original) == 4 and len(result.fresh) == 3
    assert len(set(ops + [o.operation_id for o in result.fresh])) == 7
    assert store.read("r", run)["watch"] == 2
    with store.engine.connect() as db:
        rows = db.exec_driver_sql("""SELECT accepted,max(e.tick) FROM operations o JOIN effects e
                                  ON o.id=e.op WHERE cohort='fresh' GROUP BY o.id ORDER BY accepted""").all()
        assert all(a[1] <= b[0] for a, b in zip(rows, rows[1:]))


@pytest.mark.parametrize("sql", [
    "UPDATE projections SET body='{}' WHERE op=?",
    "UPDATE effects SET value='fake' WHERE op=?",
    "DELETE FROM effects WHERE op=?",
])
def test_no_false_green(tmp_path, sql):
    store, run, ops = repaired(tmp_path / "db")
    for _ in range(6):
        advance(store, "r", run)
    with store.write() as db:
        db.exec_driver_sql(sql, (ops[0],))
    assert progress(store, "r", run) == "PARTIAL"
    result = verify(store, "r", run)
    assert result.status == "FAIL" and ops[0] in result.remaining_operation_ids


def test_reopen(tmp_path):
    store, run, _ = repaired(tmp_path / "db", scenario="recurrence")
    for _ in range(22):
        advance(store, "r", run)
        if progress(store, "r", run) == "DETECTED":
            break
    assert store.read("r", run)["status"] == "DETECTED"
    assert verify(store, "r", run).status != "PASS"
    assert not verify(store, "r", run).fresh


def test_stop_freezes_verification(tmp_path):
    from backend.engine.recovery import control
    store, run, _ = repaired(tmp_path / "db")
    control(store, "r", run, "STOP")
    before = store.read("r", run)
    progress(store, "r", run)
    assert store.read("r", run) == before
    assert verify(store, "r", run).status == "INCONCLUSIVE"

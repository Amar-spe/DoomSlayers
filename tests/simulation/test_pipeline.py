import pytest

from backend.db import Store
from backend.engine.pipeline import advance, customer_view, seed


@pytest.mark.parametrize("name,artifact", [("ticket", "ticket"), ("commerce", "shipment"),
                                           ("food", "assignment"), ("custom", None)])
def test_pipeline(tmp_path, name, artifact):
    path = tmp_path / "db.sqlite"
    store = Store(path)
    if name == "custom":
        item, _ = store.register("r", dict(templateId="asynchronous-processing",
                                 displayName="Files", config={"workflowLabel": "Run"},
                                 requestKey="file"))
    else:
        item = next(s for s in store.services("r") if s.service_id == name)
    workflow = item.workflows[0]
    run = store.start("r", item, workflow.workflow_id)
    ops = seed(store, "r", run)
    with pytest.raises(ValueError):
        seed(store, "r", run)
    advance(store, "r", run)
    assert customer_view(store, "r", run, ops[0]) is None
    store = Store(path)
    for _ in range(workflow.deadline_ticks-1):
        advance(store, "r", run)
    with store.engine.connect() as db:
        for op in ops:
            stages = db.exec_driver_sql("SELECT stage FROM effects WHERE op=? ORDER BY tick",
                                        (op,)).scalars().all()
            assert stages == workflow.stage_ids
            view = customer_view(store, "r", run, op)
            assert view["ref"] == op and view["status"] == "complete"
            if artifact:
                assert view[artifact] == f"{artifact}.{op}"
        assert not db.exec_driver_sql("SELECT * FROM jobs WHERE processed=0").first()
    with pytest.raises(KeyError):
        customer_view(store, "b", run, ops[0])


def test_failure_rolls_back_entire_tick(tmp_path, monkeypatch):
    store = Store(tmp_path / "db.sqlite")
    run = store.start("r", store.services("r")[0], "book")
    seed(store, "r", run, 1)
    lease = store.claim(2)
    with pytest.raises(ValueError):
        advance(store, "r", run)

    def crash(*args):
        raise RuntimeError("Failure after effect")

    with monkeypatch.context() as m:
        m.setattr("backend.engine.pipeline.audit", crash)
        with pytest.raises(RuntimeError):
            advance(store, "r", run, token=lease[2], now=3)
    assert store.read("r", run)["tick"] == 0
    with store.engine.connect() as db:
        assert not db.exec_driver_sql("SELECT * FROM effects").first()
    assert advance(store, "r", run, token=lease[2], now=4) == 1
    with pytest.raises(ValueError):
        advance(store, "r", run, token=lease[2], now=4)

def test_retry_committed_inventory_stage(tmp_path):
    from backend.db import scoped
    from backend.engine.pipeline import process
    store = Store(tmp_path / "inventory.sqlite")
    item = store.services("r")[1]
    stages = item.workflows[0].stage_ids
    run = store.start("r", item, "purchase")
    op = seed(store, "r", run, 1)[0]
    for _ in range(2):
        advance(store, "r", run)
    with store.write() as db:
        process(db, scoped(db, "r", run), op, stages, 1, 2)
        assert db.exec_driver_sql("SELECT count(*) FROM effects WHERE stage='reserve-inventory'").scalar() == 1
        assert db.exec_driver_sql("SELECT count(*) FROM jobs WHERE stage='create-shipment'").scalar() == 1


def test_inventory_limit(tmp_path):
    from backend.adapters.effects import effect
    store = Store(tmp_path / "inventory.sqlite")
    item = store.services("r")[1]
    run = store.start("r", item, "purchase")
    with store.write() as db:
        for n in range(32):
            op = f"order{n}"
            db.exec_driver_sql("INSERT INTO operations VALUES(?,?,?,?,?,?,?)",
                               (op, run, op, op, "{}", 0, "original"))
            db.exec_driver_sql("INSERT INTO jobs VALUES(?,?,?,?)", (op, "reserve-inventory", 1, 1))
            db.exec_driver_sql("INSERT INTO effects VALUES(?,?,?,?)",
                               (op, "reserve-inventory", 1, effect(db, run, op, "reserve-inventory")))
        with pytest.raises(ValueError):
            effect(db, run, "extra", "reserve-inventory")

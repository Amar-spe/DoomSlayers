import pytest

from backend.contracts import DiagnosticCommand, Target
from backend.db import Store
from backend.engine.monitor import diagnose
from backend.engine.pipeline import advance, seed
from backend.sim.fixtures import inject


def scenario(path, name):
    store = Store(path)
    item = store.services("r")[0]
    run = store.start("r", item, "book")
    ops = seed(store, "r", run)
    inject(store, "r", run, name)
    for _ in range(8):
        advance(store, "r", run)
    return store, run, ops[0]


def observe(store, run, name, **target):
    return diagnose(store, "r", run, DiagnosticCommand(name=name, target=Target(
        service_id="ticket", workflow_id="book", **target)))


COMP = dict(component_id="ticket.checkout", queue_id="ticket.checkout")


@pytest.mark.parametrize("name", ["normal", "delayed", "workerStopped", "restrictedRepair",
                                  "queueBlocked", "unrecoverable", "recurrence", "blind"])
def test_monitor(tmp_path, name):
    store, run, _ = scenario(tmp_path / "s.db", name)
    health = observe(store, run, "inspectHealth", **COMP)
    queue = observe(store, run, "inspectQueue", **COMP)
    if name in {"normal", "delayed"}:
        assert store.read("r", run)["status"] == "HEALTHY"
        assert queue.facts["depth"] == 0
    elif name != "blind":
        assert store.read("r", run)["status"] == "DETECTED"
        assert queue.facts["depth"] == 4
        assert health.facts["available"] == queue.facts["blocked"] == (name == "queueBlocked")
    for obs in (health, queue):
        assert name not in obs.model_dump_json() and "seed" not in obs.model_dump_json()


@pytest.mark.parametrize("name", ["staleProjection", "missingEffect"])
def test_disagreement(tmp_path, name):
    store, run, op = scenario(tmp_path / "s.db", name)
    assert store.read("r", run)["status"] == "DETECTED"
    assert observe(store, run, "readProjection", operation_id=op).facts["complete"] == (name == "missingEffect")
    assert observe(store, run, "compareEffects", operation_id=op).facts["committed"] == (name == "staleProjection")


def test_scoped_diagnostic_budget(tmp_path):
    store, run, op = scenario(tmp_path / "s.db", "normal")
    with pytest.raises(ValueError):
        observe(store, run, "probeEndpoint", component_id="outside", queue_id="outside")
    for name in ["readLogs", "readMetrics", "inspectDependencies", "probeEndpoint"]:
        assert observe(store, run, name, **COMP).facts
    for _ in range(8):
        assert observe(store, run, "readOperation", operation_id=op).facts["completed"]
    with pytest.raises(ValueError):
        observe(store, run, "readLogs", **COMP)

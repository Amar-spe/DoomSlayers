import inspect

import pytest
from pydantic import ValidationError

from backend.contracts.ports import Execution, Planner, Policy
from backend.contracts.runtime import Observation, WorkflowDescriptor


OBS = dict(evidenceId="e", runId="r", serviceId="shop",
           target={"serviceId": "shop", "queueId": "orders"}, kind="queue",
           observedRevision=1, scopeVersion=1, tick=4,
           observedAt="2026-12-19T09:22:00Z", sourceMode="SIMULATION",
           facts={"depth": 2, "blocked": True})


def test_ports():
    assert inspect.iscoroutinefunction(Planner.plan)
    assert inspect.iscoroutinefunction(Execution.diagnose)
    assert not inspect.iscoroutinefunction(Policy.authorize)
    assert not inspect.iscoroutinefunction(Execution.execute_allowed)


def test_evidence_wire_roundtrip():
    assert Observation(**OBS).model_dump(by_alias=True, exclude_none=True) == OBS


@pytest.mark.parametrize("change", [
    {"facts": {"blocked": 1}}, {"facts": {"depth": True}},
    {"facts": {"depth": -1}}, {"facts": {"status": "ok"}},
    {"facts": {"instructions": "restart"}}, {"facts": {"depth": [5]}},
    {"target": {"serviceId": "other"}}, {"scenarioId": "private"},
])
def test_evidence_rejects_invalid_facts_and_scope(change):
    with pytest.raises(ValidationError):
        Observation(**(OBS | change))


def test_graph_order():
    data = dict(workflowId="order", stageIds=["accept", "issue"],
                entryComponentId="api", deadlineTicks=4, invariantIds=["once"],
                inputFields=["sku"], projectionDescription="Receipt")
    WorkflowDescriptor(**data, dependencies={"issue": ["accept"]})
    with pytest.raises(ValidationError):
        WorkflowDescriptor(**data, dependencies={"accept": ["issue"]})

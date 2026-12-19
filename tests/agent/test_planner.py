import asyncio

import pytest

from backend.agent.planner import plan, validate
from backend.contracts.runtime import AgentInput


def request():
    return AgentInput.model_validate(dict(
        runId="r", workflowId="checkout", revision=2, controlEpoch=1, tick=4,
        status="INVESTIGATING", plannerMode="FIXTURE", externalMode="OFF",
        service=dict(serviceId="shop", displayName="Shop", categories=[], customerFields=[],
                     capabilities=["unblockQueue"],
                     components=[dict(componentId="worker", kind="worker", dependencies=[])],
                     workflows=[dict(workflowId="checkout", stageIds=["issue"],
                                     entryComponentId="worker", deadlineTicks=5,
                                     dependencies={}, invariantIds=[], inputFields=[],
                                     projectionDescription="Receipt")]),
        hypotheses=[], observations=[],
        availableTools=[dict(name=name, description=name, serviceId="shop",
                             risk="LOW", readOnly=name != "unblockQueue", targetKinds=[kind])
                        for name, kind in [("inspectQueue", "service"),
                                           ("inspectHealth", "component"),
                                           ("unblockQueue", "queue")]],
        budgets=dict(maxTicks=6, ticksUsed=4, maxRepairs=2, repairsUsed=0,
                     maxModelCalls=1, modelCallsUsed=0, maxDiagnosticSteps=5,
                     diagnosticStepsUsed=1, maxExternalCalls=0, externalCallsUsed=0)))


def observed():
    data = request().model_dump(by_alias=True)
    common = dict(runId="r", serviceId="shop", observedRevision=2, scopeVersion=1,
                  tick=4, observedAt="2026-12-19T09:00:00Z", sourceMode="SIMULATION")
    target = dict(serviceId="shop", componentId="worker")
    data["observations"] = [
        dict(**common, kind="queue", evidenceId="q", target=dict(**target, queueId="orders"),
             facts={"blocked": True, "depth": 3}),
        dict(**common, kind="health", evidenceId="h", target=target,
             facts={"available": True, "heartbeat": 4})]
    return AgentInput.model_validate(data)


def test_discriminating_probe_then_repair_proposal():
    assert asyncio.run(plan(request())).command.name == "inspectQueue"
    inp = observed()
    before = inp.model_dump()
    decision = asyncio.run(plan(inp))
    assert decision.command.name == "unblockQueue"
    assert decision.evidence_ids == ["q", "h"]
    assert inp.model_dump() == before
    decision.hypotheses[0].contradicting_evidence_ids.append("invented")
    with pytest.raises(ValueError, match="Unknown evidence"):
        validate({"request": inp, "decision": decision})
    inp.observations.pop()
    probe = asyncio.run(plan(inp)).command
    assert probe.name == "inspectHealth" and probe.target.component_id == "worker"


def test_budget_and_fallback():
    inp = observed()
    inp.planner_mode = "LLM"
    inp.budgets.repairs_used = 2
    decision = asyncio.run(plan(inp))
    assert decision.command.name == "wait"
    assert "FIXTURE fallback" in decision.reason
    inp.budgets.ticks_used = 6
    assert asyncio.run(plan(inp)).command.name == "escalate"


def test_stale_or_unavailable_evidence_never_triggers_repair():
    inp = observed()
    inp.observations[1].source_mode = "UNAVAILABLE"
    assert asyncio.run(plan(inp)).command.name == "inspectHealth"
    inp.observations[0].observed_revision = 1
    assert asyncio.run(plan(inp)).command.name == "inspectQueue"


def test_model_decision_and_invalid_output_fallback(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend.agent import provider

    inp = observed()
    inp.planner_mode = "LLM"
    inp.budgets.model_calls_used = 1
    monkeypatch.setenv("GEMINI_MODEL", "unit-test")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-value")
    response = dict(stepId="generated", runId="r", serviceId="shop",
                    expectedRevision=2, expectedControlEpoch=1, hypotheses=[],
                    evidenceIds=["q"], command={"name": "wait", "ticks": 1},
                    reason="Check the next heartbeat")
    import json
    mock = AsyncMock(return_value=SimpleNamespace(text=json.dumps(response)))
    monkeypatch.setattr(provider, "client", lambda *_: SimpleNamespace(ainvoke=mock))
    assert asyncio.run(plan(inp)).step_id == "generated"
    mock.assert_awaited_once()
    assert "fake-test-value" not in str(mock.await_args)
    for raw in [
        json.dumps(response | {"evidenceIds": ["invented"]}),
        json.dumps(response | {"expectedRevision": 1}),
        json.dumps(response | {"command": {"name": "inspectHealth",
                                          "target": {"serviceId": "shop", "componentId": "fake"}}}),
        '{"stepId":"first","stepId":"second"}',
        "not JSON",
    ]:
        mock.reset_mock()
        mock.return_value = SimpleNamespace(text=raw)
        result = asyncio.run(plan(inp))
        assert result.reason.startswith("FIXTURE fallback")
        mock.assert_awaited_once()


def test_timeout_no_retries(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from backend.agent import provider

    inp = request()
    inp.planner_mode = "LLM"
    monkeypatch.setenv("GEMINI_MODEL", "unit-test")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-value")
    mock = AsyncMock(side_effect=TimeoutError("sensitive upstream detail"))
    monkeypatch.setattr(provider, "client", lambda *_: SimpleNamespace(ainvoke=mock))
    asyncio.run(plan(inp))
    mock.assert_not_awaited()
    inp.budgets.model_calls_used = 1
    result = asyncio.run(plan(inp))
    mock.assert_awaited_once()
    assert result.reason.startswith("FIXTURE fallback")
    assert "sensitive" not in result.reason


def policy_case():
    from backend.contracts.runtime import PolicyContext

    inp = observed()
    d = asyncio.run(plan(inp))
    c = PolicyContext(run_id="r", service_id="shop", revision=2, control_mode="NORMAL",
                      control_epoch=1, observations=inp.observations, budgets=inp.budgets,
                      current_targets=[d.command.target], workflow_id="checkout",
                      component_kinds={"worker": "worker"}, tick=4, scope_version=1,
                      now="2026-12-19T09:00:00Z",
                      capabilities=[dict(commandName="unblockQueue", componentKind="worker",
                                         supportedWorkflowIds=["checkout"], risk="LOW",
                                         requiredEvidenceKinds=["health", "queue"],
                                         preconditionCode="QUEUE_BLOCKED")])
    return d, c


@pytest.mark.parametrize("field,value", [
    ("control_mode", "SAFE"), ("control_mode", "STOP"), ("revision", 3),
    ("control_epoch", 2), ("tick", 5), ("scope_version", 2),
    ("current_targets", []), ("component_kinds", {}), ("workflow_id", "foreign"),
])
def test_policy_fails_closed(field, value):
    from backend.policy import authorize

    d, c = policy_case()
    assert authorize(d, c).allowed
    setattr(c, field, value)
    assert not authorize(d, c).allowed


def test_policy_conflicts_and_missing_evidence():
    from backend.policy import authorize

    d, c = policy_case()
    c.observations.append(c.observations[0].model_copy(
        update={"evidence_id": "conflict", "facts": {"blocked": False}}))
    assert not authorize(d, c).allowed
    c.observations.pop()
    d.evidence_ids.remove("q")
    assert not authorize(d, c).allowed


def test_restricted_approval_binding():
    from backend.contracts.runtime import Approval
    from backend.policy import action_fingerprint, authorize

    d, c = policy_case()
    c.capabilities[0].risk = "RESTRICTED"
    result = authorize(d, c)
    assert result.requires_approval and not result.allowed
    c.approval = Approval(approval_id="a", run_id="r", service_id="shop",
                          action_fingerprint=action_fingerprint(d), expected_revision=2,
                          expected_control_epoch=1, expires_at="2026-12-19T09:01:00Z",
                          status="APPROVED")
    assert authorize(d, c).allowed
    for status in ["DENIED", "CONSUMED", "EXPIRED", "PENDING"]:
        c.approval.status = status
        assert not authorize(d, c).allowed
    c.approval.status = "APPROVED"
    c.now = c.approval.expires_at
    assert not authorize(d, c).allowed
    c.now = "2026-12-19T09:00:00Z"
    c.approval.action_fingerprint = "different"
    assert not authorize(d, c).allowed

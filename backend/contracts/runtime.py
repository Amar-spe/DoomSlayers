"""Public observations, planning and execution contracts for the v4 simulation."""
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from . import (Contract, ControlMode, Counter, ExternalMode, Hypothesis, Id,
               PlannerMode, Refs, Target, Text)

Utc = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z$")]
Risk = Literal["LOW", "RESTRICTED"]
Purpose = Literal["DIAGNOSIS", "POST_REPAIR", "FRESH_JOURNEY", "RECURRENCE"]
SourceMode = Literal["SIMULATION", "LIVE", "FIXTURE", "REPLAY", "UNAVAILABLE"]
RunStatus = Literal["HEALTHY", "DETECTED", "INVESTIGATING", "PLANNING",
                    "AWAITING_APPROVAL", "RECOVERING", "VERIFYING", "WATCHING",
                    "RESOLVED", "PARTIAL", "ESCALATED"]
VerificationStatus = Literal["PASS", "FAIL", "INCONCLUSIVE"]


class ProviderBudget(Contract):
    max_ticks: Counter
    ticks_used: Counter
    max_repairs: Counter
    repairs_used: Counter
    max_model_calls: Counter
    model_calls_used: Counter
    max_diagnostic_steps: Counter
    diagnostic_steps_used: Counter
    max_external_calls: Counter
    external_calls_used: Counter


class ToolDescriptor(Contract):
    name: Id
    description: Text
    target_kinds: Refs
    read_only: bool
    risk: Risk
    service_id: Id


class CapabilityRule(Contract):
    command_name: Id
    component_kind: Id
    supported_workflow_ids: Refs
    risk: Risk
    required_evidence_kinds: Refs
    precondition_code: Id


class Component(Contract):
    component_id: Id
    kind: Id
    dependencies: Refs


class WorkflowDescriptor(Contract):
    workflow_id: Id
    stage_ids: Refs = Field(min_length=1)
    entry_component_id: Id
    deadline_ticks: Counter = Field(gt=0)
    dependencies: dict[Id, Refs] = Field(max_length=32)
    invariant_ids: Refs
    input_fields: Refs
    projection_description: Text

    @model_validator(mode="after")
    def ordered_dependencies(self) -> Self:
        seen = set()
        for stage in self.stage_ids:
            if stage in seen or not seen.issuperset(self.dependencies.get(stage, [])):
                raise ValueError("Duplicate stage or invalid dependency order")
            seen.add(stage)
        if not seen.issuperset(self.dependencies):
            raise ValueError("Unknown stage")
        return self


class ServiceDescriptor(Contract):
    service_id: Id
    display_name: Text
    workflows: list[WorkflowDescriptor] = Field(min_length=1, max_length=16)
    components: list[Component] = Field(min_length=1, max_length=64)
    capabilities: Refs
    categories: Refs
    customer_fields: Refs


class RunContext(Contract):
    run_id: Id
    service_id: Id
    revision: Counter
    control_epoch: Counter
    tick: Counter


# Only structured scalar facts enter planning. New keys require a reviewed schema.
FACT_KEYS = {
    "health": {"status", "heartbeat", "available", "latencyMs"},
    "logs": {"code", "severity", "correlationId", "operationId"},
    "metrics": {"latencyMs", "errors", "completions", "heartbeat"},
    "dependencies": {"dependencyId", "available", "status"},
    "queue": {"depth", "oldestAge", "paused", "blocked", "completions"},
    "operation": {"status", "accepted", "completed", "ageTicks"},
    "projection": {"status", "complete", "version"},
    "effects": {"committed", "duplicateCount", "exactlyOnce"},
    "external": {"status", "validated", "discrepancy"},
    "verification": {"status", "duplicateCount"},
    "policy": {"code", "allowed"},
    "action": {"status", "code"},
}
FLAGS = {"available", "paused", "blocked", "accepted", "completed", "complete",
         "committed", "exactlyOnce", "validated", "discrepancy", "allowed"}
LABELS = {"status", "code", "severity", "correlationId", "operationId", "dependencyId"}


class Observation(Contract):
    evidence_id: Id
    run_id: Id
    service_id: Id
    target: Target
    kind: Literal["health", "logs", "metrics", "dependencies", "queue", "operation",
                  "projection", "effects", "external", "verification", "policy", "action"]
    observed_revision: Counter
    scope_version: Counter
    tick: Counter
    observed_at: Utc
    source_mode: SourceMode
    facts: dict[Id, Id | Counter | bool] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_scope_and_facts(self) -> Self:
        if self.service_id != self.target.service_id:
            raise ValueError("Foreign evidence target")
        for key, value in self.facts.items():
            expected = bool if key in FLAGS else str if key in LABELS else int
            if key not in FACT_KEYS[self.kind] or type(value) is not expected:
                raise ValueError("Unexpected observation fact")
        return self


class AgentInput(Contract):
    run_id: Id
    service: ServiceDescriptor
    workflow_id: Id
    revision: Counter
    control_epoch: Counter
    tick: Counter
    status: RunStatus
    observations: list[Observation] = Field(max_length=128)
    available_tools: list[ToolDescriptor] = Field(max_length=64)
    hypotheses: list[Hypothesis] = Field(max_length=6)
    budgets: ProviderBudget
    prior_incident_summaries: list[Text] | None = Field(None, max_length=4)
    planner_mode: PlannerMode
    external_mode: ExternalMode

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.workflow_id not in {w.workflow_id for w in self.service.workflows}:
            raise ValueError("Unregistered workflow")
        if any(t.service_id != self.service.service_id for t in self.available_tools):
            raise ValueError("Foreign tool")
        seen = set()
        for obs in self.observations:
            if (obs.run_id != self.run_id or obs.service_id != self.service.service_id
                    or obs.observed_revision > self.revision or obs.tick > self.tick
                    or obs.evidence_id in seen):
                raise ValueError("Foreign, future or duplicate evidence")
            seen.add(obs.evidence_id)
        return self


class InvariantCheck(Contract):
    invariant_id: Id
    passed: bool
    evidence_ids: Refs

class PolicyVerdict(Contract):
    allowed: bool
    requires_approval: bool
    code: Text
    reason: Text
    risk: Risk

class Approval(Contract):
    approval_id: Id
    run_id: Id
    service_id: Id
    action_fingerprint: Text
    expected_revision: Counter
    expected_control_epoch: Counter
    expires_at: Utc
    status: Literal["PENDING","APPROVED","DENIED","EXPIRED","CONSUMED"]

class VerifiedPermit(Contract):
    run_id: Id
    service_id: Id
    step_id: Id
    expected_revision: Counter
    expected_control_epoch: Counter
    action_fingerprint: Text
    approval_id: Id | None = None

class ActionResult(Contract):
    action_id: Id
    run_id: Id
    revision: Counter
    status: Literal["SUCCEEDED","REJECTED","FAILED","UNKNOWN"]
    affected_operation_ids: Refs
    evidence_ids: Refs
    error: Text | None = None

class OperationCheck(Contract):
    operation_id: Id
    accepted: bool
    completed: bool
    effects_exactly_once: bool
    projection_complete: bool
    invariants: list[InvariantCheck] = Field(max_length=32)
    evidence_ids: Refs

class VerificationResult(Contract):
    run_id: Id
    revision: Counter
    status: VerificationStatus
    original: list[OperationCheck] = Field(max_length=128)
    fresh: list[OperationCheck] = Field(max_length=128)
    duplicate_count: Counter
    remaining_operation_ids: Refs
    unaffected_check_passed: bool
    external_status: Literal["NOT_REQUESTED","VERIFIED","FIXTURE","INCOMPLETE"]
    evidence_ids: Refs
    reason: Text | None = None


class PolicyContext(Contract):
    run_id: Id
    service_id: Id
    revision: Counter
    control_mode: ControlMode
    control_epoch: Counter
    observations: list[Observation] = Field(max_length=128)
    capabilities: list[CapabilityRule] = Field(max_length=64)
    budgets: ProviderBudget
    current_targets: list[Target] = Field(max_length=128)
    approval: Approval | None = None
    now: Utc

    # Supplied only by the engine from the active registry and durable state.
    workflow_id: Id | None = None
    component_kinds: dict[Id, Id] = Field(default_factory=dict, max_length=64)
    scope_version: Counter | None = None
    tick: Counter | None = None
    external_mode: ExternalMode = "OFF"

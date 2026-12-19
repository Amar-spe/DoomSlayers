from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel

CONTRACT_VERSION = "4.0"
Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
Counter = Annotated[int, Field(ge=0, le=2**53-1)]
Text = Annotated[str, Field(min_length=1, max_length=512)]
Refs = Annotated[list[Id], Field(max_length=32)]
PlannerMode = Literal["LLM", "FIXTURE"]
ExternalMode = Literal["OFF", "LIVE", "FIXTURE"]
ControlMode = Literal["NORMAL", "SAFE", "STOP"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, alias_generator=to_camel,
                              populate_by_name=True, allow_inf_nan=False)


class StartRequest(Contract):
    service_id: Id
    workflow_id: Id
    scenario_id: Id
    request_key: Id
    planner_mode: PlannerMode
    external_mode: ExternalMode


class OperationRequest(Contract):
    run_id: Id
    expected_revision: Counter
    service_id: Id
    workflow_id: Id
    request_key: Id
    input: dict[Id, Text | bool | int | float] = Field(max_length=24)


class Target(Contract):
    service_id: Id
    component_id: Id | None = None
    workflow_id: Id | None = None
    operation_id: Id | None = None
    stage_id: Id | None = None
    queue_id: Id | None = None


class DiagnosticCommand(Contract):
    name: Literal["inspectHealth", "probeEndpoint", "readLogs", "readMetrics",
                  "inspectDependencies", "inspectQueue", "readOperation",
                  "readProjection", "compareEffects"]
    target: Target


class ObserveCommand(Contract):
    name: Literal["observeExternal"]
    target: Target
    purpose: Literal["DIAGNOSIS"]


class RepairCommand(Contract):
    name: Literal["resumeWorker", "restartComponent", "unblockQueue",
                  "replayStage", "refreshProjection", "reconnectDependency"]
    target: Target

    @model_validator(mode="after")
    def check_scope(self):
        required = {
            "replayStage": ("operation_id", "stage_id"),
            "refreshProjection": ("operation_id",),
            "unblockQueue": ("queue_id",),
        }.get(self.name, ("component_id",))
        if not all(getattr(self.target, key) for key in required):
            raise ValueError("Missing repair target")
        return self


class WaitCommand(Contract):
    name: Literal["wait"]
    ticks: int = Field(ge=1, le=1)


class EscalateCommand(Contract):
    name: Literal["escalate"]
    reason: Text


Command = Annotated[DiagnosticCommand | ObserveCommand | RepairCommand |
                    WaitCommand | EscalateCommand, Field(discriminator="name")]


class Hypothesis(Contract):
    hypothesis_id: Id
    summary: Text
    supporting_evidence_ids: Refs
    contradicting_evidence_ids: Refs
    status: Literal["plausible", "weakened", "supported", "unresolved"]


class Decision(Contract):
    step_id: Id
    run_id: Id
    service_id: Id
    expected_revision: Counter
    expected_control_epoch: Counter
    hypotheses: list[Hypothesis] = Field(max_length=6)
    command: Command
    evidence_ids: Refs
    reason: Text

    @model_validator(mode="after")
    def check_service(self):
        target = getattr(self.command, "target", None)
        if target and target.service_id != self.service_id:
            raise ValueError("Cross-service command")
        return self

"""One bounded plan per engine invocation. No mutation tools are bound."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from backend.contracts import Decision, RepairCommand
from backend.contracts.runtime import AgentInput
from . import provider
from .fixture import fixture_plan


class State(TypedDict, total=False):
    request: AgentInput
    decision: Decision
    strict_live: bool


async def propose(state: State):
    inp = state["request"]
    b = inp.budgets
    if (inp.planner_mode == "LLM" and 0 < b.model_calls_used <= b.max_model_calls
            and b.ticks_used < b.max_ticks
            and inp.status in {"DETECTED", "INVESTIGATING", "PLANNING"}):
        if state.get("strict_live"):
            return {"decision": await provider.choose(inp)}
        try:
            decision = await provider.generate(inp)
            return validate({"request": inp, "decision": decision})
        except Exception:
            # Never expose provider errors, credentials or rejected text to the UI.
            pass
    if state.get("strict_live"):
        raise ValueError("Live plan unavailable")
    return {"decision": fixture_plan(state["request"])}


def validate(state: State):
    inp, decision = state["request"], state["decision"]
    known = {o.evidence_id for o in inp.observations}
    refs = set(decision.evidence_ids)
    for hypothesis in decision.hypotheses:
        refs.update(hypothesis.supporting_evidence_ids)
        refs.update(hypothesis.contradicting_evidence_ids)
    if not refs <= known:
        raise ValueError("Unknown evidence")
    if (decision.run_id, decision.service_id, decision.expected_revision,
        decision.expected_control_epoch) != (
            inp.run_id, inp.service.service_id, inp.revision, inp.control_epoch):
        raise ValueError("Scope mismatch")
    if decision.command.name not in {"wait", "escalate", *(t.name for t in inp.available_tools)}:
        raise ValueError("Unavailable command")
    cmd = decision.command
    if hasattr(cmd, "target"):
        target = cmd.target
        if target.workflow_id not in (None, inp.workflow_id):
            raise ValueError("Foreign workflow")
        if target.component_id and target.component_id not in {
                c.component_id for c in inp.service.components}:
            raise ValueError("Unregistered component")
        tool = next(t for t in inp.available_tools if t.name == cmd.name)
        if tool.read_only == isinstance(cmd, RepairCommand):
            raise ValueError("Tool capability mismatch")
        if cmd.name == "observeExternal" and inp.external_mode == "OFF":
            raise ValueError("External observations disabled")
        for field in ("queue_id", "operation_id", "stage_id"):
            value = getattr(target, field)
            if value and not any(getattr(o.target, field) == value for o in inp.observations):
                raise ValueError("Unobserved target")
        if isinstance(cmd, RepairCommand):
            if inp.budgets.repairs_used >= inp.budgets.max_repairs:
                raise ValueError("No repair budget")
            if not any(o.evidence_id in decision.evidence_ids
                       and o.observed_revision == inp.revision
                       and o.source_mode != "UNAVAILABLE"
                       and o.target == target for o in inp.observations):
                raise ValueError("No current target evidence")
    return {"decision": decision}


graph = StateGraph(State)
graph.add_node("propose", propose)
graph.add_node("validate", validate)
graph.add_edge(START, "propose")
graph.add_edge("propose", "validate")
graph.add_edge("validate", END)
pipeline = graph.compile()


async def plan(inp: AgentInput, *, strict_live=False) -> Decision:
    result = await pipeline.ainvoke({"request": inp, "strict_live": strict_live}, config={"recursion_limit": 4})
    return result["decision"]

"""One bounded plan per engine invocation. No mutation tools are bound."""
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from backend.contracts import Decision
from backend.contracts.runtime import AgentInput
from .fixture import fixture_plan


class State(TypedDict, total=False):
    request: AgentInput
    decision: Decision


def propose(state: State):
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
    return {"decision": decision}


graph = StateGraph(State)
graph.add_node("propose", propose)
graph.add_node("validate", validate)
graph.add_edge(START, "propose")
graph.add_edge("propose", "validate")
graph.add_edge("validate", END)
pipeline = graph.compile()


async def plan(inp: AgentInput) -> Decision:
    result = await pipeline.ainvoke({"request": inp}, config={"recursion_limit": 4})
    return result["decision"]

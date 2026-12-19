"""Deterministic diagnostic proposals. No execution or state changes."""
from uuid import uuid4

from backend.contracts import Decision, Hypothesis
from backend.contracts.runtime import AgentInput


def fixture_plan(inp: AgentInput) -> Decision:
    tools = {t.name: t for t in inp.available_tools}
    budget = inp.budgets
    service = inp.service.service_id
    label = "FIXTURE" if inp.planner_mode == "FIXTURE" else "FIXTURE fallback"

    def propose(command, reason, evidence=(), supported=False):
        ids = [o.evidence_id for o in evidence]
        hypotheses = [Hypothesis(
            hypothesis_id="diagnosis", summary=reason,
            supporting_evidence_ids=ids, contradicting_evidence_ids=[],
            status="supported" if supported else "unresolved",
        )] if ids else []
        return Decision(step_id=uuid4().hex, run_id=inp.run_id, service_id=service,
                        expected_revision=inp.revision, expected_control_epoch=inp.control_epoch,
                        hypotheses=hypotheses, command=command, evidence_ids=ids,
                        reason=f"{label}: {reason}")

    def stop(reason):
        return propose({"name": "escalate", "reason": reason}, reason)

    if budget.ticks_used >= budget.max_ticks:
        return stop("Investigation time exhausted")
    if inp.status not in {"DETECTED", "INVESTIGATING", "PLANNING"}:
        return stop("Run is outside the planning phase")

    current = [o for o in inp.observations if o.source_mode == "SIMULATION"
               and o.observed_revision == inp.revision
               and o.target.workflow_id in (None, inp.workflow_id)]
    components = {c.component_id for c in inp.service.components}
    queues = [o for o in current if o.kind == "queue" and o.target.queue_id
              and o.target.component_id in components]
    queue = max(queues, key=lambda o: o.tick, default=None)
    if budget.repairs_used < budget.max_repairs and "refreshProjection" in tools:
        for effect in current:
            if (effect.kind == "effects" and effect.facts.get("committed")
                    and effect.target.operation_id):
                for view in current:
                    if (view.kind == "projection" and view.target == effect.target
                            and view.facts.get("complete") is False):
                        proof = [o for o in inp.observations if o.kind == "external"
                                 and o.source_mode == "LIVE" and o.target == effect.target
                                 and o.observed_revision == inp.revision
                                 and o.facts.get("validated") and o.facts.get("discrepancy")]
                        if inp.external_mode == "LIVE" and not proof:
                            continue
                        return propose({"name": "refreshProjection", "target": effect.target},
                                       "Committed effects missing from customer view",
                                       [effect, view, *proof], True)
    if queue:
        target = queue.target
        health = [o for o in current if o.kind == "health"
                  and o.target.component_id == target.component_id]
        latest = max((o.tick for o in health), default=-1)
        heartbeats = [o for o in health if o.tick == latest]
        blocked = {o.facts.get("blocked") for o in queues
                   if o.target.queue_id == target.queue_id and o.tick == queue.tick}
        if len(blocked) > 1 or len({o.facts.get("available") for o in heartbeats}) > 1:
            return stop("Conflicting current observations require review")
        if (blocked == {False} and queue.facts.get("paused") and queue.facts.get("depth")
                and heartbeats and latest == queue.tick == inp.tick
                and heartbeats[0].facts.get("available") is False
                and heartbeats[0].facts.get("heartbeat", inp.tick) < inp.tick
                and "resumeWorker" in tools and not tools["resumeWorker"].read_only
                and budget.repairs_used < budget.max_repairs):
            return propose({"name": "resumeWorker", "target": target},
                           "Paused queue and missing worker heartbeat",
                           [queue, heartbeats[0]], True)
        if (blocked == {True} and queue.facts.get("depth", 0) > 0
                and heartbeats and latest == queue.tick == inp.tick
                and heartbeats[0].facts.get("available") is True
                and heartbeats[0].facts.get("heartbeat") == inp.tick
                and "unblockQueue" in tools and not tools["unblockQueue"].read_only
                and "queue" in tools["unblockQueue"].target_kinds
                and budget.repairs_used < budget.max_repairs):
            return propose({"name": "unblockQueue", "target": target},
                           "Queue blocked despite current worker heartbeat",
                           [queue, heartbeats[0]], True)

    if budget.diagnostic_steps_used >= budget.max_diagnostic_steps:
        return stop("Diagnostic budget exhausted")
    seen = {o.kind for o in current}
    for name, kind in [("inspectQueue", "queue"), ("inspectHealth", "health"),
                       ("inspectDependencies", "dependencies"), ("readMetrics", "metrics")]:
        if name not in tools or not tools[name].read_only:
            continue
        target = {"serviceId": service}
        if name == "inspectHealth" and queue:
            if any(o.tick == inp.tick for o in health):
                continue
            target["componentId"] = queue.target.component_id
        elif kind in seen:
            continue
        scope = "component" if "componentId" in target else "service"
        if scope not in tools[name].target_kinds:
            continue
        return propose({"name": name, "target": target},
                       f"Check {kind} before proposing a repair", [queue] if queue else [])
    if current:
        return propose({"name": "wait", "ticks": 1}, "Observe next tick before intervention")
    return stop("No relevant observations or permitted probes")

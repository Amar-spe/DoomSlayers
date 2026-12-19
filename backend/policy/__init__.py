"""Pure authorization. The engine must recheck and consume approval atomically."""
from datetime import datetime
import hashlib
import json

from backend.contracts import Decision, RepairCommand
from backend.contracts.runtime import PolicyContext, PolicyVerdict


def action_fingerprint(d: Decision) -> str:
    data = d.model_dump(mode="json", by_alias=True, exclude_none=True,
                        include={"run_id", "service_id", "expected_revision",
                                 "expected_control_epoch", "command"})
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def verdict(code, risk="RESTRICTED"):
    return PolicyVerdict(allowed=code == "ALLOW", requires_approval=code == "APPROVAL_REQUIRED",
                         code=code, reason=code.replace("_", " ").lower(), risk=risk)


def prerequisites(d, ctx, rule):
    target = d.command.target
    relevant = []
    for o in ctx.observations:
        if (o.observed_revision != ctx.revision or o.scope_version != ctx.scope_version
                or o.tick != ctx.tick or o.target.workflow_id not in (None, ctx.workflow_id)):
            continue
        if o.kind in {"projection", "effects", "external"}:
            if not target.operation_id or o.target.operation_id != target.operation_id:
                continue
        elif o.kind in {"health", "queue"}:
            if not target.component_id or o.target.component_id != target.component_id:
                continue
            if o.kind == "queue" and o.target.queue_id != target.queue_id:
                continue
        else:
            continue
        if o.source_mode != ("LIVE" if o.kind == "external" else "SIMULATION"):
            continue
        relevant.append(o)

    if not set(d.evidence_ids) <= {o.evidence_id for o in relevant}:
        return False
    facts = {}
    for obs in relevant:
        if obs.kind in facts and facts[obs.kind] != obs.facts:
            return False
        if obs.evidence_id in d.evidence_ids:
            facts[obs.kind] = obs.facts
    if any(o.kind in facts and facts[o.kind] != o.facts for o in relevant):
        return False
    if not set(rule.required_evidence_kinds) <= facts.keys():
        return False
    health = facts.get("health", {})
    queue = facts.get("queue", {})
    if d.command.name == "unblockQueue":
        return (rule.precondition_code == "QUEUE_BLOCKED" and health.get("available") is True
                and health.get("heartbeat") == ctx.tick and queue.get("blocked") is True
                and queue.get("depth", 0) > 0)
    if d.command.name in {"resumeWorker", "restartComponent"}:
        return (rule.precondition_code == "WORKER_STALLED" and bool(target.queue_id)
                and health.get("available") is False and "heartbeat" in health
                and health["heartbeat"] < ctx.tick and queue.get("paused") is True
                and queue.get("depth", 0) > 0 and queue.get("blocked") is False)
    if d.command.name == "refreshProjection":
        external = facts.get("external", {})
        return (rule.precondition_code == "STALE_PROJECTION"
                and facts.get("effects", {}).get("committed") is True
                and facts.get("projection", {}).get("complete") is False
                and (ctx.external_mode != "LIVE" or (
                    external.get("validated") is True and external.get("discrepancy") is True)))
    return False


def authorize(decision: Decision, context: PolicyContext) -> PolicyVerdict:
    d, c = decision, context
    if (d.run_id, d.service_id, d.expected_revision, d.expected_control_epoch) != (
            c.run_id, c.service_id, c.revision, c.control_epoch):
        return verdict("STALE_SCOPE")
    cmd = d.command
    if cmd.name == "escalate":
        return verdict("ALLOW", "LOW")
    if c.control_mode == "STOP" or c.budgets.ticks_used >= c.budgets.max_ticks:
        return verdict("STOPPED_OR_EXHAUSTED")
    refs = set(d.evidence_ids)
    for h in d.hypotheses:
        refs.update(h.supporting_evidence_ids + h.contradicting_evidence_ids)
    known = {o.evidence_id for o in c.observations}
    if len(known) != len(c.observations) or not refs <= known or any(
            o.run_id != c.run_id or o.service_id != c.service_id for o in c.observations):
        return verdict("INVALID_EVIDENCE")
    if cmd.name == "wait":
        return verdict("ALLOW", "LOW")
    t = cmd.target
    if (t not in c.current_targets or t.service_id != c.service_id or not c.workflow_id
            or t.workflow_id not in (None, c.workflow_id)):
        return verdict("UNKNOWN_TARGET")
    kind = c.component_kinds.get(t.component_id) if t.component_id else "service"
    rules = [r for r in c.capabilities if r.command_name == cmd.name
             and r.component_kind == kind and c.workflow_id in r.supported_workflow_ids]
    if len(rules) != 1:
        return verdict("UNSUPPORTED_CAPABILITY")
    rule = rules[0]
    if isinstance(cmd, RepairCommand):
        if c.control_mode != "NORMAL" or c.budgets.repairs_used >= c.budgets.max_repairs:
            return verdict("REPAIR_DISABLED")
        if c.tick is None or c.scope_version is None or not prerequisites(d, c, rule):
            return verdict("MISSING_PREREQUISITES")
    else:
        if c.budgets.diagnostic_steps_used >= c.budgets.max_diagnostic_steps:
            return verdict("DIAGNOSTICS_EXHAUSTED")
        if cmd.name == "observeExternal" and (c.external_mode == "OFF" or
                c.budgets.external_calls_used >= c.budgets.max_external_calls - 1):
            return verdict("EXTERNAL_UNAVAILABLE")
    if rule.risk == "RESTRICTED":
        a = c.approval
        if a is None:
            return verdict("APPROVAL_REQUIRED")
        try:
            valid_time = datetime.fromisoformat(c.now) < datetime.fromisoformat(a.expires_at)
        except ValueError:
            valid_time = False
        if not valid_time or (a.status, a.run_id, a.service_id, a.expected_revision,
                              a.expected_control_epoch, a.action_fingerprint) != (
                "APPROVED", c.run_id, c.service_id, c.revision, c.control_epoch,
                action_fingerprint(d)):
            return verdict("INVALID_APPROVAL")
    return verdict("ALLOW", rule.risk)

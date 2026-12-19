"""Offline recovery. Authorization and state transitions share the SQLite write gate."""
from datetime import datetime, timezone
import hashlib
import json
from time import time

from backend.contracts import Decision, DiagnosticCommand, RepairCommand, Target
from backend.contracts.runtime import (AgentInput, Approval, CapabilityRule, PolicyContext,
                                       ProviderBudget, ServiceDescriptor, ToolDescriptor)
from backend.db import audit, flow, one, scoped, uid
from backend.engine.monitor import inspect, overdue
from backend.engine.live import calls, finish, reserve, settings
from backend.engine.pipeline import project


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fingerprint(decision):
    data = decision.model_dump(mode="json", by_alias=True, exclude_none=True,
                               include={"run_id", "service_id", "expected_revision",
                                        "expected_control_epoch", "command"})
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def control(store, room, run, mode):
    if mode not in {"NORMAL", "SAFE", "STOP"}:
        raise ValueError("Invalid control")
    with store.write() as db:
        row = scoped(db, room, run)
        if not row["active"] or (row["mode"] == "STOP" and mode == "SAFE"):
            raise ValueError("Explicit resume required")
        db.exec_driver_sql("""UPDATE runs SET mode=?,epoch=epoch+1,revision=revision+1,
                           token=NULL,expires=NULL,status=CASE WHEN status='AWAITING_APPROVAL'
                           THEN 'DETECTED' ELSE status END WHERE id=?""", (mode, run))
        db.exec_driver_sql("""UPDATE approvals SET status='EXPIRED' WHERE run=?
                           AND status IN ('APPROVED','PENDING')""", (run,))
        audit(db, run, "control", mode)


def approval(store, room, run, decision, *, operator, allow, now=None):
    if operator is not True or type(allow) is not bool:
        raise PermissionError("Operator required")
    now = int(time()) if now is None else now
    with store.write() as db:
        row = scoped(db, room, run)
        if row["mode"] != "NORMAL" or row["status"] != "AWAITING_APPROVAL":
            raise ValueError("Inactive approval")
        state = "APPROVED" if allow else "DENIED"
        changed = db.exec_driver_sql("""UPDATE approvals SET status=? WHERE run=? AND fingerprint=?
            AND status='PENDING' AND revision=? AND epoch=? AND expires>?""",
            (state, run, fingerprint(decision), row["revision"], row["epoch"], now)).rowcount
        if changed != 1:
            raise ValueError("Expired or unknown approval")
        if not allow:
            db.exec_driver_sql("UPDATE runs SET active=0,status='ESCALATED' WHERE id=?", (run,))
        audit(db, run, "approval", state)


def budget(row):
    return ProviderBudget(max_ticks=30, ticks_used=row["tick"], max_repairs=2,
                          repairs_used=row["repairs"], max_model_calls=8, model_calls_used=0,
                          max_diagnostic_steps=12, diagnostic_steps_used=row["diagnostics"],
                          max_external_calls=4, external_calls_used=0)


def evidence(db, row):
    service = ServiceDescriptor.model_validate_json(row["descriptor"])
    common = dict(service_id=row["service"], workflow_id=row["workflow"])
    for index, component in enumerate(service.components):
        cid = component.component_id
        target = Target(**common, component_id=cid, queue_id=cid)
        observations = [inspect(db, row, DiagnosticCommand(name=name, target=target))
                        for name in ("inspectHealth", "inspectQueue")]
        if observations[1].facts["depth"] and (observations[1].facts["blocked"]
                                               or not observations[0].facts["available"]):
            return observations
    for op in overdue(db, row):
        target = Target(**common, operation_id=op)
        observations = [inspect(db, row, DiagnosticCommand(name=name, target=target))
                        for name in ("compareEffects", "readProjection")]
        if settings(db, row["id"])["external"] == "LIVE":
            receipt = one(db, """SELECT receipt FROM live_calls WHERE run=? AND revision=?
                          AND purpose='DIAGNOSIS' AND state='FINISHED'""", row["id"], row["revision"])
            if receipt and settings(db, row["id"])["affected"] == op:
                ref = hashlib.sha256(receipt["receipt"].encode()).hexdigest()
                observations.append(observations[0].model_copy(update={
                    "kind": "external", "source_mode": "LIVE", "evidence_id": ref,
                    "facts": {"validated": True, "discrepancy": not observations[1].facts["complete"]}}))
        return observations
    return []


def rules(db, row, observations):
    if not observations:
        return []
    t = observations[0].target
    service = ServiceDescriptor.model_validate_json(row["descriptor"])
    if t.component_id:
        component = next(c for c in service.components if c.component_id == t.component_id)
        restricted = one(db, "SELECT restricted FROM components WHERE run=? AND id=?",
                         row["id"], t.component_id)["restricted"]
        kind = component.kind
        actions = {"resumeWorker": "WORKER_STALLED", "unblockQueue": "QUEUE_BLOCKED"}
    else:
        restricted, kind = False, "service"
        actions = {"refreshProjection": "STALE_PROJECTION"}
    return [CapabilityRule(command_name=name, component_kind=kind,
                           supported_workflow_ids=[row["workflow"]],
                           risk="RESTRICTED" if restricted else "LOW",
                           required_evidence_kinds=[o.kind for o in observations], precondition_code=code)
            for name, code in actions.items() if name in service.capabilities]


async def propose(store, room, run, planner=None):
    if planner is None:
        from backend.agent.planner import plan

        async def planner(inp):
            return await plan(inp, strict_live=inp.planner_mode == "LLM")
    with store.write() as db:
        row = scoped(db, room, run)
        if (not row["active"] or row["status"] != "DETECTED" or row["mode"] != "NORMAL"
                or row["diagnostics"]+2 > 12):
            raise ValueError("Planning disabled")
        obs = evidence(db, row)
        if row["diagnostics"] + len(obs) > 12:
            raise ValueError("Diagnostics exhausted")
        mode = settings(db, run)
        tools = [ToolDescriptor(name=r.command_name, description=r.precondition_code,
                                target_kinds=["queue", "worker", "operation"], read_only=False,
                                risk=r.risk, service_id=row["service"]) for r in rules(db, row, obs)]
        db.exec_driver_sql("UPDATE runs SET diagnostics=diagnostics+? WHERE id=?", (len(obs), run))
        inp = AgentInput(run_id=run, service=ServiceDescriptor.model_validate_json(row["descriptor"]),
                         workflow_id=row["workflow"], revision=row["revision"], control_epoch=row["epoch"],
                         tick=row["tick"], status=row["status"], observations=obs, available_tools=tools,
                         hypotheses=[], budgets=budget(scoped(db, room, run)),
                         planner_mode=mode["planner"], external_mode=mode["external"])
        inp.budgets.external_calls_used = calls(db, run, "olostep")
    if inp.planner_mode != "LLM":
        return await planner(inp)
    inp.budgets.model_calls_used = reserve(store, row, "PLAN")
    try:
        decision = await planner(inp)
    except Exception:
        finish(store, row, "PLAN", False)
        raise ValueError("Gemini unavailable or invalid proposal") from None
    finish(store, row, "PLAN", True)
    return decision


def execute(store, room, run, decision, authorize=None, now=None):
    if authorize is None:
        from backend.policy import authorize
    d = Decision.model_validate(decision.model_dump())
    now = int(time()) if now is None else now
    with store.write() as db:
        row = scoped(db, room, run)
        if (d.run_id, d.service_id, d.expected_revision, d.expected_control_epoch) != (
                run, row["service"], row["revision"], row["epoch"]):
            raise ValueError("Stale or foreign decision")
        if (row["mode"] != "NORMAL" or not row["active"] or row["tick"] >= 30
                or row["status"] not in {"DETECTED", "AWAITING_APPROVAL"}):
            raise ValueError("Execution disabled")
        if d.command.name == "escalate":
            db.exec_driver_sql("UPDATE runs SET active=0,status='ESCALATED' WHERE id=?", (run,))
            audit(db, run, "escalated", d.step_id)
            return "ESCALATED"
        if not isinstance(d.command, RepairCommand) or row["repairs"] >= 2:
            raise ValueError("Unsupported or exhausted")
        obs = evidence(db, row)
        supported = rules(db, row, obs)
        rule = next((r for r in supported if r.command_name == d.command.name), None)
        t = d.command.target
        if not rule or t != obs[0].target or set(d.evidence_ids) != {o.evidence_id for o in obs}:
            raise ValueError("Unverified scope or evidence")
        a, b = (o.facts for o in obs[:2])
        if d.command.name == "resumeWorker":
            ok = not a["available"] and a["heartbeat"] < row["tick"] and b["paused"] and not b["blocked"]
        elif d.command.name == "unblockQueue":
            ok = a["available"] and a["heartbeat"] == row["tick"] and b["blocked"]
        else:
            ok = a["committed"] and not b["complete"]
        if not ok:
            raise ValueError("Precondition failed")
        key = fingerprint(d)
        prior = one(db, """SELECT * FROM approvals WHERE run=? AND fingerprint=?
                    AND revision=? AND epoch=?""", run, key, row["revision"], row["epoch"])
        auth = None
        if prior:
            if prior["status"] != "APPROVED" or prior["expires"] <= now:
                raise ValueError("Approval invalid")
            auth = Approval(approval_id=prior["id"], run_id=run, service_id=row["service"],
                            action_fingerprint=key, expected_revision=row["revision"],
                            expected_control_epoch=row["epoch"], status="APPROVED",
                            expires_at=utc(prior["expires"]))
        context = dict(run_id=run, service_id=row["service"], revision=row["revision"],
                       control_mode=row["mode"], control_epoch=row["epoch"], observations=obs,
                       capabilities=supported, budgets=budget(row), current_targets=[t],
                       approval=auth, now=utc(now), workflow_id=row["workflow"],
                       component_kinds={t.component_id: rule.component_kind} if t.component_id else {},
                       scope_version=row["revision"], tick=row["tick"], external_mode=settings(db, run)["external"])
        context["budgets"].model_calls_used = calls(db, run, "gemini")
        context["budgets"].external_calls_used = calls(db, run, "olostep")
        verdict = authorize(d, PolicyContext(**{k: v for k, v in context.items()
                                                 if k in PolicyContext.model_fields}))
        if rule.risk == "RESTRICTED" and not auth and verdict.requires_approval:
            db.exec_driver_sql("INSERT INTO approvals VALUES(?,?,?,?,?,?,'PENDING')",
                               (uid(), run, key, row["revision"], row["epoch"], now+60))
            db.exec_driver_sql("UPDATE runs SET status='AWAITING_APPROVAL' WHERE id=?", (run,))
            db.exec_driver_sql("INSERT OR REPLACE INTO pending VALUES(?,?)", (run, d.model_dump_json()))
            audit(db, run, "pending", key)
            return "AWAITING_APPROVAL"
        if (not verdict.allowed or verdict.requires_approval or
                (rule.risk == "RESTRICTED" or verdict.risk == "RESTRICTED") and not auth):
            raise PermissionError("Policy rejected")
        if auth:
            db.exec_driver_sql("UPDATE approvals SET status='CONSUMED' WHERE id=?", (auth.approval_id,))
        if t.component_id:
            db.exec_driver_sql("UPDATE components SET stopped=0,blocked=0 WHERE run=? AND id=?",
                               (run, t.component_id))
        elif not project(db, t.operation_id, flow(row).stage_ids):
            raise ValueError("Missing effects")
        db.exec_driver_sql("INSERT INTO actions VALUES(?,?,?)", (run, d.step_id, key))
        db.exec_driver_sql("""UPDATE runs SET repairs=repairs+1,revision=revision+1,status='VERIFYING',
                           token=NULL,expires=NULL WHERE id=?""", (run,))
        audit(db, run, "repaired", key)
        return "VERIFYING"

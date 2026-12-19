"""Trusted, data-only workflow definitions."""
from uuid import uuid4

from backend.contracts.runtime import Component, ServiceDescriptor, WorkflowDescriptor

TEMPLATES = {
    "asynchronous-processing": ("receive", "validate", "process", "publish"),
    "transaction-pipeline": ("accept", "reserve", "commit", "confirm"),
}
CAPABILITIES = ("resumeWorker", "unblockQueue", "refreshProjection")
BUILTINS = (
    ("ticket", "Ticket booking", "book", ("checkout", "issue-ticket", "deliver-receipt"), "event"),
    ("commerce", "E-commerce", "purchase",
     ("checkout", "reserve-inventory", "create-shipment", "display-order"), "item"),
    ("food", "Food delivery", "place-meal",
     ("accept", "notify-restaurant", "assign-delivery", "display-order"), "meal"),
)


def descriptor(service, label, workflow, stages, field, deadline=8,
               capabilities=CAPABILITIES, *, dynamic=False):
    components = []
    for index, stage in enumerate(stages):
        component_id = uuid4().hex if dynamic else f"{service}.{stage}"
        kind = "projection" if index == len(stages)-1 else "worker"
        components.append(Component(
            component_id=component_id, kind=kind,
            dependencies=[components[-1].component_id] if components else [],
        ))
    flow = WorkflowDescriptor(
        workflow_id=workflow, stage_ids=list(stages),
        entry_component_id=components[0].component_id, deadline_ticks=deadline,
        dependencies={s: [prev] for prev, s in zip(stages, stages[1:])},
        invariant_ids=["exactlyOnce", "orderedEffects", "visibleProjection"],
        input_fields=[field], projection_description=stages[-1],
    )
    return ServiceDescriptor(
        service_id=service, display_name=label, workflows=[flow], components=components,
        capabilities=list(capabilities), categories=["workerStopped", "staleProjection"],
        customer_fields=[field, "ref", "status"],
    )

"""In-process registry. Only trusted code may install descriptors."""
from graphlib import TopologicalSorter
from hashlib import sha256
import json
from threading import RLock
from uuid import uuid4

from pydantic import TypeAdapter

from backend.adapters import BUILTINS, CAPABILITIES, TEMPLATES, descriptor
from backend.contracts import Id
from backend.contracts.runtime import ServiceDescriptor

_identifier = TypeAdapter(Id)


def validate(item):
    item = ServiceDescriptor.model_validate(item.model_dump())
    graph = {c.component_id: c.dependencies for c in item.components}
    if not 1 <= len(graph) == len(item.components) <= 12:
        raise ValueError("Invalid component count or duplicate ID")
    if any(set(edges) - graph.keys() for edges in graph.values()):
        raise ValueError("Unknown dependency")
    tuple(TopologicalSorter(graph).static_order())
    if len({w.workflow_id for w in item.workflows}) != len(item.workflows):
        raise ValueError("Duplicate workflow")
    for flow in item.workflows:
        if flow.entry_component_id not in graph or len(flow.stage_ids) > 6:
            raise ValueError("Invalid entry or stage count")
    return item


def _label(value):
    if type(value) is not str or not value.strip() or len(value) > 80 or not value.isprintable():
        raise ValueError("Invalid label")


def _selection(values, allowed):
    if (type(values) is not list or len(values) > len(allowed)
            or any(v not in allowed for v in values) or len(set(values)) != len(values)):
        raise ValueError("Unsupported selection")
    return values


def _build(body):
    template = _identifier.validate_python(body["templateId"])
    if template not in TEMPLATES:
        raise ValueError("Unknown template")
    config = body["config"]
    if type(config) is not dict or not {"workflowLabel"} <= config.keys() <= {
        "workflowLabel", "stages", "deadlineTicks", "enabledCapabilities"
    }:
        raise ValueError("Invalid configuration")
    _label(body["displayName"])
    _label(config["workflowLabel"])
    allowed = TEMPLATES[template]
    stages = _selection(config.get("stages", list(allowed)), allowed)
    if (not stages or stages[0] != allowed[0] or stages[-1] != allowed[-1]
            or stages != sorted(stages, key=allowed.index)):
        raise ValueError("Invalid stage order or endpoints")
    caps = _selection(config.get("enabledCapabilities", list(CAPABILITIES)), CAPABILITIES)
    deadline = config.get("deadlineTicks", 8)
    if type(deadline) is not int or not len(stages) <= deadline <= 30:
        raise ValueError("Invalid deadline")
    return descriptor(uuid4().hex, body["displayName"], uuid4().hex, stages,
                      "file" if template == "asynchronous-processing" else "reference",
                      deadline, caps, dynamic=True)


class Registry:
    def __init__(self):
        self._trusted = {}
        self._instances = {}
        self._requests = {}
        self._lock = RLock()
        for spec in BUILTINS:
            self.install(descriptor(*spec))

    def install(self, item):
        item = validate(item)
        with self._lock:
            if item.service_id in self._trusted or self._instances or len(self._trusted) >= 8:
                raise ValueError("Duplicate or closed catalog")
            self._trusted[item.service_id] = item

    def list(self, room):
        _identifier.validate_python(room)
        with self._lock:
            items = self._trusted | self._instances.get(room, {})
            return [item.model_copy(deep=True) for item in items.values()]

    def get(self, room, service):
        for item in self.list(room):
            if item.service_id == service:
                return item
        raise KeyError(service)

    def register(self, room, body):
        if type(body) is not dict or body.keys() != {
            "templateId", "displayName", "config", "requestKey"
        }:
            raise ValueError("Invalid registration")
        key = (_identifier.validate_python(room), _identifier.validate_python(body["requestKey"]))
        item = validate(_build(body))
        digest = sha256(json.dumps(body, sort_keys=True).encode()).digest()
        with self._lock:
            if key in self._requests:
                prior, service = self._requests[key]
                if prior != digest:
                    raise ValueError("Conflicting request key")
                return self.get(room, service)
            if len(self.list(room)) >= 8:
                raise ValueError("Room full")
            self._instances.setdefault(room, {})[item.service_id] = item
            self._requests[key] = digest, item.service_id
            return item.model_copy(deep=True)

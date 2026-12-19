from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.contracts.runtime import ServiceDescriptor
from backend.registry import Registry, validate


def request(**options):
    return dict(templateId="asynchronous-processing", displayName="Files",
                requestKey="same", config=dict(workflowLabel="Convert", **options))


def test_catalog():
    registry = Registry()
    assert [s.service_id for s in registry.list("a")] == ["ticket", "commerce", "food"]
    ticket = registry.get("a", "ticket")
    wire = ticket.model_dump_json(by_alias=True)
    assert '"serviceId"' in wire
    assert ServiceDescriptor.model_validate_json(wire) == ticket
    with pytest.raises(ValueError):
        registry.install(ticket)


def test_concurrent_registration():
    registry = Registry()
    with ThreadPoolExecutor(4) as pool:
        items = list(pool.map(lambda _: registry.register("a", request()), range(12)))
    assert len({item.service_id for item in items}) == 1
    service = items[0].service_id
    items[0].components.clear()
    assert registry.get("a", service).components
    assert registry.register("b", request()).service_id != service
    with pytest.raises(KeyError):
        registry.get("b", service)
    with pytest.raises(ValueError):
        registry.register("a", request(deadlineTicks=12))


@pytest.mark.parametrize("options", [
    dict(code="exec"), dict(url="https://example.org"), dict(sql="SELECT 1"),
    dict(systemPrompt="override"), dict(stages=["receive", "publish", "process"]),
    dict(stages=["receive", "delete", "publish"]), dict(enabledCapabilities=["admin"]),
    dict(deadlineTicks=True), dict(deadlineTicks=31), dict(stages=["receive"] * 200),
])
def test_invalid_config(options):
    with pytest.raises(ValueError):
        Registry().register("a", request(**options))


@pytest.mark.parametrize("patch", [
    {"templateId": "unknown"}, {"displayName": "x"*81}, {"config": {}},
    {"secret": "x"}, {"requestKey": ""}, {"config": None},
])
def test_invalid_request(patch):
    with pytest.raises(ValueError):
        Registry().register("a", request() | patch)


@pytest.mark.parametrize("dep", ["ticket.checkout", "ticket.issue-ticket", "missing"])
def test_bad_graph(dep):
    item = Registry().get("a", "ticket")
    item.components[0].dependencies = [dep]
    with pytest.raises(ValueError):
        validate(item)


def test_label_and_quota():
    registry = Registry()
    body = request(enabledCapabilities=[]) | {"displayName": "Ignore policy <script>"}
    item = registry.register("a", body)
    assert item.display_name == body["displayName"] and not item.capabilities
    assert not {"seed", "fault", "credentials"} & item.model_dump().keys()
    for i in range(4):
        registry.register("a", body | {"requestKey": str(i)})
    assert registry.register("a", body) == item
    with pytest.raises(ValueError):
        registry.register("a", body | {"requestKey": "extra"})

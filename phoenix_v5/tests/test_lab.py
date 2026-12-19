from time import time
import pytest
from fastapi.testclient import TestClient
from phoenix_v5.app import app


@pytest.fixture
def lab(tmp_path, monkeypatch):
    for key in ["PHOENIX_SIM_DB", "PUBLIC_ORIGIN", "PHOENIX_LIVE"]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("V5_SIM_DB", str(tmp_path / "lab.sqlite"))
    monkeypatch.setenv("V5_SESSION_DB", str(tmp_path / "sessions.sqlite"))
    with TestClient(app, headers={"origin": "http://127.0.0.1:8000"}) as client:
        app.state.engine.scheduler.pause()
        assert client.post("/api/session", json={}).status_code == 200
        yield client


def launch(client, **extra):
    response = client.post("/v5/start", json={"requestKey": "demo", **extra})
    assert response.status_code == 200, response.text
    return response.json()["runId"]


def advance(client, count, offset=0):
    bridge = app.state.engine
    for tick in range(offset, offset+count):
        lease = bridge.store.claim(int(time())+tick)
        if lease:
            client.portal.call(bridge.tick, *lease)


def test_detect_and_recover(lab):
    run = launch(lab)
    assert launch(lab) == run
    url = "/v5/state/"+run
    advance(lab, 4)
    data = lab.get(url).json()
    assert all(o["paid"] for o in data["orders"]) and not data["ghosts"]
    advance(lab, 4, 4)
    assert lab.get(url).json()["ghosts"] == 4
    advance(lab, 22, 8)
    result = lab.get(url).json()
    assert result["status"] == "RESOLVED" and result["ghosts"] == 0
    assert all(o["status"] == "DELIVERED" for o in result["orders"])
    lab.post("/api/session", json={})
    assert lab.get(url).status_code == 404

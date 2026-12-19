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


def test_guest_denied(lab):
    assert lab.post("/v5/start", json={"requestKey":"x", "externalMode":"LIVE"}).status_code == 403


@pytest.mark.parametrize("mismatch", [False, True])
def test_witness(lab, monkeypatch, mismatch):
    import httpx
    import json
    import re
    from html import unescape

    monkeypatch.setenv("PHOENIX_LIVE", "1")
    monkeypatch.setenv("PRESENTER_SECRET", "fixture")
    monkeypatch.setenv("OLOSTEP_API_KEY", "mock-value")
    monkeypatch.setenv("PHOENIX_PROOF_ORIGIN", "https://proof.example.org")
    monkeypatch.setenv("V5_SECOND_COUNTRY", "IN")
    lab.post("/api/session", json={"presenterId":"presenter","credential":"fixture"})
    monkeypatch.setenv("GEMINI_API_KEY", "mock-value")
    urls = []
    plans = []
    real = httpx.AsyncClient.send

    async def fake(client, request, **kwargs):
        if request.url.host == "proof.example.org":
            return await real(client, request, **kwargs)
        if request.url.host == "generativelanguage.googleapis.com":
            plans.append(request.url.host)
            return httpx.Response(200, request=request, json={"candidates":[{"content":{"parts":[{"text":"unblockQueue"}]}}]})
        assert request.url.host == "api.olostep.com"
        payload = json.loads(request.content)
        urls.append(payload["url_to_scrape"])
        assert "screenshot" in payload["formats"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as reader:
            page = await reader.get(urls[-1])
        assert page.status_code == 200
        text = unescape(re.sub("<[^>]+>", " ", page.text))
        if mismatch and len(urls)==3:
            text = text.replace("Available", "Processing")
        return httpx.Response(200, request=request, json={"id": "receipt"+str(len(urls)),
            "result": {"markdown_content": text, "screenshot_hosted_url":"https://cdn.olostep.com/sample"}})

    monkeypatch.setattr(httpx.AsyncClient, "send", fake)
    run = launch(lab, externalMode="LIVE", plannerMode="LLM")
    advance(lab, 30)
    result = lab.get("/v5/state/"+run).json()
    assert result["status"] == ("PARTIAL" if mismatch else "RESOLVED")
    assert len(plans) == 1 and result["proposal"] == "unblockQueue"
    assert len(urls)==(3 if mismatch else 4)
    assert result["evidence"][0]["ticket"]=="Processing"
    assert result["evidence"][1]["ticket"]=="Available"
    assert all(lab.get(httpx.URL(url).path).status_code==404 for url in urls)


def test_no_recharge_even_if_effect_is_missing(lab):
    run = launch(lab)
    url = "/v5/replay/"+run
    assert lab.post(url,json={"requestKey":"before"}).status_code == 409
    advance(lab, 4)
    before = lab.post(url,json={"requestKey":"retry"}).json()
    assert before["amount"]==20000 and before["prevented"]==1
    assert lab.post(url,json={"requestKey":"retry"}).json()==before
    with app.state.engine.store.write() as db:
        db.exec_driver_sql("DELETE FROM effects WHERE stage='checkout'")
    again = lab.post(url,json={"requestKey":"retry2"}).json()
    assert again["prevented"]==2 and again["amount"]==20000
    with app.state.engine.store.engine.connect() as db:
        assert not db.exec_driver_sql("SELECT 1 FROM effects WHERE stage='checkout'").first()
    lab.post("/api/session",json={})
    assert lab.post(url,json={"requestKey":"other"}).status_code==404


def test_impact_excludes_fresh_charges(lab):
    run = launch(lab)
    url = "/v5/state/"+run
    advance(lab, 8)
    stats = lab.get(url).json()["impact"]
    assert stats["affected"] == 4 and stats["atRisk"] == stats["initialValue"] == 20000
    assert stats["oldest"] == 8 and stats["recoveryTicks"] is None
    advance(lab, 22, 8)
    data = lab.get(url).json()
    stats = data["impact"]
    assert stats["fresh"] == 3 and data["payments"]["charges"] == 4
    assert stats["restoredValue"] == 20000 and stats["atRisk"] == 0
    assert stats["restored"] == 4 and stats["recoveryTicks"] == data["tick"]-8

@pytest.mark.parametrize("fault", ["blind", "staleProjection", "workerStopped", "missingEffect"])
def test_challenge(lab, fault):
    run = launch(lab, scenario=fault)
    assert launch(lab, scenario=fault) == run
    assert lab.post("/v5/start", json={"requestKey":"demo"}).status_code == 409
    url = "/v5/state/"+run
    assert lab.get(url).json()["reveal"] is None
    advance(lab, 35)
    state = lab.get(url).json()
    assert state["reveal"] and (fault == "blind" or state["reveal"] == fault)
    assert state["status"] == ("ESCALATED" if state["reveal"] == "missingEffect" else "RESOLVED")

@pytest.mark.parametrize("fault", ["queueBlocked", "missingEffect"])
def test_receipt(lab, fault):
    url = "/v5/receipt/"+launch(lab, scenario=fault)
    assert lab.get(url).status_code == 409
    advance(lab, 32)
    response = lab.get(url)
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["report"]["auditValid"] and data["report"]["timeline"]
    assert data["report"]["proposedAction"] == ("unblockQueue" if fault == "queueBlocked" else "wait")
    assert data["status"] == ("RESOLVED" if fault == "queueBlocked" else "ESCALATED")
    lab.post("/api/session", json={})
    assert lab.get(url).status_code == 404

@pytest.mark.parametrize("fault", ["queueBlocked", "workerStopped", "staleProjection", "missingEffect"])
def test_comparison(lab, fault):
    run = launch(lab, scenario=fault)
    url = "/v5/benchmark/"+run
    assert lab.post(url, json={}).status_code == 409
    advance(lab, 32)
    result = lab.post(url, json={}).json()
    assert result == lab.post(url, json={}).json()
    assert result["phoenix"]["verified"] == (fault != "missingEffect")
    assert bool(result["heartbeat"]["detectedTick"]) == (fault == "workerStopped")
    assert not result["phoenix"]["duplicates"]
    lab.post("/api/session", json={})
    assert lab.post(url, json={}).status_code == 404

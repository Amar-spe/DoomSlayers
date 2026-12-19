import re
import threading
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from phoenix_v5.app import app
from phoenix_v6 import routes
from phoenix_v6.recovery import Lab, policy


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("V5_SIM_DB", str(tmp_path / "lab.sqlite"))
    monkeypatch.setenv("V5_SESSION_DB", str(tmp_path / "sessions.sqlite"))
    monkeypatch.delenv("PUBLIC_ORIGIN", raising=False)
    monkeypatch.setenv("PHOENIX_LIVE", "0")
    with TestClient(app, headers={"origin": "http://127.0.0.1:8000"}) as api:
        yield api


def test_public_boundary(client, monkeypatch):
    for path in ("/docs", "/redoc", "/openapi.json", "/v5/assets/index.html"):
        assert client.get(path).status_code == 404
    assert client.get("/v5/assets/style.css").status_code == 200
    assert client.get("/v5/assets/lab.js").status_code == 401
    for path in ("/proof/missing", "/v6/shop/missing"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "noindex" in response.headers["x-robots-tag"]
    assert client.post("/api/session", json={}).status_code == 200
    script = client.get("/v5/assets/lab.js")
    assert script.status_code == 200
    assert script.headers["x-content-type-options"] == "nosniff"
    assert client.post("/api/logout", json={}).status_code == 200
    assert client.get("/v5/assets/lab.js").status_code == 401

    lab = SimpleNamespace(checkout=lambda ref: True)
    monkeypatch.setattr(routes, "shop", lambda room: lab)
    for i in range(61):
        result = client.post("/v6/shop/demo", json={"ref": "a" * 32})
        assert result.status_code == (200 if i < 60 else 429)


def test_gates(client):
    assert client.get("/v6/state").status_code == 401
    client.post("/api/session", json={})
    assert client.post("/v6/start", json={"ai": True}).status_code == 403
    assert client.post("/v6/start", json={"external": True}).status_code == 403
    assert client.post("/v6/fault/pause", json={}).status_code == 404
    assert (
        client.post(
            "/v6/start", json={}, headers={"origin": "https://invalid.example"}
        ).status_code
        == 403
    )
    assert client.get("/v6/qr").status_code == 404
    assert client.get("/v6/shop/no").status_code == 404


@pytest.mark.parametrize("bad", ["proposal", "external", "none"])
def test_live_controls(client, monkeypatch, bad):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setenv("OLOSTEP_API_KEY", "fake")
    monkeypatch.setenv("PHOENIX_PROOF_ORIGIN", "https://proof.example.org")
    monkeypatch.setenv("V5_SECOND_COUNTRY", "IN")
    lab = Lab.__new__(Lab)
    lab.ai = lab.external = True
    lab.evidence, lab.events, lab.proofs = [], [], {}
    lab.hidden = "blind"
    lab.fresh = lab.started = 0
    lab.stop = threading.Event()
    lab.lock = threading.RLock()
    lab.r = SimpleNamespace(exists=lambda key: False)
    lab.key = "local"
    lab.order = lambda ref: {"paid": 1}
    actions = []
    lab.cached = lambda ref: bool(actions)
    lab.repair = actions.append
    lab.pending = lambda: 0
    lab.rows = list
    lab.event = lambda message: None
    facts = {
        "paymentConfirmed": True,
        "visible": False,
        "issued": True,
        "backlog": 0,
        "responseSlow": False,
        "apiError": False,
    }
    ok = {**facts, "visible": True}
    lab.facts = lambda *a: facts
    lab.read = lambda page: ok
    lab.journey = lambda page: ("bb000000", ok)
    lab.stop.wait = lambda delay: False
    routes.labs["fixture"] = lab
    urls = []

    async def send(self, request, **kwargs):
        req = request
        if req.url.host == "generativelanguage.googleapis.com":
            command = "restartWorker" if bad == "proposal" else "refreshCache"
            assert b"blind" not in req.content
            return httpx.Response(
                200,
                request=req,
                json={"candidates": [{"content": {"parts": [{"text": command}]}}]},
            )
        assert req.url.host == "api.olostep.com"
        import json

        url = json.loads(req.content)["url_to_scrape"]
        urls.append(url)
        result = client.get(url.replace("https://proof.example.org", ""))
        assert result.status_code == 200
        text = re.sub("<[^>]+>", " ", result.text)
        if bad == "external" and actions:
            text = text.replace("Available", "Processing")
        return httpx.Response(
            200,
            request=req,
            json={
                "id": "sample" + str(len(urls)),
                "result": {"markdown_content": text},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    try:
        if bad == "external":
            with pytest.raises(ValueError, match="mismatch"):
                lab.recover(SimpleNamespace(reload=lambda: None), "aa000000", facts)
            assert lab.state != "Resolved"
        else:
            lab.recover(SimpleNamespace(reload=lambda: None), "aa000000", facts)
            assert lab.state == ("Escalated" if bad == "proposal" else "Resolved")
        assert actions == ([] if bad == "proposal" else ["refreshCache"])
        assert len(urls) == {"proposal": 1, "external": 2, "none": 4}[bad]
        assert not lab.proofs
        assert (
            client.get(urls[0].replace("https://proof.example.org", "")).status_code
            == 404
        )
    finally:
        routes.labs.pop("fixture")


def test_payment_overrides_every_other_action():
    assert (
        policy({"paymentConfirmed": False, "apiError": True, "backlog": 8})
        == "escalate"
    )

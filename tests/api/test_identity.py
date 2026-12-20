import pytest
from fastapi.testclient import TestClient
from google.oauth2 import id_token
from phoenix_v5.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("V5_SIM_DB", str(tmp_path/"sim.sqlite"))
    monkeypatch.setenv("V5_SESSION_DB", str(tmp_path/"auth.sqlite"))
    monkeypatch.setenv("PRESENTER_SECRET","demo-only")
    monkeypatch.setenv("PRESENTER_ID","judge")
    monkeypatch.setenv("GOOGLE_CLIENT_ID","demo.apps.googleusercontent.com")
    monkeypatch.delenv("PUBLIC_ORIGIN",raising=False)
    with TestClient(app, headers={"Origin":"http://localhost:8000"}, follow_redirects=False) as api:
        yield api


def test_routes_and_logout(client):
    for path in ("/v5","/v6"):
        assert client.get(path).status_code == 307
    for body in [{"credential":"demo-only"},{"presenterId":"other","credential":"demo-only"},
                 {"presenterId":"judge","credential":"incorrect"}]:
        assert client.post("/api/session",json=body).status_code==403
    login=client.post("/api/session",json={"presenterId":"judge","credential":"demo-only"})
    assert login.json()["presenter"]
    for path in ("/v5","/v6"):
        assert client.get(path).status_code==200
    client.post("/api/logout",json={})
    assert client.get("/api/session").status_code==401
    assert client.post("/api/session",json={}).json()["method"]=="Guest"


def test_google_is_not_presenter(client, monkeypatch):
    def verify(token, request, audience):
        assert audience=="demo.apps.googleusercontent.com"
        if token=="invalid-token":
            raise ValueError()
        return {"sub":"synthetic", "email_verified":token=="valid-token", "presenter":True}
    monkeypatch.setattr(id_token,"verify_oauth2_token",verify)
    for value in ["invalid-token","unverified-token"]:
        assert client.post("/api/auth/google",json={"token":value}).status_code==403
    response=client.post("/api/auth/google",json={"token":"valid-token"})
    assert response.json()["presenter"] is False
    assert client.get("/api/session").json()["method"]=="Google"
    assert client.post("/v6/start",json={"ai":True}).status_code==403


def test_remove_custom_service(client):
    assert client.post("/api/session", json={}).is_success
    assert not any(s["removable"] for s in client.get("/api/services").json())
    assert client.post("/api/services/ticket/remove", json={}).status_code == 404
    registration = dict(templateId="transaction-pipeline", displayName="Parcel tracking",
                        config={"workflowLabel": "Track parcel"}, requestKey="custom")
    item = client.post("/api/services", json=registration).json()["service"]
    path = f"/api/services/{item['serviceId']}/remove"
    assert client.post(path, json={}, headers={"Origin": "https://invalid.example"}).status_code == 403
    owner = client.cookies["phoenix_session"]
    client.cookies.clear()
    assert client.post(path, json={}).status_code == 401
    client.post("/api/session", json={})
    assert client.post(path, json={}).status_code == 404
    client.cookies.clear()
    client.cookies.set("phoenix_session", owner)
    assert client.get("/api/services").json()[-1]["removable"]
    assert client.post(path, json={}).is_success
    assert len(client.get("/api/services").json()) == 3
    assert client.post(path, json={}).status_code == 404


def test_remove_preserves_history(client):
    client.post("/api/session", json={})
    registration = dict(templateId="transaction-pipeline", displayName="Parcel tracking",
                        config={"workflowLabel": "Track parcel"}, requestKey="custom")
    item = client.post("/api/services", json=registration).json()["service"]
    path = f"/api/services/{item['serviceId']}/remove"
    start = dict(serviceId=item["serviceId"], workflowId=item["workflows"][0]["workflowId"],
                 scenarioId="queueBlocked", requestKey="start", plannerMode="FIXTURE", externalMode="OFF")
    app.state.engine.scheduler.pause()
    run = client.post("/api/start", json=start).json()["runId"]
    assert client.post(path, json={}).status_code == 409
    with app.state.engine.store.write() as db:
        db.exec_driver_sql("UPDATE runs SET active=0,status='ESCALATED' WHERE id=?", (run,))
    assert client.post(path, json={}).is_success
    state = client.get("/api/state", params={"runId": run}).json()
    assert state["runService"]["displayName"] == "Parcel tracking"
    assert state["runs"][0]["displayName"] == "Parcel tracking"
    assert client.post("/api/start", json={**start, "requestKey": "next"}).status_code == 409

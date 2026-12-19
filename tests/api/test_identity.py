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

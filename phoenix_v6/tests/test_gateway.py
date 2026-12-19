from fastapi.testclient import TestClient

from phoenix_v6.live_check import gateway


def test_gateway_rejects_everything_except_proof_reads():
    client = TestClient(gateway)
    for path in [
        "/",
        "/docs",
        "/openapi.json",
        "/api/session",
        "/v6",
        "/v5",
        "/v6/state",
        "/proof/nonsense",
        "/proof/" + "a" * 43,
        "/proof/../api/session",
    ]:
        assert client.get(path).status_code == 404
    assert client.post("/proof/" + "a" * 43).status_code == 405


def test_provider_with_running_browser_loop():
    import asyncio

    from phoenix_v6.recovery import provider_call

    async def observe():
        return "Available"

    async def browser():
        return provider_call(observe)

    assert asyncio.run(browser()) == "Available"

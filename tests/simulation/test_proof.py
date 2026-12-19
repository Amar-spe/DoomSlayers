import asyncio
from dataclasses import replace

import httpx
import pytest

from backend.db import Store
from backend.engine.pipeline import seed
from backend.integrations.olostep import ProofClient, snapshot


def test_proof(tmp_path):
    store = Store(tmp_path / "state")
    run = store.start("r", store.services("r")[0], "book")
    op = seed(store, "r", run, 1)[0]
    proof = snapshot(store, "r", run, op)
    assert proof.token not in repr(proof)
    with pytest.raises(KeyError):
        snapshot(store, "other", run, op)
    with pytest.raises(KeyError):
        replace(proof, expires=0).render(proof.token)
    with pytest.raises(ValueError):
        ProofClient("http://example.org", None)

    async def run_test():
        def handler(request):
            assert str(request.url) == "https://api.olostep.com/v1/scrapes"
            return httpx.Response(200, json={"id": "receipt1",
                                  "result": {"markdown_content": proof.marker}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = ProofClient("https://example.org", client)
            with pytest.raises(PermissionError):
                await provider.observe(proof, presenter=False, reserved=True, key="fixture")
            receipt = await provider.observe(proof, presenter=True, reserved=True, key="fixture")
            assert receipt["receiptId"] == "receipt1"
            assert await provider.observe(snapshot(store, "r", run, op), presenter=True,
                                          reserved=True, key="fixture") is None
    asyncio.run(run_test())

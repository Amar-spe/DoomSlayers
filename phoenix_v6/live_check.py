"""One explicit, bounded presenter recovery. No public console or automatic retries."""

import argparse
import os
import re
import secrets
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException

from .routes import evidence
from .sandbox import connect

gateway = FastAPI(
    docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
)
LOCAL = "http://127.0.0.1:8063"


@gateway.get("/proof/{token}")
async def page(token: str):
    if not re.fullmatch("[A-Za-z0-9_-]{43}", token):
        raise HTTPException(404)
    return await evidence(token)


@contextmanager
def serve(app, port):
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            access_log=False,
            proxy_headers=False,
            log_level="critical",
            ws="none",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("listener unavailable")
        yield
    finally:
        server.should_exit = True
        thread.join(15)


def configure(external, directory):
    allowed = {
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "OLOSTEP_API_KEY",
        "PHOENIX_PROOF_ORIGIN",
    }
    for line in Path(".env.live").read_text(encoding="utf-8-sig").splitlines():
        key, _, value = line.partition("=")
        if key.strip() in allowed and value.strip():
            os.environ[key.strip()] = value.strip().strip("\"'")
    if not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("Missing Gemini credential")
    if external and (
        not os.getenv("OLOSTEP_API_KEY")
        or not re.fullmatch(
            r"https://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
            os.getenv("PHOENIX_PROOF_ORIGIN", ""),
        )
    ):
        raise RuntimeError("Missing Olostep credential or HTTPS origin")
    os.environ.update(
        PHOENIX_LIVE="1",
        PRESENTER_SECRET=secrets.token_urlsafe(32),
        PUBLIC_ORIGIN=LOCAL,
        PHOENIX_LOCAL_PORT="8063",
        V5_SECOND_COUNTRY="",
        V5_SIM_DB=str(directory / "sim.sqlite"),
        V5_SESSION_DB=str(directory / "session.sqlite"),
        PHOENIX_TICKET_DB=str(directory / "tickets.sqlite"),
    )


def run(client, external):
    def post(url, **body):
        return client.post(url, json=body).raise_for_status().json()

    caps = post("/api/session", presenterId=os.getenv("PRESENTER_ID","presenter"), credential=os.environ["PRESENTER_SECRET"])["providers"]
    if not caps["gemini"] or (external and not caps["olostep"]):
        raise RuntimeError("Presenter configuration missing")
    post("/v6/start", ai=True, external=external)
    try:
        triggered = False
        for _ in range(225):
            time.sleep(2)
            state = client.get("/v6/state").raise_for_status().json()
            if state["canInject"] and not triggered:
                post("/v6/fault/freeze")
                triggered = True
            if state["status"] in ("Incomplete", "Resolved", "Escalated", "Expired"):
                break
        action = (state["case"] or {}).get("proposal")
        proof = state["evidence"]
        print(
            "Status",
            state["status"],
            "proposal",
            action,
            "fresh",
            state["fresh"],
            "backlog",
            state["backlog"],
            "observations",
            len(proof),
        )
        for entry in proof:
            print(
                entry["purpose"],
                entry["source"],
                entry["ticket"],
                entry.get("latencyMs"),
            )
        if not (
            triggered
            and state["ai"]
            and state["status"] == "Resolved"
            and action == "refreshCache"
            and state["fresh"] == 3
            and state["backlog"] == 0
            and [p["ticket"] for p in proof] == ["Processing", "Available", "Available"]
            and proof[0]["reference"] == proof[1]["reference"] != proof[2]["reference"]
        ):
            print(
                [
                    e["text"]
                    for e in state["events"]
                    if "failed" in e["text"] or "stopped" in e["text"]
                ]
            )
            raise RuntimeError("Recovery unverified")
        if external and (
            not all(p["source"] == "Olostep" for p in proof)
            or len({p["receiptId"] for p in proof}) != 3
        ):
            raise RuntimeError("Receipts incomplete")
    finally:
        post("/v6/close")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", choices=["gemini", "both"], required=True)
    external = parser.parse_args().live == "both"
    from backend.main import production_app

    connect().ping()
    with tempfile.TemporaryDirectory() as tmp:
        configure(external, Path(tmp))
        with (
            serve(production_app(), 8063),
            serve(gateway, 8064),
            httpx.Client(
                base_url=LOCAL, headers={"Origin": LOCAL}, trust_env=False, timeout=15
            ) as client,
        ):
            run(client, external)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - never print provider payloads or secrets
        raise SystemExit("Live check stopped: " + type(exc).__name__) from None

import os
import logging
from fastapi import HTTPException
from fastapi.responses import HTMLResponse

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders

from backend.api.operator import router
from backend.contracts import CONTRACT_VERSION


class Boundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def private(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["cache-control"] = "no-store"
                headers.setdefault("referrer-policy", "no-referrer")
                headers["x-content-type-options"] = "nosniff"
                headers["x-frame-options"] = "DENY"
                headers["content-security-policy"] = "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
                if scope["path"].startswith(("/proof/", "/v6/shop/")):
                    headers["x-robots-tag"] = "noindex, nofollow"
            await send(message)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, private)

        if scope["method"] != "POST":
            return await self.app(scope, receive, private)
        headers = Headers(scope=scope)
        configured = os.getenv("PUBLIC_ORIGIN")
        local = {f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in (5173, 8000)}
        port = os.getenv("PHOENIX_LOCAL_PORT", "")
        if configured and port.isascii() and port.isdigit() and len(port) <= 5 and 1 <= int(port) <= 65535:
            local.add(f"http://127.0.0.1:{int(port)}")
            local.add(f"http://localhost:{int(port)}")
        origin = headers.get("origin", "")
        if (len(headers.getlist("origin")) != 1 or (configured and origin != configured)
                or not (origin in local or (origin == configured and origin.startswith("https://")))):
            return await reject(403, "Origin rejected")
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(body) + len(chunk) > 16384:
                return await reject(413, "Payload too large")
            body.extend(chunk)
            if not event.get("more_body"):
                break
        if body and headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return await reject(415, "JSON required")

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            data, body = bytes(body), None
            return {"type": "http.request", "body": data, "more_body": False}

        await self.app(scope, replay, private)


from backend.engine.offline import create_app

app = FastAPI(title="Phoenix AI", version=CONTRACT_VERSION,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(Boundary)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid request"}, status_code=422)


class ProofLogFilter(logging.Filter):
    def filter(self, record):
        return "/proof/" not in record.getMessage()


logging.getLogger("uvicorn.access").addFilter(ProofLogFilter())


@app.get("/proof/{token}", include_in_schema=False)
async def proof_page(token: str):
    engine = getattr(app.state, "engine", None)
    page = engine.runtime.proofs.pages.get(token) if engine else None
    if page is None:
        raise HTTPException(404)
    try:
        return HTMLResponse(page.render(token), headers={"Cache-Control": "no-store",
                            "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})
    except KeyError:
        raise HTTPException(404) from None


@app.get("/api/health")
def health():
    return {"contractVersion": CONTRACT_VERSION, "api": "ready", "engine": "ready" if hasattr(app.state, "engine") else "unavailable"}


# Install the verified offline runtime once, with a single scheduler.
create_app()


def console_app():
    """Serve the built React application and the API from one origin."""
    from pathlib import Path
    from fastapi.staticfiles import StaticFiles

    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise RuntimeError("Build the frontend first with npm --prefix frontend run build")
    app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
    return app


def production_app():
    from phoenix_v5.app import app as integrated
    return integrated

"""The judge controls only their own sandbox. The shop link grants sandbox checkout only."""

import asyncio
import io
import os
import re
import secrets
import threading
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import Field

from backend.api.routes import session
from backend.contracts import Contract
from backend.engine.live import capabilities
from backend.main import proof_page
from phoenix_v5.witness import Page

router = APIRouter()
ROOT = Path(__file__).parent
labs = {}
guard = threading.Lock()
FINAL = {"Escalated", "Incomplete", "Resolved", "Expired"}


class Options(Contract):
    ai: bool = False
    external: bool = False


class Checkout(Contract):
    ref: str = Field(pattern=r"^[0-9a-f]{32}$")


def shutdown():
    for lab in list(labs.values()):
        try:
            lab.close()
        except Exception:
            continue
    labs.clear()


@contextmanager
def redis_guard():
    from redis.exceptions import RedisError

    try:
        yield
    except RedisError:
        raise HTTPException(503, "Redis unavailable") from None


def limit_shop_read(req, room):
    host = req.client.host if req.client else "local"
    req.app.state.sessions.count(f"{room}:{host}", "shop_read", 120)


def shop(room):
    lab = next((l for l in list(labs.values()) if l.room == room), None)
    if not lab or lab.stop.is_set():
        raise HTTPException(404, "Concert closed")
    with redis_guard():
        if not lab.r.exists(lab.key + "open"):
            raise HTTPException(404, "Concert closed")
    return lab


def own(req):
    lab = labs.get(session(req).room)
    if not lab:
        raise HTTPException(404, "No active concert")
    return lab


def proof(lab, ref, marker=None):
    row = lab.order(ref)
    if not row:
        raise HTTPException(404)
    return Page(
        payment="Paid" if row["paid"] else "Pending",
        ticket="Available"
        if lab.cached(ref) and not lab.r.exists(lab.key + "hide")
        else "Processing",
        reference=ref[:8],
        marker=marker or "PHX" + secrets.token_hex(18),
        expires=monotonic() + 135,
    )


@router.get("/proof/{token}")
async def evidence(token: str):
    for lab in list(labs.values()):
        pair = lab.proofs.get(token)
        if pair:
            view, ref = pair
            if lab.stop.is_set() or monotonic() >= view.expires:
                raise HTTPException(404)
            actual = proof(lab, ref, view.marker)
            if (actual.ticket, actual.payment) != (view.ticket, view.payment):
                raise HTTPException(409)
            try:
                return HTMLResponse(
                    view.render(token),
                    headers={
                        "Referrer-Policy": "no-referrer",
                        "X-Robots-Tag": "noindex",
                    },
                )
            except KeyError:
                raise HTTPException(404) from None
    return await proof_page(token)


@router.get("/v6")
def dashboard(req: Request):
    if not req.app.state.sessions.lookup(req.cookies.get("phoenix_session", "")):
        return RedirectResponse("/")
    return FileResponse(ROOT / "index.html")


@router.post("/v6/start")
def start(req: Request, body: Options):
    user = session(req)
    req.app.state.sessions.count(user.room, "v6_start", 4)
    caps = capabilities(user.presenter)
    if (body.ai and not caps["gemini"]) or (body.external and not caps["olostep"]):
        raise HTTPException(403, "Live provider unavailable")
    try:
        port = int(os.getenv("PHOENIX_LOCAL_PORT", "8000"))
        limit = int(os.getenv("PHOENIX_CONCERT_LIMIT", "3"))
    except ValueError:
        raise HTTPException(503, "Invalid server configuration") from None
    if limit <= 1 and not user.presenter:
        raise HTTPException(403, "Presenter session required for single-sandbox mode")
    origin = "http://127.0.0.1:" + str(port)
    configured = os.getenv("PUBLIC_ORIGIN", "")
    if configured.startswith("https://") or re.fullmatch(
        r"http://(?:localhost|127\.0\.0\.1):[0-9]{1,5}", configured
    ):
        origin = configured
    with guard:
        try:
            from redis.exceptions import RedisError

            from .recovery import Lab
        except ImportError:
            raise HTTPException(
                503, "Install phoenix_v6/requirements.txt and Chrome"
            ) from None
        try:
            for key, old in list(labs.items()):
                if old.state == "Expired" or not old.r.exists(old.key + "open"):
                    labs.pop(key).close()
            if user.room in labs:
                raise HTTPException(409, "Close your existing concert first")
            if len(labs) >= limit:
                raise HTTPException(429, "Close an existing sandbox first")
            lab = Lab(origin, body.ai, body.external)
        except RedisError:
            raise HTTPException(
                503, "Start local Redis on the configured port"
            ) from None
        labs[user.room] = lab
        return {"room": lab.room}


@router.post("/v6/close")
def close(req: Request):
    user = session(req)
    with guard:
        lab = labs.pop(user.room, None)
        if lab:
            lab.close()
    return {"closed": True}


@router.post("/v6/fault/{fault}")
def inject(req: Request, fault: str):
    try:
        own(req).inject(fault)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"applied": True}


@router.get("/v6/state")
def state(req: Request):
    lab = own(req)
    with redis_guard(), lab.lock:
        orders = [
            {
                "reference": r["id"][:8],
                "kind": "Probe" if r["id"] in lab.synthetic else "Visitor",
                "issued": bool(r["issued"]),
                "visible": lab.cached(r["id"])
                and not lab.r.exists(lab.key + "hide")
                and not lab.r.exists(lab.key + "apiError"),
            }
            for r in lab.rows()
        ]
        return {
            "room": lab.room,
            "status": lab.state,
            "heartbeat": bool(lab.r.exists(lab.key + "heartbeat")),
            "backlog": lab.pending(),
            "orders": orders,
            "events": list(lab.events),
            "evidence": list(lab.evidence),
            "probes": lab.probes,
            "fresh": lab.fresh,
            "duplicatesBlocked": lab.retries,
            "case": lab.case,
            "ai": lab.ai,
            "external": lab.external,
            "canInject": lab.canInject,
            "reveal": lab.hidden if lab.state in FINAL else None,
        }


@router.get("/v6/qr")
def qr(req: Request):
    lab = own(req)
    import qrcode
    import qrcode.image.svg

    output = io.BytesIO()
    qrcode.make(
        lab.origin + "/v6/shop/" + lab.room, image_factory=qrcode.image.svg.SvgPathImage
    ).save(output)
    return Response(output.getvalue(), media_type="image/svg+xml")


@router.get("/v6/shop/{room}")
def concert(room: str, req: Request):
    shop(room)
    limit_shop_read(req, room)
    return FileResponse(ROOT / "shop.html", headers={"Referrer-Policy": "no-referrer"})


@router.post("/v6/shop/{room}")
def buy(room: str, body: Checkout, req: Request):
    lab = shop(room)
    host = req.client.host if req.client else "local"
    req.app.state.sessions.count(f"{room}:{host}", "checkout", 60)
    try:
        with redis_guard():
            added = lab.checkout(body.ref)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"added": added}


@router.get("/v6/shop/{room}/{ref}")
async def booking(room: str, ref: str, req: Request):
    lab = shop(room)
    limit_shop_read(req, room)
    if not re.fullmatch("[a-f0-9]{32}", ref):
        raise HTTPException(404)
    with redis_guard():
        if lab.r.exists(lab.key + "apiError"):
            return JSONResponse(
                {"payment": "Paid", "ticket": "Service unavailable"}, status_code=503
            )
        if lab.r.exists(lab.key + "delay"):
            await asyncio.sleep(2.3)
        page = proof(lab, ref)
        return {
            "payment": page.payment,
            "ticket": "Available" if lab.cached(ref) else "Processing",
            "hide": bool(lab.r.exists(lab.key + "hide")),
        }

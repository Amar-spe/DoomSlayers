import os
from secrets import compare_digest

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field, SecretStr

from backend.contracts import Contract, Id, OperationRequest, StartRequest
from .sessions import Sessions
from backend.engine.live import capabilities, permitted

router = APIRouter(prefix="/api")
COOKIE = "phoenix_session"


class Login(Contract):
    presenter_id: str | None = Field(default=None, max_length=100)
    credential: SecretStr | None = None


def store(req):
    if not hasattr(req.app.state, "sessions"):
        req.app.state.sessions = Sessions(os.getenv("PHOENIX_SESSION_DB", "phoenix_sessions.sqlite"))
    return req.app.state.sessions


def authenticate(req, credential, key, presenter_id=None):
    host = req.client.host if req.client else "local"
    scope = f"{host}|{presenter_id}" if presenter_id is not None else host
    store(req).count(scope, "auth", 5)
    expected = os.getenv(key)
    if not expected or not credential or not compare_digest(
            credential.get_secret_value().encode(), expected.encode()):
        raise HTTPException(403, "Access denied")


def session(req):
    current = store(req).lookup(req.cookies.get(COOKIE, ""))
    if not current:
        raise HTTPException(401, "Session required")
    write = req.method == "POST"
    store(req).count(current.room, "write" if write else "read", 20 if write else 60)
    return current


async def dispatch(req, current, action, data):
    engine = getattr(req.app.state, "engine", None)
    if engine is None:
        raise HTTPException(503, "Simulation engine unavailable")
    return await engine.dispatch(current, action, data)


class GoogleLogin(Contract):
    token: SecretStr = Field(min_length=10, max_length=12000)


@router.get("/auth/config")
def config():
    return {"googleClientId": os.getenv("GOOGLE_CLIENT_ID", "")}


@router.post("/auth/google")
def google_login(req: Request, body: GoogleLogin, response: Response):
    from google.auth.transport.requests import Request as GoogleRequest
    from google.auth.exceptions import GoogleAuthError
    from google.oauth2 import id_token
    from requests.exceptions import RequestException

    store(req).count(req.client.host if req.client else "local", "google", 15)
    audience = os.getenv("GOOGLE_CLIENT_ID")
    if not audience:
        raise HTTPException(503, "Google sign-in unavailable")
    try:
        claims = id_token.verify_oauth2_token(body.token.get_secret_value(), GoogleRequest(), audience=audience)
        if not claims.get("sub") or claims.get("email_verified") is not True:
            raise ValueError()
    except (GoogleAuthError, ValueError, TypeError, KeyError, RequestException):
        raise HTTPException(403, "Google identity rejected") from None
    return issue_session(req, response, False, "Google")


@router.post("/session")
async def login(req: Request, body: Login, response: Response):
    presenter = body.presenter_id is not None or body.credential is not None
    if presenter:
        authenticate(req, body.credential, "PRESENTER_SECRET", body.presenter_id)
        if not compare_digest((body.presenter_id or "").encode(), os.getenv("PRESENTER_ID", "presenter").encode()):
            raise HTTPException(403, "Access denied")
    else:
        store(req).count(req.client.host if req.client else "local", "guest", 20)
    return issue_session(req, response, presenter, "Presenter" if presenter else "Guest")


def issue_session(req, response, presenter, method):
    token = store(req).issue(req.cookies.get(COOKIE, ""), presenter, method)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=14400,
                        secure=req.headers.get("origin", "").startswith("https://"))
    return features(presenter, method)


def features(presenter, method):
    caps = capabilities(presenter)
    return {"method": method, "presenter": presenter, "liveEnabled": any(caps.values()), "providers": caps}


@router.get("/session")
async def whoami(req: Request):
    current = session(req)
    return features(current.presenter, current.method)


@router.post("/logout")
async def logout(req: Request, response: Response):
    session(req)
    store(req).revoke(req.cookies[COOKIE])
    response.delete_cookie(COOKIE, httponly=True, samesite="strict",
                           secure=req.headers.get("origin", "").startswith("https://"))
    return {"signedOut": True}


@router.post("/start")
async def start(req: Request, body: StartRequest):
    current = session(req)
    store(req).count(current.room, "start", 4)
    if not permitted(current.presenter, body):
        raise HTTPException(403, "Live provider quota gate unavailable")
    return await dispatch(req, current, "start", body)


@router.post("/operations")
async def operate(req: Request, body: OperationRequest):
    return await dispatch(req, session(req), "operations", body)


@router.get("/operations/{operation_id}")
async def operation(req: Request, operation_id: Id):
    return await dispatch(req, session(req), "operation", operation_id)


@router.get("/state")
async def state(req: Request, runId: Id | None = None):
    return await dispatch(req, session(req), "state", runId)


@router.get("/report")
async def report(req: Request, runId: Id):
    return await dispatch(req, session(req), "report", runId)


def read_endpoint(action):
    async def read(req: Request):
        return await dispatch(req, session(req), action, None)
    return read


for name in ("services", "templates", "incidents", "benchmarks", "control", "resilience"):
    router.add_api_route("/" + name, read_endpoint(name), methods=["GET"], name=name)


class TemplateSettings(Contract):
    workflow_label: str = Field(min_length=1, max_length=80)
    stages: list[Id] | None = Field(None, min_length=2, max_length=6)
    deadline_ticks: int | None = Field(None, ge=2, le=30)
    enabled_capabilities: list[Id] | None = Field(None, max_length=8)


class Registration(Contract):
    template_id: Id
    display_name: str = Field(min_length=1, max_length=80)
    config: TemplateSettings
    request_key: Id


@router.post("/services")
async def register(req: Request, body: Registration):
    current = session(req)
    store(req).count(current.room, "register", 4)
    return await dispatch(req, current, "register", body.model_dump(by_alias=True, exclude_none=True))


@router.post("/services/{service_id}/remove")
async def remove_service(req: Request, service_id: Id):
    current = session(req)
    store(req).count(current.room, "remove_service", 5)
    return await dispatch(req, current, "remove_service", service_id)

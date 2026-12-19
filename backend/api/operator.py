"""Operator authentication is scoped to one request. No credential reaches the engine."""
import os
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import SecretStr

from backend.contracts import Contract, ControlMode, Counter, Id
from .routes import authenticate, dispatch, router, session, store


class OperatorRequest(Contract):
    expected_control_epoch: Counter
    credential: SecretStr


class Control(OperatorRequest):
    run_id: Id | None = None
    request_key: Id
    mode: ControlMode


class ApprovalChoice(OperatorRequest):
    approval_id: Id
    run_id: Id
    service_id: Id
    expected_revision: Counter
    decision: Literal["APPROVE", "DENY"]


async def operator(req, action, body):
    current = session(req)
    store(req).count(current.room, "operator", 10)
    if os.getenv("APPROVER_SECRET") == os.getenv("PRESENTER_SECRET"):
        raise HTTPException(403, "Separate operator credential required")
    authenticate(req, body.credential, "APPROVER_SECRET")
    payload = body.model_dump(exclude={"credential"})
    return await dispatch(req, current, action, payload)


@router.post("/control")
async def control(req: Request, body: Control):
    return await operator(req, "control", body)


@router.post("/approve")
async def approve(req: Request, body: ApprovalChoice):
    return await operator(req, "approve", body)

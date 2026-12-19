"""Optional proof transport. No default network client or live application route."""
import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
from time import monotonic
from urllib.parse import urlsplit

import httpx

from backend.db import digest, one, scoped


@dataclass(frozen=True)
class Snapshot:
    token: str = field(repr=False)
    marker: str
    expires: float

    def render(self, token):
        if token != self.token or monotonic() >= self.expires:
            raise KeyError("Snapshot unavailable")
        return f"<p>{self.marker}</p>"


def snapshot(store, room, run, operation):
    with store.engine.connect() as db:
        db.exec_driver_sql("BEGIN")
        row = scoped(db, room, run)
        op = one(db, """SELECT p.body FROM operations o LEFT JOIN projections p ON p.op=o.id
                  WHERE o.run=? AND o.id=?""", run, operation)
        if not op:
            raise KeyError("Unknown operation")
        status = json.loads(op["body"]).get("status") if op["body"] else "pending"
        nonce = token_urlsafe(20)
        marker = digest([run, row["service"], operation, row["revision"], nonce, status])
        return Snapshot(token_urlsafe(32), "PHOENIX"+marker, monotonic()+60)


class ProofClient:
    def __init__(self, origin, client: httpx.AsyncClient):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.path or parsed.query or parsed.fragment or parsed.port not in (None, 443)):
            raise ValueError("Expected configured HTTPS origin")
        self.origin = origin
        self.client = client

    async def observe(self, proof, *, presenter, reserved, key=None):
        if presenter is True and reserved is True and key is None:
            key = os.getenv("OLOSTEP_API_KEY")
            path = Path(__file__).resolve().parents[1] / ".env.olostep"
            if not key and path.is_file():
                name, _, value = path.read_text(encoding="utf-8").strip().partition("=")
                if name == "OLOSTEP_API_KEY":
                    key = value.strip()
        if presenter is not True or reserved is not True or not key:
            raise PermissionError("Live access disabled")
        proof.render(proof.token)
        start = monotonic()
        try:
            async with asyncio.timeout(8):
                async with self.client.stream("POST", "https://api.olostep.com/v1/scrapes",
                        headers={"Authorization": "Bearer "+key}, follow_redirects=False,
                        json={"url_to_scrape": self.origin+"/proof/"+proof.token,
                              "formats": ["markdown"]}) as response:
                    if response.status_code != 200:
                        return None
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body)+len(chunk) > 65536:
                            return None
                        body.extend(chunk)
            data = json.loads(body)
            receipt = data["id"]
            if (not isinstance(receipt, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", receipt)
                    or data["result"]["markdown_content"].strip() != proof.marker
                    or monotonic() >= proof.expires):
                return None
            return dict(receiptId=receipt, bytes=len(body), latencyMs=int((monotonic()-start)*1000))
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            return None

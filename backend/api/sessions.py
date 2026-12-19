"""Server-only session and request accounting, independent of simulation state."""
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import secrets
import sqlite3
import time

from fastapi import HTTPException


@dataclass(frozen=True)
class Session:
    room: str
    presenter: bool
    method: str = "Guest"


def digest(value: str):
    return sha256(value.encode()).hexdigest()


class Sessions:
    def __init__(self, path):
        self.path = path
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS api_sessions(
                    token TEXT PRIMARY KEY, room TEXT, presenter INTEGER, expires INTEGER);
                CREATE TABLE IF NOT EXISTS api_limits(
                    scope TEXT, category TEXT, minute INTEGER, hits INTEGER,
                    PRIMARY KEY(scope, category, minute));
            """)

            if "method" not in {r[1] for r in db.execute("PRAGMA table_info(api_sessions)")}:
                db.execute("ALTER TABLE api_sessions ADD COLUMN method TEXT DEFAULT 'Guest'")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def count(self, scope, category, limit):
        minute = int(time.time()) // 60
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM api_limits WHERE minute < ?", (minute,))
            hits = db.execute("""
                INSERT INTO api_limits VALUES (?, ?, ?, 1)
                ON CONFLICT(scope, category, minute) DO UPDATE SET hits=hits+1
                RETURNING hits
            """, (digest(scope), category, minute)).fetchone()[0]
        if hits > limit:
            raise HTTPException(429, "Rate limit reached")

    def lookup(self, token):
        with closing(self._connect()) as db:
            row = db.execute("SELECT room,presenter,method FROM api_sessions WHERE token=? AND expires>?",
                             (digest(token), time.time())).fetchone()
        return Session(row[0], bool(row[1]), row[2]) if row else None

    def issue(self, previous, presenter, method="Guest"):
        token = secrets.token_urlsafe(32)
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM api_sessions WHERE token=? OR expires<=?",
                       (digest(previous), time.time()))
            db.execute("INSERT INTO api_sessions VALUES (?,?,?,?,?)",
                       (digest(token), secrets.token_hex(16), presenter, int(time.time()) + 14400, method))
        return token

    def revoke(self, token):
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM api_sessions WHERE token=?", (digest(token),))

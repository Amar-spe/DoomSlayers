"""A checkout ledger and a separately runnable Redis Streams consumer."""

import os
import sqlite3
import sys
import time
from contextlib import contextmanager

import redis


def connect():
    return redis.Redis(
        host="127.0.0.1",
        port=int(os.getenv("PHOENIX_REDIS_PORT", "6396")),
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=1,
    )


@contextmanager
def ledger():
    db = sqlite3.connect(os.getenv("PHOENIX_TICKET_DB", "concert.sqlite"), timeout=4)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def setup():
    with ledger() as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS bookings(
              room TEXT, id TEXT, created REAL, paid INTEGER DEFAULT 1,
              issued INTEGER DEFAULT 0, sent INTEGER DEFAULT 0,
              PRIMARY KEY(room,id));
        """)


class Concert:
    def __init__(self, room):
        self.room = room
        self.r = connect()
        self.key = "phoenix6:" + room + ":"
        self.jobs = self.key + "jobs"

    def start(self):
        setup()
        self.r.xgroup_create(self.jobs, "tickets", id="0", mkstream=True)
        self.r.expire(self.jobs, 3600)
        self.r.set(self.key + "open", 1, ex=1800)

    def order(self, ref):
        with ledger() as db:
            return db.execute(
                "SELECT * FROM bookings WHERE room=? AND id=?", (self.room, ref)
            ).fetchone()

    def rows(self):
        with ledger() as db:
            return db.execute(
                "SELECT * FROM bookings WHERE room=? ORDER BY created", (self.room,)
            ).fetchall()

    def book(self, ref):
        with ledger() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM bookings WHERE room=? AND id=?", (self.room, ref)
            ).fetchone():
                return False
            if (
                db.execute(
                    "SELECT count(*) FROM bookings WHERE room=?", (self.room,)
                ).fetchone()[0]
                >= 320
            ):
                raise ValueError("Sandbox full")
            if not self.r.exists(self.key + "conflict"):
                self.r.set(self.key + "payment:" + ref, 1, ex=3600)
            db.execute(
                "INSERT INTO bookings(room,id,created) VALUES(?,?,?)",
                (self.room, ref, time.time()),
            )
        self.dispatch()
        return True

    def dispatch(self):
        # Transactional outbox. Duplicate deliveries after interruption are safe.
        with ledger() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute(
                "SELECT id FROM bookings WHERE room=? AND sent=0", (self.room,)
            ).fetchall():
                self.r.xadd(self.jobs, {"id": row["id"]})
                db.execute(
                    "UPDATE bookings SET sent=1 WHERE room=? AND id=?",
                    (self.room, row["id"]),
                )

    def cached(self, ref):
        return self.r.get(self.key + ref) == "Available"

    def pending(self):
        group = next((g for g in self.r.xinfo_groups(self.jobs) if g["name"] == "tickets"), None)
        if group is None:
            return 0
        return group["pending"] + (group["lag"] or 0)

    def work(self):
        while self.r.exists(self.key + "open"):
            self.r.set(self.key + "heartbeat", 1, ex=2)
            if self.r.exists(self.key + "offline"):
                self.r.set(self.key + "dependencyError", "issuer unavailable", ex=3)
                time.sleep(0.15)
                continue
            if self.r.exists(self.key + "blocked"):
                time.sleep(0.15)
                continue
            batch = self.r.xreadgroup("tickets", "issuer", {self.jobs: "0"}, count=8)
            if not batch or not batch[0][1]:
                batch = self.r.xreadgroup(
                    "tickets", "issuer", {self.jobs: ">"}, block=250, count=8
                )
            for _, entries in batch:
                for job, data in entries:
                    ref = data["id"]
                    if not self.r.exists(self.key + "payment:" + ref):
                        # Keep the claim pending for reconciliation without issuing a ticket.
                        time.sleep(0.2)
                        break
                    if self.r.exists(self.key + "hold"):
                        self.r.set(self.key + "writeError", "commit deferred", ex=3)
                        time.sleep(0.2)
                        break
                    with ledger() as db:
                        db.execute(
                            "UPDATE bookings SET issued=1 WHERE room=? AND id=? AND paid=1 AND issued=0",
                            (self.room, ref),
                        )
                    row = self.order(ref)
                    if row and row["issued"] and not self.r.exists(self.key + "freeze"):
                        self.r.set(self.key + ref, "Available", ex=3600)
                    self.r.xack(self.jobs, "tickets", job)


if __name__ == "__main__":
    Concert(sys.argv[1]).work()

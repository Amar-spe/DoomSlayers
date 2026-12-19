"""Single-process polling, started and stopped by the FastAPI lifespan owner."""
import asyncio
from time import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler


def scheduler(store, advance, clock=time):
    async def poll():
        # Keep blocking SQLite calls off the event loop. Lease expiry recovers a crash.
        for _ in range(2):
            lease = await asyncio.to_thread(store.claim, int(clock()))
            if not lease:
                break
            await advance(*lease)

    instance = AsyncIOScheduler()
    instance.add_job(poll, "interval", seconds=1, coalesce=True, max_instances=1,
                     id="phoenix-poll", misfire_grace_time=2)
    return instance

"""Optional local FastAPI factory for a combined checkout with Amar's routes and guard.

Run from the repository root with one worker:
python -m uvicorn backend.engine.offline:create_app --factory --host 127.0.0.1 --workers 1
"""
from contextlib import asynccontextmanager
from pathlib import Path

from backend.db import Store
from backend.engine.runtime import Engine


async def offline_plan(inp):
    """Use the shared queue planner, with explicit deterministic fixtures for other tools."""
    from backend.agent.planner import plan
    from backend.benchmark import measured_plan

    if any(o.kind == "queue" and o.facts.get("blocked") for o in inp.observations):
        return await plan(inp)
    return await measured_plan(inp)


def create_app(path=Path("phoenix.sqlite")):
    from backend.main import app
    from backend.policy import authorize

    if getattr(app.state, "engine", None) is not None:
        raise RuntimeError("An engine is already attached")
    engine = Engine(Store(path), authorize=authorize, planner=offline_plan)
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application) as state:
            engine.scheduler.start()
            try:
                yield state
            finally:
                engine.scheduler.shutdown(wait=False)

    app.state.engine = engine
    app.router.lifespan_context = lifespan
    return app

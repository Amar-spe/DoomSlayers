"""Single-process demo with ephemeral loopback Redis."""
import os
import subprocess
import time

import redis
import uvicorn

if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    origin = os.getenv("RENDER_EXTERNAL_URL") or os.getenv("PUBLIC_ORIGIN")
    if not origin:
        raise SystemExit("Configure PUBLIC_ORIGIN or RENDER_EXTERNAL_URL")
    os.environ["PUBLIC_ORIGIN"] = origin.rstrip("/")
    os.environ.setdefault("PHOENIX_PROOF_ORIGIN", origin.rstrip("/"))
    os.environ["PHOENIX_LOCAL_PORT"] = str(port)
    os.environ["PHOENIX_REDIS_PORT"] = "6396"
    if not os.getenv("PRESENTER_SECRET"):
        raise SystemExit("Configure presenter password")
    server = subprocess.Popen(["redis-server","--bind","127.0.0.1","--protected-mode","yes",
                               "--port","6396","--save","","--appendonly","no"],env={"PATH":os.environ["PATH"]})
    try:
        for _ in range(50):
            try:
                if redis.Redis(port=6396).ping():
                    break
            except redis.ConnectionError:
                time.sleep(.1)
        else:
            raise SystemExit("Redis unavailable")
        uvicorn.run("backend.main:production_app",factory=True,host="0.0.0.0",port=port,
                    workers=1,access_log=False)
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()

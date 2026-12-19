from fastapi import FastAPI
from backend.contracts import CONTRACT_VERSION

app = FastAPI(title="Phoenix AI", version=CONTRACT_VERSION)


@app.get("/api/health")
def health():
    return {"contractVersion": CONTRACT_VERSION, "api": "ready", "engine": "unavailable"}

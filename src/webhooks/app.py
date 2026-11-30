"""Webhook receiver. Endpoints are added in a later step; this is a health check only."""

from fastapi import FastAPI

app = FastAPI(title="hoot-quarterback webhooks")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}

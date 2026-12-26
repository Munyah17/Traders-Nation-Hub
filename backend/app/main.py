import asyncio
import os
from contextlib import suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .db import init_db
from .routers import accounts, ai, analytics, backtests, bots, mt5, risk, training
from .routers.analytics import collect_equity_snapshots

app = FastAPI(title="Money More MT5 Control Plane", version="0.1.0")
collector_task: asyncio.Task | None = None

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup() -> None:
    global collector_task
    init_db()
    collector_task = asyncio.create_task(collect_equity_snapshots())


@app.on_event("shutdown")
async def shutdown() -> None:
    if collector_task:
        collector_task.cancel()
        with suppress(asyncio.CancelledError):
            await collector_task


@app.middleware("http")
async def optional_bearer_auth(request: Request, call_next):
    required = os.environ.get("MONEYMORE_API_TOKEN", "").strip()
    if required and request.url.path.startswith("/api/"):
        expected = f"Bearer {required}"
        if request.headers.get("authorization", "") != expected:
            return JSONResponse(status_code=401, content={"detail": "invalid or missing bearer token"})
    return await call_next(request)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "money-more-control-plane"}


app.include_router(accounts.router)
app.include_router(analytics.router)
app.include_router(bots.router)
app.include_router(ai.router)
app.include_router(risk.router)
app.include_router(mt5.router)
app.include_router(backtests.router)
app.include_router(training.router)

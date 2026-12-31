import asyncio
import json
import os
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .db import init_db, rows
from .routers import accounts, ai, analytics, autonomy, backtests, bots, broker_audit, charts, chat, event_trading, mt5, risk, trades, trading, training
from .routers.analytics import collect_equity_snapshots
from .services.ai_outcomes import evaluate_pending_outcomes
from .services.autonomous_supervisor import supervise_autonomous_bots
from .services.scalp_shadow import maintain_scalp_shadow
from .services.control_plane import write_bot_control_preserving
from .services.event_monitor import monitor_volatile_events
from .services.mt5_link import link_probe
from .services.outcome_learning import maintain_outcome_learning_snapshots
from .services.trade_learning import refresh_trade_learning_if_needed


def _read_app_version() -> str:
    version_path = Path(__file__).resolve().parents[2] / "version.json"
    try:
        data = json.loads(version_path.read_text(encoding="utf-8"))
        version = str(data.get("version", "")).strip()
        return version or "0.0.0"
    except Exception:
        return "0.0.0"


APP_VERSION = _read_app_version()
app = FastAPI(title="Money More MT5 Control Plane", version=APP_VERSION)
collector_task: asyncio.Task | None = None
event_monitor_task: asyncio.Task | None = None
outcome_task: asyncio.Task | None = None
autonomy_task: asyncio.Task | None = None
shadow_task: asyncio.Task | None = None
link_task: asyncio.Task | None = None


async def scalp_shadow_loop(interval_seconds: int = 60) -> None:
    while True:
        try:
            await asyncio.to_thread(maintain_scalp_shadow)
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)


async def autonomy_supervisor_loop(interval_seconds: int = 30) -> None:
    while True:
        try:
            await asyncio.to_thread(supervise_autonomous_bots)
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)


async def mt5_link_loop(interval_seconds: int = 90) -> None:
    while True:
        try:
            await asyncio.to_thread(link_probe)
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)


async def evaluate_outcomes_loop(interval_seconds: int = 900) -> None:
    while True:
        try:
            await asyncio.to_thread(evaluate_pending_outcomes)
        except Exception:
            pass
        try:
            await asyncio.to_thread(refresh_trade_learning_if_needed)
        except Exception:
            pass
        try:
            await asyncio.to_thread(maintain_outcome_learning_snapshots)
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)

@app.on_event("startup")
async def startup() -> None:
    global collector_task, event_monitor_task, outcome_task, autonomy_task, shadow_task, link_task
    init_db()
    for bot in rows("SELECT * FROM bots"):
        try:
            write_bot_control_preserving(bot)
        except Exception:
            pass
    collector_task = asyncio.create_task(collect_equity_snapshots())
    event_monitor_task = asyncio.create_task(monitor_volatile_events())
    outcome_task = asyncio.create_task(evaluate_outcomes_loop())
    autonomy_task = asyncio.create_task(autonomy_supervisor_loop())
    shadow_task = asyncio.create_task(scalp_shadow_loop())
    link_task = asyncio.create_task(mt5_link_loop())


@app.on_event("shutdown")
async def shutdown() -> None:
    tasks = [task for task in (collector_task, event_monitor_task, outcome_task, autonomy_task, shadow_task, link_task) if task]
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


@app.middleware("http")
async def optional_bearer_auth(request: Request, call_next):
    required = os.environ.get("MONEYMORE_API_TOKEN", "").strip()
    if required and request.method != "OPTIONS" and request.url.path.startswith("/api/"):
        expected = f"Bearer {required}"
        if request.headers.get("authorization", "") != expected:
            return JSONResponse(status_code=401, content={"detail": "invalid or missing bearer token"})
    return await call_next(request)


# Starlette wraps middleware in reverse registration order — the LAST
# registered middleware is OUTERMOST. CORS must stay outermost so it can
# answer OPTIONS preflights and decorate auth's early 401 responses with
# CORS headers (otherwise browsers see a network error, not a 401).
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "money-more-control-plane", "version": APP_VERSION}


app.include_router(accounts.router)
app.include_router(analytics.router)
app.include_router(bots.router)
app.include_router(autonomy.router)
app.include_router(ai.router)
app.include_router(risk.router)
app.include_router(mt5.router)
app.include_router(backtests.router)
app.include_router(broker_audit.router)
app.include_router(training.router)
app.include_router(event_trading.router)
app.include_router(charts.router)
app.include_router(trades.router)
app.include_router(trading.router)
app.include_router(chat.router)


# Serve the built Vite app when present so a single exposed port offers the
# whole dashboard (e.g. through the VPS tunnel). API routes stay registered
# above and are not shadowed; unknown /api paths still 404 rather than
# returning index.html.
DIST_DIR = Path(__file__).resolve().parents[2] / "dist"
if DIST_DIR.is_dir():
    assets_dir = DIST_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="app-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_index(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404)
        candidate = (DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(DIST_DIR):
            return FileResponse(candidate)
        return FileResponse(DIST_DIR / "index.html")

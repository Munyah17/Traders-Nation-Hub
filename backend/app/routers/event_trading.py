import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..db import execute, row, rows
from ..services.control_plane import write_bot_control_preserving
from ..services.event_trading import (
    affected_bot_symbols,
    analyze_event,
    canonical_symbol,
    classify_event,
    list_volatile_events,
)
from ..services.market_data import fetch_biquote_calendar, upsert_economic_events

router = APIRouter(prefix="/api/event-trading", tags=["event-trading"])


class ApprovalIn(BaseModel):
    bot_id: int
    event_source: str
    event_id: str
    symbol: str = "XAUUSD"
    risk_percent: float = Field(default=0.25, gt=0, le=0.5)
    max_spread_points: int = Field(default=250, ge=1, le=1000)
    max_positions: int = Field(default=1, ge=1, le=1)


class RevokeIn(BaseModel):
    bot_id: int
    event_source: str
    event_id: str


def get_bot_or_404(bot_id: int) -> dict:
    bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
    if not bot:
        raise HTTPException(status_code=404, detail="bot not found")
    return bot


def get_event_or_404(source: str, event_id: str) -> dict:
    event = row("SELECT * FROM economic_events WHERE source=? AND event_id=?", (source, event_id))
    if not event or not classify_event(event):
        raise HTTPException(status_code=404, detail="supported volatile USD event not found")
    return event


def public_approval(item: dict) -> dict:
    result = dict(item)
    try:
        result["analysis"] = json.loads(result.get("analysis") or "{}")
    except ValueError:
        result["analysis"] = {}
    result["approved"] = bool(result.get("approved"))
    return result


def validate_symbol_exposure(bot: dict, symbol: str) -> str:
    canonical = canonical_symbol(symbol)
    exposed = {canonical_symbol(item) for item in affected_bot_symbols(bot)}
    if canonical not in exposed:
        raise HTTPException(status_code=400, detail=f"{canonical} is not a USD-sensitive configured symbol for this bot")
    return canonical


@router.get("/opportunities")
def opportunities(days_back: int = 7, days_forward: int = 45) -> dict:
    days_back = max(0, min(30, days_back))
    days_forward = max(1, min(120, days_forward))
    events = list_volatile_events(days_back, days_forward)
    return {
        "events": events,
        "next_nfp": next((item for item in events if item["event_type"] == "nfp" and item["phase"] != "expired"), None),
        "safety": "Volatile-event trading is disabled unless the bot configuration is manually enabled or a specific event is explicitly approved after reviewing analysis.",
    }


@router.get("/analysis")
def analysis(bot_id: int, event_source: str, event_id: str, symbol: str = "XAUUSD") -> dict:
    bot = get_bot_or_404(bot_id)
    event = get_event_or_404(event_source, event_id)
    canonical = validate_symbol_exposure(bot, symbol)
    return {"event": event, "analysis": analyze_event(event, canonical)}


@router.get("/outcomes")
def outcomes() -> dict:
    from ..services.event_trading import compute_event_outcomes
    return compute_event_outcomes()


@router.get("/approvals")
def approvals(bot_id: int | None = None, limit: int = 100) -> list[dict]:
    limit = max(1, min(300, limit))
    if bot_id is None:
        found = rows("SELECT * FROM volatile_event_approvals ORDER BY event_timestamp ASC LIMIT ?", (limit,))
    else:
        found = rows(
            "SELECT * FROM volatile_event_approvals WHERE bot_id=? ORDER BY event_timestamp ASC LIMIT ?",
            (bot_id, limit),
        )
    return [public_approval(item) for item in found]


@router.post("/approve")
def approve(payload: ApprovalIn) -> dict:
    bot = get_bot_or_404(payload.bot_id)
    event = get_event_or_404(payload.event_source, payload.event_id)
    canonical = validate_symbol_exposure(bot, payload.symbol)
    analysis = analyze_event(event, canonical)
    now = datetime.now(timezone.utc).isoformat()
    execute(
        """
        INSERT INTO volatile_event_approvals(
            bot_id,event_source,event_id,event_timestamp,event_title,symbol,approval_mode,
            risk_percent,max_spread_points,max_positions,analysis,explanation,approved,approved_by,approved_at,revoked_at,updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(bot_id,event_source,event_id) DO UPDATE SET
            event_timestamp=excluded.event_timestamp,
            event_title=excluded.event_title,
            symbol=excluded.symbol,
            approval_mode=excluded.approval_mode,
            risk_percent=excluded.risk_percent,
            max_spread_points=excluded.max_spread_points,
            max_positions=excluded.max_positions,
            analysis=excluded.analysis,
            explanation=excluded.explanation,
            approved=1,
            approved_by=excluded.approved_by,
            approved_at=excluded.approved_at,
            revoked_at=NULL,
            updated_at=excluded.updated_at
        """,
        (
            payload.bot_id, payload.event_source, payload.event_id, event["timestamp"], event["title"], canonical,
            "manual-approval", payload.risk_percent, payload.max_spread_points, payload.max_positions,
            json.dumps(analysis, separators=(",", ":")), analysis["explanation"], 1, "dashboard-user", now, None, now,
        ),
    )
    path = write_bot_control_preserving(bot)
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (
            payload.bot_id, bot.get("account_id"), "volatile-event-approved", "warning",
            f"Volatile event approved: {event['title']}",
            json.dumps({"symbol": canonical, "event": event["title"], "risk_percent": payload.risk_percent, "control_file": str(path)}),
        ),
    )
    approval = row(
        "SELECT * FROM volatile_event_approvals WHERE bot_id=? AND event_source=? AND event_id=?",
        (payload.bot_id, payload.event_source, payload.event_id),
    )
    return {"approval": public_approval(approval), "analysis": analysis, "control_file": str(path)}


@router.post("/revoke")
def revoke(payload: RevokeIn) -> dict:
    bot = get_bot_or_404(payload.bot_id)
    event = get_event_or_404(payload.event_source, payload.event_id)
    existing = row(
        "SELECT * FROM volatile_event_approvals WHERE bot_id=? AND event_source=? AND event_id=?",
        (payload.bot_id, payload.event_source, payload.event_id),
    )
    now = datetime.now(timezone.utc).isoformat()
    if existing:
        execute(
            "UPDATE volatile_event_approvals SET approved=0,revoked_at=?,updated_at=? WHERE id=?",
            (now, now, existing["id"]),
        )
    else:
        execute(
            """
            INSERT INTO volatile_event_approvals(
                bot_id,event_source,event_id,event_timestamp,event_title,symbol,approval_mode,
                analysis,explanation,approved,approved_by,revoked_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                payload.bot_id, payload.event_source, payload.event_id, event["timestamp"], event["title"], "",
                "manual-revocation", "{}", "Explicitly blocked by dashboard user.", 0, "dashboard-user", now, now,
            ),
        )
    path = write_bot_control_preserving(bot)
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (
            payload.bot_id, bot.get("account_id"), "volatile-event-revoked", "warning",
            f"Volatile event blocked or revoked: {event['title']}",
            json.dumps({"event": event["title"], "control_file": str(path)}),
        ),
    )
    return {"revoked": True, "control_file": str(path)}


@router.post("/refresh-calendar")
def refresh_calendar() -> dict:
    records = fetch_biquote_calendar(days_back=7, days_forward=45, importance="high")
    changed = upsert_economic_events(records)
    return {"events_seen": len(records), "events_inserted_or_updated": changed}

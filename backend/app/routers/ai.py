import json
import os

from fastapi import APIRouter, HTTPException

from ..db import execute, get_setting, row, rows
from ..schemas import AnalyzeRequest
from ..services.ai_engine import analyze
from ..services.control_plane import write_bot_control

router = APIRouter(prefix="/api/ai", tags=["ai"])


@router.get("/status")
def ai_status() -> dict:
    return {
        "embedded_rules": True,
        "external_ai_configured": bool(os.environ.get("OPENAI_API_KEY") and os.environ.get("AI_MODEL")),
        "autonomy": "AI may adapt bias and risk inside deterministic hard limits; it cannot bypass risk controls.",
    }


@router.post("/analyze")
def analyze_now(payload: AnalyzeRequest) -> dict:
    bot = None
    if payload.bot_id:
        bot = row("SELECT * FROM bots WHERE id=?", (payload.bot_id,))
        if not bot:
            raise HTTPException(status_code=404, detail="bot not found")
    decision = analyze(payload.symbol, payload.timeframe, payload.context)
    decision_id = execute(
        """
        INSERT INTO ai_decisions(bot_id,account_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload)
        VALUES(?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.bot_id, bot.get("account_id") if bot else None, payload.symbol, payload.timeframe,
            decision["action"], decision["confidence"], decision["risk_multiplier"], decision["rationale"],
            json.dumps(decision),
        ),
    )
    applied = False
    control_file = ""
    if payload.apply and bot:
        if get_setting("global_kill_switch", "0") == "1":
            raise HTTPException(status_code=409, detail="global kill switch is enabled")
        if bot["status"] != "running":
            raise HTTPException(status_code=409, detail="bot must be running before AI control can be applied")
        path = write_bot_control(
            bot,
            enabled=True,
            kill_switch=decision["ai_bias"] == "blocked",
            risk_multiplier=decision["risk_multiplier"],
            news_block=decision["news_block"],
            ai_bias=decision["ai_bias"],
        )
        applied = True
        control_file = str(path)
    return {"id": decision_id, "decision": decision, "applied": applied, "control_file": control_file}


@router.get("/decisions")
def decisions(limit: int = 50) -> list[dict]:
    limit = max(1, min(200, limit))
    return rows("SELECT * FROM ai_decisions ORDER BY id DESC LIMIT ?", (limit,))

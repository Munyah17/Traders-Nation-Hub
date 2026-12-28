import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import execute, get_setting, row, rows
from ..schemas import AnalyzeRequest
from ..services.ai_engine import analyze
from ..services.ai_outcomes import evaluate_pending_outcomes, provider_scorecard
from ..services.ai_providers import (
    AIProviderError,
    PROVIDER_PRESETS,
    clear_provider_config,
    provider_has_stored_key,
    resolve_provider_config,
    save_provider_config,
)
from ..services.control_plane import write_bot_control

router = APIRouter(prefix="/api/ai", tags=["ai"])


class AIConfigIn(BaseModel):
    provider: str
    model: str
    base_url: str = ""
    api_key: str = ""


@router.get("/status")
def ai_status() -> dict:
    config = resolve_provider_config()
    return {
        "embedded_rules": True,
        "external_ai_configured": config is not None,
        "provider": config.public() if config else None,
        "autonomy": "AI may adapt bias and risk inside deterministic hard limits; it cannot bypass risk controls.",
    }


@router.get("/providers")
def list_providers() -> dict:
    return {
        "presets": [
            {
                "name": name,
                "kind": preset["kind"],
                "base_url": preset["base_url"],
                "default_model": preset["default_model"],
                "models": preset.get("models", []),
                "needs_key": preset.get("needs_key", True),
                "has_stored_key": provider_has_stored_key(name),
            }
            for name, preset in PROVIDER_PRESETS.items()
        ]
    }


@router.post("/config")
def configure_ai(payload: AIConfigIn) -> dict:
    try:
        save_provider_config(payload.provider, payload.model, payload.base_url, payload.api_key)
    except AIProviderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    config = resolve_provider_config()
    if not config:
        raise HTTPException(status_code=400, detail="configuration incomplete; provider unreachable without model and key")
    return {"configured": True, "provider": config.public()}


@router.delete("/config")
def remove_ai_config() -> dict:
    clear_provider_config()
    return {"configured": False}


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
        INSERT INTO ai_decisions(bot_id,account_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload,provider,model,fallback)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.bot_id, bot.get("account_id") if bot else None, payload.symbol, payload.timeframe,
            decision["action"], decision["confidence"], decision["risk_multiplier"], decision["rationale"],
            json.dumps(decision), decision.get("provider", ""), decision.get("model", ""),
            int(bool(decision.get("fallback"))),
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


@router.post("/evaluate-outcomes")
def evaluate_outcomes(horizon_bars: int = 16) -> dict:
    horizon_bars = max(1, min(200, horizon_bars))
    return evaluate_pending_outcomes(horizon_bars=horizon_bars)


@router.get("/scorecard")
def scorecard() -> list[dict]:
    return provider_scorecard()

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import execute, get_setting, row, rows
from ..schemas import AnalyzeRequest
from ..services.ai_engine import analyze
from ..services.ai_outcomes import evaluate_pending_outcomes, fresh_bar_window, parse_stamp, provider_scorecard, timeframe_minutes
from ..services.ai_providers import (
    AIProviderError,
    PROVIDER_PRESETS,
    clear_provider_config,
    provider_has_stored_key,
    resolve_provider_config,
    save_provider_config,
)
from ..services.control_plane import (
    AUTONOMY_LEVEL_ALIASES,
    CANONICAL_AUTONOMY_LEVELS,
    normalize_autonomy_level,
    write_bot_control,
    written_control_version,
)

router = APIRouter(prefix="/api/ai", tags=["ai"])


def latest_reference_bar(symbol: str, timeframe: str) -> dict | None:
    """Return a fresh stored bar usable as the decision-time market reference.

    Stale research-history bars are not pretend quotes. If no fresh bar exists,
    the decision is still stored, but outcome evaluation waits until point-in-time
    bars around the decision are available.
    """
    candidates = rows(
        """
        SELECT source, timestamp, close
        FROM market_bars
        WHERE symbol=? AND timeframe=?
        ORDER BY CASE WHEN source='mt5' THEN 0 ELSE 1 END, timestamp DESC
        LIMIT 20
        """,
        (symbol.upper(), timeframe.upper()),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    bar_minutes = timeframe_minutes(timeframe)
    for candidate in candidates:
        stamp = parse_stamp(candidate.get("timestamp") or "")
        if stamp is None:
            continue
        bar_close = stamp + timedelta(minutes=bar_minutes)
        if bar_close <= now and now - bar_close <= fresh_bar_window(timeframe):
            return candidate
    return None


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
    reference_bar = latest_reference_bar(payload.symbol, payload.timeframe)
    prediction_target = "risk-governor-control"
    prediction_horizon_bars = int(decision.get("prediction_horizon_bars") or 16)
    feature_version = decision.get("feature_version") or (
        "external-llm-risk-governor-v1" if decision.get("provider") else "embedded-context-risk-governor-v1"
    )
    execution_owner = "deterministic-ea"
    expected_round_trip_cost_pct = decision.get("expected_round_trip_cost_pct")
    decision_contract = {
        "kind": prediction_target,
        "causal_role": "risk and directional-bias control input, not a standalone price forecast",
        "prediction_horizon_bars": prediction_horizon_bars,
        "reference_price": reference_bar.get("close") if reference_bar else None,
        "reference_bar_timestamp": reference_bar.get("timestamp") if reference_bar else "",
        "reference_source": reference_bar.get("source") if reference_bar else "",
        "feature_version": feature_version,
        "execution_owner": execution_owner,
        "expected_round_trip_cost_pct": expected_round_trip_cost_pct,
        "outcome_evaluation_meaning": "forward price movement is contextual evidence only; it is not a complete measure of risk-governor quality or profitability",
    }
    stored_payload = {
        **decision,
        "applied_requested": bool(payload.apply),
        "applied": False,
        "decision_contract": decision_contract,
    }
    decision_id = execute(
        """
        INSERT INTO ai_decisions(
            bot_id,account_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload,provider,model,fallback,
            prediction_target,prediction_horizon_bars,reference_price,reference_bar_timestamp,reference_source,feature_version,
            execution_owner,expected_round_trip_cost_pct,applied
        )
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.bot_id, bot.get("account_id") if bot else None, payload.symbol, payload.timeframe,
            decision["action"], decision["confidence"], decision["risk_multiplier"], decision["rationale"],
            json.dumps(stored_payload), decision.get("provider", ""), decision.get("model", ""),
            int(bool(decision.get("fallback"))), prediction_target, prediction_horizon_bars,
            reference_bar.get("close") if reference_bar else None,
            reference_bar.get("timestamp") if reference_bar else "",
            reference_bar.get("source") if reference_bar else "",
            feature_version, execution_owner, expected_round_trip_cost_pct, 0,
        ),
    )
    applied = False
    control_file = ""
    control_version = None
    applied_autonomy_level = None
    if payload.apply and bot:
        if get_setting("global_kill_switch", "0") == "1":
            raise HTTPException(status_code=409, detail="global kill switch is enabled")
        if bot["status"] != "running":
            raise HTTPException(status_code=409, detail="bot must be running before AI control can be applied")
        if payload.autonomy_level:
            raw_level = str(payload.autonomy_level).strip().lower()
            if raw_level not in CANONICAL_AUTONOMY_LEVELS and raw_level not in AUTONOMY_LEVEL_ALIASES:
                raise HTTPException(
                    status_code=400,
                    detail="autonomy_level must be one of analysis-only, analysis-signal, semi-autonomous, guided-autonomous, or full-autonomous",
                )
            level = normalize_autonomy_level(payload.autonomy_level)
            if level != normalize_autonomy_level(bot.get("autonomy_level")):
                execute("UPDATE bots SET autonomy_level=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (level, bot["id"]))
                bot = row("SELECT * FROM bots WHERE id=?", (payload.bot_id,))
            applied_autonomy_level = level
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
        control_version = written_control_version(bot.get("control_file") or "MoneyMore_control.csv")
    stored_payload["applied"] = applied
    stored_payload["applied_autonomy_level"] = applied_autonomy_level
    stored_payload["control_file"] = control_file
    stored_payload["control_version"] = control_version
    execute(
        "UPDATE ai_decisions SET payload=?, applied=?, control_version=? WHERE id=?",
        (json.dumps(stored_payload), int(applied), control_version, decision_id),
    )
    return {
        "id": decision_id,
        "decision": decision,
        "decision_contract": decision_contract,
        "applied": applied,
        "applied_autonomy_level": applied_autonomy_level,
        "control_file": control_file,
        "control_version": control_version,
    }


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

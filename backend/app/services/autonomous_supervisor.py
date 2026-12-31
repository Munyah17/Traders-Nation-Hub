"""Deterministic pre-trade supervision for autonomous bots.

This service does not place orders. It converts already validated, shadow-governed
model evidence into explicit control-file constraints. The EA remains the only
execution authority and still enforces spread, session, position, risk-budget,
kill-switch, and catastrophic-equity controls locally.
"""

import json
import math
import re
from datetime import datetime, timedelta, timezone

from ..db import execute, rows, row
from .ai_engine import analyze
from .control_plane import (
    analysis_fields_from_control,
    bot_files_root,
    bot_runtime,
    control_bool,
    effective_atr_multipliers,
    normalize_autonomy_level,
    read_control_file,
    write_bot_control,
)
from .market_data import normalize_symbol_for_storage

ENTRY_WINDOW_FRACTION = 0.10
MIN_ENTRY_WINDOW_SECONDS = 20
MAX_ENTRY_WINDOW_SECONDS = 90
MIN_AUTONOMOUS_TRADES = 30

TIMEFRAME_MINUTES = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 60, "H2": 120, "H4": 240, "H6": 360, "H12": 720,
    "D1": 1440, "W1": 10080, "MN1": 43200,
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_timestamp(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def epoch(value: datetime | None) -> int:
    return int(value.timestamp()) if value else 0


def timeframe_minutes_value(timeframe: str) -> int:
    return TIMEFRAME_MINUTES.get(str(timeframe or "").upper(), 15)


def entry_window(prediction: dict, timeframe: str) -> tuple[datetime | None, datetime | None]:
    """Return the next-open entry window for a closed-bar prediction.

    MT5 bar timestamps are bar-open times. A signal based on the bar that opened at
    T becomes available at T+period and is execution-aligned only near that next
    bar open. A short freshness window prevents a next-open-trained artifact from
    being treated as a valid mid-bar entry instruction.
    """
    bar_time = parse_timestamp(prediction.get("bar_timestamp"))
    if not bar_time:
        return None, None
    minutes = timeframe_minutes_value(timeframe)
    opens_at = datetime.fromtimestamp(bar_time.timestamp() + minutes * 60, tz=timezone.utc)
    window_seconds = min(MAX_ENTRY_WINDOW_SECONDS, max(MIN_ENTRY_WINDOW_SECONDS, int(minutes * 60 * ENTRY_WINDOW_FRACTION)))
    valid_until = datetime.fromtimestamp(opens_at.timestamp() + window_seconds, tz=timezone.utc)
    return opens_at, valid_until


def json_object(value) -> dict:
    try:
        return json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}


def bot_symbols(bot: dict) -> list[str]:
    try:
        values = json.loads(bot.get("symbols") or "[]")
    except ValueError:
        values = []
    return [normalize_symbol_for_storage(str(item)) for item in values if str(item).strip()]


def registry_champion(symbol: str, timeframe: str) -> dict | None:
    return row(
        """
        SELECT * FROM model_registry
        WHERE artifact_type='scalp_shadow' AND role='champion' AND status='shadow_champion'
          AND symbol=? AND timeframe=?
        ORDER BY updated_at DESC,id DESC LIMIT 1
        """,
        (normalize_symbol_for_storage(symbol), timeframe.upper()),
    )


def latest_prediction_for_model(model_path: str) -> dict | None:
    item = row(
        """
        SELECT * FROM scalp_shadow_predictions
        WHERE model_path=?
        ORDER BY bar_timestamp DESC,id DESC LIMIT 1
        """,
        (model_path,),
    )
    if not item:
        return None
    result = dict(item)
    payload = json_object(result.get("payload"))
    result.update({key: value for key, value in payload.items() if key not in result})
    return result


def contract_from_registry(registry: dict) -> dict:
    manifest = json_object(registry.get("manifest"))
    dataset = manifest.get("dataset_manifest") or {}
    extra = dataset.get("extra") or {}
    return extra.get("bot_execution_contract") or {}


def numbers_close(left, right, tolerance: float = 1e-6) -> bool:
    try:
        return math.isclose(float(left), float(right), abs_tol=tolerance, rel_tol=0.0)
    except (TypeError, ValueError):
        return False


def execution_contract_reasons(bot: dict, registry: dict) -> list[str]:
    contract = contract_from_registry(registry)
    if not contract:
        return ["artifact has no explicit bot execution contract; retrain with bot execution configuration"]
    reasons = []
    if int(contract.get("bot_id") or 0) != int(bot.get("id") or 0):
        reasons.append(f"artifact is linked to bot #{contract.get('bot_id')}, not bot #{bot.get('id')}")
    if str(contract.get("timeframe") or "").upper() != str(bot.get("timeframe") or "").upper():
        reasons.append(f"artifact timeframe {contract.get('timeframe')} differs from bot timeframe {bot.get('timeframe')}")
    if str(contract.get("strategy_mode") or "").lower() != str(bot.get("strategy_mode") or "").lower():
        reasons.append(f"artifact mode {contract.get('strategy_mode')} differs from bot mode {bot.get('strategy_mode')}")
    stop_mult, target_mult = effective_atr_multipliers(bot)
    if contract.get("atr_stop_mult") is not None and not numbers_close(contract.get("atr_stop_mult"), stop_mult):
        reasons.append(f"artifact stop {contract.get('atr_stop_mult')} ATR differs from effective bot stop {stop_mult} ATR")
    if contract.get("atr_target_mult") is not None and not numbers_close(contract.get("atr_target_mult"), target_mult):
        reasons.append(f"artifact target {contract.get('atr_target_mult')} ATR differs from effective bot target {target_mult} ATR")
    if int(contract.get("bot_max_spread_points") or 0) != int(bot.get("max_spread_points") or 0):
        reasons.append(f"artifact spread gate {contract.get('bot_max_spread_points')} differs from bot gate {bot.get('max_spread_points')}")
    return reasons


def validation_quality_reasons(registry: dict, prediction: dict) -> list[str]:
    reasons = []
    if not bool(registry.get("validation_edge")) or not bool(prediction.get("validation_edge")):
        reasons.append("artifact does not currently carry validated out-of-sample edge")
    summary = json_object(registry.get("validation_summary"))
    out_of_sample = prediction.get("out_of_sample") or summary.get("out_of_sample") or {}
    trades = int(out_of_sample.get("trades") or summary.get("trades") or 0)
    if trades < MIN_AUTONOMOUS_TRADES:
        reasons.append(f"only {trades} validation trades; at least {MIN_AUTONOMOUS_TRADES} required for autonomous gating")
    expectancy = out_of_sample.get("expectancy_r")
    if expectancy is not None and float(expectancy) <= 0:
        reasons.append("out-of-sample expectancy is not positive")
    stress = prediction.get("stress_2x") or summary.get("stress_2x") or {}
    stress_expectancy = stress.get("expectancy_r")
    if stress and stress_expectancy is not None and float(stress_expectancy) <= 0:
        reasons.append("2x spread-stress expectancy is not positive")
    if prediction.get("label_version") != "scalp-dynamic-atr-v2":
        reasons.append(f"unsupported label version {prediction.get('label_version') or 'unknown'}")
    if (prediction.get("execution_mode") or "shadow_only") != "shadow_only":
        reasons.append("artifact is not marked shadow-only")
    return reasons


def directional_quality(prediction: dict) -> dict:
    signal = prediction.get("raw_model_signal") or "flat"
    if signal not in {"long", "short"}:
        return {
            "signal": "flat", "bias": "neutral", "confidence": 0.0, "risk_multiplier": 0.0,
            "tradable": False, "reason": "model is flat or abstaining",
        }
    probability = prediction.get("probability_long") if signal == "long" else prediction.get("probability_short")
    threshold = prediction.get("threshold_long") if signal == "long" else prediction.get("threshold_short")
    try:
        probability = float(probability)
        threshold = float(threshold)
    except (TypeError, ValueError):
        return {
            "signal": signal, "bias": "blocked", "confidence": 0.0, "risk_multiplier": 0.0,
            "tradable": False, "reason": "calibrated probability or abstention threshold unavailable",
        }
    if probability < threshold:
        return {
            "signal": signal, "bias": "neutral", "confidence": probability, "risk_multiplier": 0.0,
            "tradable": False, "reason": f"calibrated probability {probability:.3f} is below abstention threshold {threshold:.3f}",
        }
    edge = probability - threshold
    # Transparent deterministic quality ladder. This never increases risk above the
    # configured bot risk; it only scales down marginal signals inside the EA's cap.
    if edge >= 0.10:
        risk_multiplier = 1.0
        quality = "strong"
    elif edge >= 0.05:
        risk_multiplier = 0.75
        quality = "adequate"
    else:
        risk_multiplier = 0.50
        quality = "marginal"
    return {
        "signal": signal,
        "bias": "long_only" if signal == "long" else "short_only",
        "confidence": probability,
        "threshold": threshold,
        "probability_edge": edge,
        "risk_multiplier": risk_multiplier,
        "tradable": True,
        "reason": f"{quality} validated {signal} signal: calibrated {probability:.3f} vs threshold {threshold:.3f}",
    }


def evaluate_symbol(bot: dict, symbol: str) -> dict:
    timeframe = str(bot.get("timeframe") or "M15").upper()
    registry = registry_champion(symbol, timeframe)
    if not registry:
        return {"symbol": symbol, "tradable": False, "bias": "blocked", "risk_multiplier": 0.0,
                "reason": "no promoted shadow-champion scalp artifact for this symbol/timeframe"}
    prediction = latest_prediction_for_model(registry.get("model_path") or "")
    if not prediction:
        return {"symbol": symbol, "tradable": False, "bias": "blocked", "risk_multiplier": 0.0,
                "reason": "no recorded shadow prediction for the promoted artifact", "model_registry_id": registry.get("id")}

    reasons = execution_contract_reasons(bot, registry) + validation_quality_reasons(registry, prediction)
    opens_at, valid_until = entry_window(prediction, timeframe)
    now = utc_now()
    if not valid_until or now > valid_until:
        reasons.append("latest prediction is outside the next-open execution window")
    quality = directional_quality(prediction)
    if not quality.get("tradable"):
        reasons.append(quality.get("reason") or "signal is not tradable")
    tradable = not reasons and bool(quality.get("tradable"))
    return {
        "symbol": symbol,
        "tradable": tradable,
        "bias": quality.get("bias") if tradable else ("neutral" if quality.get("signal") == "flat" else "blocked"),
        "signal": quality.get("signal"),
        "confidence": float(quality.get("confidence") or 0.0),
        "threshold": quality.get("threshold"),
        "probability_edge": quality.get("probability_edge"),
        "risk_multiplier": float(quality.get("risk_multiplier") or 0.0) if tradable else 0.0,
        "reason": quality.get("reason") if tradable else "; ".join(reasons[:5]),
        "reasons": reasons,
        "model_registry_id": registry.get("id"),
        "model_path": registry.get("model_path"),
        "bar_timestamp": prediction.get("bar_timestamp"),
        "entry_opens_at": opens_at.isoformat() if opens_at else "",
        "valid_until": valid_until.isoformat() if valid_until else "",
        "validation_edge": bool(prediction.get("validation_edge")),
        "calibration_method": prediction.get("calibration_method") or "",
    }


def combine_symbol_evaluations(evaluations: list[dict]) -> dict:
    if not evaluations:
        return {"bias": "blocked", "risk_multiplier": 0.0, "tradable": False, "reason": "bot has no configured symbols"}
    tradable = [item for item in evaluations if item.get("tradable")]
    if len(tradable) != len(evaluations):
        blocked = [item for item in evaluations if not item.get("tradable")]
        return {
            "bias": "blocked", "risk_multiplier": 0.0, "tradable": False,
            "reason": f"not all symbols pass autonomous analysis; first blocker: {blocked[0]['symbol']}: {blocked[0]['reason']}",
        }
    biases = {item.get("bias") for item in tradable}
    if len(biases) != 1:
        return {"bias": "blocked", "risk_multiplier": 0.0, "tradable": False,
                "reason": "validated symbol directions disagree; control file has only one global bias"}
    return {
        "bias": tradable[0]["bias"],
        "risk_multiplier": min(float(item.get("risk_multiplier") or 0.0) for item in tradable),
        "tradable": True,
        "reason": "; ".join(f"{item['symbol']}: {item['reason']}" for item in tradable)[:700],
    }


def latest_applied_decision(bot: dict) -> dict | None:
    """Newest still-fresh authoritative decision for this bot.

    Covers both owner-applied decisions and self-governed ones (the app marks
    its own with payload.self_governed). A decision stays authoritative for
    its prediction horizon; after that the supervisor makes a new one rather
    than trading on stale judgment.
    """
    item = row(
        """
        SELECT * FROM ai_decisions
        WHERE bot_id=? AND applied=1
        ORDER BY id DESC LIMIT 1
        """,
        (bot.get("id"),),
    )
    if not item:
        return None
    created = parse_timestamp(item.get("created_at"))
    horizon = int(item.get("prediction_horizon_bars") or 16)
    expires = created + timedelta(minutes=timeframe_minutes_value(bot.get("timeframe")) * horizon) if created else None
    if not expires or utc_now() > expires:
        return None
    payload = json_object(item.get("payload"))
    return {
        "id": item.get("id"),
        "ai_bias": payload.get("ai_bias") or "neutral",
        "risk_multiplier": payload.get("risk_multiplier") if payload.get("risk_multiplier") is not None else item.get("risk_multiplier"),
        "news_block": bool(payload.get("news_block")),
        "confidence": item.get("confidence"),
        "action": item.get("action") or "",
        "self_governed": bool(payload.get("self_governed")),
        "expires_at": expires.isoformat(),
    }


ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNH",
    "SGD", "HKD", "NOK", "SEK", "MXN", "ZAR", "TRY", "PLN",
}
SELF_GOVERN_LOOKAHEAD_HOURS = 24


def symbol_currencies(symbol: str) -> list[str]:
    """Currencies whose macro events can plausibly move this symbol."""
    from .synthetic_instruments import is_synthetic_symbol

    if is_synthetic_symbol(symbol):
        return []
    code = re.sub(r"[^A-Z]", "", symbol.upper())
    if len(code) >= 6 and code[:3] in ISO_CURRENCIES and code[3:6] in ISO_CURRENCIES:
        return [code[:3], code[3:6]]
    return ["USD"]


def market_drift(symbol: str, timeframe: str, bars: int = 16) -> str:
    found = rows(
        """
        SELECT close FROM market_bars
        WHERE symbol=? AND timeframe=?
        ORDER BY timestamp DESC LIMIT ?
        """,
        (normalize_symbol_for_storage(symbol).upper(), timeframe.upper(), bars + 1),
    )
    closes = [float(item["close"]) for item in found if item.get("close") is not None]
    if len(closes) < 2 or not closes[-1]:
        return "no stored bars"
    change = (closes[0] - closes[-1]) / closes[-1] * 100
    return f"{change:+.2f}% over the last {len(closes) - 1} {timeframe} bars"


def upcoming_events_context(symbols: list[str], hours: int = SELF_GOVERN_LOOKAHEAD_HOURS) -> str:
    currencies = sorted({currency for symbol in symbols for currency in symbol_currencies(symbol)})
    if not currencies:
        return "none (symbols are synthetic/RNG-priced; the macro calendar does not apply)"
    now = utc_now()
    marks = ",".join("?" for _ in currencies)
    events = rows(
        f"""
        SELECT title, currency, importance, timestamp, actual, forecast, previous
        FROM economic_events
        WHERE timestamp>=? AND timestamp<=? AND currency IN ({marks})
          AND lower(importance) IN ('high','medium')
        ORDER BY timestamp ASC LIMIT 8
        """,
        (now.strftime("%Y-%m-%dT%H:%M:%SZ"), (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"), *currencies),
    )
    if not events:
        return f"no high/medium impact events in the next {hours}h for {', '.join(currencies)}"
    lines = []
    for event in events:
        detail = f"forecast {event['forecast']} vs previous {event['previous']}" if event.get("forecast") is not None else "no forecast stored"
        if event.get("actual") is not None:
            detail = f"actual {event['actual']} vs {detail}"
        lines.append(f"{event['title']} [{event['currency']}, {event['importance']}] at {event['timestamp']} ({detail})")
    return "; ".join(lines)


def self_governance_context(bot: dict, symbols: list[str], timeframe: str) -> str:
    parts = [
        f"Self-governing decision for bot '{bot.get('name')}' trading {', '.join(symbols) or 'no symbols'} "
        f"on {timeframe} in {bot.get('strategy_mode') or 'adaptive'} mode.",
        f"Upcoming macro events for traded currencies (next {SELF_GOVERN_LOOKAHEAD_HOURS}h): "
        f"{upcoming_events_context(symbols)}",
    ]
    drift = "; ".join(f"{symbol}: {market_drift(symbol, timeframe)}" for symbol in symbols[:3])
    parts.append(f"Recent market drift: {drift or 'no stored bars'}.")
    snapshot = row("SELECT * FROM equity_snapshots WHERE magic=? ORDER BY id DESC LIMIT 1", (bot.get("magic"),))
    if snapshot:
        parts.append(
            f"Latest recorded account state: equity {snapshot.get('equity')}, balance {snapshot.get('balance')}, "
            f"floating {snapshot.get('floating_profit')}, positions {snapshot.get('positions')}."
        )
    runtime = bot_runtime(bot)
    if runtime.get("ea_connected"):
        parts.append(
            f"Live EA state: {runtime.get('ea_positions') or 0} open position(s), "
            f"equity {runtime.get('ea_equity')}, halted={bool(runtime.get('ea_halted'))}."
        )
    return "\n".join(parts)


def self_governed_decision(bot: dict) -> dict | None:
    """Make and approve a bounded decision on the app's own authority.

    At full-autonomous the app is the owner: it assembles the context it can
    see (calendar, market drift, account state), asks the same decision engine
    the owner uses in Market Analysis, records the outcome as a self-approved
    decision, and carries it until the horizon expires.
    """
    symbols = bot_symbols(bot)
    if not symbols:
        return None
    primary = symbols[0]
    timeframe = str(bot.get("timeframe") or "M15").upper()
    context = self_governance_context(bot, symbols, timeframe)
    try:
        decision = analyze(primary, timeframe, context)
    except Exception:
        return None
    horizon = int(decision.get("prediction_horizon_bars") or 16)
    feature_version = decision.get("feature_version") or (
        "external-llm-risk-governor-v1" if decision.get("provider") else "embedded-context-risk-governor-v1"
    )
    stored_payload = {
        **decision,
        "applied": True,
        "self_governed": True,
        "applied_requested": False,
        "autonomy_level": "full-autonomous",
        "context": context[:1200],
    }
    decision_id = execute(
        """
        INSERT INTO ai_decisions(
            bot_id,account_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload,
            provider,model,fallback,prediction_target,prediction_horizon_bars,feature_version,execution_owner,applied
        )
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            bot.get("id"), bot.get("account_id"), primary, timeframe,
            decision["action"], decision["confidence"], decision["risk_multiplier"], decision["rationale"],
            json.dumps(stored_payload), decision.get("provider", ""), decision.get("model", ""),
            int(bool(decision.get("fallback"))), "risk-governor-control", horizon,
            feature_version, "deterministic-ea", 1,
        ),
    )
    expires = utc_now() + timedelta(minutes=timeframe_minutes_value(timeframe) * horizon)
    return {
        "id": decision_id,
        "ai_bias": decision.get("ai_bias") or "neutral",
        "risk_multiplier": decision.get("risk_multiplier"),
        "news_block": bool(decision.get("news_block")),
        "confidence": decision.get("confidence"),
        "action": decision.get("action") or "",
        "self_governed": True,
        "expires_at": expires.isoformat(),
    }


def preserve_control_state(bot: dict) -> dict:
    existing = read_control_file(bot.get("control_file") or "MoneyMore_control.csv", bot_files_root(bot))
    halted = bot.get("status") == "halted"
    return {
        "existing": existing,
        "enabled": control_bool(existing.get("enabled"), bot.get("status") == "running"),
        "kill_switch": control_bool(existing.get("kill_switch"), halted),
        "news_block": control_bool(existing.get("news_block"), False),
    }


def write_supervision(bot: dict, evaluation: dict, combined: dict, *, signal_bias: str | None = None) -> dict:
    state = preserve_control_state(bot)
    now = utc_now()
    valid_until = parse_timestamp(combined.get("valid_until")) or (
        parse_timestamp(evaluation.get("valid_until")) if evaluation else None
    )
    analysis = {
        "analysis_epoch": epoch(now),
        "analysis_bar_epoch": epoch(parse_timestamp((evaluation or {}).get("bar_timestamp"))),
        "analysis_valid_until_epoch": epoch(valid_until),
        "analysis_signal": signal_bias or combined.get("bias") or "blocked",
        "analysis_confidence": f"{float((evaluation or {}).get('confidence') or 0.0):.4f}",
        "analysis_reason": (combined.get("reason") or "autonomous analysis unavailable")[:110],
    }
    news_block = combined.get("news_block")
    path = write_bot_control(
        bot,
        enabled=state["enabled"],
        kill_switch=state["kill_switch"],
        risk_multiplier=max(0.0, min(1.0, float(combined.get("risk_multiplier") or 0.0))),
        news_block=state["news_block"] if news_block is None else bool(news_block),
        ai_bias=combined.get("bias") or "blocked",
        analysis_fields=analysis,
    )
    return {"path": str(path), "analysis": analysis, "control_version_written": True}


def analysis_already_current(bot: dict, evaluation: dict, bias: str, reason: str = "") -> bool:
    existing = read_control_file(bot.get("control_file") or "MoneyMore_control.csv", bot_files_root(bot))
    fields = analysis_fields_from_control(existing)
    if evaluation:
        return bool(
            fields.get("analysis_bar_epoch")
            and str(fields.get("analysis_bar_epoch")) == str(epoch(parse_timestamp(evaluation.get("bar_timestamp"))))
            and existing.get("ai_bias") == bias
            and fields.get("analysis_valid_until_epoch")
        )
    return bool(
        existing.get("ai_bias") == bias
        and fields.get("analysis_signal") == bias
        and (fields.get("analysis_reason") or "") == (reason or "")[:110]
    )


def record_autonomy_decision(bot: dict, evaluation: dict, combined: dict) -> None:
    payload = {
        "autonomy_level": bot.get("autonomy_level"),
        "evaluation": evaluation or {},
        "combined": combined,
        "deterministic_boundary": "pre-trade control-file gating only; the EA remains the sole execution authority",
    }
    execute(
        """
        INSERT INTO ai_decisions(bot_id,account_id,symbol,timeframe,action,confidence,risk_multiplier,rationale,payload,provider,model,fallback)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            bot.get("id"), bot.get("account_id"), (evaluation or {}).get("symbol") or "", bot.get("timeframe") or "",
            "autonomous-pretrade-analysis", float((evaluation or {}).get("confidence") or 0.0),
            float(combined.get("risk_multiplier") or 0.0), (combined.get("reason") or "")[:2000],
            json.dumps(payload), "autonomous-supervisor", (evaluation or {}).get("model_path") or "", 0,
        ),
    )


def supervise_bot(bot: dict, *, force: bool = False) -> dict:
    level = normalize_autonomy_level(bot.get("autonomy_level"))
    runtime = bot_runtime(bot)
    result = {
        "bot_id": bot.get("id"), "bot_name": bot.get("name"), "autonomy_level": level,
        "ea_connected": runtime.get("ea_connected"), "positions": runtime.get("ea_positions"),
        "written": False, "tradable": False, "bias": "neutral", "risk_multiplier": 0.0,
    }
    symbols = bot_symbols(bot)
    evaluations = [evaluate_symbol(bot, symbol) for symbol in symbols]
    evaluation = min(evaluations, key=lambda item: item.get("valid_until") or "9999") if evaluations else {}
    computed = combine_symbol_evaluations(evaluations)
    result["evaluations"] = evaluations
    computed_bias = computed.get("bias") or "blocked"
    signal_bias = computed_bias

    if level == "full-autonomous":
        # Power of attorney: the app is the owner. It carries the newest
        # authoritative decision (its own or the owner's latest applied word),
        # makes a fresh self-governed decision when none is current, uses
        # validated signals when they exist, and only leaves the EA to its own
        # closed-bar analysis when the app genuinely has nothing to say.
        decision = latest_applied_decision(bot)
        if not decision:
            decision = self_governed_decision(bot)
        if decision:
            origin = "self-governed" if decision.get("self_governed") else "owner-applied"
            signal_bias = str(decision.get("ai_bias") or "neutral")
            combined = {
                "bias": signal_bias,
                "risk_multiplier": max(0.0, min(1.0, float(decision.get("risk_multiplier") or 0.0))),
                "news_block": bool(decision.get("news_block")),
                "tradable": True,
                "valid_until": decision.get("expires_at"),
                "dedupe_on_decision": True,
                "reason": f"{origin} decision #{decision['id']} ({decision.get('action') or 'bounded analysis'}) in force until {decision.get('expires_at')}",
            }
        elif computed.get("tradable"):
            pass
        else:
            combined = {
                "bias": "neutral", "risk_multiplier": 1.0, "tradable": True,
                "reason": f"full autonomy with no fresh decision or validated signal; EA trades its own analysis ({computed.get('reason')})"[:700],
            }
    elif level == "analysis-only":
        # Entries stay blocked; the computed signal is still written so the
        # dashboard and the control file show what the analysis would do.
        combined = {
            "bias": "blocked", "risk_multiplier": 0.0, "tradable": False,
            "reason": f"analysis-only blocks new entries; computed signal: {computed.get('reason')}"[:700],
        }
    elif level == "analysis-signal":
        # Advisory direction filter: the EA trades its own deterministic setups,
        # constrained to the signal direction only while the analysis is fresh
        # and validated. Missing/stale analysis does not gate entries.
        advisory = computed_bias if computed.get("tradable") else "neutral"
        combined = {
            "bias": advisory, "risk_multiplier": 1.0, "tradable": True,
            "reason": f"advisory signal filter {advisory}: {computed.get('reason')}"[:700],
        }
    elif level == "semi-autonomous":
        combined = {
            **computed,
            "risk_multiplier": min(0.5, float(computed.get("risk_multiplier") or 0.0)),
            "reason": f"{computed.get('reason') or ''} (semi-autonomous caps entry risk at 50%)"[:700],
        }
    else:  # guided-autonomous
        combined = computed

    result.update({
        "tradable": bool(combined.get("tradable")), "bias": combined.get("bias"),
        "risk_multiplier": combined.get("risk_multiplier"), "reason": combined.get("reason"),
    })
    current = analysis_already_current(
        bot,
        None if combined.get("dedupe_on_decision") else evaluation,
        combined.get("bias") or "blocked",
        combined.get("reason") or "",
    )
    if force or not current:
        write_result = write_supervision(bot, evaluation, combined, signal_bias=signal_bias)
        result.update(write_result)
        result["written"] = True
        record_autonomy_decision(bot, evaluation, combined)
    else:
        result["reason"] = f"{result.get('reason') or ''} (control already current)".strip()
    return result


def supervise_autonomous_bots(*, bot_id: int | None = None, force: bool = False) -> dict:
    if bot_id is not None:
        bots = rows("SELECT * FROM bots WHERE id=?", (bot_id,))
    else:
        bots = rows("SELECT * FROM bots WHERE status='running' ORDER BY id")
    results = []
    for bot in bots:
        if not int(bot.get("ai_enabled") or 0) and normalize_autonomy_level(bot.get("autonomy_level")) in {
            "analysis-signal", "semi-autonomous", "guided-autonomous",
        }:
            results.append({"bot_id": bot.get("id"), "bot_name": bot.get("name"), "written": False, "tradable": False,
                            "bias": "blocked", "risk_multiplier": 0.0, "reason": "AI supervision is disabled for this bot"})
            continue
        try:
            results.append(supervise_bot(bot, force=force))
        except Exception as exc:
            results.append({"bot_id": bot.get("id"), "bot_name": bot.get("name"), "written": False, "tradable": False,
                            "bias": "blocked", "risk_multiplier": 0.0, "error": str(exc)[:500]})
    return {
        "timestamp": utc_now().isoformat(),
        "bots": results,
        "policy": {
            "analysis-only": "the supervisor computes and records the ML signal every cycle but new entries stay blocked; deterministic management continues",
            "analysis-signal": "advisory: the EA trades its own setups; a fresh validated signal restricts direction, stale or missing analysis does not gate",
            "semi-autonomous": "full ML artifact gate required and entries run at half the configured risk",
            "guided-autonomous": "entries require a promoted compatible shadow-champion artifact, positive validated evidence, calibrated threshold pass, and fresh next-open analysis",
            "full-autonomous": "deterministic EA analysis can trade inside configured hard limits without an ML artifact gate",
            "legacy_aliases": "manual-guarded=analysis-only; ml-gated-autonomous=guided-autonomous; guarded-autonomous=full-autonomous",
            "execution_boundary": "the supervisor never sends orders; it only constrains the deterministic EA control file",
        },
    }

"""Outcome evaluation for AI decisions.

Decisions mean nothing without measurement. This module joins past AI
decisions to stored market bars and records what price actually did after
the decision, so providers and modes can be compared on evidence rather
than vibes. It records facts (forward return, directional agreement where
the bias was directional); it does not judge profitability.
"""

import json
from datetime import datetime, timedelta, timezone

from ..db import execute, rows

TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


def timeframe_minutes(timeframe: str) -> int:
    value = (timeframe or "").upper()
    if value in TIMEFRAME_MINUTES:
        return TIMEFRAME_MINUTES[value]
    try:
        if value.startswith("MN"):
            return int(value[2:] or "1") * 43200
        unit = value[0]
        amount = int(value[1:])
        if unit == "M":
            return amount
        if unit == "H":
            return amount * 60
        if unit == "D":
            return amount * 1440
        if unit == "W":
            return amount * 10080
    except (IndexError, ValueError):
        pass
    return 15


def fresh_bar_window(timeframe: str) -> timedelta:
    # A bar timestamp is the bar open time. Allow normal ingestion delay after the
    # bar closes, but do not treat days/weeks-old research data as a decision-time quote.
    return timedelta(minutes=timeframe_minutes(timeframe) * 3 + 10)


def parse_stamp(value: str) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp


def load_close_series(symbol: str, timeframe: str, preferred_source: str = "") -> list[tuple[datetime, float]]:
    sources = rows(
        """
        SELECT DISTINCT source FROM market_bars
        WHERE symbol=? AND timeframe=?
        ORDER BY CASE WHEN source=? THEN 0 ELSE 1 END, source
        """,
        (symbol.upper(), timeframe.upper(), preferred_source),
    )
    if not sources:
        return []
    source = sources[0]["source"]
    data = rows(
        "SELECT timestamp, close FROM market_bars WHERE source=? AND symbol=? AND timeframe=? ORDER BY timestamp",
        (source, symbol.upper(), timeframe.upper()),
    )
    series = []
    for item in data:
        stamp = parse_stamp(item["timestamp"])
        if stamp is not None:
            series.append((stamp, float(item["close"])))
    return series


def evaluate_decision(decision: dict, series: list[tuple[datetime, float]], horizon_bars: int) -> dict | None:
    try:
        contracted_horizon = int(decision.get("prediction_horizon_bars") or horizon_bars)
    except (TypeError, ValueError):
        contracted_horizon = int(horizon_bars)
    contracted_horizon = max(1, min(500, contracted_horizon))
    if len(series) < contracted_horizon + 2:
        return None
    decided_at = parse_stamp(decision["created_at"])
    if decided_at is None:
        return None
    recorded_reference = parse_stamp(decision.get("reference_bar_timestamp") or "")
    reference_stamp = recorded_reference or decided_at
    entry_index = None
    for index, (stamp, _close) in enumerate(series):
        if stamp <= reference_stamp:
            entry_index = index
        else:
            break
    if entry_index is None:
        return None
    minutes = timeframe_minutes(decision.get("timeframe") or "")
    if recorded_reference is None:
        # Legacy rows did not store the exact decision-time bar. Their decision
        # timestamp falls inside a forming bar, so step back to the last bar that
        # was already closed instead of using a nonexistent forming-bar close.
        while entry_index >= 0 and series[entry_index][0] + timedelta(minutes=minutes) > decided_at:
            entry_index -= 1
        if entry_index < 0:
            return None
    entry_stamp = series[entry_index][0]
    reference_close = entry_stamp + timedelta(minutes=minutes)
    if reference_close > decided_at or decided_at - reference_close > fresh_bar_window(decision.get("timeframe") or ""):
        return None
    outcome_index = entry_index + contracted_horizon
    if outcome_index >= len(series):
        return None
    entry_close = series[entry_index][1]
    outcome_close = series[outcome_index][1]
    if entry_close <= 0:
        return None
    forward_return = (outcome_close / entry_close - 1.0) * 100.0
    direction_correct = None
    try:
        payload = json.loads(decision.get("payload") or "{}")
    except ValueError:
        payload = {}
    bias = payload.get("ai_bias", "neutral")
    if bias == "long_only":
        direction_correct = 1 if forward_return > 0 else 0
    elif bias == "short_only":
        direction_correct = 1 if forward_return < 0 else 0

    cost_adjusted_return = None
    cost_exceeded = None
    try:
        expected_cost = float(decision.get("expected_round_trip_cost_pct"))
    except (TypeError, ValueError):
        expected_cost = None
    if expected_cost is not None and bias in {"long_only", "short_only"}:
        directional_return = forward_return if bias == "long_only" else -forward_return
        cost_adjusted_return = round(directional_return - expected_cost, 4)
        cost_exceeded = int(directional_return <= expected_cost)
    return {
        "outcome_return_pct": round(forward_return, 4),
        "outcome_direction_correct": direction_correct,
        "outcome_horizon_bars": int(contracted_horizon),
        "outcome_reference_price": float(entry_close),
        "outcome_cost_adjusted_return_pct": cost_adjusted_return,
        "outcome_cost_exceeded": cost_exceeded,
    }


def evaluate_pending_outcomes(horizon_bars: int = 16, limit: int = 100) -> dict:
    pending = rows(
        """
        SELECT id, symbol, timeframe, payload, created_at, prediction_horizon_bars, reference_bar_timestamp, reference_source, expected_round_trip_cost_pct
        FROM ai_decisions
        WHERE outcome_evaluated_at IS NULL AND symbol != '' AND timeframe != ''
        ORDER BY id DESC LIMIT ?
        """,
        (max(1, min(500, limit)),),
    )
    evaluated = 0
    insufficient = 0
    series_cache: dict[tuple[str, str, str], list] = {}
    for decision in pending:
        preferred_source = decision.get("reference_source") or ""
        key = (decision["symbol"], decision["timeframe"], preferred_source)
        if key not in series_cache:
            series_cache[key] = load_close_series(decision["symbol"], decision["timeframe"], preferred_source)
        result = evaluate_decision(decision, series_cache[key], horizon_bars)
        if result is None:
            insufficient += 1
            continue
        execute(
            """
            UPDATE ai_decisions
            SET outcome_return_pct=?, outcome_direction_correct=?, outcome_horizon_bars=?, outcome_reference_price=?,
                outcome_cost_adjusted_return_pct=?, outcome_cost_exceeded=?, outcome_evaluated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (
                result["outcome_return_pct"],
                result["outcome_direction_correct"],
                result["outcome_horizon_bars"],
                result["outcome_reference_price"],
                result["outcome_cost_adjusted_return_pct"],
                result["outcome_cost_exceeded"],
                decision["id"],
            ),
        )
        evaluated += 1
    return {"evaluated": evaluated, "pending_skipped": insufficient, "horizon_bars": horizon_bars}


def provider_scorecard() -> list[dict]:
    return rows(
        """
        SELECT
            CASE WHEN fallback = 1 THEN 'fallback' WHEN provider = '' THEN 'embedded-rules' ELSE provider || '/' || model END AS engine,
            COUNT(*) AS decisions,
            SUM(fallback) AS fallbacks,
            ROUND(AVG(confidence), 3) AS avg_confidence,
            ROUND(AVG(outcome_return_pct), 4) AS avg_forward_return_pct,
            ROUND(AVG(outcome_cost_adjusted_return_pct), 4) AS avg_cost_adjusted_return_pct,
            SUM(CASE WHEN outcome_cost_exceeded = 1 THEN 1 ELSE 0 END) AS cost_exceeded_count,
            SUM(CASE WHEN outcome_direction_correct = 1 THEN 1 ELSE 0 END) AS directional_hits,
            SUM(CASE WHEN outcome_direction_correct = 0 THEN 1 ELSE 0 END) AS directional_misses,
            SUM(CASE WHEN outcome_evaluated_at IS NOT NULL THEN 1 ELSE 0 END) AS outcomes_evaluated
        FROM ai_decisions
        GROUP BY engine
        ORDER BY decisions DESC
        """
    )

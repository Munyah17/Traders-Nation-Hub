"""Outcome evaluation for AI decisions.

Decisions mean nothing without measurement. This module joins past AI
decisions to stored market bars and records what price actually did after
the decision, so providers and modes can be compared on evidence rather
than vibes. It records facts (forward return, directional agreement where
the bias was directional); it does not judge profitability.
"""

import json
from datetime import datetime, timezone

from ..db import execute, rows

TIMEFRAME_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}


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


def load_close_series(symbol: str, timeframe: str) -> list[tuple[datetime, float]]:
    sources = rows(
        "SELECT DISTINCT source FROM market_bars WHERE symbol=? AND timeframe=?",
        (symbol.upper(), timeframe.upper()),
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
    if len(series) < horizon_bars + 2:
        return None
    decided_at = parse_stamp(decision["created_at"])
    if decided_at is None:
        return None
    entry_index = None
    for index, (stamp, _close) in enumerate(series):
        if stamp <= decided_at:
            entry_index = index
        else:
            break
    if entry_index is None:
        return None
    outcome_index = entry_index + horizon_bars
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
    return {
        "outcome_return_pct": round(forward_return, 4),
        "outcome_direction_correct": direction_correct,
    }


def evaluate_pending_outcomes(horizon_bars: int = 16, limit: int = 100) -> dict:
    pending = rows(
        """
        SELECT id, symbol, timeframe, payload, created_at FROM ai_decisions
        WHERE outcome_evaluated_at IS NULL AND symbol != '' AND timeframe != ''
        ORDER BY id DESC LIMIT ?
        """,
        (max(1, min(500, limit)),),
    )
    evaluated = 0
    insufficient = 0
    series_cache: dict[tuple[str, str], list] = {}
    for decision in pending:
        key = (decision["symbol"], decision["timeframe"])
        if key not in series_cache:
            series_cache[key] = load_close_series(decision["symbol"], decision["timeframe"])
        result = evaluate_decision(decision, series_cache[key], horizon_bars)
        if result is None:
            insufficient += 1
            continue
        execute(
            """
            UPDATE ai_decisions
            SET outcome_return_pct=?, outcome_direction_correct=?, outcome_evaluated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (result["outcome_return_pct"], result["outcome_direction_correct"], decision["id"]),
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
            SUM(CASE WHEN outcome_direction_correct = 1 THEN 1 ELSE 0 END) AS directional_hits,
            SUM(CASE WHEN outcome_direction_correct = 0 THEN 1 ELSE 0 END) AS directional_misses,
            SUM(CASE WHEN outcome_evaluated_at IS NOT NULL THEN 1 ELSE 0 END) AS outcomes_evaluated
        FROM ai_decisions
        GROUP BY engine
        ORDER BY decisions DESC
        """
    )

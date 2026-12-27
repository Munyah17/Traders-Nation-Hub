"""Shadow-mode inference for cost-aware scalp models.

Shadow mode deliberately produces zero risk allocation. Predictions are recorded so the
dashboard can compare them with later market movement and EA decisions, but they are not
written as executable trade instructions and must not bypass normal EA gates.
"""

import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ..db import execute, row, rows
from .training_pipeline import build_feature_frame, jsonable, timeframe_minutes


def load_scalp_artifact(path: str | Path) -> dict:
    artifact = joblib.load(path)
    if not isinstance(artifact, dict) or "models" not in artifact or "metadata" not in artifact:
        raise RuntimeError("invalid scalp shadow artifact")
    metadata = artifact.get("metadata") or {}
    if metadata.get("artifact_type") != "scalp_shadow":
        raise RuntimeError("model artifact is not a scalp shadow artifact")
    return artifact


def latest_scalp_model_path(symbol: str | None = None, timeframe: str | None = None, source: str | None = None) -> str:
    clauses = ["status='completed'", "model_path!=''"]
    params: list[str] = []
    if symbol:
        clauses.append("symbol=?")
        params.append(symbol.upper())
    if timeframe:
        clauses.append("timeframe=?")
        params.append(timeframe.upper())
    if source:
        clauses.append("source=?")
        params.append(source)
    candidates = rows(
        f"SELECT model_path FROM training_runs WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT 30",
        tuple(params),
    )
    for item in candidates:
        path = item.get("model_path") or ""
        try:
            load_scalp_artifact(path)
            return path
        except Exception:
            continue
    raise RuntimeError("no completed scalp shadow model is available")


def calibrated_probability(entry: dict, features: pd.DataFrame) -> float | None:
    model = entry.get("model")
    if model is None:
        return None
    raw = float(model.predict_proba(features)[0, 1])
    calibrator = entry.get("calibrator")
    if calibrator is not None:
        raw = float(calibrator.predict([raw])[0])
    return max(0.0, min(1.0, raw))


def compute_scalp_shadow(
    *,
    model_path: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    source: str | None = None,
) -> dict:
    selected_path = model_path or latest_scalp_model_path(symbol, timeframe, source)
    artifact = load_scalp_artifact(selected_path)
    metadata = dict(artifact["metadata"])
    selected_symbol = (symbol or metadata.get("symbol") or "XAUUSD").upper()
    selected_timeframe = (timeframe or metadata.get("timeframe") or "M15").upper()
    selected_source = source or metadata.get("source") or "mt5"
    frame, _ = build_feature_frame(
        symbol=selected_symbol,
        timeframe=selected_timeframe,
        source=selected_source,
        include_macro=bool(metadata.get("include_macro", True)),
        include_calendar=bool(metadata.get("include_calendar", True)),
    )
    if frame.empty:
        raise RuntimeError("no bars are available for scalp shadow inference")
    feature_columns = list(metadata.get("feature_columns") or [])
    if not feature_columns:
        raise RuntimeError("scalp artifact does not contain its feature list")
    for column in feature_columns:
        if column not in frame:
            frame[column] = np.nan
    latest = frame.iloc[[-1]].copy()
    features = latest[feature_columns]
    probabilities = {}
    for side in ("long", "short"):
        probabilities[side] = calibrated_probability((artifact["models"] or {}).get(side) or {}, features)
    thresholds = dict(metadata.get("consensus_abstention_thresholds") or {})
    long_probability = probabilities.get("long")
    short_probability = probabilities.get("short")
    long_threshold = thresholds.get("long")
    short_threshold = thresholds.get("short")
    long_ok = long_probability is not None and long_threshold is not None and long_probability >= long_threshold
    short_ok = short_probability is not None and short_threshold is not None and short_probability >= short_threshold
    if long_ok and short_ok:
        raw_signal = "long" if (long_probability or 0) >= (short_probability or 0) else "short"
    elif long_ok:
        raw_signal = "long"
    elif short_ok:
        raw_signal = "short"
    else:
        raw_signal = "abstain"
    validation_edge = bool(metadata.get("validation_edge"))
    if validation_edge and raw_signal == "long":
        shadow_bias = "long_only"
    elif validation_edge and raw_signal == "short":
        shadow_bias = "short_only"
    else:
        shadow_bias = "neutral"
    bar_timestamp = latest["timestamp"].iloc[0]
    minutes = timeframe_minutes(selected_timeframe)
    valid_until = bar_timestamp + pd.Timedelta(minutes=minutes) if minutes else bar_timestamp
    strongest = max((value for value in probabilities.values() if value is not None), default=None)
    result = {
        "model_path": selected_path,
        "symbol": selected_symbol,
        "timeframe": selected_timeframe,
        "source": selected_source,
        "bar_timestamp": bar_timestamp.isoformat(),
        "valid_until": valid_until.isoformat(),
        "probability_long": long_probability,
        "probability_short": short_probability,
        "threshold_long": long_threshold,
        "threshold_short": short_threshold,
        "raw_model_signal": raw_signal,
        "shadow_bias": shadow_bias,
        "validation_edge": validation_edge,
        "execution_mode": "shadow_only",
        "risk_multiplier": 0.0,
        "confidence": strongest,
        "out_of_sample": metadata.get("out_of_sample") or {},
        "stress_2x": metadata.get("stress_2x") or {},
        "warning": "Shadow-only output: risk multiplier is deliberately zero and this is not an executable trade instruction.",
    }
    return jsonable(result)


def record_scalp_shadow(prediction: dict) -> dict:
    execute(
        """
        INSERT INTO scalp_shadow_predictions(
            model_path,symbol,timeframe,source,bar_timestamp,probability_long,probability_short,
            raw_signal,shadow_bias,validation_edge,execution_mode,payload
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(model_path,bar_timestamp) DO UPDATE SET
            probability_long=excluded.probability_long,
            probability_short=excluded.probability_short,
            raw_signal=excluded.raw_signal,
            shadow_bias=excluded.shadow_bias,
            validation_edge=excluded.validation_edge,
            execution_mode=excluded.execution_mode,
            payload=excluded.payload,
            created_at=CURRENT_TIMESTAMP
        """,
        (
            prediction["model_path"], prediction["symbol"], prediction["timeframe"], prediction["source"],
            prediction["bar_timestamp"], prediction.get("probability_long") or 0.0, prediction.get("probability_short") or 0.0,
            prediction["raw_model_signal"], prediction["shadow_bias"], int(bool(prediction.get("validation_edge"))),
            prediction.get("execution_mode") or "shadow_only", json.dumps(jsonable(prediction)),
        ),
    )
    return prediction


def refresh_scalp_shadow(**kwargs) -> dict:
    return record_scalp_shadow(compute_scalp_shadow(**kwargs))


def public_shadow_row(item: dict | None) -> dict | None:
    if not item:
        return None
    result = dict(item)
    try:
        payload = json.loads(result.get("payload") or "{}")
    except ValueError:
        payload = {}
    result.update({key: value for key, value in payload.items() if key not in result})
    result["validation_edge"] = bool(result.get("validation_edge"))
    return result


def latest_shadow_predictions(limit: int = 10) -> dict:
    limit = max(1, min(100, limit))
    latest = row("SELECT * FROM scalp_shadow_predictions ORDER BY bar_timestamp DESC, id DESC LIMIT 1")
    recent = rows("SELECT * FROM scalp_shadow_predictions ORDER BY bar_timestamp DESC, id DESC LIMIT ?", (limit,))
    return {
        "latest": public_shadow_row(latest),
        "recent": [public_shadow_row(item) for item in recent],
        "execution_mode": "shadow_only",
        "activation_boundary": "Predictions are observational only. Live activation requires explicit owner approval after broker-data validation and successful shadow/demo evidence.",
    }

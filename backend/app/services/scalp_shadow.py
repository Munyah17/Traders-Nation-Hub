"""Shadow-mode inference for cost-aware scalp models.

Shadow mode deliberately produces zero risk allocation. Predictions are recorded so the
dashboard can compare them with later market movement and EA decisions, but they are not
written as executable trade instructions and must not bypass normal EA gates.
"""

import json
import subprocess
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ..config import PROJECT_ROOT
from ..db import execute, row, rows
from .model_governance import registry_state_for_model_path, shadow_champion_model_path
from .scalp_training import BarrierSpec, ScalpCostModel, triple_barrier_outcomes
from .training_pipeline import build_feature_frame, jsonable, load_bars, timeframe_minutes


def load_scalp_artifact(path: str | Path) -> dict:
    artifact = joblib.load(path)
    if not isinstance(artifact, dict) or "models" not in artifact or "metadata" not in artifact:
        raise RuntimeError("invalid scalp shadow artifact")
    metadata = artifact.get("metadata") or {}
    if metadata.get("artifact_type") != "scalp_shadow":
        raise RuntimeError("model artifact is not a scalp shadow artifact")
    return artifact


def latest_scalp_model_path(symbol: str | None = None, timeframe: str | None = None, source: str | None = None) -> str:
    champion = shadow_champion_model_path("scalp_shadow", symbol, timeframe, source)
    if champion:
        try:
            load_scalp_artifact(champion)
            return champion
        except Exception as exc:
            raise RuntimeError("shadow champion artifact is unavailable or invalid; reset or retire it before using challengers") from exc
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
        if registry_state_for_model_path(path).get("status") in {"rejected", "retired"}:
            continue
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
        ON CONFLICT(model_path,bar_timestamp) DO NOTHING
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


def refresh_recent_mt5_bars(symbol: str, timeframe: str) -> dict:
    script = PROJECT_ROOT / "tools" / "import_mt5_live_bars.py"
    if not script.is_file():
        return {"attempted": False, "ok": False, "error": "direct MT5 importer missing"}
    try:
        completed = subprocess.run(
            ["py", "-3.13", str(script), "--symbols", symbol, "--timeframes", timeframe, "--bars", "300"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"attempted": True, "ok": False, "error": str(exc)[:300]}
    output = (completed.stdout or completed.stderr or "").strip()[:500]
    return {"attempted": True, "ok": completed.returncode == 0, "output": output}


def maintain_scalp_shadow() -> dict:
    try:
        model_path = latest_scalp_model_path()
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300], "recorded": False}
    artifact = load_scalp_artifact(model_path)
    metadata = artifact.get("metadata") or {}
    symbol = (metadata.get("symbol") or "XAUUSD").upper()
    timeframe = (metadata.get("timeframe") or "M15").upper()
    source = metadata.get("source") or "mt5"
    import_result = None
    if source == "mt5":
        import_result = refresh_recent_mt5_bars(symbol, timeframe)
    prediction = refresh_scalp_shadow(model_path=model_path, symbol=symbol, timeframe=timeframe, source=source)
    outcomes = evaluate_pending_scalp_shadow()
    return {
        "ok": True,
        "recorded": True,
        "model_path": model_path,
        "bar_timestamp": prediction.get("bar_timestamp"),
        "raw_signal": prediction.get("raw_model_signal"),
        "mt5_import": import_result,
        "outcomes": outcomes,
    }


def artifact_barrier_cost(metadata: dict) -> tuple[BarrierSpec, ScalpCostModel]:
    barrier_data = metadata.get("barriers") or {}
    cost_data = metadata.get("cost_model") or {}
    barriers = BarrierSpec(
        stop_distance=float(barrier_data.get("stop_distance") or 0.0),
        target_distance=float(barrier_data.get("target_distance") or 0.0),
        max_bars=int(barrier_data.get("max_bars") or 0),
    )
    cost = ScalpCostModel(
        spread=float(cost_data.get("spread") or 0.0),
        slippage_price=float(cost_data.get("slippage_price_per_side") or 0.0),
        commission_per_lot=float(cost_data.get("commission_per_lot") or 0.0),
        contract_size=float(cost_data.get("contract_size") or 0.0),
        quote_to_account_rate=float(cost_data.get("quote_to_account_rate") or 1.0),
    )
    barriers.validate()
    return barriers, cost


def bar_frame_index(frame: pd.DataFrame, bar_timestamp: str) -> int | None:
    try:
        target = pd.Timestamp(bar_timestamp)
    except (TypeError, ValueError):
        return None
    if target.tzinfo is None:
        target = target.tz_localize("UTC")
    else:
        target = target.tz_convert("UTC")
    matches = frame.index[frame["timestamp"] == target]
    return int(matches[0]) if len(matches) else None


def evaluate_shadow_prediction(prediction: dict, artifact: dict, frame: pd.DataFrame) -> dict | None:
    signal = prediction.get("raw_signal")
    if signal not in {"long", "short"}:
        return None
    index = bar_frame_index(frame, prediction.get("bar_timestamp") or "")
    if index is None:
        return None
    barriers, cost = artifact_barrier_cost(artifact.get("metadata") or {})
    window = frame.iloc[index:index + barriers.max_bars + 1].reset_index(drop=True)
    outcomes = triple_barrier_outcomes(window, 1 if signal == "long" else -1, barriers, cost)
    if outcomes.empty:
        return None
    outcome = outcomes.iloc[0].to_dict()
    return {
        "hit": str(outcome.get("hit") or ""),
        "bars_held": int(outcome.get("bars_held") or 0),
        "net_r": float(outcome.get("net_r") or 0.0),
        "gross_r": float(outcome.get("gross_r") or 0.0),
    }


def evaluate_pending_scalp_shadow(limit: int = 200) -> dict:
    pending = rows(
        """
        SELECT * FROM scalp_shadow_predictions
        WHERE outcome_evaluated_at IS NULL AND raw_signal IN ('long','short')
        ORDER BY bar_timestamp ASC LIMIT ?
        """,
        (max(1, min(1000, int(limit))),),
    )
    artifacts: dict[str, dict] = {}
    frames: dict[tuple[str, str, str], pd.DataFrame] = {}
    evaluated = 0
    waiting = 0
    errors = 0
    for prediction in pending:
        model_path = prediction.get("model_path") or ""
        key = (prediction.get("symbol") or "", prediction.get("timeframe") or "", prediction.get("source") or "")
        try:
            if model_path not in artifacts:
                artifacts[model_path] = load_scalp_artifact(model_path)
            if key not in frames:
                frames[key] = load_bars(key[0], key[1], key[2])
            outcome = evaluate_shadow_prediction(prediction, artifacts[model_path], frames[key])
        except Exception:
            errors += 1
            continue
        if outcome is None:
            waiting += 1
            continue
        execute(
            """
            UPDATE scalp_shadow_predictions
            SET outcome_hit=?,outcome_bars_held=?,outcome_net_r=?,outcome_gross_r=?,outcome_evaluated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (outcome["hit"], outcome["bars_held"], outcome["net_r"], outcome["gross_r"], prediction["id"]),
        )
        evaluated += 1
    return {"evaluated": evaluated, "waiting_for_horizon_or_bar": waiting, "errors": errors, "pending_scanned": len(pending)}


def scalp_shadow_scorecard() -> list[dict]:
    return rows(
        """
        SELECT
            model_path,
            raw_signal,
            COUNT(*) AS predictions,
            SUM(CASE WHEN outcome_evaluated_at IS NOT NULL THEN 1 ELSE 0 END) AS evaluated,
            ROUND(AVG(outcome_net_r), 4) AS avg_net_r,
            ROUND(SUM(outcome_net_r), 3) AS total_net_r,
            SUM(CASE WHEN outcome_net_r > 0 THEN 1 ELSE 0 END) AS wins,
            SUM(CASE WHEN outcome_net_r < 0 THEN 1 ELSE 0 END) AS losses,
            MAX(bar_timestamp) AS latest_bar
        FROM scalp_shadow_predictions
        GROUP BY model_path,raw_signal
        ORDER BY latest_bar DESC
        LIMIT 30
        """
    )


def latest_shadow_predictions(limit: int = 10) -> dict:
    limit = max(1, min(100, limit))
    latest = row("SELECT * FROM scalp_shadow_predictions ORDER BY bar_timestamp DESC, id DESC LIMIT 1")
    recent = rows("SELECT * FROM scalp_shadow_predictions ORDER BY bar_timestamp DESC, id DESC LIMIT ?", (limit,))
    return {
        "latest": public_shadow_row(latest),
        "recent": [public_shadow_row(item) for item in recent],
        "execution_mode": "shadow_only",
        "scorecard": scalp_shadow_scorecard(),
        "activation_boundary": "Predictions are observational only. Live activation requires explicit owner approval after broker-data validation and successful shadow/demo evidence.",
    }

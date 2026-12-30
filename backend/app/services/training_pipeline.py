import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

try:
    import talib
except ImportError:
    talib = None
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss, log_loss, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ..config import DATA_DIR
from ..db import rows
from .market_data import normalize_symbol_for_storage
from .model_governance import build_dataset_manifest, registry_state_for_model_path, shadow_champion_model_path

MODEL_DIR = DATA_DIR / "models"
RANDOM_STATE = 42

def _require_talib() -> None:
    if talib is None:
        raise RuntimeError("TA-Lib is not installed; technical and candlestick features are unavailable")


CANDLESTICK_PATTERNS = {} if talib is None else {
    "hammer": talib.CDLHAMMER,
    "inverted_hammer": talib.CDLINVERTEDHAMMER,
    "engulfing": talib.CDLENGULFING,
    "doji": talib.CDLDOJI,
    "shooting_star": talib.CDLSHOOTINGSTAR,
    "hanging_man": talib.CDLHANGINGMAN,
    "morning_star": talib.CDLMORNINGSTAR,
    "evening_star": talib.CDLEVENINGSTAR,
    "piercing": talib.CDLPIERCING,
    "dark_cloud": talib.CDLDARKCLOUDCOVER,
    "harami": talib.CDLHARAMI,
    "three_white_soldiers": talib.CDL3WHITESOLDIERS,
    "three_black_crows": talib.CDL3BLACKCROWS,
}

LEAKAGE_NOTE = (
    "Features are calculated only from data available at the close of each bar. "
    "The label uses future returns and those rows are excluded from inference. "
    "TimeSeriesSplit uses a gap equal to the label horizon so training and test windows do not overlap through the target. "
    "Macro observations are merged backward in time after conservative publication-availability lags; event outcomes are not used as features. "
    "Scheduled event timing is treated as publicly known in advance. Calendar fields are masked outside the ingested calendar coverage window, "
    "and source columns present in fewer than 20% of rows are excluded as coverage artifacts."
)


def jsonable(value: Any) -> Any:
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        if not np.isfinite(value):
            return None
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def load_bars(symbol: str, timeframe: str, source: str) -> pd.DataFrame:
    data = rows(
        """
        SELECT timestamp,open,high,low,close,volume,tick_volume,spread_points,spread_price,point_size,spread_provenance,
               broker_server,broker_company,account_login,server_timezone_model,import_batch
        FROM market_bars
        WHERE (symbol=? OR source_symbol=?) AND timeframe=? AND source=?
        ORDER BY timestamp
        """,
        (normalize_symbol_for_storage(symbol), str(symbol or "").strip(), timeframe.upper(), source),
    )
    if not data:
        raise RuntimeError(f"no stored {source} bars for {symbol} {timeframe}; run data ingestion first")
    frame = pd.DataFrame(data)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    for column in ("open", "high", "low", "close", "volume", "tick_volume", "spread_points", "spread_price", "point_size"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close"])
    frame = frame.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").reset_index(drop=True)
    if frame["volume"].fillna(0).le(0).all() and frame["tick_volume"].fillna(0).gt(0).any():
        frame["volume"] = frame["tick_volume"]
    if len(frame) < 100:
        raise RuntimeError(f"only {len(frame)} usable bars are stored; ingest more history before training")
    return frame


def add_technical_features(frame: pd.DataFrame) -> pd.DataFrame:
    _require_talib()
    result = frame.copy()
    open_values = result["open"].to_numpy(dtype=float)
    high = result["high"].to_numpy(dtype=float)
    low = result["low"].to_numpy(dtype=float)
    close = result["close"].to_numpy(dtype=float)
    volume = result["volume"].to_numpy(dtype=float)

    result["atr_14"] = talib.ATR(high, low, close, timeperiod=14)
    result["rsi_14"] = talib.RSI(close, timeperiod=14)
    result["adx_14"] = talib.ADX(high, low, close, timeperiod=14)
    result["ema_21"] = talib.EMA(close, timeperiod=21)
    result["ema_55"] = talib.EMA(close, timeperiod=55)
    result["ema_fast_slow_ratio"] = (result["ema_21"] - result["ema_55"]) / result["atr_14"].replace(0, np.nan)
    result["ema_21_slope_4"] = result["ema_21"].diff(4) / result["atr_14"].replace(0, np.nan)
    result["close_ema21_atr"] = (result["close"] - result["ema_21"]) / result["atr_14"].replace(0, np.nan)
    result["atr_percent"] = result["atr_14"] / result["close"]
    result["atr_ratio_20"] = result["atr_14"] / result["atr_14"].rolling(20, min_periods=5).mean()

    result["return_1"] = result["close"].pct_change()
    result["return_4"] = result["close"].pct_change(4)
    result["return_16"] = result["close"].pct_change(16)
    result["volatility_16"] = result["return_1"].rolling(16, min_periods=4).std()
    result["volatility_64"] = result["return_1"].rolling(64, min_periods=8).std()
    result["range_atr"] = (result["high"] - result["low"]) / result["atr_14"].replace(0, np.nan)
    candle_range = (result["high"] - result["low"]).replace(0, np.nan)
    body = (result["close"] - result["open"]).abs()
    result["body_fraction"] = body / candle_range
    result["body_atr"] = body / result["atr_14"].replace(0, np.nan)
    result["close_location"] = (result["close"] - result["low"]) / candle_range
    upper_wick = result["high"] - result[["open", "close"]].max(axis=1)
    lower_wick = result[["open", "close"]].min(axis=1) - result["low"]
    result["upper_wick_fraction"] = upper_wick / candle_range
    result["lower_wick_fraction"] = lower_wick / candle_range

    volume_series = pd.Series(volume, index=result.index, dtype=float)
    volume_mean = volume_series.rolling(64, min_periods=8).mean()
    volume_std = volume_series.rolling(64, min_periods=8).std().replace(0, np.nan)
    result["volume_zscore_64"] = ((volume_series - volume_mean) / volume_std).fillna(0.0)

    for name, function in CANDLESTICK_PATTERNS.items():
        result[f"cdl_{name}"] = np.sign(function(open_values, high, low, close)).astype(float)

    timestamps = result["timestamp"]
    hours = timestamps.dt.hour + timestamps.dt.minute / 60.0
    weekdays = timestamps.dt.dayofweek.astype(float)
    result["hour_sin"] = np.sin(2 * np.pi * hours / 24.0)
    result["hour_cos"] = np.cos(2 * np.pi * hours / 24.0)
    result["weekday_sin"] = np.sin(2 * np.pi * weekdays / 7.0)
    result["weekday_cos"] = np.cos(2 * np.pi * weekdays / 7.0)
    return result


def macro_series_frames() -> dict[str, pd.DataFrame]:
    data = rows("SELECT source,series_id,timestamp,value FROM macro_series ORDER BY timestamp")
    frames = {}
    for item in data:
        series_key = f"{item['source']}_{item['series_id']}"
        frames.setdefault(series_key, []).append(item)
    result = {}
    for series_key, items in frames.items():
        frame = pd.DataFrame(items)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
        frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
        frame = frame.dropna(subset=["timestamp"]).drop_duplicates("timestamp", keep="last")
        frame = frame.sort_values("timestamp")[["timestamp", "value"]]
        if len(frame):
            result[series_key] = frame
    return result


def series_column_name(series_key: str) -> str:
    return "macro_" + re.sub(r"[^a-z0-9]+", "_", series_key.lower()).strip("_")[:80]


def macro_publication_lag_days(series_key: str) -> int:
    key = series_key.upper()
    if key.startswith("CFTC-COT_") or key.startswith("CFTC_COT_"):
        return 4
    if key.startswith("BLS-API_"):
        return 35
    if key.startswith("SPDR-GLD_"):
        return 1
    if key.endswith("_CPIAUCSL") or key.endswith("_M2SL"):
        return 20
    if key.endswith("_UNRATE") or key.endswith("_FEDFUNDS"):
        return 35
    if key.startswith("ECB_") or key.endswith(("_DGS2", "_DGS10", "_DFII10", "_T10YIE", "_DTWEXBGS", "_VIXCLS", "_DCOILWTICO")):
        return 1
    return 2


def add_macro_features(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    result = frame.sort_values("timestamp").copy()
    columns = []
    for series_key, series in macro_series_frames().items():
        column = series_column_name(series_key)
        change_column = f"{column}_chg5"
        available_series = series.copy()
        available_series["change_5"] = pd.to_numeric(available_series["value"], errors="coerce").diff(5)
        available_series["timestamp"] = available_series["timestamp"] + pd.Timedelta(days=macro_publication_lag_days(series_key))
        merged = pd.merge_asof(
            result[["timestamp"]],
            available_series,
            on="timestamp",
            direction="backward",
        )
        result[column] = pd.to_numeric(merged["value"], errors="coerce")
        result[change_column] = pd.to_numeric(merged["change_5"], errors="coerce")
        columns.extend((column, change_column))
    return result, columns


def add_calendar_features(frame: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    result = frame.sort_values("timestamp").copy()
    events = rows(
        """
        SELECT timestamp,importance,country,currency,title
        FROM economic_events
        ORDER BY timestamp
        """
    )
    columns = [
        "minutes_to_next_event",
        "minutes_since_last_event",
        "events_next_24h",
        "high_impact_next_24h",
    ]
    if not events:
        for column in columns:
            result[column] = np.nan
        return result, columns
    event_frame = pd.DataFrame(events)
    event_frame["timestamp"] = pd.to_datetime(event_frame["timestamp"], utc=True, errors="coerce")
    event_frame = event_frame.dropna(subset=["timestamp"]).sort_values("timestamp")
    relevant = event_frame[
        event_frame["country"].isin(["US", "EU", "GB", "JP", "CH", "AU"])
        | event_frame["currency"].isin(["USD", "EUR", "GBP", "JPY", "CHF", "AUD"])
    ].copy()
    if relevant.empty:
        relevant = event_frame
    times = relevant["timestamp"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy(dtype="datetime64[ns]")
    high_times = relevant.loc[relevant["importance"].str.lower().eq("high"), "timestamp"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy(dtype="datetime64[ns]")
    bar_times = result["timestamp"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy(dtype="datetime64[ns]")
    next_minutes = []
    since_minutes = []
    next_counts = []
    high_next_counts = []
    day = np.timedelta64(24, "h")
    for stamp in bar_times:
        index = np.searchsorted(times, stamp, side="left")
        if index < len(times):
            next_minutes.append((times[index] - stamp) / np.timedelta64(1, "m"))
        else:
            next_minutes.append(np.nan)
        if index > 0:
            since_minutes.append((stamp - times[index - 1]) / np.timedelta64(1, "m"))
        else:
            since_minutes.append(np.nan)
        end_index = np.searchsorted(times, stamp + day, side="left")
        next_counts.append(end_index - index)
        high_index = np.searchsorted(high_times, stamp, side="left")
        high_end = np.searchsorted(high_times, stamp + day, side="left")
        high_next_counts.append(high_end - high_index)
    result["minutes_to_next_event"] = next_minutes
    result["minutes_since_last_event"] = since_minutes
    result["events_next_24h"] = next_counts
    result["high_impact_next_24h"] = high_next_counts

    coverage_start = relevant["timestamp"].min()
    coverage_end = relevant["timestamp"].max() - pd.Timedelta(days=1)
    covered = result["timestamp"].between(coverage_start, coverage_end, inclusive="both")
    for column in columns:
        result.loc[~covered, column] = np.nan
    return result, columns


def add_labels(frame: pd.DataFrame, horizon_bars: int) -> pd.DataFrame:
    result = frame.copy()
    result["forward_close"] = result["close"].shift(-horizon_bars)
    result["forward_return"] = result["forward_close"] / result["close"] - 1.0
    result["label"] = (result["forward_return"] > 0).astype(float)
    result.loc[result["forward_close"].isna(), "label"] = np.nan
    return result


def build_feature_frame(
    *,
    symbol: str,
    timeframe: str,
    source: str,
    include_macro: bool,
    include_calendar: bool,
) -> tuple[pd.DataFrame, list[str]]:
    frame = load_bars(symbol, timeframe, source)
    frame = add_technical_features(frame)
    feature_columns = [
        "atr_percent", "atr_ratio_20", "rsi_14", "adx_14", "ema_fast_slow_ratio", "ema_21_slope_4",
        "close_ema21_atr", "return_1", "return_4", "return_16", "volatility_16", "volatility_64",
        "range_atr", "body_fraction", "body_atr", "close_location", "upper_wick_fraction", "lower_wick_fraction",
        "volume_zscore_64", "hour_sin", "hour_cos", "weekday_sin", "weekday_cos",
    ]
    feature_columns.extend(f"cdl_{name}" for name in CANDLESTICK_PATTERNS)
    if include_macro:
        frame, macro_columns = add_macro_features(frame)
        feature_columns.extend(macro_columns)
    if include_calendar:
        frame, calendar_columns = add_calendar_features(frame)
        feature_columns.extend(calendar_columns)
    frame = frame.replace([np.inf, -np.inf], np.nan).reset_index(drop=True)
    coverage = frame[feature_columns].notna().mean()
    keep_columns = [column for column in feature_columns if coverage.get(column, 0.0) >= 0.20]
    frame.attrs["dropped_sparse_features"] = [column for column in feature_columns if column not in keep_columns]
    return frame, keep_columns


def build_dataset(
    *,
    symbol: str,
    timeframe: str,
    source: str,
    horizon_bars: int,
    include_macro: bool,
    include_calendar: bool,
) -> tuple[pd.DataFrame, list[str]]:
    frame, feature_columns = build_feature_frame(
        symbol=symbol,
        timeframe=timeframe,
        source=source,
        include_macro=include_macro,
        include_calendar=include_calendar,
    )
    frame = add_labels(frame, horizon_bars)
    frame = frame.dropna(subset=["label", "forward_return"]).reset_index(drop=True)
    coverage = frame[feature_columns].notna().mean()
    keep_columns = [column for column in feature_columns if coverage.get(column, 0.0) >= 0.20]
    previously_dropped = list(frame.attrs.get("dropped_sparse_features", []))
    dropped_sparse = [column for column in feature_columns if column not in keep_columns]
    feature_columns = keep_columns
    missing_critical = frame[feature_columns].isna().all(axis=1) if feature_columns else pd.Series(True, index=frame.index)
    frame = frame.loc[~missing_critical].reset_index(drop=True)
    frame.attrs["dropped_sparse_features"] = previously_dropped + dropped_sparse
    return frame, feature_columns


def classifier_pipeline() -> Pipeline:
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
        ("model", HistGradientBoostingClassifier(
            max_iter=160,
            learning_rate=0.06,
            min_samples_leaf=30,
            l2_regularization=1.0,
            random_state=RANDOM_STATE,
        )),
    ])


def probability_calibration_report(y_true: np.ndarray, probabilities: np.ndarray, bins: int = 10) -> dict:
    probabilities = np.clip(probabilities.astype(float), 1e-6, 1.0 - 1e-6)
    report = {
        "brier_score": float(brier_score_loss(y_true, probabilities)),
        "log_loss": float(log_loss(y_true, probabilities, labels=[0, 1])),
        "mean_predicted_probability": float(np.mean(probabilities)),
        "observed_positive_rate": float(np.mean(y_true)),
        "calibration_error": None,
        "bins": [],
    }
    edges = np.linspace(0.0, 1.0, bins + 1)
    weighted_error = 0.0
    total = len(probabilities)
    for index in range(bins):
        lower = edges[index]
        upper = edges[index + 1]
        if index == bins - 1:
            mask = (probabilities >= lower) & (probabilities <= upper)
        else:
            mask = (probabilities >= lower) & (probabilities < upper)
        count = int(np.sum(mask))
        if not count:
            continue
        mean_prediction = float(np.mean(probabilities[mask]))
        observed = float(np.mean(y_true[mask]))
        weighted_error += (count / total) * abs(mean_prediction - observed)
        report["bins"].append({
            "lower": round(float(lower), 2),
            "upper": round(float(upper), 2),
            "count": count,
            "mean_predicted_probability": mean_prediction,
            "observed_positive_rate": observed,
            "gap": observed - mean_prediction,
        })
    report["calibration_error"] = float(weighted_error) if total else None
    return report


def classification_metrics(y_true: np.ndarray, predictions: np.ndarray, probabilities: np.ndarray) -> dict:
    calibration = probability_calibration_report(y_true, probabilities)
    metrics = {
        "accuracy": accuracy_score(y_true, predictions),
        "balanced_accuracy": balanced_accuracy_score(y_true, predictions),
        "precision_up": precision_score(y_true, predictions, zero_division=0),
        "recall_up": recall_score(y_true, predictions, zero_division=0),
        "brier_score": calibration["brier_score"],
        "log_loss": calibration["log_loss"],
        "calibration_error": calibration["calibration_error"],
        "mean_predicted_probability": calibration["mean_predicted_probability"],
        "observed_positive_rate": calibration["observed_positive_rate"],
        "calibration_bins": calibration["bins"],
    }
    if len(np.unique(y_true)) == 2:
        metrics["roc_auc"] = roc_auc_score(y_true, probabilities)
    else:
        metrics["roc_auc"] = None
    return metrics


def directional_metrics(forward_returns: np.ndarray, predictions: np.ndarray, probabilities: np.ndarray) -> dict:
    direction = np.where(predictions == 1, 1.0, -1.0)
    always_in = direction * forward_returns
    selective_direction = np.where(probabilities >= 0.55, 1.0, np.where(probabilities <= 0.45, -1.0, 0.0))
    selective = selective_direction * forward_returns
    active = selective_direction != 0
    metrics = {
        "always_in_mean_forward_return": float(np.mean(always_in)),
        "always_in_cumulative_sum": float(np.sum(always_in)),
        "always_in_hit_rate": float(np.mean(always_in > 0)),
        "selective_mean_forward_return": float(np.mean(selective[active])) if np.any(active) else None,
        "selective_cumulative_sum": float(np.sum(selective)),
        "selective_hit_rate": float(np.mean(selective[active] > 0)) if np.any(active) else None,
        "selective_coverage": float(np.mean(active)),
        "note": "Directional return metrics are research proxies before exact spread, commission, slippage, execution latency, and position sizing; they are not a trading backtest.",
    }
    for basis_points, cost_return in ((2, 0.0002), (5, 0.0005), (10, 0.0010)):
        net = selective - cost_return * active.astype(float)
        metrics[f"selective_mean_net_after_{basis_points}bp_cost"] = float(np.mean(net[active])) if np.any(active) else None
        metrics[f"selective_cumulative_net_after_{basis_points}bp_cost"] = float(np.sum(net))
    metrics["cost_stress_note"] = "Cost sensitivity subtracts a fixed fractional cost per active directional decision; use the scalp triple-barrier validation for symbol-specific realistic cost modeling."
    return metrics


def evaluate_walk_forward(frame: pd.DataFrame, feature_columns: list[str], horizon_bars: int) -> tuple[dict, list[float], Pipeline | None, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None]:
    X = frame[feature_columns]
    y = frame["label"].astype(int).to_numpy()
    forward_returns = frame["forward_return"].to_numpy(dtype=float)
    if len(frame) < 240:
        raise RuntimeError(f"only {len(frame)} labeled rows are available; at least 240 are required")
    split_count = min(5, max(2, len(frame) // 500))
    splitter = TimeSeriesSplit(n_splits=split_count, gap=horizon_bars)
    fold_metrics = []
    last_model = None
    last_eval = None
    for fold, (train_index, test_index) in enumerate(splitter.split(X), start=1):
        if len(np.unique(y[train_index])) < 2 or len(test_index) < 20:
            continue
        model = classifier_pipeline()
        model.fit(X.iloc[train_index], y[train_index])
        probabilities = model.predict_proba(X.iloc[test_index])[:, 1]
        predictions = (probabilities >= 0.5).astype(int)
        metrics = classification_metrics(y[test_index], predictions, probabilities)
        metrics.update(directional_metrics(forward_returns[test_index], predictions, probabilities))
        metrics["fold"] = fold
        metrics["train_rows"] = len(train_index)
        metrics["test_rows"] = len(test_index)
        fold_metrics.append(jsonable(metrics))
        last_model = model
        last_eval = (X.iloc[test_index], y[test_index], forward_returns[test_index], probabilities)
    if not fold_metrics:
        raise RuntimeError("walk-forward validation could not create a valid train/test split")
    aggregate = {}
    numeric_keys = (
        "accuracy", "balanced_accuracy", "precision_up", "recall_up", "roc_auc",
        "brier_score", "log_loss", "calibration_error", "mean_predicted_probability", "observed_positive_rate",
        "always_in_mean_forward_return", "always_in_cumulative_sum", "always_in_hit_rate",
        "selective_mean_forward_return", "selective_cumulative_sum", "selective_hit_rate", "selective_coverage",
        "selective_mean_net_after_2bp_cost", "selective_cumulative_net_after_2bp_cost",
        "selective_mean_net_after_5bp_cost", "selective_cumulative_net_after_5bp_cost",
        "selective_mean_net_after_10bp_cost", "selective_cumulative_net_after_10bp_cost",
    )
    for key in numeric_keys:
        values = [fold[key] for fold in fold_metrics if isinstance(fold.get(key), (int, float))]
        if values:
            aggregate[f"{key}_mean"] = float(np.mean(values))
            aggregate[f"{key}_std"] = float(np.std(values))
    return {"folds": fold_metrics, "aggregate": jsonable(aggregate)}, feature_columns, last_model, last_eval


def feature_importance_report(model: Pipeline | None, evaluation: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray] | None, feature_columns: list[str]) -> list[dict]:
    if model is None or evaluation is None:
        return []
    X_test, y_test, _, _ = evaluation
    if len(X_test) < 30 or len(np.unique(y_test)) < 2:
        return []
    try:
        result = permutation_importance(model, X_test, y_test, n_repeats=5, random_state=RANDOM_STATE, scoring="balanced_accuracy")
    except Exception:
        return []
    rows_out = []
    for index, importance in enumerate(result.importances_mean):
        rows_out.append({
            "feature": feature_columns[index],
            "importance": float(importance),
            "std": float(result.importances_std[index]),
        })
    return sorted(rows_out, key=lambda item: abs(item["importance"]), reverse=True)[:15]


def timeframe_minutes(timeframe: str) -> float:
    selected = timeframe.upper()
    if selected == "W1":
        return 10080.0
    month_match = re.fullmatch(r"MN(\d+(?:\.\d+)?)", selected)
    if month_match:
        return float(month_match.group(1)) * 43200.0
    units = {"M": 1.0, "H": 60.0, "D": 1440.0}
    match = re.fullmatch(r"([MHD])(\d+(?:\.\d+)?)", selected)
    if not match:
        return 0.0
    unit, value = match.groups()
    return float(value) * units.get(unit, 0.0)


def data_quality_report(frame: pd.DataFrame, timeframe: str) -> dict:
    intervals = frame["timestamp"].diff().dt.total_seconds().div(60).dropna()
    expected = timeframe_minutes(timeframe.upper())
    bad_ohlc = int(((frame["high"] < frame["low"]) | (frame["high"] < frame[["open", "close"]].max(axis=1)) | (frame["low"] > frame[["open", "close"]].min(axis=1))).sum())
    return jsonable({
        "rows": len(frame),
        "duplicate_timestamps": int(frame["timestamp"].duplicated().sum()),
        "bad_ohlc_rows": bad_ohlc,
        "expected_bar_minutes": expected,
        "largest_gap_minutes": float(intervals.max()) if len(intervals) else 0.0,
        "median_gap_minutes": float(intervals.median()) if len(intervals) else 0.0,
        "note": "Large gaps can be normal weekends, holidays, or futures session breaks; inspect source-specific coverage before interpreting them as missing data.",
    })


def train_model(
    *,
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    source: str = "yahoo",
    horizon_bars: int = 16,
    include_macro: bool = True,
    include_calendar: bool = True,
    min_rows: int = 500,
) -> dict:
    horizon_bars = int(horizon_bars)
    if horizon_bars < 4 or horizon_bars > 256:
        raise RuntimeError("horizon_bars must be between 4 and 256")
    frame, feature_columns = build_dataset(
        symbol=symbol,
        timeframe=timeframe,
        source=source,
        horizon_bars=horizon_bars,
        include_macro=include_macro,
        include_calendar=include_calendar,
    )
    if len(frame) < min_rows:
        raise RuntimeError(f"only {len(frame)} labeled rows available; requested minimum is {min_rows}")
    validation, _, last_model, last_eval = evaluate_walk_forward(frame, feature_columns, horizon_bars)
    dataset_manifest = build_dataset_manifest(
        kind="directional-research",
        frame=frame,
        feature_columns=feature_columns,
        symbol=symbol,
        timeframe=timeframe,
        source=source,
        horizon_bars=horizon_bars,
        label_definition="binary sign of fixed-horizon close-to-close forward return; zero-cost direction research label",
        label_version="directional-forward-close-v1",
        validation_method=f"TimeSeriesSplit with gap={horizon_bars} bars",
        purge_bars=horizon_bars,
        embargo_bars=0,
        cost_model={"type": "unpriced-directional-research", "cost_stress_basis_points": [2, 5, 10]},
        extra={
            "include_macro": include_macro,
            "include_calendar": include_calendar,
            "dropped_sparse_features": list(frame.attrs.get("dropped_sparse_features", [])),
            "limitation": "This directional dataset is not a realistic execution-cost training label; use cost-aware scalp validation for tradeability evidence.",
        },
    )

    X = frame[feature_columns]
    y = frame["label"].astype(int).to_numpy()
    final_model = clone(classifier_pipeline())
    final_model.fit(X, y)

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    created = datetime.now(timezone.utc)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{symbol}_{timeframe}_{source}_{created.strftime('%Y%m%dT%H%M%SZ')}")
    artifact_path = MODEL_DIR / f"{safe_name}.joblib"
    metadata = {
        "symbol": normalize_symbol_for_storage(symbol),
        "timeframe": timeframe.upper(),
        "source": source,
        "horizon_bars": horizon_bars,
        "include_macro": include_macro,
        "include_calendar": include_calendar,
        "feature_columns": feature_columns,
        "dropped_sparse_features": list(frame.attrs.get("dropped_sparse_features", [])),
        "dataset_fingerprint": dataset_manifest["fingerprint"],
        "dataset_manifest": dataset_manifest,
        "validation_aggregate": validation["aggregate"],
        "leakage_controls": LEAKAGE_NOTE,
        "created_at": created.isoformat().replace("+00:00", "Z"),
        "training_rows": len(frame),
        "data_start": frame["timestamp"].iloc[0].isoformat(),
        "data_end": frame["timestamp"].iloc[-1].isoformat(),
    }
    joblib.dump({"model": final_model, "metadata": metadata}, artifact_path)

    metrics = {
        "validation_method": f"TimeSeriesSplit with gap={horizon_bars} bars",
        "leakage_controls": LEAKAGE_NOTE,
        "data_quality": data_quality_report(frame, timeframe),
        "class_balance": {
            "up": float(np.mean(y)),
            "down": float(1.0 - np.mean(y)),
        },
        "walk_forward": validation,
        "top_permutation_features": feature_importance_report(last_model, last_eval, feature_columns),
        "interpretation_warning": "Predictive accuracy does not imply tradable profit. Validate spread, slippage, execution, risk sizing, and out-of-sample forward performance before use.",
    }
    last_fold = validation["folds"][-1]
    return {
        "status": "completed",
        "rows_total": len(frame),
        "rows_train": last_fold["train_rows"],
        "rows_test": last_fold["test_rows"],
        "data_start": frame["timestamp"].iloc[0].isoformat(),
        "data_end": frame["timestamp"].iloc[-1].isoformat(),
        "metrics": jsonable(metrics),
        "config": jsonable(metadata),
        "dataset_manifest": jsonable(dataset_manifest),
        "model_path": str(artifact_path),
    }


def load_model(path: str | Path) -> dict:
    artifact = joblib.load(path)
    if not isinstance(artifact, dict) or "model" not in artifact or "metadata" not in artifact:
        raise RuntimeError("invalid model artifact")
    return artifact


def latest_model_path(symbol: str | None = None, timeframe: str | None = None, source: str | None = None) -> str:
    champion = shadow_champion_model_path("directional_research", symbol, timeframe, source)
    if champion:
        try:
            artifact = joblib.load(champion)
            if isinstance(artifact, dict) and "model" in artifact and "metadata" in artifact:
                return champion
            raise RuntimeError("invalid directional research artifact")
        except Exception as exc:
            raise RuntimeError("shadow champion artifact is unavailable or invalid; reset or retire it before using challengers") from exc
    clauses = ["status='completed'", "model_path!=''"]
    params = []
    if symbol:
        clauses.append("symbol=?")
        params.append(normalize_symbol_for_storage(symbol))
    if timeframe:
        clauses.append("timeframe=?")
        params.append(timeframe.upper())
    if source:
        clauses.append("source=?")
        params.append(source)
    found = rows(
        f"SELECT model_path FROM training_runs WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT 30",
        tuple(params),
    )
    for item in found:
        path = item.get("model_path") or ""
        if registry_state_for_model_path(path).get("status") in {"rejected", "retired"}:
            continue
        try:
            artifact = joblib.load(path)
            if isinstance(artifact, dict) and "model" in artifact and "metadata" in artifact:
                return path
        except Exception:
            continue
    raise RuntimeError("no completed directional trained model is available")


def predict_latest(
    *,
    model_path: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    source: str | None = None,
) -> dict:
    selected_path = model_path or latest_model_path(symbol, timeframe, source)
    artifact = load_model(selected_path)
    metadata = dict(artifact["metadata"])
    model = artifact["model"]
    selected_symbol = (symbol or metadata.get("symbol") or "XAUUSD").upper()
    selected_timeframe = (timeframe or metadata.get("timeframe") or "M15").upper()
    selected_source = source or metadata.get("source") or "yahoo"
    frame, _ = build_feature_frame(
        symbol=selected_symbol,
        timeframe=selected_timeframe,
        source=selected_source,
        include_macro=bool(metadata.get("include_macro", True)),
        include_calendar=bool(metadata.get("include_calendar", True)),
    )
    feature_columns = list(metadata.get("feature_columns") or [])
    if not feature_columns:
        raise RuntimeError("model artifact does not contain its feature list")
    for column in feature_columns:
        if column not in frame:
            frame[column] = np.nan
    latest = frame.iloc[[-1]].copy()
    probability_up = float(model.predict_proba(latest[feature_columns])[0, 1])
    directional_edge = probability_up - 0.5
    conviction = min(1.0, abs(directional_edge) * 2.0)
    if probability_up >= 0.60:
        bias = "long_only"
        direction = "up"
    elif probability_up <= 0.40:
        bias = "short_only"
        direction = "down"
    else:
        bias = "neutral"
        direction = "neutral"
    risk_multiplier = 0.35 + min(0.50, conviction * 0.50)
    validation = metadata.get("validation_aggregate") or {}
    validation_edge = (
        validation.get("balanced_accuracy_mean", 0.0) >= 0.53
        and validation.get("roc_auc_mean", 0.0) >= 0.56
        and validation.get("selective_hit_rate_mean", 0.0) >= 0.52
    )
    raw_directional_bias = bias
    if not validation_edge:
        bias = "neutral"
        risk_multiplier = min(risk_multiplier, 0.25)
    feature_snapshot = {
        column: jsonable(latest.iloc[0][column])
        for column in feature_columns[:20]
    }
    return jsonable({
        "model_path": selected_path,
        "symbol": selected_symbol,
        "timeframe": selected_timeframe,
        "source": selected_source,
        "bar_timestamp": latest["timestamp"].iloc[0].isoformat(),
        "probability_up": probability_up,
        "probability_down": 1.0 - probability_up,
        "direction": direction,
        "raw_directional_bias": raw_directional_bias,
        "validation_edge": validation_edge,
        "suggested_ai_bias": bias,
        "suggested_risk_multiplier": risk_multiplier,
        "horizon_bars": metadata.get("horizon_bars"),
        "feature_snapshot": feature_snapshot,
        "warning": "Research inference only. Do not apply as a live trading instruction without broker-data validation, realistic-cost backtesting, and demo forward evidence.",
    })

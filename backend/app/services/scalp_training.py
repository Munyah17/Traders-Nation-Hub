"""Cost-aware scalp training: triple-barrier labels, purged walk-forward validation,
probability calibration, abstention thresholds, and execution stress tests.

Methodology (the design contract this module implements):

1. TRIPLE-BARRIER LABELS, NET OF COSTS. A trade is never labeled "up/down". For each
   candidate entry we simulate the actual position: a profit-target barrier, a stop-loss
   barrier, and a time barrier. The label is whether the position would have made money
   AFTER spread, commission, and slippage. A direction can be "right" and still lose
   money once costs are paid; only net outcomes count.

2. NO TIME-SERIES LEAKAGE. Walk-forward evaluation uses expanding training windows with
   a purge gap at least as long as the maximum trade lifetime, so no label whose outcome
   window overlaps the test period is ever trained on. Features come only from data
   available at the close of the decision bar (inherited from training_pipeline, which
   already lags macro publications and never uses the forming bar).

3. PROBABILITY CALIBRATION. Raw model scores are not probabilities. Each fold fits
   isotonic calibration on a time-held-out tail of the training window only — never on
   test data — so that "0.65" means the setup really is net-profitable about 65% of the
   time historically.

4. ABSTENTION. The system is not required to trade. Per fold, a probability threshold is
   chosen on training-period data by maximizing net expectancy subject to a minimum
   sample size, then frozen and applied to the test window. Low-quality setups are
   skipped by construction.

5. EXECUTION STRESS TESTS. The final report re-nets every simulated trade at 1.5x and
   2x slippage. A strategy whose edge evaporates under stress is reported as fragile,
   not profitable.

6. PROFITABILITY-FIRST METRICS. Win rate is reported together with average win, average
   loss, payoff ratio, expectancy in R and account currency, profit factor, longest
   losing streak, maximum drawdown of the cumulative R curve, cost share of gross
   profit, and the out-of-sample sample size. Win rate alone is meaningless: a 90% win
   rate with a 1:10 payoff loses money, and this report makes that visible.

Cost model units: all price-unit costs are in units of the traded symbol's price.
Currency conversion uses contract_size x quote_to_account_rate; for XAUUSD and XXXUSD
pairs that rate is 1.0. Commission is specified per 1.0 lot round-trip and converted to
price units per unit volume.
"""

from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

try:
    import talib
except ImportError:
    talib = None
from sklearn.base import clone
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

RANDOM_STATE = 42


@dataclass(frozen=True)
class ScalpCostModel:
    """Round-trip transaction costs for one unit of volume, expressed in price units.

    spread: full bid-ask spread in price units (paid once per round trip).
    slippage_price: adverse execution slippage per SIDE in price units (entry and exit
        both slip, so a round trip pays 2x).
    commission_per_lot: round-trip commission in account currency per 1.0 lot.
    contract_size: units of the underlying per 1.0 lot (100 for XAUUSD, 100000 forex).
    quote_to_account_rate: conversion from quote currency to account currency
        (1.0 for USD-quoted instruments on a USD account).
    """

    spread: float
    slippage_price: float
    commission_per_lot: float
    contract_size: float
    quote_to_account_rate: float = 1.0

    def round_trip_cost_price(self) -> float:
        """Total cost of a round trip per unit of volume, in price units."""
        commission_price = 0.0
        if self.contract_size > 0 and self.quote_to_account_rate > 0:
            commission_price = self.commission_per_lot / (self.contract_size * self.quote_to_account_rate)
        return self.spread + 2.0 * self.slippage_price + commission_price

    def stressed(self, multiplier: float) -> "ScalpCostModel":
        """Cost model with slippage scaled by the stress multiplier."""
        return replace(self, slippage_price=self.slippage_price * multiplier)


@dataclass(frozen=True)
class BarrierSpec:
    """Legacy fixed-price triple-barrier definition relative to the entry."""

    stop_distance: float
    target_distance: float
    max_bars: int

    def validate(self) -> None:
        if self.stop_distance <= 0 or self.target_distance <= 0:
            raise ValueError("barrier distances must be positive")
        if self.max_bars < 1:
            raise ValueError("max_bars must be at least 1")


SCALP_LABEL_V1 = "scalp-triple-barrier-fixed-close-v1"
SCALP_LABEL_V2 = "scalp-triple-barrier-dynamic-atr-next-open-v2"
CALIBRATION_METHOD_V2 = "time-tail-isotonic-no-refit-v1"


@dataclass(frozen=True)
class DynamicBarrierSpec:
    """Execution-aligned triple-barrier definition using decision-bar ATR.

    The decision bar is the last closed bar. Entry is approximated at the next bar's
    open. Stop and target distances are recalculated for every candidate entry from
    that decision bar's ATR, matching the EA's dynamic ATR risk logic more closely
    than a fixed dataset-wide price distance.
    """

    stop_atr_mult: float
    target_atr_mult: float
    max_bars: int
    atr_column: str = "atr_14"
    entry_timing: str = "next_open"
    expected_bar_minutes: float = 0.0
    max_gap_multiplier: float = 1.5
    label_version: str = SCALP_LABEL_V2

    def validate(self) -> None:
        if self.stop_atr_mult <= 0 or self.target_atr_mult <= 0:
            raise ValueError("ATR barrier multipliers must be positive")
        if self.max_bars < 1:
            raise ValueError("max_bars must be at least 1")
        if self.entry_timing != "next_open":
            raise ValueError("only next_open entry timing is supported for scalp label v2")
        if self.max_gap_multiplier < 1.0:
            raise ValueError("max_gap_multiplier must be at least 1")


def ensure_atr_column(frame: pd.DataFrame, atr_column: str = "atr_14") -> pd.DataFrame:
    if atr_column in frame:
        return frame
    if talib is None:
        raise RuntimeError("TA-Lib is not installed; ATR features are unavailable")
    result = frame.copy()
    high = result["high"].to_numpy(dtype=float)
    low = result["low"].to_numpy(dtype=float)
    close = result["close"].to_numpy(dtype=float)
    result[atr_column] = talib.ATR(high, low, close, timeperiod=14)
    return result


def fixed_non_spread_cost_price(cost: ScalpCostModel) -> float:
    commission_price = 0.0
    if cost.contract_size > 0 and cost.quote_to_account_rate > 0:
        commission_price = cost.commission_per_lot / (cost.contract_size * cost.quote_to_account_rate)
    return 2.0 * cost.slippage_price + commission_price


def triple_barrier_outcomes_v2(
    frame: pd.DataFrame,
    side: int,
    barriers: DynamicBarrierSpec,
    cost: ScalpCostModel,
) -> pd.DataFrame:
    """Simulate execution-aware fixed-barrier trades for scalp label v2.

    The decision timestamp is bar ``i`` after that bar has closed. Entry occurs at the
    open of bar ``i+1``. Stop/target distances are decision-bar ATR multiplied by the
    configured EA-style multipliers. Observed spread_price on the entry bar is used
    when available; otherwise the explicitly configured fallback spread is used and
    provenance is recorded as configured-fallback.

    Rows whose entry or holding horizon crosses an abnormally large timestamp gap are
    skipped because a fixed-barrier OHLC simulation cannot honestly represent session
    flattening or weekend gap behavior. The conservative same-bar stop-first rule is
    preserved.
    """
    barriers.validate()
    if side not in (1, -1):
        raise ValueError("side must be +1 (long) or -1 (short)")
    frame = ensure_atr_column(frame, barriers.atr_column).reset_index(drop=True)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    open_values = frame["open"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    atr = pd.to_numeric(frame[barriers.atr_column], errors="coerce").to_numpy(dtype=float)
    spread_price = (
        pd.to_numeric(frame["spread_price"], errors="coerce").to_numpy(dtype=float)
        if "spread_price" in frame else np.full(len(frame), np.nan)
    )
    timestamps = frame["timestamp"] if "timestamp" in frame else pd.Series(pd.NaT, index=frame.index)
    n = len(frame)
    non_spread_cost = fixed_non_spread_cost_price(cost)
    max_gap_minutes = barriers.expected_bar_minutes * barriers.max_gap_multiplier if barriers.expected_bar_minutes > 0 else 0.0

    def abnormal_gap(left_index: int, right_index: int) -> bool:
        if not max_gap_minutes or pd.isna(timestamps.iloc[left_index]) or pd.isna(timestamps.iloc[right_index]):
            return False
        minutes = (timestamps.iloc[right_index] - timestamps.iloc[left_index]).total_seconds() / 60.0
        return minutes > max_gap_minutes

    records = []
    skipped_entry_gap = 0
    skipped_horizon_gap = 0
    skipped_invalid_atr = 0
    for i in range(0, n - barriers.max_bars):
        entry_index = i + 1
        end = i + barriers.max_bars
        if entry_index >= n or end >= n:
            continue
        decision_atr = atr[i]
        entry = open_values[entry_index]
        if not np.isfinite(decision_atr) or decision_atr <= 0 or not np.isfinite(entry) or entry <= 0:
            skipped_invalid_atr += 1
            continue
        if abnormal_gap(i, entry_index):
            skipped_entry_gap += 1
            continue
        stop_distance = decision_atr * barriers.stop_atr_mult
        target_distance = decision_atr * barriers.target_atr_mult
        observed_spread = spread_price[entry_index] if entry_index < len(spread_price) else np.nan
        spread_used = float(observed_spread) if np.isfinite(observed_spread) and observed_spread >= 0 else float(cost.spread)
        spread_provenance = "observed" if np.isfinite(observed_spread) and observed_spread >= 0 else "configured-fallback"
        round_trip_cost = spread_used + non_spread_cost
        hit = "time"
        exit_price = close[end]
        bars_held = end - i
        crossed_gap = False
        for j in range(entry_index, end + 1):
            if j > entry_index and abnormal_gap(j - 1, j):
                crossed_gap = True
                break
            if side == 1:
                stop_hit = low[j] <= entry - stop_distance
                target_hit = high[j] >= entry + target_distance
            else:
                stop_hit = high[j] >= entry + stop_distance
                target_hit = low[j] <= entry - target_distance
            if stop_hit and target_hit:
                hit = "stop"
                exit_price = entry - side * stop_distance
                bars_held = j - i
                break
            if stop_hit:
                hit = "stop"
                exit_price = entry - side * stop_distance
                bars_held = j - i
                break
            if target_hit:
                hit = "target"
                exit_price = entry + side * target_distance
                bars_held = j - i
                break
        if crossed_gap:
            skipped_horizon_gap += 1
            continue
        gross_price = side * (exit_price - entry)
        net_price = gross_price - round_trip_cost
        records.append({
            "bar_index": i,
            "entry_bar_index": entry_index,
            "timestamp": timestamps.iloc[i] if "timestamp" in frame else i,
            "entry_timestamp": timestamps.iloc[entry_index] if "timestamp" in frame else entry_index,
            "hit": hit,
            "bars_held": bars_held,
            "entry_price": float(entry),
            "atr_at_decision": float(decision_atr),
            "stop_distance": float(stop_distance),
            "target_distance": float(target_distance),
            "spread_price": float(spread_used),
            "spread_provenance": spread_provenance,
            "gross_price": gross_price,
            "cost_price": round_trip_cost,
            "cost_r": round_trip_cost / stop_distance,
            "net_price": net_price,
            "net_r": net_price / stop_distance,
            "gross_r": gross_price / stop_distance,
        })
    result = pd.DataFrame(records)
    result.attrs["skipped_entry_gap"] = skipped_entry_gap
    result.attrs["skipped_horizon_gap"] = skipped_horizon_gap
    result.attrs["skipped_invalid_atr"] = skipped_invalid_atr
    result.attrs["label_version"] = barriers.label_version
    return result


def triple_barrier_outcomes(
    frame: pd.DataFrame,
    side: int,
    barriers: BarrierSpec,
    cost: ScalpCostModel,
) -> pd.DataFrame:
    """Simulate a fixed-barrier trade entered at the close of every bar.

    side: +1 for long, -1 for short.
    Returns one row per entry bar with the barrier that was hit, bars held, gross and
    net outcome in price units, and the net outcome in R multiples (net / stop distance).

    Conservative same-bar rule: if a single bar's range touches both the stop and the
    target, the stop is assumed hit first. With only OHLC data the true sequence is
    unknowable, and assuming the worst case is the only honest choice.
    """
    barriers.validate()
    if side not in (1, -1):
        raise ValueError("side must be +1 (long) or -1 (short)")
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    n = len(frame)
    round_trip_cost = cost.round_trip_cost_price()

    records = []
    last_start = n - barriers.max_bars - 1  # need the full outcome horizon after the entry bar
    for i in range(last_start + 1):
        entry = close[i]
        if not np.isfinite(entry) or entry <= 0:
            continue
        end = min(i + barriers.max_bars, n - 1)
        hit = "time"
        exit_price = close[end]
        bars_held = end - i
        for j in range(i + 1, end + 1):
            if side == 1:
                stop_hit = low[j] <= entry - barriers.stop_distance
                target_hit = high[j] >= entry + barriers.target_distance
            else:
                stop_hit = high[j] >= entry + barriers.stop_distance
                target_hit = low[j] <= entry - barriers.target_distance
            if stop_hit and target_hit:
                hit = "stop"  # conservative: both touched in one bar -> stop first
                exit_price = entry - side * barriers.stop_distance
                bars_held = j - i
                break
            if stop_hit:
                hit = "stop"
                exit_price = entry - side * barriers.stop_distance
                bars_held = j - i
                break
            if target_hit:
                hit = "target"
                exit_price = entry + side * barriers.target_distance
                bars_held = j - i
                break
        gross_price = side * (exit_price - entry)
        net_price = gross_price - round_trip_cost
        records.append({
            "bar_index": i,
            "timestamp": frame["timestamp"].iloc[i] if "timestamp" in frame else i,
            "hit": hit,
            "bars_held": bars_held,
            "entry_price": float(entry),
            "stop_distance": float(barriers.stop_distance),
            "target_distance": float(barriers.target_distance),
            "spread_price": float(cost.spread),
            "spread_provenance": "configured-fixed",
            "gross_price": gross_price,
            "cost_price": round_trip_cost,
            "cost_r": round_trip_cost / barriers.stop_distance,
            "net_price": net_price,
            "net_r": net_price / barriers.stop_distance,
            "gross_r": gross_price / barriers.stop_distance,
        })
    return pd.DataFrame(records)


def performance_report(
    outcomes: pd.DataFrame,
    *,
    risk_per_trade_currency: float,
    cost_per_trade_currency: float,
    label: str = "",
) -> dict:
    """The full profitability-first metric suite for a set of net-of-cost trades.

    Currency figures assume each trade risks risk_per_trade_currency at the stop, so
    one R equals that amount. cost share = total costs paid / gross profit of winners;
    it answers "how much of what the market gave us did the broker/spread take back".
    """
    if outcomes.empty:
        return {
            "label": label, "trades": 0, "win_rate": None, "avg_win_r": None, "avg_loss_r": None,
            "payoff_ratio": None, "expectancy_r": None, "expectancy_currency": None, "profit_factor": None,
            "max_losing_streak": 0, "max_drawdown_r": None, "max_drawdown_currency": None, "total_net_r": 0.0,
            "cost_share_of_gross_profit": None, "cost_per_trade_r": None, "oos_sample_size": 0,
            "barrier_hit_counts": {}, "note": "no trades simulated — abstention filtered everything",
        }
    net_r = outcomes["net_r"].to_numpy(dtype=float)
    gross_r = outcomes["gross_r"].to_numpy(dtype=float)
    wins = net_r[net_r > 0]
    losses = net_r[net_r < 0]
    gross_profit_r = float(wins.sum()) if len(wins) else 0.0
    gross_loss_r = float(-losses.sum()) if len(losses) else 0.0
    expectancy_r = float(net_r.mean())
    payoff = float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) else None

    streak = 0
    max_streak = 0
    for value in net_r:
        if value < 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0

    cumulative = np.cumsum(net_r)
    running_peak = np.maximum.accumulate(np.concatenate(([0.0], cumulative)))
    drawdowns = running_peak - np.concatenate(([0.0], cumulative))
    max_dd_r = float(drawdowns.max()) if len(drawdowns) else 0.0

    if "cost_r" in outcomes:
        cost_r_values = pd.to_numeric(outcomes["cost_r"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        total_cost_currency = float(cost_r_values.sum() * risk_per_trade_currency)
        mean_cost_r = float(cost_r_values.mean()) if len(cost_r_values) else None
    else:
        total_cost_currency = cost_per_trade_currency * len(outcomes)
        mean_cost_r = cost_per_trade_currency / risk_per_trade_currency if risk_per_trade_currency else None
    cost_share = (
        total_cost_currency / (gross_profit_r * risk_per_trade_currency)
        if gross_profit_r > 0 else None
    )
    spread_provenance_counts = {}
    if "spread_provenance" in outcomes:
        spread_provenance_counts = outcomes["spread_provenance"].fillna("unknown").value_counts().to_dict()
    return {
        "label": label,
        "trades": int(len(outcomes)),
        "win_rate": float(len(wins) / len(outcomes)),
        "avg_win_r": float(wins.mean()) if len(wins) else None,
        "avg_loss_r": float(losses.mean()) if len(losses) else None,
        "payoff_ratio": payoff,
        "expectancy_r": expectancy_r,
        "expectancy_currency": expectancy_r * risk_per_trade_currency,
        "profit_factor": gross_profit_r / gross_loss_r if gross_loss_r > 0 else None,
        "max_losing_streak": int(max_streak),
        "max_drawdown_r": max_dd_r,
        "max_drawdown_currency": max_dd_r * risk_per_trade_currency,
        "total_net_r": float(cumulative[-1]) if len(cumulative) else 0.0,
        "cost_share_of_gross_profit": cost_share,
        "cost_per_trade_r": mean_cost_r,
        "spread_provenance_counts": spread_provenance_counts,
        "oos_sample_size": int(len(outcomes)),
        "barrier_hit_counts": outcomes["hit"].value_counts().to_dict(),
    }


def purged_walk_forward_splits(
    n_rows: int,
    *,
    n_splits: int,
    min_train: int,
    test_size: int,
    purge: int,
    embargo: int = 0,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Expanding-window walk-forward splits with purge and embargo.

    purge: bars dropped from the END of each training window so no training label whose
        outcome window overlaps the test period survives (labels span up to max_bars
        forward bars, so the purge must be >= max_bars).
    embargo: bars dropped from the START of each test window, for additional separation
        when features use long rolling windows.
    """
    splits = []
    start = min_train + purge + embargo
    while start + test_size <= n_rows and len(splits) < n_splits:
        train_index = np.arange(0, start - purge - embargo)
        test_index = np.arange(start, start + test_size)
        if len(train_index) >= min_train and len(test_index) > 0:
            splits.append((train_index, test_index))
        start += test_size
    return splits


def scalp_model_spec() -> dict:
    """Explicit algorithm/hyperparameter lineage for the fixed v2 scalp classifier."""
    return {
        "algorithm": "sklearn.pipeline.Pipeline[SimpleImputer(median), StandardScaler, HistGradientBoostingClassifier]",
        "hyperparameters": {
            "max_iter": 120,
            "learning_rate": 0.07,
            "min_samples_leaf": 40,
            "l2_regularization": 2.0,
        },
        "random_seed": RANDOM_STATE,
    }


def scalp_classifier() -> Pipeline:
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
        ("model", HistGradientBoostingClassifier(
            max_iter=120,
            learning_rate=0.07,
            min_samples_leaf=40,
            l2_regularization=2.0,
            random_state=RANDOM_STATE,
        )),
    ])


def fit_timeaware_calibrator(
    X_train: pd.DataFrame,
    y_train: np.ndarray,
    *,
    calibration_tail_fraction: float = 0.25,
) -> tuple[Pipeline, object | None]:
    """Fit the classifier on the early part of the training window and calibrate its
    probabilities on the LATER tail — preserving time ordering inside the training
    window itself. Returns (model, calibrator) where calibrator is None when the tail
    is too small or single-class for isotonic regression."""
    n = len(X_train)
    split = int(n * (1.0 - calibration_tail_fraction))
    model = clone(scalp_classifier())
    model.fit(X_train.iloc[:split], y_train[:split])
    X_cal = X_train.iloc[split:]
    y_cal = y_train[split:]
    if len(X_cal) < 60 or len(np.unique(y_cal)) < 2:
        # not enough calibration data: fit on everything, probabilities stay raw
        model.fit(X_train, y_train)
        return model, None
    raw_scores = model.predict_proba(X_cal)[:, 1]
    calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    calibrator.fit(raw_scores, y_cal)
    # Keep the exact base model that produced the calibration scores. Refitting the
    # model on all rows after fitting the calibrator would invalidate the probability
    # mapping and can collapse calibrated outputs into a nearly constant value.
    return model, calibrator


def choose_abstention_threshold(
    probabilities: np.ndarray,
    outcomes: pd.DataFrame,
    *,
    min_trades: int = 30,
    grid: tuple = tuple(np.arange(0.50, 0.85, 0.02)),
) -> dict:
    """Pick the probability threshold that maximizes net expectancy on TRAINING-period
    data, subject to a minimum trade count. If no threshold yields positive expectancy
    with enough trades, the honest answer is total abstention (threshold None)."""
    net_r = outcomes["net_r"].to_numpy(dtype=float)
    best = None
    scan = []
    for threshold in grid:
        mask = probabilities >= threshold
        count = int(mask.sum())
        if count >= min_trades:
            expectancy = float(net_r[mask].mean())
            scan.append({"threshold": round(float(threshold), 2), "trades": count, "expectancy_r": expectancy})
            if expectancy > 0 and (best is None or expectancy > best["expectancy_r"]):
                best = {"threshold": float(threshold), "trades": count, "expectancy_r": expectancy}
    return {
        "threshold": best["threshold"] if best else None,
        "scan": scan,
        "note": "threshold=None means no quality bar produced positive expectancy in training; the fold abstains entirely",
    }


def simulate_fold_trades(
    probabilities: np.ndarray,
    outcomes: pd.DataFrame,
    threshold: float | None,
) -> pd.DataFrame:
    """Apply a frozen abstention threshold to out-of-sample probabilities.

    probabilities is positionally aligned with the rows of outcomes, so selection is
    positional (iloc), never label-based."""
    if threshold is None or len(probabilities) == 0:
        return outcomes.iloc[0:0].copy()
    positions = np.flatnonzero(probabilities >= threshold)
    selected = outcomes.iloc[positions].copy()
    selected["probability"] = probabilities[positions]
    return selected


def combine_directional_trades(trade_frames: list[pd.DataFrame]) -> pd.DataFrame:
    """Combine long/short trade selections, keeping only the stronger side per bar."""
    frames = [frame for frame in trade_frames if frame is not None and len(frame)]
    if not frames:
        return pd.DataFrame()
    combined = pd.concat(frames).sort_index()
    combined = combined.sort_values("probability", ascending=False)
    return combined[~combined.index.duplicated(keep="first")].sort_index()


def reprice_trades_for_cost(trades: pd.DataFrame, *, base_cost: ScalpCostModel, stressed_cost: ScalpCostModel, stop_distance: float) -> pd.DataFrame:
    """Re-net fixed round-trip trades under a different cost assumption.

    v2 outcomes carry per-trade stop_distance/cost_price because ATR barriers and
    observed spread vary by row. v1 legacy outcomes fall back to the scalar distance.
    """
    adjusted = trades.copy()
    if len(adjusted):
        non_spread_delta = (
            (stressed_cost.round_trip_cost_price() - stressed_cost.spread)
            - (base_cost.round_trip_cost_price() - base_cost.spread)
        )
        if "spread_price" in adjusted:
            base_spread = pd.to_numeric(adjusted["spread_price"], errors="coerce").fillna(base_cost.spread)
        else:
            base_spread = pd.Series(base_cost.spread, index=adjusted.index, dtype=float)
        target_spread = np.maximum(float(stressed_cost.spread), base_spread.to_numpy(dtype=float))
        extra_cost_price = (target_spread - base_spread.to_numpy(dtype=float)) + non_spread_delta
        adjusted["net_price"] = adjusted["net_price"] - extra_cost_price
        if "cost_price" in adjusted:
            adjusted["cost_price"] = adjusted["cost_price"] + extra_cost_price
        distances = pd.to_numeric(adjusted["stop_distance"], errors="coerce").replace(0, np.nan) if "stop_distance" in adjusted else pd.Series(stop_distance, index=adjusted.index, dtype=float)
        adjusted["net_r"] = adjusted["net_price"] / distances
        if "cost_price" in adjusted:
            adjusted["cost_r"] = adjusted["cost_price"] / distances
    return adjusted


def slippage_stress_reports(
    trades: pd.DataFrame,
    *,
    cost: ScalpCostModel,
    stop_distance: float,
    risk_per_trade_currency: float,
    label_prefix: str,
) -> dict:
    reports = {}
    for multiplier in (1.5, 2.0):
        stressed_cost = cost.stressed(multiplier)
        stressed = reprice_trades_for_cost(trades, base_cost=cost, stressed_cost=stressed_cost, stop_distance=stop_distance)
        stressed_cost_currency = cost_currency_per_trade(stressed_cost, stop_distance, risk_per_trade_currency)
        reports[f"{multiplier}x"] = performance_report(
            stressed,
            risk_per_trade_currency=risk_per_trade_currency,
            cost_per_trade_currency=stressed_cost_currency,
            label=f"{label_prefix}, {multiplier}x slippage",
        )
    return reports


def spread_stress_reports(
    trades: pd.DataFrame,
    *,
    cost: ScalpCostModel,
    stress_spread: float | None,
    stop_distance: float,
    risk_per_trade_currency: float,
    label_prefix: str,
) -> dict:
    """Re-net trades at an audit-observed high spread, alone and with 2x slippage."""
    if stress_spread is None or stress_spread <= cost.spread:
        return {}
    reports = {}
    for multiplier in (1.0, 2.0):
        stressed_cost = replace(
            cost,
            spread=float(stress_spread),
            slippage_price=cost.slippage_price * multiplier,
        )
        stressed = reprice_trades_for_cost(trades, base_cost=cost, stressed_cost=stressed_cost, stop_distance=stop_distance)
        stressed_cost_currency = cost_currency_per_trade(stressed_cost, stop_distance, risk_per_trade_currency)
        suffix = "spread stress" if multiplier == 1.0 else "spread stress + 2x slippage"
        key = f"spread_{stress_spread:.2f}" if multiplier == 1.0 else f"spread_{stress_spread:.2f}_slippage_2x"
        reports[key] = performance_report(
            stressed,
            risk_per_trade_currency=risk_per_trade_currency,
            cost_per_trade_currency=stressed_cost_currency,
            label=f"{label_prefix}, {suffix}",
        )
    return reports


def evaluate_scalp_models(
    models: dict,
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: BarrierSpec,
    cost: ScalpCostModel,
    thresholds: dict,
    start_index: int,
    end_index: int | None = None,
    risk_per_trade_currency: float = 1.0,
    stress_spread: float | None = None,
) -> dict:
    """Evaluate frozen long/short scalp models on a later, untouched index range.

    The models, calibrators and abstention thresholds must have been fitted using only
    data before start_index. Outcome windows are computed on the full frame so early
    holdout entries can use their full forward horizon, but no rows inside the holdout
    are used to fit anything here.
    """
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    n = len(frame)
    start = max(0, min(int(start_index), n))
    end = n if end_index is None else max(start, min(int(end_index), n))
    outcomes = {
        "long": triple_barrier_outcomes(frame, 1, barriers, cost).set_index("bar_index"),
        "short": triple_barrier_outcomes(frame, -1, barriers, cost).set_index("bar_index"),
    }
    valid = np.zeros(n, dtype=bool)
    valid[outcomes["long"].index.to_numpy()] = True
    positions = np.arange(start, end)
    positions = positions[valid[positions]] if len(positions) else positions
    X = frame[feature_columns]
    trade_frames = []
    side_details = {}
    for side in ("long", "short"):
        entry = (models or {}).get(side) or {}
        model = entry.get("model")
        outcome_frame = outcomes[side]
        if model is None or len(positions) == 0:
            side_details[side] = {"test_trades": 0, "coverage_rows": int(len(positions)), "abstention_threshold": thresholds.get(side)}
            continue
        side_positions = positions[np.isin(positions, outcome_frame.index.to_numpy())]
        raw = model.predict_proba(X.iloc[side_positions])[:, 1] if len(side_positions) else np.array([])
        calibrator = entry.get("calibrator")
        probabilities = calibrator.predict(raw) if calibrator is not None and len(raw) else raw
        trades = simulate_fold_trades(probabilities, outcome_frame.loc[side_positions].copy(), thresholds.get(side))
        if len(trades):
            trades = trades.copy()
            trades["side"] = side
            trade_frames.append(trades)
        side_details[side] = {
            "test_trades": int(len(trades)),
            "coverage_rows": int(len(side_positions)),
            "test_coverage": float(len(trades) / len(side_positions)) if len(side_positions) else 0.0,
            "abstention_threshold": thresholds.get(side),
        }
    combined = combine_directional_trades(trade_frames)
    cost_r = cost.round_trip_cost_price() / barriers.stop_distance
    cost_currency = cost_r * risk_per_trade_currency
    base_report = performance_report(
        combined,
        risk_per_trade_currency=risk_per_trade_currency,
        cost_per_trade_currency=cost_currency,
        label="holdout, 1.0x slippage",
    )
    stress = slippage_stress_reports(
        combined,
        cost=cost,
        stop_distance=barriers.stop_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="holdout",
    )
    stress.update(spread_stress_reports(
        combined,
        cost=cost,
        stress_spread=stress_spread,
        stop_distance=barriers.stop_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="holdout",
    ))
    fragile = bool(
        base_report.get("profit_factor")
        and stress["2.0x"].get("expectancy_r") is not None
        and len(combined) > 0
        and stress["2.0x"]["expectancy_r"] <= 0
    )
    return {
        "window": {
            "start_index": int(start),
            "end_index": int(end),
            "rows": int(end - start),
            "valid_outcome_rows": int(len(positions)),
            "start_timestamp": frame["timestamp"].iloc[start].isoformat() if "timestamp" in frame and start < end else None,
            "end_timestamp": frame["timestamp"].iloc[end - 1].isoformat() if "timestamp" in frame and start < end else None,
        },
        "sides": side_details,
        "out_of_sample": base_report,
        "stress": stress,
        "fragile_edge": fragile,
    }


def cost_currency_per_trade(cost: ScalpCostModel, risk_price_distance: float, risk_per_trade_currency: float) -> float:
    """Cost of one round trip in account currency when the position is sized so the
    stop distance equals risk_per_trade_currency. Cost scales exactly like risk with
    volume, so this stays proportional: cost_r x risk currency."""
    cost_r = cost.round_trip_cost_price() / risk_price_distance if risk_price_distance > 0 else 0.0
    return cost_r * risk_per_trade_currency


def probability_quality_summary(raw: np.ndarray, calibrated: np.ndarray) -> dict:
    """Compact diagnostics used to detect collapsed or degenerate probability outputs."""
    raw = np.asarray(raw, dtype=float)
    calibrated = np.asarray(calibrated, dtype=float)

    def summarize(values: np.ndarray) -> dict:
        finite = values[np.isfinite(values)]
        if not len(finite):
            return {"min": None, "mean": None, "max": None, "unique": 0, "range": None}
        rounded = np.round(finite, 9)
        return {
            "min": float(finite.min()),
            "mean": float(finite.mean()),
            "max": float(finite.max()),
            "unique": int(len(np.unique(rounded))),
            "range": float(finite.max() - finite.min()),
        }

    raw_summary = summarize(raw)
    calibrated_summary = summarize(calibrated)
    return {
        "raw": raw_summary,
        "calibrated": calibrated_summary,
        "degenerate_calibrated": bool(
            calibrated_summary["unique"] <= 2 or (calibrated_summary["range"] is not None and calibrated_summary["range"] < 0.005)
        ) if len(calibrated) else True,
    }


def fit_final_scalp_models(
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: BarrierSpec,
    cost: ScalpCostModel,
) -> dict:
    """Fit final long/short scalp models on all complete outcome windows.

    The walk-forward report remains the validation evidence. These final models are for
    shadow inference only; their thresholds and deployability flags must come from the
    out-of-sample report, not from in-sample performance.
    """
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    outcomes_long = triple_barrier_outcomes(frame, 1, barriers, cost).set_index("bar_index")
    outcomes_short = triple_barrier_outcomes(frame, -1, barriers, cost).set_index("bar_index")
    valid = outcomes_long.index.to_numpy()
    if len(valid) < 300:
        raise RuntimeError(f"only {len(valid)} complete outcome windows are available for final scalp models")
    X = frame[feature_columns]
    fitted = {}
    for side_name, outcome_frame in (("long", outcomes_long), ("short", outcomes_short)):
        y = (outcome_frame["net_price"] > 0).astype(int).to_numpy()
        if len(np.unique(y)) < 2:
            fitted[side_name] = {"skipped": "single-class complete outcome window", "rows": int(len(y))}
            continue
        X_side = X.iloc[outcome_frame.index.to_numpy()]
        model, calibrator = fit_timeaware_calibrator(X_side, y)
        raw = model.predict_proba(X_side)[:, 1]
        probabilities = calibrator.predict(raw) if calibrator is not None else raw
        choice = choose_abstention_threshold(probabilities, outcome_frame)
        fitted[side_name] = {
            "model": model,
            "calibrator": calibrator,
            "rows": int(len(y)),
            "base_rate": float(np.mean(y)),
            "in_sample_threshold": choice["threshold"],
            "calibrated": calibrator is not None,
        }
    if not any("model" in item for item in fitted.values()):
        raise RuntimeError("neither long nor short scalp model could be fitted")
    return fitted


def train_scalp_model(
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: BarrierSpec,
    cost: ScalpCostModel,
    risk_per_trade_currency: float = 1.0,
    n_splits: int = 5,
    min_train: int = 1500,
    test_size: int = 500,
    min_trades_for_threshold: int = 30,
    stress_spread: float | None = None,
) -> dict:
    """Run the full cost-aware scalp training protocol and return the report.

    Both directions are modeled independently: a long-trade model and a short-trade
    model, each answering "would entering in my direction at this bar have been
    net-profitable after all costs?". The evaluation trades whichever side clears its
    abstention bar; if both do, the stronger probability wins.
    """
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    n = len(frame)
    splits = purged_walk_forward_splits(
        n, n_splits=n_splits, min_train=min_train, test_size=test_size,
        purge=barriers.max_bars, embargo=0,
    )
    if not splits:
        raise RuntimeError(
            f"not enough rows ({n}) for purged walk-forward: need at least "
            f"{min_train + barriers.max_bars + test_size}"
        )

    outcomes_long = triple_barrier_outcomes(frame, 1, barriers, cost)
    outcomes_short = triple_barrier_outcomes(frame, -1, barriers, cost)
    outcomes_long = outcomes_long.set_index("bar_index")
    outcomes_short = outcomes_short.set_index("bar_index")

    y_long = np.zeros(n)
    y_short = np.zeros(n)
    y_long[outcomes_long.index.to_numpy()] = (outcomes_long["net_price"] > 0).astype(float).to_numpy()
    y_short[outcomes_short.index.to_numpy()] = (outcomes_short["net_price"] > 0).astype(float).to_numpy()
    # bars without a complete outcome window are excluded from training AND evaluation
    valid = np.zeros(n, dtype=bool)
    valid[outcomes_long.index.to_numpy()] = True

    X = frame[feature_columns]
    cost_r = cost.round_trip_cost_price() / barriers.stop_distance
    cost_currency = cost_r * risk_per_trade_currency

    folds = []
    all_test_trades = []
    for fold_number, (train_index, test_index) in enumerate(splits, start=1):
        train_valid = train_index[valid[train_index]]
        test_valid = test_index[valid[test_index]]
        if len(train_valid) < 200 or len(test_valid) < 20:
            continue
        fold_result = {"fold": fold_number, "train_rows": int(len(train_valid)), "test_rows": int(len(test_valid))}
        for side_name, y_all, outcome_frame in (("long", y_long, outcomes_long), ("short", y_short, outcomes_short)):
            y_train = y_all[train_valid].astype(int)
            if len(np.unique(y_train)) < 2:
                fold_result[side_name] = {"skipped": "single-class training window"}
                continue
            model, calibrator = fit_timeaware_calibrator(X.iloc[train_valid], y_train)
            raw_train = model.predict_proba(X.iloc[train_valid])[:, 1]
            raw_test = model.predict_proba(X.iloc[test_valid])[:, 1]
            prob_train = calibrator.predict(raw_train) if calibrator is not None else raw_train
            prob_test = calibrator.predict(raw_test) if calibrator is not None else raw_test

            train_outcomes = outcome_frame.loc[train_valid]
            choice = choose_abstention_threshold(prob_train, train_outcomes, min_trades=min_trades_for_threshold)
            test_outcomes = outcome_frame.loc[test_valid].copy()
            trades = simulate_fold_trades(prob_test, test_outcomes, choice["threshold"])
            if len(trades):
                trades = trades.copy()
                trades["side"] = side_name
                trades["fold"] = fold_number
                all_test_trades.append(trades)
            fold_result[side_name] = {
                "abstention_threshold": choice["threshold"],
                "threshold_scan_size": len(choice["scan"]),
                "test_trades": int(len(trades)),
                "test_coverage": float(len(trades) / len(test_valid)),
                "calibrated": calibrator is not None,
                "base_rate": float(y_train.mean()),
            }
        folds.append(fold_result)

    #--- when both directions clear their abstention bar on the same bar, keep the
    #--- stronger calibrated probability; trading both sides simultaneously is a
    #--- guaranteed double cost with zero net edge
    combined = combine_directional_trades(all_test_trades) if all_test_trades else outcomes_long.iloc[0:0].copy()

    base_report = performance_report(
        combined,
        risk_per_trade_currency=risk_per_trade_currency,
        cost_per_trade_currency=cost_currency,
        label="out-of-sample, 1.0x slippage",
    )

    # execution stress tests: re-net every trade at higher slippage and, when supplied,
    # at the broker audit's high-spread percentile
    stress = slippage_stress_reports(
        combined,
        cost=cost,
        stop_distance=barriers.stop_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="out-of-sample",
    )
    stress.update(spread_stress_reports(
        combined,
        cost=cost,
        stress_spread=stress_spread,
        stop_distance=barriers.stop_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="out-of-sample",
    ))

    fragile = bool(
        base_report.get("profit_factor")
        and stress["2.0x"].get("expectancy_r") is not None
        and len(combined) > 0
        and stress["2.0x"]["expectancy_r"] <= 0
    )
    return {
        "status": "completed",
        "protocol": {
            "labeling": "triple-barrier (target/stop/time), labels positive only when net of spread+commission+slippage",
            "validation": f"expanding walk-forward, purge={barriers.max_bars} bars (>= max trade lifetime), {len(folds)} folds",
            "calibration": "isotonic on time-held-out tail of each training window; test data never touched",
            "abstention": f"threshold per fold maximizes training expectancy, min {min_trades_for_threshold} trades, then frozen for OOS",
            "stress_tests": "every OOS trade re-netted at 1.5x/2x slippage and optional audit high-spread scenarios",
        },
        "barriers": {
            "stop_distance": barriers.stop_distance,
            "target_distance": barriers.target_distance,
            "max_bars": barriers.max_bars,
        },
        "cost_model": {
            "spread": cost.spread,
            "slippage_price_per_side": cost.slippage_price,
            "commission_per_lot": cost.commission_per_lot,
            "round_trip_cost_price": cost.round_trip_cost_price(),
            "cost_in_r": cost_r,
            "stress_spread": stress_spread,
        },
        "folds": folds,
        "out_of_sample": base_report,
        "stress": stress,
        "fragile_edge": fragile,
        "interpretation": (
            "All figures are net of modeled costs and out-of-sample only. Positive expectancy here is a "
            "necessary but not sufficient condition: demo forward execution on the target broker remains "
            "mandatory before live capital."
        ),
    }


def fit_final_scalp_models_v2(
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: DynamicBarrierSpec,
    cost: ScalpCostModel,
) -> dict:
    """Fit final v2 long/short scalp models on complete dynamic-ATR outcome windows.

    Walk-forward and holdout reports remain the validation evidence. These models are
    shadow-inference artifacts only. The base model is intentionally the same model
    whose scores were used for time-tail calibration.
    """
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    outcomes_long = triple_barrier_outcomes_v2(frame, 1, barriers, cost).set_index("bar_index")
    outcomes_short = triple_barrier_outcomes_v2(frame, -1, barriers, cost).set_index("bar_index")
    valid = outcomes_long.index.to_numpy()
    if len(valid) < 300:
        raise RuntimeError(f"only {len(valid)} complete v2 outcome windows are available for final scalp models")
    X = frame[feature_columns]
    fitted = {}
    for side_name, outcome_frame in (("long", outcomes_long), ("short", outcomes_short)):
        y = (outcome_frame["net_price"] > 0).astype(int).to_numpy()
        if len(np.unique(y)) < 2:
            fitted[side_name] = {"skipped": "single-class complete outcome window", "rows": int(len(y))}
            continue
        X_side = X.iloc[outcome_frame.index.to_numpy()]
        model, calibrator = fit_timeaware_calibrator(X_side, y)
        raw = model.predict_proba(X_side)[:, 1]
        probabilities = calibrator.predict(raw) if calibrator is not None else raw
        choice = choose_abstention_threshold(probabilities, outcome_frame)
        fitted[side_name] = {
            "model": model,
            "calibrator": calibrator,
            "rows": int(len(y)),
            "base_rate": float(np.mean(y)),
            "in_sample_threshold": choice["threshold"],
            "calibrated": calibrator is not None,
            "calibration_method": CALIBRATION_METHOD_V2 if calibrator is not None else "uncalibrated-insufficient-time-tail",
            "probability_quality": probability_quality_summary(raw, probabilities),
        }
    if not any("model" in item for item in fitted.values()):
        raise RuntimeError("neither long nor short v2 scalp model could be fitted")
    return fitted


def evaluate_scalp_models_v2(
    models: dict,
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: DynamicBarrierSpec,
    cost: ScalpCostModel,
    thresholds: dict,
    start_index: int,
    end_index: int | None = None,
    risk_per_trade_currency: float = 1.0,
    stress_spread: float | None = None,
) -> dict:
    """Evaluate frozen v2 models on a later untouched index range."""
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    n = len(frame)
    start = max(0, min(int(start_index), n))
    end = n if end_index is None else max(start, min(int(end_index), n))
    outcomes = {
        "long": triple_barrier_outcomes_v2(frame, 1, barriers, cost).set_index("bar_index"),
        "short": triple_barrier_outcomes_v2(frame, -1, barriers, cost).set_index("bar_index"),
    }
    valid = np.zeros(n, dtype=bool)
    valid[outcomes["long"].index.to_numpy()] = True
    positions = np.arange(start, end)
    positions = positions[valid[positions]] if len(positions) else positions
    X = frame[feature_columns]
    trade_frames = []
    side_details = {}
    for side in ("long", "short"):
        entry = (models or {}).get(side) or {}
        model = entry.get("model")
        outcome_frame = outcomes[side]
        if model is None or len(positions) == 0:
            side_details[side] = {"test_trades": 0, "coverage_rows": int(len(positions)), "abstention_threshold": thresholds.get(side)}
            continue
        side_positions = positions[np.isin(positions, outcome_frame.index.to_numpy())]
        raw = model.predict_proba(X.iloc[side_positions])[:, 1] if len(side_positions) else np.array([])
        calibrator = entry.get("calibrator")
        probabilities = calibrator.predict(raw) if calibrator is not None and len(raw) else raw
        trades = simulate_fold_trades(probabilities, outcome_frame.loc[side_positions].copy(), thresholds.get(side))
        if len(trades):
            trades = trades.copy()
            trades["side"] = side
            trade_frames.append(trades)
        side_details[side] = {
            "test_trades": int(len(trades)),
            "coverage_rows": int(len(side_positions)),
            "test_coverage": float(len(trades) / len(side_positions)) if len(side_positions) else 0.0,
            "abstention_threshold": thresholds.get(side),
            "probability_quality": probability_quality_summary(raw, probabilities),
        }
    combined = combine_directional_trades(trade_frames)
    fallback_distance = float(pd.concat([outcomes["long"]["stop_distance"], outcomes["short"]["stop_distance"]]).median()) if len(outcomes["long"]) or len(outcomes["short"]) else 1.0
    cost_r = cost.round_trip_cost_price() / fallback_distance if fallback_distance > 0 else 0.0
    cost_currency = cost_r * risk_per_trade_currency
    base_report = performance_report(
        combined,
        risk_per_trade_currency=risk_per_trade_currency,
        cost_per_trade_currency=cost_currency,
        label="holdout, 1.0x slippage",
    )
    stress = slippage_stress_reports(
        combined,
        cost=cost,
        stop_distance=fallback_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="holdout",
    )
    stress.update(spread_stress_reports(
        combined,
        cost=cost,
        stress_spread=stress_spread,
        stop_distance=fallback_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="holdout",
    ))
    fragile = bool(
        base_report.get("profit_factor")
        and stress["2.0x"].get("expectancy_r") is not None
        and len(combined) > 0
        and stress["2.0x"]["expectancy_r"] <= 0
    )
    return {
        "window": {
            "start_index": int(start),
            "end_index": int(end),
            "rows": int(end - start),
            "valid_outcome_rows": int(len(positions)),
            "start_timestamp": frame["timestamp"].iloc[start].isoformat() if "timestamp" in frame and start < end else None,
            "end_timestamp": frame["timestamp"].iloc[end - 1].isoformat() if "timestamp" in frame and start < end else None,
        },
        "sides": side_details,
        "out_of_sample": base_report,
        "stress": stress,
        "fragile_edge": fragile,
        "label_version": barriers.label_version,
    }


def train_scalp_model_v2(
    frame: pd.DataFrame,
    feature_columns: list[str],
    *,
    barriers: DynamicBarrierSpec,
    cost: ScalpCostModel,
    risk_per_trade_currency: float = 1.0,
    n_splits: int = 5,
    min_train: int = 1500,
    test_size: int = 500,
    min_trades_for_threshold: int = 30,
    stress_spread: float | None = None,
) -> dict:
    """Run purged walk-forward validation for dynamic-ATR, next-open scalp labels."""
    barriers.validate()
    frame = frame.sort_values("timestamp").reset_index(drop=True) if "timestamp" in frame else frame.reset_index(drop=True)
    n = len(frame)
    splits = purged_walk_forward_splits(
        n, n_splits=n_splits, min_train=min_train, test_size=test_size,
        purge=barriers.max_bars, embargo=0,
    )
    if not splits:
        raise RuntimeError(
            f"not enough rows ({n}) for purged walk-forward: need at least "
            f"{min_train + barriers.max_bars + test_size}"
        )

    outcomes_long_raw = triple_barrier_outcomes_v2(frame, 1, barriers, cost)
    outcomes_short_raw = triple_barrier_outcomes_v2(frame, -1, barriers, cost)
    outcomes_long = outcomes_long_raw.set_index("bar_index")
    outcomes_short = outcomes_short_raw.set_index("bar_index")

    y_long = np.zeros(n)
    y_short = np.zeros(n)
    y_long[outcomes_long.index.to_numpy()] = (outcomes_long["net_price"] > 0).astype(float).to_numpy()
    y_short[outcomes_short.index.to_numpy()] = (outcomes_short["net_price"] > 0).astype(float).to_numpy()
    valid = np.zeros(n, dtype=bool)
    valid[outcomes_long.index.to_numpy()] = True

    X = frame[feature_columns]
    if len(outcomes_long) or len(outcomes_short):
        all_distances = pd.concat([outcomes_long["stop_distance"], outcomes_short["stop_distance"]])
    else:
        all_distances = pd.Series([1.0])
    fallback_distance = float(all_distances.median())
    cost_r = cost.round_trip_cost_price() / fallback_distance if fallback_distance > 0 else 0.0
    cost_currency = cost_r * risk_per_trade_currency

    folds = []
    all_test_trades = []
    for fold_number, (train_index, test_index) in enumerate(splits, start=1):
        train_valid = train_index[valid[train_index]]
        test_valid = test_index[valid[test_index]]
        if len(train_valid) < 200 or len(test_valid) < 20:
            continue
        fold_result = {"fold": fold_number, "train_rows": int(len(train_valid)), "test_rows": int(len(test_valid))}
        for side_name, y_all, outcome_frame in (("long", y_long, outcomes_long), ("short", y_short, outcomes_short)):
            y_train = y_all[train_valid].astype(int)
            if len(np.unique(y_train)) < 2:
                fold_result[side_name] = {"skipped": "single-class training window"}
                continue
            model, calibrator = fit_timeaware_calibrator(X.iloc[train_valid], y_train)
            raw_train = model.predict_proba(X.iloc[train_valid])[:, 1]
            raw_test = model.predict_proba(X.iloc[test_valid])[:, 1]
            prob_train = calibrator.predict(raw_train) if calibrator is not None else raw_train
            prob_test = calibrator.predict(raw_test) if calibrator is not None else raw_test

            train_outcomes = outcome_frame.loc[train_valid]
            choice = choose_abstention_threshold(prob_train, train_outcomes, min_trades=min_trades_for_threshold)
            test_outcomes = outcome_frame.loc[test_valid].copy()
            trades = simulate_fold_trades(prob_test, test_outcomes, choice["threshold"])
            if len(trades):
                trades = trades.copy()
                trades["side"] = side_name
                trades["fold"] = fold_number
                all_test_trades.append(trades)
            fold_result[side_name] = {
                "abstention_threshold": choice["threshold"],
                "threshold_scan_size": len(choice["scan"]),
                "test_trades": int(len(trades)),
                "test_coverage": float(len(trades) / len(test_valid)),
                "calibrated": calibrator is not None,
                "calibration_method": CALIBRATION_METHOD_V2 if calibrator is not None else "uncalibrated-insufficient-time-tail",
                "base_rate": float(y_train.mean()),
                "probability_quality": probability_quality_summary(raw_test, prob_test),
            }
        folds.append(fold_result)

    combined = combine_directional_trades(all_test_trades) if all_test_trades else outcomes_long.iloc[0:0].copy()
    base_report = performance_report(
        combined,
        risk_per_trade_currency=risk_per_trade_currency,
        cost_per_trade_currency=cost_currency,
        label="out-of-sample, 1.0x slippage",
    )
    stress = slippage_stress_reports(
        combined,
        cost=cost,
        stop_distance=fallback_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="out-of-sample",
    )
    stress.update(spread_stress_reports(
        combined,
        cost=cost,
        stress_spread=stress_spread,
        stop_distance=fallback_distance,
        risk_per_trade_currency=risk_per_trade_currency,
        label_prefix="out-of-sample",
    ))
    fragile = bool(
        base_report.get("profit_factor")
        and stress["2.0x"].get("expectancy_r") is not None
        and len(combined) > 0
        and stress["2.0x"]["expectancy_r"] <= 0
    )
    outcome_rows = pd.concat([outcomes_long.reset_index(), outcomes_short.reset_index()], ignore_index=True)
    spread_counts = outcome_rows["spread_provenance"].value_counts().to_dict() if len(outcome_rows) else {}
    return {
        "status": "completed",
        "protocol": {
            "labeling": "v2 triple-barrier: next-open entry, decision-bar dynamic ATR stop/target, positive only when net of spread+commission+slippage",
            "entry_timing": "next_open",
            "validation": f"expanding walk-forward, purge={barriers.max_bars} bars (>= max trade lifetime), {len(folds)} folds",
            "calibration": CALIBRATION_METHOD_V2,
            "abstention": f"threshold per fold maximizes training expectancy, min {min_trades_for_threshold} trades, then frozen for OOS",
            "stress_tests": "every OOS trade re-netted at 1.5x/2x slippage and optional audit high-spread scenarios",
            "session_gap_policy": "candidate entries whose entry or holding horizon crosses an abnormally large bar gap are skipped",
        },
        "label_version": barriers.label_version,
        "barriers": {
            "stop_atr_mult": barriers.stop_atr_mult,
            "target_atr_mult": barriers.target_atr_mult,
            "max_bars": barriers.max_bars,
            "atr_column": barriers.atr_column,
            "entry_timing": barriers.entry_timing,
            "expected_bar_minutes": barriers.expected_bar_minutes,
        },
        "cost_model": {
            "fallback_spread": cost.spread,
            "slippage_price_per_side": cost.slippage_price,
            "commission_per_lot": cost.commission_per_lot,
            "round_trip_cost_price_at_fallback_spread": cost.round_trip_cost_price(),
            "reference_cost_in_r": cost_r,
            "stress_spread": stress_spread,
            "spread_provenance_counts": spread_counts,
        },
        "data_quality": {
            "complete_long_outcomes": int(len(outcomes_long)),
            "complete_short_outcomes": int(len(outcomes_short)),
            "skipped_entry_gap": int(outcomes_long_raw.attrs.get("skipped_entry_gap", 0)),
            "skipped_horizon_gap": int(outcomes_long_raw.attrs.get("skipped_horizon_gap", 0)),
            "skipped_invalid_atr": int(outcomes_long_raw.attrs.get("skipped_invalid_atr", 0)),
        },
        "folds": folds,
        "out_of_sample": base_report,
        "stress": stress,
        "fragile_edge": fragile,
        "interpretation": (
            "Figures are net of modeled/observed costs and out-of-sample only, using next-open dynamic-ATR "
            "fixed-barrier outcomes. This is an entry-quality research target, not a complete simulation of "
            "break-even locking, trailing, or session flattening. Demo forward execution remains mandatory."
        ),
    }

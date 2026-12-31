"""Execution-aware EA-management labels using decision-timeframe bars only.

The v3 label is intentionally separate from the v2 fixed-barrier label. It is an
OHLC-bar approximation of EA-style break-even, trailing, time, and session-flatten
management. Because lower-timeframe and tick replay are deliberately excluded from
this milestone, intrabar sequencing is approximate and conservative; v3 must be
validated against realized/tester evidence before becoming a training target.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .scalp_training import ScalpCostModel, ensure_atr_column, fixed_non_spread_cost_price


SCALP_LABEL_V3 = "scalp-ea-management-next-open-ohlc-v3"


@dataclass(frozen=True)
class EAManagementSpec:
    """Configuration for a bar-level approximation of EA trade management.

    Portfolio-level equity/floating-loss guards are deliberately outside this
    isolated per-trade outcome label. Break-even and trailing improvements are
    detected from bar extremes because the EA manages positions continuously, but
    they are applied only after that bar. Trigger and trailing distances use the
    previously closed bar's ATR, matching the EA's closed-bar snapshot. The result
    remains an approximation rather than exact execution replay.
    """

    stop_atr_mult: float
    target_atr_mult: float
    max_bars: int
    atr_column: str = "atr_14"
    entry_timing: str = "next_open"
    expected_bar_minutes: float = 0.0
    max_gap_multiplier: float = 1.5
    break_even_trigger_atr: float = 1.2
    break_even_buffer_points: float = 20.0
    trail_trigger_atr: float = 1.2
    trail_distance_atr: float = 1.6
    use_break_even: bool = True
    use_trailing: bool = True
    flatten_before_session_end_minutes: float = 5.0
    no_entry_before_session_end_minutes: float = 15.0
    max_holding_minutes: float = 0.0
    point_size_fallback: float = 0.0
    label_version: str = SCALP_LABEL_V3

    def validate(self) -> None:
        if self.stop_atr_mult <= 0 or self.target_atr_mult <= 0:
            raise ValueError("ATR stop/target multipliers must be positive")
        if self.max_bars < 1:
            raise ValueError("max_bars must be at least 1")
        if self.entry_timing != "next_open":
            raise ValueError("only next_open entry timing is supported for scalp label v3")
        if self.break_even_trigger_atr < 0 or self.break_even_buffer_points < 0:
            raise ValueError("break-even settings cannot be negative")
        if self.trail_trigger_atr < 0 or self.trail_distance_atr < 0:
            raise ValueError("trailing settings cannot be negative")
        if self.flatten_before_session_end_minutes < 0 or self.no_entry_before_session_end_minutes < 0:
            raise ValueError("session timing settings cannot be negative")
        if self.max_holding_minutes < 0:
            raise ValueError("max_holding_minutes cannot be negative")


def derive_session_end_timestamps(
    timestamps: pd.Series,
    *,
    expected_bar_minutes: float,
    max_gap_multiplier: float = 1.5,
) -> list[pd.Timestamp | None]:
    """Infer visible session ends from abnormally large bar-timestamp gaps.

    This is data-derived evidence, not a broker session table. It works when
    session breaks appear as missing bars, but it can misclassify missing-data
    gaps, so downstream outcomes retain explicit approximation provenance.
    """
    count = len(timestamps)
    result: list[pd.Timestamp | None] = [None] * count
    if not expected_bar_minutes or count == 0:
        return result
    max_gap_minutes = expected_bar_minutes * max_gap_multiplier

    def abnormal(left: int, right: int) -> bool:
        if pd.isna(timestamps.iloc[left]) or pd.isna(timestamps.iloc[right]):
            return False
        minutes = (timestamps.iloc[right] - timestamps.iloc[left]).total_seconds() / 60.0
        return minutes > max_gap_minutes

    start = 0
    while start < count:
        end = start
        while end + 1 < count and not abnormal(end, end + 1):
            end += 1
        if not pd.isna(timestamps.iloc[end]):
            session_end = timestamps.iloc[end] + pd.Timedelta(minutes=expected_bar_minutes)
            for index in range(start, end + 1):
                result[index] = session_end
        start = end + 1
    return result


def ea_management_outcomes_v3(
    frame: pd.DataFrame,
    side: int,
    management: EAManagementSpec,
    cost: ScalpCostModel,
    *,
    session_end_timestamps: list | None = None,
    session_end_provenance: str | None = None,
) -> pd.DataFrame:
    """Simulate EA-style managed outcomes for scalp label v3.

    MT5 bars are treated as bid prices. Long entries pay the entry-bar spread;
    short exits pay the exit-bar spread. Spread therefore affects gross outcome
    through side-adjusted entry/exit prices rather than being subtracted twice.
    Slippage and commission remain explicit non-spread costs.
    """
    management.validate()
    if side not in (1, -1):
        raise ValueError("side must be +1 (long) or -1 (short)")
    frame = ensure_atr_column(frame, management.atr_column).reset_index(drop=True)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    open_values = frame["open"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    atr = pd.to_numeric(frame[management.atr_column], errors="coerce").to_numpy(dtype=float)
    spread_values = (
        pd.to_numeric(frame["spread_price"], errors="coerce").to_numpy(dtype=float)
        if "spread_price" in frame
        else np.full(len(frame), np.nan)
    )
    point_values = (
        pd.to_numeric(frame["point_size"], errors="coerce").to_numpy(dtype=float)
        if "point_size" in frame
        else np.full(len(frame), np.nan)
    )
    timestamps = frame["timestamp"] if "timestamp" in frame else pd.Series(pd.NaT, index=frame.index)
    count = len(frame)
    non_spread_cost = fixed_non_spread_cost_price(cost)
    max_gap_minutes = (
        management.expected_bar_minutes * management.max_gap_multiplier
        if management.expected_bar_minutes > 0
        else 0.0
    )
    if session_end_timestamps is not None:
        if len(session_end_timestamps) != count:
            raise ValueError("session_end_timestamps must have the same length as frame")
        session_ends = list(session_end_timestamps)
        session_provenance = session_end_provenance or "provided-session-table"
    else:
        session_ends = derive_session_end_timestamps(
            timestamps,
            expected_bar_minutes=management.expected_bar_minutes,
            max_gap_multiplier=management.max_gap_multiplier,
        )
        session_provenance = session_end_provenance or "inferred-bar-gap"

    def abnormal_gap(left_index: int, right_index: int) -> bool:
        if not max_gap_minutes or pd.isna(timestamps.iloc[left_index]) or pd.isna(timestamps.iloc[right_index]):
            return False
        minutes = (timestamps.iloc[right_index] - timestamps.iloc[left_index]).total_seconds() / 60.0
        return minutes > max_gap_minutes

    def spread_at(index: int) -> tuple[float, str]:
        value = spread_values[index] if index < len(spread_values) else np.nan
        if np.isfinite(value) and value >= 0:
            return float(value), "observed"
        return float(cost.spread), "configured-fallback"

    def point_at(index: int) -> tuple[float, str]:
        value = point_values[index] if index < len(point_values) else np.nan
        if np.isfinite(value) and value > 0:
            return float(value), "observed"
        if management.point_size_fallback > 0:
            return float(management.point_size_fallback), "configured-fallback"
        return 0.0, "unavailable"

    records = []
    skipped_entry_gap = 0
    skipped_horizon_gap = 0
    skipped_invalid_atr = 0
    skipped_session_entry = 0
    ambiguous_intrabar = 0

    for i in range(0, count - management.max_bars):
        entry_index = i + 1
        end = i + management.max_bars
        if entry_index >= count or end >= count:
            continue
        decision_atr = atr[i]
        if (
            not np.isfinite(decision_atr)
            or decision_atr <= 0
            or not np.isfinite(open_values[entry_index])
            or open_values[entry_index] <= 0
        ):
            skipped_invalid_atr += 1
            continue
        if abnormal_gap(i, entry_index):
            skipped_entry_gap += 1
            continue

        entry_spread, entry_spread_provenance = spread_at(entry_index)
        entry = open_values[entry_index] + (entry_spread if side == 1 else 0.0)
        stop_distance = decision_atr * management.stop_atr_mult
        target_distance = decision_atr * management.target_atr_mult
        initial_stop = entry - side * stop_distance
        target = entry + side * target_distance
        stop = initial_stop
        point_size, point_provenance = point_at(entry_index)
        buffer_price = management.break_even_buffer_points * point_size if point_size > 0 else 0.0
        entry_timestamp = timestamps.iloc[entry_index] if "timestamp" in frame else None

        if (
            management.no_entry_before_session_end_minutes
            and session_ends[entry_index] is not None
            and entry_timestamp is not None
            and not pd.isna(entry_timestamp)
        ):
            remaining = (session_ends[entry_index] - entry_timestamp).total_seconds() / 60.0
            if remaining <= management.no_entry_before_session_end_minutes:
                skipped_session_entry += 1
                continue

        hit = ""
        exit_price = np.nan
        exit_index = end
        exit_spread = entry_spread
        exit_spread_provenance = entry_spread_provenance
        bars_held = 0
        crossed_gap = False
        break_even_triggered = False
        trailing_activated = False
        ambiguous_reason = ""

        for j in range(entry_index, end + 1):
            if j > entry_index and abnormal_gap(j - 1, j):
                crossed_gap = True
                break
            spread_j, provenance_j = spread_at(j)
            timestamp_j = timestamps.iloc[j] if "timestamp" in frame else None

            if (
                management.flatten_before_session_end_minutes
                and session_ends[j] is not None
                and timestamp_j is not None
                and not pd.isna(timestamp_j)
            ):
                remaining = (session_ends[j] - timestamp_j).total_seconds() / 60.0
                if remaining <= management.flatten_before_session_end_minutes:
                    hit = "session-flatten"
                    exit_price = open_values[j] + (spread_j if side == -1 else 0.0)
                    exit_index = j
                    exit_spread = spread_j
                    exit_spread_provenance = provenance_j
                    bars_held = j - i
                    break

            if (
                management.max_holding_minutes
                and entry_timestamp is not None
                and timestamp_j is not None
                and not pd.isna(entry_timestamp)
                and not pd.isna(timestamp_j)
            ):
                held_minutes = (timestamp_j - entry_timestamp).total_seconds() / 60.0
                if held_minutes >= management.max_holding_minutes:
                    hit = "max-hold"
                    exit_price = open_values[j] + (spread_j if side == -1 else 0.0)
                    exit_index = j
                    exit_spread = spread_j
                    exit_spread_provenance = provenance_j
                    bars_held = j - i
                    break

            position_close = close[j] + (spread_j if side == -1 else 0.0)
            favorable_extreme_price = high[j] if side == 1 else low[j] + spread_j
            favorable_extreme = side * (favorable_extreme_price - entry)
            management_atr = atr[j - 1] if j > 0 and np.isfinite(atr[j - 1]) and atr[j - 1] > 0 else decision_atr

            old_stop = stop
            candidate_stop = stop
            candidate_break_even = False
            candidate_trailing = False
            if (
                management.use_break_even
                and management.break_even_trigger_atr > 0
                and favorable_extreme >= management_atr * management.break_even_trigger_atr
            ):
                lock_price = entry + side * buffer_price
                improves_stop = lock_price > candidate_stop + 1e-12 if side == 1 else lock_price < candidate_stop - 1e-12
                if improves_stop:
                    candidate_break_even = True
                    candidate_stop = lock_price
            if (
                management.use_trailing
                and management.trail_trigger_atr > 0
                and management.trail_distance_atr > 0
                and favorable_extreme >= management_atr * management.trail_trigger_atr
            ):
                trail_candidate = favorable_extreme_price - side * management_atr * management.trail_distance_atr
                improves_stop = trail_candidate > candidate_stop + 1e-12 if side == 1 else trail_candidate < candidate_stop - 1e-12
                if improves_stop:
                    candidate_trailing = True
                    candidate_stop = trail_candidate

            if side == 1:
                stop_hit = low[j] <= stop
                target_hit = high[j] >= target
                adverse_crosses_candidate_stop = low[j] <= candidate_stop
                candidate_improved = candidate_stop > old_stop + 1e-12
            else:
                ask_high = high[j] + spread_j
                ask_low = low[j] + spread_j
                stop_hit = ask_high >= stop
                target_hit = ask_low <= target
                adverse_crosses_candidate_stop = ask_high >= candidate_stop
                candidate_improved = candidate_stop < old_stop - 1e-12

            # OHLC bars do not reveal whether the favorable trigger or the adverse
            # move came first. If the management stop would first improve inside this
            # same bar and the bar also crosses that improved stop, forcing either
            # sequence would fabricate precision the data does not contain.
            if not stop_hit and candidate_improved and adverse_crosses_candidate_stop:
                hit = "ambiguous-intrabar"
                ambiguous_reason = "management-stop-order-unknown-within-ohlc-bar"
                exit_price = np.nan
                exit_index = j
                exit_spread = spread_j
                exit_spread_provenance = provenance_j
                bars_held = j - i
                stop = candidate_stop
                break_even_triggered = break_even_triggered or candidate_break_even
                trailing_activated = trailing_activated or candidate_trailing
                break

            if stop_hit or target_hit:
                hit = "stop" if stop_hit else "target"
                exit_price = stop if hit == "stop" else target
                exit_index = j
                exit_spread = spread_j
                exit_spread_provenance = provenance_j
                bars_held = j - i
                break

            if j == end:
                hit = "time"
                exit_price = close[j] + (spread_j if side == -1 else 0.0)
                exit_index = j
                exit_spread = spread_j
                exit_spread_provenance = provenance_j
                bars_held = j - i
                break

            break_even_triggered = break_even_triggered or candidate_break_even
            trailing_activated = trailing_activated or candidate_trailing
            stop = candidate_stop

        if crossed_gap:
            skipped_horizon_gap += 1
            continue
        ambiguous = hit == "ambiguous-intrabar"
        if not hit or (not ambiguous and not np.isfinite(exit_price)):
            continue

        spread_cost = entry_spread if side == 1 else exit_spread
        total_cost_price = spread_cost + non_spread_cost
        if ambiguous:
            ambiguous_intrabar += 1
            gross_price = np.nan
            net_price = np.nan
        else:
            gross_price = side * (exit_price - entry)
            net_price = gross_price - non_spread_cost
        stop_tolerance = max(1e-12, point_size / 2 if point_size else 1e-12)
        stop_kind = (
            "ambiguous-managed-stop"
            if ambiguous
            else "initial-stop"
            if hit == "stop" and abs(stop - initial_stop) <= stop_tolerance
            else "managed-stop"
            if hit == "stop"
            else hit
        )
        records.append({
            "bar_index": i,
            "entry_bar_index": entry_index,
            "timestamp": timestamps.iloc[i] if "timestamp" in frame else i,
            "entry_timestamp": entry_timestamp if entry_timestamp is not None else entry_index,
            "hit": hit,
            "exit_reason": hit,
            "outcome_state": "ambiguous" if ambiguous else "evaluable",
            "evaluable": not ambiguous,
            "ambiguous_reason": ambiguous_reason if ambiguous else "",
            "stop_kind": stop_kind,
            "bars_held": bars_held,
            "exit_bar_index": exit_index,
            "entry_price": float(entry),
            "exit_price": float(exit_price),
            "atr_at_decision": float(decision_atr),
            "stop_distance": float(stop_distance),
            "target_distance": float(target_distance),
            "initial_stop_price": float(initial_stop),
            "final_stop_price": float(stop),
            "target_price": float(target),
            "break_even_triggered": bool(break_even_triggered),
            "trailing_activated": bool(trailing_activated),
            "spread_entry_price": float(entry_spread),
            "spread_exit_price": float(exit_spread),
            "spread_price": float(spread_cost),
            "spread_provenance": entry_spread_provenance if side == 1 else exit_spread_provenance,
            "spread_provenance_detail": {
                "entry": entry_spread_provenance,
                "exit": exit_spread_provenance,
                "point_size": point_provenance,
                "management": "ohlc-bar-approximation",
            },
            "point_size": float(point_size),
            "session_end_provenance": session_provenance,
            "gross_price": gross_price,
            "cost_price": total_cost_price,
            "cost_r": total_cost_price / stop_distance,
            "net_price": net_price,
            "net_r": net_price / stop_distance,
            "gross_r": gross_price / stop_distance,
        })

    result = pd.DataFrame(records)
    result.attrs["skipped_entry_gap"] = skipped_entry_gap
    result.attrs["skipped_horizon_gap"] = skipped_horizon_gap
    result.attrs["skipped_invalid_atr"] = skipped_invalid_atr
    result.attrs["skipped_session_entry"] = skipped_session_entry
    result.attrs["ambiguous_intrabar"] = ambiguous_intrabar
    result.attrs["session_end_provenance"] = session_provenance
    result.attrs["label_version"] = management.label_version
    result.attrs["management_provenance"] = "ohlc-bar-approximation-no-tick-replay"
    return result

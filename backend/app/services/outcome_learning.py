"""Continuous outcome-learning evidence accounting.

This module is deliberately conservative. It does not train a model, mutate a live
artifact, or turn individual outcomes into immediate behavior changes. It measures
how much completed outcome evidence exists, how complete its lineage is, and whether
enough evidence has accumulated to justify a manual, batch-trained shadow challenger.
"""

import json
import math
import random
import statistics
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import db
from ..db import execute, row, rows
from .model_governance import canonical_json, feature_columns_hash, sha256_text
from .trade_learning import TIMEFRAME_MINUTES, parse_any_utc

EVIDENCE_KIND = "continuous-outcome-evidence"
EVIDENCE_LABEL_VERSION = "continuous-outcome-evidence-v1"
BASELINE_MIN_MARKET_ROWS = 2012  # default scalp protocol: min_train 1500 + test 500 + max_bars 12
MIN_REALIZED_OUTCOMES = 20
MIN_SHADOW_OUTCOMES = 50
MIN_EXECUTION_LINEAGE_COVERAGE = 0.5
MIN_MODEL_LINEAGE_COVERAGE = 0.5
SNAPSHOT_MIN_NEW_OUTCOMES = 5
SNAPSHOT_MIN_INTERVAL_SECONDS = 6 * 60 * 60
REPORT_CACHE_TTL_SECONDS = 30.0
_report_cache: dict[tuple, tuple[float, tuple[int, int], dict]] = {}

EVIDENCE_FIELDS = [
    "realized_round_trip_id", "realized_net_profit", "realized_cost_amount", "realized_outcome_category",
    "realized_execution_linkage", "shadow_prediction_id", "shadow_model_path", "shadow_side",
    "shadow_outcome_role", "shadow_label_version", "shadow_net_r", "shadow_spread_price",
    "shadow_spread_provenance", "shadow_raw_probability_long", "shadow_raw_probability_short",
    "shadow_calibration_method", "ai_decision_id", "ai_cost_adjusted_return", "outcome_completion_timestamp",
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def numeric(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def rounded(value, digits: int = 4):
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def coverage(numerator: int, denominator: int):
    return round(numerator / denominator, 4) if denominator else None


def percentile(values: list[float], fraction: float):
    ordered = sorted(values)
    if not ordered:
        return None
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[max(0, min(index, len(ordered) - 1))]


def mean_interval(values: list[float], z: float = 1.96) -> dict:
    if len(values) < 2:
        return {"available": False, "reason": "at least two completed outcomes are required"}
    mean = statistics.fmean(values)
    stdev = statistics.stdev(values)
    standard_error = stdev / math.sqrt(len(values))
    margin = z * standard_error
    return {
        "available": True,
        "method": "normal approximation; wide and unstable for small or skewed samples",
        "mean": rounded(mean, 6),
        "standard_error": rounded(standard_error, 6),
        "low_95": rounded(mean - margin, 6),
        "high_95": rounded(mean + margin, 6),
    }


def circular_block_bootstrap_mean_interval(
    values: list[float],
    *,
    block_length: int | None = None,
    resamples: int = 1000,
    seed: int = 90241001,
) -> dict:
    """Deterministic circular block-bootstrap mean interval for dependent outcomes.

    This is not a full solution to overlapping labels, but it is more honest than a
    normal independent-sample interval because consecutive blocks of time-ordered
    outcomes are resampled together.
    """
    count = len(values)
    if count < 20:
        return {"available": False, "reason": "at least 20 completed outcomes are required for block bootstrap"}
    block = max(2, int(block_length or math.ceil(math.sqrt(count))))
    block = min(block, count)
    generator = random.Random(seed)
    means = []
    for _ in range(max(200, int(resamples))):
        sampled = []
        while len(sampled) < count:
            start = generator.randrange(count)
            for offset in range(block):
                sampled.append(values[(start + offset) % count])
                if len(sampled) >= count:
                    break
        means.append(statistics.fmean(sampled[:count]))
    means.sort()
    low_index = int(0.025 * (len(means) - 1))
    high_index = int(0.975 * (len(means) - 1))
    return {
        "available": True,
        "method": "deterministic circular block bootstrap; preserves local time dependence but does not remove overlapping-label dependence",
        "block_length": block,
        "resamples": len(means),
        "mean": rounded(statistics.fmean(values), 6),
        "low_95": rounded(means[low_index], 6),
        "high_95": rounded(means[high_index], 6),
    }


def wilson_interval(successes: int, total: int, z: float = 1.96) -> dict:
    if total <= 0:
        return {"available": False, "reason": "no completed binary outcomes"}
    p_hat = successes / total
    denominator = 1 + z * z / total
    center = (p_hat + z * z / (2 * total)) / denominator
    margin = (z / denominator) * math.sqrt((p_hat * (1 - p_hat) / total) + (z * z / (4 * total * total)))
    return {
        "available": True,
        "method": "Wilson score interval",
        "low_95": rounded(max(0.0, center - margin), 4),
        "center": rounded(center, 4),
        "high_95": rounded(min(1.0, center + margin), 4),
    }


def max_drawdown(values: list[float]) -> float | None:
    if not values:
        return None
    cumulative = 0.0
    peak = 0.0
    worst = 0.0
    for value in values:
        cumulative += value
        peak = max(peak, cumulative)
        worst = max(worst, peak - cumulative)
    return worst


def losing_streak(values: list[float]) -> int:
    current = 0
    worst = 0
    for value in values:
        if value < 0:
            current += 1
            worst = max(worst, current)
        else:
            current = 0
    return worst


def outcome_metrics(values: list[float], *, unit: str, dependence_block_length: int | None = None) -> dict:
    count = len(values)
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    average_win = gross_profit / len(wins) if wins else None
    average_loss = gross_loss / len(losses) if losses else None
    p05 = percentile(values, 0.05)
    tail_values = [value for value in values if p05 is not None and value <= p05]
    expectancy_interval = mean_interval(values)
    return {
        "unit": unit,
        "count": count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": rounded(len(wins) / count, 4) if count else None,
        "win_rate_wilson_95": wilson_interval(len(wins), count),
        "total": rounded(sum(values), 4),
        "expectancy": rounded(statistics.fmean(values), 6) if count else None,
        "expectancy_interval_95": expectancy_interval,
        "expectancy_block_bootstrap_95": circular_block_bootstrap_mean_interval(values, block_length=dependence_block_length),
        "profit_factor": rounded(gross_profit / abs(gross_loss), 4) if gross_loss else None,
        "payoff_ratio": rounded(average_win / abs(average_loss), 4) if average_win is not None and average_loss not in (None, 0) else None,
        "max_drawdown": rounded(max_drawdown(values), 4),
        "worst_loss": rounded(min(values), 4) if values else None,
        "tail_loss_p05": rounded(p05, 4),
        "tail_loss_expected_shortfall": rounded(statistics.fmean(tail_values), 4) if tail_values else None,
        "max_losing_streak": losing_streak(values),
        "small_sample_warning": count < 30,
        "uncertainty_note": "Intervals describe sampling uncertainty only; they do not make a small or regime-shifted sample trustworthy.",
    }


def probability_buckets(items: list[dict], *, bins: int = 10) -> dict:
    buckets = {}
    brier_parts = []
    for item in items:
        probability = numeric(item.get("probability"))
        outcome = item.get("outcome")
        if probability is None or outcome is None:
            continue
        probability = max(0.0, min(1.0, probability))
        index = min(bins - 1, max(0, int(probability * bins)))
        key = (index / bins, (index + 1) / bins)
        bucket = buckets.setdefault(key, {"probabilities": [], "outcomes": [], "net_values": []})
        bucket["probabilities"].append(probability)
        bucket["outcomes"].append(1 if outcome else 0)
        net_value = numeric(item.get("net_value"))
        if net_value is not None:
            bucket["net_values"].append(net_value)
        brier_parts.append((probability - (1 if outcome else 0)) ** 2)
    rendered = []
    weighted_error = 0.0
    total = 0
    for (low, high), bucket in sorted(buckets.items()):
        count = len(bucket["outcomes"])
        successes = sum(bucket["outcomes"])
        mean_predicted = statistics.fmean(bucket["probabilities"])
        observed = successes / count
        weighted_error += abs(mean_predicted - observed) * count
        total += count
        rendered.append({
            "bucket": f"{low:.1f}-{high:.1f}",
            "predictions": count,
            "mean_predicted_probability": rounded(mean_predicted, 4),
            "observed_positive_rate": rounded(observed, 4),
            "observed_rate_wilson_95": wilson_interval(successes, count),
            "mean_net_value": rounded(statistics.fmean(bucket["net_values"]), 4) if bucket["net_values"] else None,
            "small_sample_warning": count < 30,
        })
    return {
        "bins": rendered,
        "brier_score": rounded(statistics.fmean(brier_parts), 6) if brier_parts else None,
        "calibration_error": rounded(weighted_error / total, 6) if total else None,
        "note": "Calibration is descriptive until each bucket has enough completed outcomes; empty buckets are not evidence.",
    }


def execution_linked(item: dict) -> bool:
    attribution = item.get("attribution") or ""
    return bool(attribution) and "deal-only" not in attribution


def shadow_episode_window(item: dict) -> tuple[datetime, datetime] | None:
    start = parse_any_utc(item.get("bar_timestamp") or item.get("timestamp") or "")
    if start is None:
        return None
    timeframe = str(item.get("timeframe") or "").upper().replace("PERIOD_", "")
    minutes = TIMEFRAME_MINUTES.get(timeframe, 5)
    bars = numeric(item.get("outcome_bars_held"), numeric(item.get("bars_held"), 1.0)) or 1.0
    duration_minutes = max(1.0, float(bars)) * minutes
    return start, start + timedelta(minutes=duration_minutes)


def overlap_aware_shadow_analysis(selected_rows: list[dict]) -> dict:
    episodes = []
    for item in selected_rows:
        window = shadow_episode_window(item)
        if window is None:
            continue
        episodes.append((window[0], window[1], item))
    episodes.sort(key=lambda entry: (entry[0], int(entry[2].get("prediction_id") or entry[2].get("id") or 0)))
    if not episodes:
        return {
            "available": False,
            "reason": "selected shadow outcomes do not have parseable episode timestamps",
            "selected_outcomes": len(selected_rows),
        }

    non_overlapping = []
    previous_end = None
    for start, end, item in episodes:
        if previous_end is None or start >= previous_end:
            non_overlapping.append(item)
            previous_end = end
    events = []
    for start, end, _item in episodes:
        events.append((end, 0, -1))
        events.append((start, 1, 1))
    events.sort()
    active = 0
    max_active = 0
    for _stamp, _order, delta in events:
        active += delta
        max_active = max(max_active, active)
    bars_held = [numeric(item.get("outcome_bars_held"), numeric(item.get("bars_held"), 1.0)) or 1.0 for _start, _end, item in episodes]
    non_overlap_values = [numeric(item.get("outcome_net_r"), 0.0) or 0.0 for item in non_overlapping]
    return {
        "available": True,
        "selected_outcomes": len(selected_rows),
        "timestamped_episodes": len(episodes),
        "non_overlapping_episodes": len(non_overlapping),
        "overlapping_episodes_excluded": len(episodes) - len(non_overlapping),
        "overlap_fraction": round((len(episodes) - len(non_overlapping)) / len(episodes), 4) if episodes else None,
        "max_concurrent_episodes": max_active,
        "mean_bars_held": rounded(statistics.fmean(bars_held), 4) if bars_held else None,
        "median_bars_held": rounded(percentile(bars_held, 0.5), 4),
        "dependence_block_length": max(2, int(round(percentile(bars_held, 0.5) or 2))),
        "non_overlapping_metrics": outcome_metrics(
            non_overlap_values,
            unit="R",
            dependence_block_length=max(2, int(round(percentile(bars_held, 0.5) or 2))),
        ),
        "construction": "greedy non-overlapping episodes selected in time order using bar timestamp plus bars-held times timeframe minutes",
        "note": "Non-overlapping filtering and block bootstrap reduce dependence inflation; neither turns overlapping forward labels into fully independent observations.",
    }


def parse_time_candidates(*values: str) -> list[datetime]:
    parsed = []
    for value in values:
        stamp = parse_any_utc(value or "")
        if stamp is not None:
            parsed.append(stamp)
    return parsed


def realized_summary() -> dict:
    all_trips = rows("SELECT * FROM trade_learning_round_trips ORDER BY close_time,position_id,id")
    closed = [item for item in all_trips if item.get("closed")]
    open_or_incomplete = len(all_trips) - len(closed)
    profits = [numeric(item.get("profit"), 0.0) or 0.0 for item in closed]
    metrics = outcome_metrics(profits, unit="account-currency")
    categories = {}
    for item in closed:
        categories[item.get("outcome_category") or "uncategorized"] = categories.get(item.get("outcome_category") or "uncategorized", 0) + 1
    execution = sum(1 for item in closed if execution_linked(item))
    ai_linked = sum(1 for item in closed if item.get("ai_decision_id"))
    shadow_linked = sum(1 for item in closed if item.get("shadow_prediction_id"))
    excursion = sum(1 for item in closed if (item.get("excursion_bars") or 0) > 0)
    categorized = sum(1 for item in closed if item.get("outcome_category"))
    missing_execution_price = sum(1 for item in closed if item.get("intended_price") is None or item.get("executed_price") is None)
    missing_exit_reason = sum(1 for item in closed if not item.get("exit_reason"))
    return {
        "rows_total": len(all_trips),
        "completed": len(closed),
        "open_or_incomplete_excluded": open_or_incomplete,
        "metrics": metrics,
        "cost_amount": rounded(sum(numeric(item.get("cost_amount"), 0.0) or 0.0 for item in closed), 4),
        "gross_before_cost": rounded(sum(numeric(item.get("gross_before_cost"), 0.0) or 0.0 for item in closed), 4),
        "outcome_categories": dict(sorted(categories.items())),
        "lineage": {
            "execution_context_linked": execution,
            "execution_context_coverage": coverage(execution, len(closed)),
            "applied_ai_control_matches": ai_linked,
            "applied_ai_control_coverage": coverage(ai_linked, len(closed)),
            "temporal_shadow_matches": shadow_linked,
            "temporal_shadow_coverage": coverage(shadow_linked, len(closed)),
            "excursion_measured": excursion,
            "excursion_coverage": coverage(excursion, len(closed)),
            "outcome_categorized": categorized,
            "outcome_category_coverage": coverage(categorized, len(closed)),
        },
        "missing_data": {
            "intended_or_executed_price_missing": missing_execution_price,
            "exit_reason_missing": missing_exit_reason,
            "note": "Missing fields are excluded from the relevant attribution slice rather than silently filled.",
        },
        "rows": closed,
    }


def detailed_shadow_outcome_rows() -> list[dict]:
    return rows(
        """
        SELECT
            o.id AS outcome_row_id,o.prediction_id,o.model_path,o.symbol,o.timeframe,o.source,o.bar_timestamp,
            o.side,o.outcome_role,o.label_version,o.hit,o.bars_held,o.entry_price,o.stop_distance,o.target_distance,
            o.spread_price,o.spread_provenance,o.gross_r,o.net_r,o.evaluated_at,
            p.raw_signal AS prediction_raw_signal,
            p.probability_long AS prediction_probability_long,
            p.probability_short AS prediction_probability_short,
            p.raw_probability_long AS prediction_raw_probability_long,
            p.raw_probability_short AS prediction_raw_probability_short,
            p.calibration_method AS prediction_calibration_method,
            p.validation_edge AS prediction_validation_edge,
            p.execution_mode AS prediction_execution_mode
        FROM scalp_shadow_outcomes o
        JOIN scalp_shadow_predictions p ON p.id=o.prediction_id
        ORDER BY o.bar_timestamp,o.prediction_id,o.side,o.id
        """
    )


def normalize_detailed_shadow_row(item: dict) -> dict:
    normalized = dict(item)
    normalized.update({
        "id": item.get("outcome_row_id"),
        "evidence_row_type": "detailed-side-outcome",
        "raw_signal": item.get("prediction_raw_signal"),
        "probability_long": item.get("prediction_probability_long"),
        "probability_short": item.get("prediction_probability_short"),
        "raw_probability_long": item.get("prediction_raw_probability_long"),
        "raw_probability_short": item.get("prediction_raw_probability_short"),
        "calibration_method": item.get("prediction_calibration_method"),
        "validation_edge": item.get("prediction_validation_edge"),
        "outcome_hit": item.get("hit"),
        "outcome_bars_held": item.get("bars_held"),
        "outcome_net_r": item.get("net_r"),
        "outcome_gross_r": item.get("gross_r"),
        "outcome_evaluated_at": item.get("evaluated_at"),
    })
    return normalized


def shadow_summary() -> dict:
    predictions = rows("SELECT * FROM scalp_shadow_predictions ORDER BY bar_timestamp,id")
    directional = [item for item in predictions if item.get("raw_signal") in {"long", "short"}]
    detailed_raw = [normalize_detailed_shadow_row(item) for item in detailed_shadow_outcome_rows()]
    sides_by_prediction: dict[int, set[str]] = {}
    detailed_any_ids = set()
    for item in detailed_raw:
        prediction_id = int(item.get("prediction_id") or 0)
        detailed_any_ids.add(prediction_id)
        if item.get("hit") and item.get("net_r") is not None and item.get("side") in {"long", "short"}:
            sides_by_prediction.setdefault(prediction_id, set()).add(item["side"])
    complete_detail_ids = {
        prediction_id
        for prediction_id, sides in sides_by_prediction.items()
        if {"long", "short"}.issubset(sides)
    }
    detailed = [item for item in detailed_raw if int(item.get("prediction_id") or 0) in complete_detail_ids]
    detailed_selected = [
        item for item in detailed
        if item.get("raw_signal") in {"long", "short"} and item.get("side") == item.get("raw_signal")
    ]
    legacy_evaluated = []
    for item in directional:
        prediction_id = int(item.get("id") or 0)
        if prediction_id in detailed_any_ids:
            continue
        if item.get("outcome_evaluated_at") and item.get("outcome_net_r") is not None:
            legacy = dict(item)
            legacy["evidence_row_type"] = "legacy-selected-outcome"
            legacy_evaluated.append(legacy)
    legacy_ids = {int(item.get("id") or 0) for item in legacy_evaluated}
    completed_ids = complete_detail_ids | legacy_ids
    selected_rows = detailed_selected + legacy_evaluated
    outcome_rows_included = detailed + legacy_evaluated
    incomplete_ids = {int(item.get("id") or 0) for item in predictions if int(item.get("id") or 0) not in completed_ids}
    pending = sum(1 for item in predictions if int(item.get("id") or 0) in incomplete_ids and not item.get("outcome_evaluated_at"))
    unevaluable = sum(1 for item in predictions if int(item.get("id") or 0) in incomplete_ids and item.get("outcome_evaluated_at"))
    abstain_predictions = [item for item in predictions if item.get("raw_signal") == "abstain"]
    abstain_ids = {int(item.get("id") or 0) for item in abstain_predictions}
    abstain_labeled_ids = abstain_ids & complete_detail_ids
    counterfactual_rows = [
        item for item in detailed
        if not (item.get("raw_signal") in {"long", "short"} and item.get("side") == item.get("raw_signal"))
    ]
    net_r = [numeric(item.get("outcome_net_r"), 0.0) or 0.0 for item in selected_rows]
    overlap_analysis = overlap_aware_shadow_analysis(selected_rows)
    metrics = outcome_metrics(
        net_r,
        unit="R",
        dependence_block_length=int(overlap_analysis.get("dependence_block_length") or 2),
    )
    calibration_items = []
    for item in detailed:
        probability = numeric(item.get("probability_long")) if item.get("side") == "long" else numeric(item.get("probability_short"))
        calibration_items.append({
            "probability": probability,
            "outcome": (numeric(item.get("net_r"), 0.0) or 0.0) > 0,
            "net_value": numeric(item.get("net_r"), 0.0) or 0.0,
        })
    for item in legacy_evaluated:
        probability = numeric(item.get("probability_long")) if item.get("raw_signal") == "long" else numeric(item.get("probability_short"))
        calibration_items.append({
            "probability": probability,
            "outcome": (numeric(item.get("outcome_net_r"), 0.0) or 0.0) > 0,
            "net_value": numeric(item.get("outcome_net_r"), 0.0) or 0.0,
        })
    registry_rows = rows("SELECT model_path,artifact_type,status,role,validation_edge FROM model_registry")
    registry_by_path = {item.get("model_path"): item for item in registry_rows}
    model_paths = sorted({item.get("model_path") or "" for item in predictions if item.get("model_path")})
    artifact_rows = []
    registered_outcomes = 0
    existing_artifact_outcomes = 0
    validation_edge_outcomes = 0
    for item in selected_rows:
        path = item.get("model_path") or ""
        registry = registry_by_path.get(path)
        if registry:
            registered_outcomes += 1
        if path and Path(path).is_file():
            existing_artifact_outcomes += 1
        if item.get("validation_edge"):
            validation_edge_outcomes += 1
    for path in model_paths:
        registry = registry_by_path.get(path)
        artifact_rows.append({
            "model_path": path,
            "registered": bool(registry),
            "registry_status": (registry or {}).get("status") or "unregistered",
            "registry_role": (registry or {}).get("role") or "challenger",
            "validation_edge": bool((registry or {}).get("validation_edge")),
            "artifact_file_exists": Path(path).is_file() if path else False,
        })
    label_versions = {}
    spread_provenance = {}
    for item in detailed:
        label_versions[item.get("label_version") or "unknown"] = label_versions.get(item.get("label_version") or "unknown", 0) + 1
        provenance = item.get("spread_provenance") or "unknown"
        spread_provenance[provenance] = spread_provenance.get(provenance, 0) + 1
    return {
        "predictions_total": len(predictions),
        "directional_predictions": len(directional),
        "completed": len(completed_ids),
        "completed_basis": "unique prediction episodes with complete immutable outcome evidence",
        "outcome_rows_included": len(outcome_rows_included),
        "directional_policy_completed": len(selected_rows),
        "counterfactual_rows_included": len(counterfactual_rows),
        "pending_or_incomplete_excluded": pending,
        "unevaluable_excluded": unevaluable,
        "abstentions_total": len(abstain_predictions),
        "abstention_episodes_labeled": len(abstain_labeled_ids),
        "abstentions_not_labeled": len(abstain_predictions) - len(abstain_labeled_ids),
        "metrics": metrics,
        "metrics_basis": "selected directional policy outcomes only; counterfactual side labels are calibration/diagnostic evidence, not executable trades",
        "calibration": probability_buckets(calibration_items),
        "calibration_label_rows": len(calibration_items),
        "validation_edge_outcomes": validation_edge_outcomes,
        "label_versions": dict(sorted(label_versions.items())),
        "spread_provenance_counts": dict(sorted(spread_provenance.items())),
        "model_lineage": {
            "unique_models": len(model_paths),
            "registered_models": sum(1 for item in artifact_rows if item["registered"]),
            "artifact_files_present": sum(1 for item in artifact_rows if item["artifact_file_exists"]),
            "registered_outcome_coverage": coverage(registered_outcomes, len(selected_rows)),
            "existing_artifact_outcome_coverage": coverage(existing_artifact_outcomes, len(selected_rows)),
            "artifacts": artifact_rows[:20],
        },
        "dependence_note": "Long and short labels from the same bar share market path dependence; outcome-row counts are not independent-sample proof.",
        "overlap_analysis": overlap_analysis,
        "rows": outcome_rows_included,
    }


def ai_context_summary() -> dict:
    decisions = rows(
        """
        SELECT id,provider,model,fallback,confidence,outcome_direction_correct,outcome_return_pct,
               outcome_cost_adjusted_return_pct,outcome_cost_exceeded,outcome_evaluated_at,created_at
        FROM ai_decisions
        ORDER BY id
        """
    )
    evaluated = [item for item in decisions if item.get("outcome_evaluated_at")]
    directional = [item for item in evaluated if item.get("outcome_direction_correct") in (0, 1)]
    pending = len(decisions) - len(evaluated)
    cost_values = [numeric(item.get("outcome_cost_adjusted_return_pct")) for item in evaluated]
    cost_values = [value for value in cost_values if value is not None]
    hits = sum(1 for item in directional if item.get("outcome_direction_correct") == 1)
    calibration_items = [
        {
            "probability": numeric(item.get("confidence")),
            "outcome": item.get("outcome_direction_correct") == 1,
            "net_value": numeric(item.get("outcome_cost_adjusted_return_pct")),
        }
        for item in directional
    ]
    return {
        "decisions_total": len(decisions),
        "completed": len(evaluated),
        "directional_completed": len(directional),
        "pending_or_incomplete_excluded": pending,
        "directional_hits": hits,
        "directional_hit_rate": rounded(hits / len(directional), 4) if directional else None,
        "directional_hit_rate_wilson_95": wilson_interval(hits, len(directional)),
        "cost_adjusted_return_metrics": outcome_metrics(cost_values, unit="percent"),
        "confidence_calibration": probability_buckets(calibration_items),
        "cost_exceeded_count": sum(1 for item in evaluated if item.get("outcome_cost_exceeded") == 1),
        "interpretation": "AI rows are contextual risk-governor decisions, not standalone trade signals; their outcomes are evidence about control context rather than complete profitability attribution.",
        "rows": evaluated,
    }


def evidence_hash(realized_rows: list[dict], shadow_rows: list[dict], ai_rows: list[dict]) -> str:
    payload = {
        "version": EVIDENCE_LABEL_VERSION,
        "realized": [
            [
                item.get("id"), item.get("closed"), item.get("profit"), item.get("cost_amount"),
                item.get("gross_before_cost"), item.get("outcome_category"), item.get("ai_decision_id"),
                item.get("shadow_prediction_id"), item.get("close_time"),
            ]
            for item in realized_rows
        ],
        "shadow": [
            [
                item.get("evidence_row_type") or "legacy-selected-outcome", item.get("id"), item.get("prediction_id"),
                item.get("model_path"), item.get("raw_signal"), item.get("side"), item.get("outcome_role"),
                item.get("label_version"), item.get("outcome_hit"), item.get("outcome_net_r"), item.get("outcome_evaluated_at"),
                item.get("spread_price"), item.get("spread_provenance"), item.get("raw_probability_long"),
                item.get("raw_probability_short"), item.get("calibration_method"),
            ]
            for item in shadow_rows
        ],
        "ai_context": [
            [
                item.get("id"), item.get("outcome_direction_correct"), item.get("outcome_return_pct"),
                item.get("outcome_cost_adjusted_return_pct"), item.get("outcome_evaluated_at"),
            ]
            for item in ai_rows
        ],
    }
    return sha256_text(canonical_json(payload))


def evidence_window(realized_rows: list[dict], shadow_rows: list[dict], ai_rows: list[dict]) -> dict:
    stamps = []
    for item in realized_rows:
        stamps.extend(parse_time_candidates(item.get("close_time") or "", item.get("updated_at") or ""))
    for item in shadow_rows:
        stamps.extend(parse_time_candidates(item.get("outcome_evaluated_at") or "", item.get("bar_timestamp") or ""))
    for item in ai_rows:
        stamps.extend(parse_time_candidates(item.get("outcome_evaluated_at") or "", item.get("created_at") or ""))
    if not stamps:
        return {"start": "", "end": "", "basis": "mixed outcome timestamps; no completed evidence"}
    return {
        "start": min(stamps).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "end": max(stamps).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "basis": "mixed realized close, shadow evaluation, and AI evaluation timestamps converted to UTC where possible",
    }


def market_data_candidates() -> list[dict]:
    return rows(
        """
        SELECT source,symbol,timeframe,COUNT(*) AS rows,MIN(timestamp) AS first_timestamp,MAX(timestamp) AS latest_timestamp
        FROM market_bars
        GROUP BY source,symbol,timeframe
        ORDER BY rows DESC, latest_timestamp DESC
        LIMIT 12
        """
    )


def gate(key: str, label: str, passed: bool, current, required, detail: str) -> dict:
    return {
        "key": key,
        "label": label,
        "passed": bool(passed),
        "current": current,
        "required": required,
        "detail": detail,
    }


def latest_evidence_snapshot() -> dict | None:
    found = row(
        """
        SELECT fingerprint,created_at,rows_total,manifest
        FROM training_datasets
        WHERE kind=?
        ORDER BY id DESC
        LIMIT 1
        """,
        (EVIDENCE_KIND,),
    )
    if not found:
        return None
    try:
        manifest = json.loads(found.get("manifest") or "{}")
    except ValueError:
        manifest = {}
    found["manifest"] = manifest if isinstance(manifest, dict) else {}
    return found


def snapshot_completed_total(snapshot: dict | None) -> int:
    if not snapshot:
        return 0
    manifest = snapshot.get("manifest") or {}
    extra = manifest.get("extra") or {}
    composition = extra.get("composition") or {}
    return int(composition.get("completed_total") or snapshot.get("rows_total") or 0)


def parse_sqlite_time(value: str) -> datetime | None:
    return parse_any_utc(value or "")


def build_outcome_learning_report(
    *,
    baseline_min_rows: int = BASELINE_MIN_MARKET_ROWS,
    min_realized: int = MIN_REALIZED_OUTCOMES,
    min_shadow: int = MIN_SHADOW_OUTCOMES,
    min_execution_lineage: float = MIN_EXECUTION_LINEAGE_COVERAGE,
    min_model_lineage: float = MIN_MODEL_LINEAGE_COVERAGE,
) -> dict:
    realized = realized_summary()
    shadow = shadow_summary()
    ai_context = ai_context_summary()
    data_hash = evidence_hash(realized["rows"], shadow["rows"], ai_context["rows"])
    window = evidence_window(realized["rows"], shadow["rows"], ai_context["rows"])
    completed_total = int(realized["completed"] + shadow["completed"] + ai_context["completed"])
    incomplete_total = int(
        realized["open_or_incomplete_excluded"]
        + shadow["pending_or_incomplete_excluded"]
        + shadow["unevaluable_excluded"]
        + ai_context["pending_or_incomplete_excluded"]
    )
    candidates = market_data_candidates()
    best_market = candidates[0] if candidates else None
    mt5_candidates = [item for item in candidates if item.get("source") == "mt5"]
    best_mt5 = mt5_candidates[0] if mt5_candidates else None
    execution_coverage = realized["lineage"]["execution_context_coverage"]
    artifact_coverage = shadow["model_lineage"]["existing_artifact_outcome_coverage"]
    registered_coverage = shadow["model_lineage"]["registered_outcome_coverage"]
    model_lineage_current = artifact_coverage if artifact_coverage is not None else registered_coverage
    model_lineage_passed = bool(
        shadow["completed"] > 0
        and model_lineage_current is not None
        and model_lineage_current >= min_model_lineage
    )
    evidence_gates = [
        gate(
            "realized-outcomes",
            "Completed realized round trips",
            realized["completed"] >= min_realized,
            realized["completed"],
            min_realized,
            "Real closed round trips measure execution cost and management outcomes; open/incomplete trips are excluded.",
        ),
        gate(
            "shadow-outcomes",
            "Completed shadow outcomes",
            shadow["directional_policy_completed"] >= min_shadow,
            shadow["directional_policy_completed"],
            min_shadow,
            "Selected directional shadow outcomes measure decision quality without risking capital; pending horizon rows and abstentions are not selected policy trades.",
        ),
        gate(
            "execution-lineage",
            "Execution lineage coverage",
            execution_coverage is not None and execution_coverage >= min_execution_lineage,
            execution_coverage,
            min_execution_lineage,
            "Round trips should join to execution telemetry before entry/timing or execution failure can be separated.",
        ),
        gate(
            "model-lineage",
            "Shadow model artifact lineage",
            model_lineage_passed,
            model_lineage_current,
            min_model_lineage,
            "Completed shadow outcomes should remain reproducible through a registered/existing artifact; missing artifacts fail closed.",
        ),
        gate(
            "label-integrity",
            "Incomplete labels excluded",
            True,
            {"incomplete_excluded": incomplete_total},
            "all pending/open outcomes excluded",
            "The report only counts completed outcomes; abstentions and pending horizons are never treated as finished labels.",
        ),
    ]
    continuous_ready = all(item["passed"] for item in evidence_gates)
    market_rows = int((best_market or {}).get("rows") or 0)
    baseline_gates = [
        gate(
            "market-data-volume",
            "Market rows for batch validation",
            market_rows >= baseline_min_rows,
            {"rows": market_rows, "candidate": best_market},
            baseline_min_rows,
            "Approximate minimum for the default scalp walk-forward protocol; exact usability still depends on feature completeness.",
        ),
        gate(
            "explicit-cost-model",
            "Explicit cost assumptions",
            True,
            "spread/slippage/commission are required scalp-training inputs and are written to manifests",
            "recorded per dataset",
            "Outcome-oriented validation must be net of costs; no zero-cost result is treated as tradeability evidence.",
        ),
        gate(
            "controlled-validation",
            "Purged batch validation",
            True,
            "expanding walk-forward plus optional terminal holdout",
            "batch-only validation",
            "Challengers are trained as batch artifacts, not by naive online updates after each trade.",
        ),
        gate(
            "shadow-governance",
            "Shadow-only governance registry",
            True,
            "registered artifacts start as shadow candidates",
            "manual review for shadow champion status",
            "Promotion in the registry is research governance only and never activates production execution.",
        ),
    ]
    baseline_ready = all(item["passed"] for item in baseline_gates)
    snapshot = latest_evidence_snapshot()
    snapshot_total = snapshot_completed_total(snapshot)
    latest_snapshot_at = (snapshot or {}).get("created_at") or ""
    new_since_snapshot = max(0, completed_total - snapshot_total) if snapshot else completed_total
    actions = []
    if not baseline_gates[0]["passed"]:
        actions.append("Ingest more timestamped market series rows before baseline challenger training; prefer broker-exported mt5 bars for execution relevance.")
    if realized["completed"] < min_realized:
        actions.append(f"Preserve at least {min_realized - realized['completed']} more completed real round trips before trusting realized-outcome evidence.")
    if shadow["directional_policy_completed"] < min_shadow:
        actions.append(f"Collect at least {min_shadow - shadow['directional_policy_completed']} more completed directional shadow outcomes before outcome-trained challenger review.")
    if execution_coverage is None or execution_coverage < min_execution_lineage:
        actions.append("Improve execution telemetry/control-version propagation so entry timing, spread, slippage, and management actions can be separated from prediction failure.")
    if continuous_ready:
        actions.append("Evidence volume is sufficient for a manual controlled-batch challenger review; keep the artifact shadow-only and validate it out-of-sample.")
    elif not actions:
        actions.append("Continue continuous outcome collection; no batch challenger review is justified yet.")

    composition = {
        "realized_round_trips_included": realized["completed"],
        "shadow_outcomes_included": shadow["completed"],
        "ai_context_outcomes_included": ai_context["completed"],
        "completed_total": completed_total,
        "open_or_pending_excluded_total": incomplete_total,
        "knowledge_material_rows_included": 0,
        "incomplete_label_policy": "pending/open/partial outcome episodes are excluded; abstentions are never selected policy trades but complete counterfactual side labels may inform calibration",
    }
    return {
        "schema_version": EVIDENCE_LABEL_VERSION,
        "generated_at": utc_now_iso(),
        "evidence": {
            "data_hash": data_hash,
            "fingerprint": sha256_text(canonical_json({
                "kind": EVIDENCE_KIND,
                "label_version": EVIDENCE_LABEL_VERSION,
                "data_hash": data_hash,
                "composition": composition,
            })),
            "window": window,
            "feature_hash": feature_columns_hash(EVIDENCE_FIELDS),
        },
        "composition": composition,
        "realized": {key: value for key, value in realized.items() if key != "rows"},
        "shadow": {key: value for key, value in shadow.items() if key != "rows"},
        "ai_context": {key: value for key, value in ai_context.items() if key != "rows"},
        "market_data": {
            "best_candidate": best_market,
            "best_mt5_candidate": best_mt5,
            "candidates": candidates,
        },
        "readiness": {
            "continuous_outcome_learning_ready": continuous_ready,
            "evidence_gates": evidence_gates,
            "baseline_challenger_ready": baseline_ready,
            "baseline_gates": baseline_gates,
            "quality_note": "Readiness means enough evidence exists to justify controlled batch validation. It does not require or imply positive expectancy, and it never authorizes live activation.",
        },
        "snapshot": {
            "kind": EVIDENCE_KIND,
            "latest_fingerprint": (snapshot or {}).get("fingerprint") or "",
            "latest_created_at": latest_snapshot_at,
            "latest_completed_total": snapshot_total if snapshot else 0,
            "new_completed_since_snapshot": new_since_snapshot,
            "controlled_schedule": {
                "min_new_completed_outcomes": SNAPSHOT_MIN_NEW_OUTCOMES,
                "min_interval_seconds": SNAPSHOT_MIN_INTERVAL_SECONDS,
                "purpose": "version outcome evidence in batches; no challenger training or production activation is triggered",
            },
        },
        "knowledge_boundary": "Notes, documents, links, images, and other knowledge material are context only in this evidence layer. They contribute zero outcome rows here; statistical use requires a separate controlled point-in-time feature pipeline.",
        "recommended_actions": actions[:5],
        "safety": {
            "auto_train": False,
            "auto_apply": False,
            "production_activation": False,
            "risk_boundary": "This evidence layer cannot relax drawdown, catastrophic-equity, kill-switch, break-even, news-blocking, or high-impact approval controls.",
        },
    }


def database_file_signature() -> tuple[int, int]:
    try:
        stat = Path(db.DATABASE_PATH).stat()
        return int(stat.st_mtime_ns), int(stat.st_size)
    except (OSError, TypeError):
        return -1, -1


def build_outcome_learning_report_cached(**kwargs) -> dict:
    """Bounded dashboard cache for the read-only evidence report.

    Direct service calls remain uncached for tests and maintenance. The cache key
    includes the database path and file signature so writes invalidate it, while the
    short TTL also bounds stale artifact-file existence checks.
    """
    key = (str(db.DATABASE_PATH), tuple(sorted(kwargs.items())))
    signature = database_file_signature()
    now = time.monotonic()
    cached = _report_cache.get(key)
    if cached and now - cached[0] < REPORT_CACHE_TTL_SECONDS and cached[1] == signature:
        return cached[2]
    report = build_outcome_learning_report(**kwargs)
    if len(_report_cache) > 32:
        _report_cache.clear()
    _report_cache[key] = (now, signature, report)
    return report


def snapshot_manifest_from_report(report: dict) -> dict:
    return {
        "kind": EVIDENCE_KIND,
        "symbol": "",
        "timeframe": "",
        "source": "realized+shadow+ai-context",
        "horizon_bars": 0,
        "rows_total": report["composition"]["completed_total"],
        "feature_count": len(EVIDENCE_FIELDS),
        "feature_columns": EVIDENCE_FIELDS,
        "feature_hash": report["evidence"]["feature_hash"],
        "label_definition": "completed realized, shadow, and AI-context outcome labels; open, pending, or incomplete/partial outcomes are excluded; abstaining shadow episodes may contribute counterfactual calibration labels but are not selected policy trades",
        "label_version": EVIDENCE_LABEL_VERSION,
        "cost_model": {
            "type": "mixed-outcome-evidence",
            "realized": "realized profit is net of recorded commission/swap; spread/slippage telemetry is attribution evidence where present",
            "shadow": "net R is produced by the artifact-specific triple-barrier cost model",
            "ai_context": "cost-adjusted return subtracts the expected round-trip cost stored immutably with the decision",
        },
        "validation_method": "evidence snapshot only; no model trained; future challenger validation must use batch walk-forward/holdout evaluation",
        "purge_bars": 0,
        "embargo_bars": 0,
        "data_start": report["evidence"]["window"]["start"],
        "data_end": report["evidence"]["window"]["end"],
        "data_sha256": report["evidence"]["data_hash"],
        "created_at": report["generated_at"],
        "extra": {
            "composition": report["composition"],
            "readiness": report["readiness"],
            "snapshot": report["snapshot"],
            "knowledge_boundary": report["knowledge_boundary"],
            "safety": report["safety"],
        },
    }


def snapshot_outcome_learning_evidence(report: dict | None = None) -> dict:
    report = report or build_outcome_learning_report()
    manifest = snapshot_manifest_from_report(report)
    fingerprint = report["evidence"]["fingerprint"]
    existing = row("SELECT fingerprint,created_at FROM training_datasets WHERE fingerprint=?", (fingerprint,))
    if existing:
        return {
            "created": False,
            "already_exists": True,
            "fingerprint": fingerprint,
            "created_at": existing.get("created_at") or "",
            "boundary": "existing immutable evidence snapshot reused; it was not overwritten",
        }
    execute(
        """
        INSERT INTO training_datasets(
            fingerprint,kind,symbol,timeframe,source,horizon_bars,rows_total,feature_count,feature_hash,
            label_definition,label_version,cost_model,validation_method,purge_bars,embargo_bars,
            data_start,data_end,data_sha256,manifest
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            fingerprint,
            manifest["kind"],
            manifest["symbol"],
            manifest["timeframe"],
            manifest["source"],
            0,
            manifest["rows_total"],
            manifest["feature_count"],
            manifest["feature_hash"],
            manifest["label_definition"],
            manifest["label_version"],
            canonical_json(manifest["cost_model"]),
            manifest["validation_method"],
            0,
            0,
            manifest["data_start"],
            manifest["data_end"],
            manifest["data_sha256"],
            canonical_json({**manifest, "fingerprint": fingerprint}),
        ),
    )
    return {
        "created": True,
        "already_exists": False,
        "fingerprint": fingerprint,
        "rows_total": manifest["rows_total"],
        "boundary": "immutable evidence snapshot registered; no model was trained or activated",
    }


def maintain_outcome_learning_snapshots(
    *,
    min_new_outcomes: int = SNAPSHOT_MIN_NEW_OUTCOMES,
    min_interval_seconds: int = SNAPSHOT_MIN_INTERVAL_SECONDS,
) -> dict:
    """Version newly completed outcome evidence on a controlled schedule.

    This maintenance hook deliberately stops at evidence snapshots. It does not queue
    training and it does not alter any model or control artifact.
    """
    report = build_outcome_learning_report()
    completed_total = report["composition"]["completed_total"]
    if completed_total <= 0:
        return {"ok": True, "snapshot_created": False, "reason": "no completed outcome evidence"}
    latest = latest_evidence_snapshot()
    if not latest:
        result = snapshot_outcome_learning_evidence(report)
        return {"ok": True, "snapshot_created": bool(result.get("created")), "reason": "initial evidence snapshot", "result": result}
    new_completed = max(0, completed_total - snapshot_completed_total(latest))
    latest_at = parse_sqlite_time(latest.get("created_at") or "")
    now = datetime.now(timezone.utc)
    age_seconds = (now - latest_at).total_seconds() if latest_at else float("inf")
    if new_completed >= min_new_outcomes and age_seconds >= min_interval_seconds:
        result = snapshot_outcome_learning_evidence(report)
        return {
            "ok": True,
            "snapshot_created": bool(result.get("created")),
            "reason": f"{new_completed} completed outcomes since previous snapshot",
            "result": result,
        }
    return {
        "ok": True,
        "snapshot_created": False,
        "reason": "controlled evidence-versioning threshold not reached",
        "new_completed_since_snapshot": new_completed,
        "age_seconds": int(age_seconds) if math.isfinite(age_seconds) else None,
    }

"""Spread provenance and fallback-quality reporting for training datasets.

This report is read-only. It does not choose a new cost model or mutate training
configuration; it makes visible where spread is broker-observed, unpriced,
missing, or merely configured fallback evidence.
"""

import math
import time
from collections import defaultdict

from ..db import rows
from .execution_analytics import execution_file_path, parse_execution_lines, read_tail_lines


def numeric(value, default=None):
    try:
        if value in (None, ""):
            return default
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def percentile(values: list[float], fraction: float):
    ordered = sorted(values)
    if not ordered:
        return None
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[max(0, min(index, len(ordered) - 1))]


def rounded(value, digits: int = 8):
    if value is None:
        return None
    return round(float(value), digits)


def distribution(values: list[float], *, digits: int = 8) -> dict:
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "p75": None,
            "p90": None,
            "p95": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean": rounded(sum(values) / len(values), digits),
        "median": rounded(percentile(values, 0.50), digits),
        "p75": rounded(percentile(values, 0.75), digits),
        "p90": rounded(percentile(values, 0.90), digits),
        "p95": rounded(percentile(values, 0.95), digits),
        "max": rounded(max(values), digits),
    }


def spread_quality_by_series() -> list[dict]:
    data = rows(
        """
        SELECT source,symbol,timeframe,timestamp,spread_points,spread_price,point_size,spread_provenance
        FROM market_bars
        ORDER BY source,symbol,timeframe,timestamp
        """
    )
    grouped = defaultdict(list)
    for item in data:
        grouped[(item.get("source") or "", item.get("symbol") or "", item.get("timeframe") or "")].append(item)

    report = []
    for (source, symbol, timeframe), items in sorted(grouped.items()):
        provenance = defaultdict(int)
        spread_prices = []
        spread_points = []
        point_sizes = []
        first_timestamp = items[0].get("timestamp") if items else ""
        latest_timestamp = items[-1].get("timestamp") if items else ""
        for item in items:
            state = item.get("spread_provenance") or "unavailable"
            provenance[state] += 1
            price = numeric(item.get("spread_price"))
            points = numeric(item.get("spread_points"))
            point_size = numeric(item.get("point_size"))
            if price is not None and price >= 0:
                spread_prices.append(price)
            if points is not None and points >= 0:
                spread_points.append(points)
            if point_size is not None and point_size > 0:
                point_sizes.append(point_size)
        total = len(items)
        observed = int(provenance.get("observed", 0))
        unpriced = int(provenance.get("observed-points-unpriced", 0))
        unavailable = int(provenance.get("unavailable", 0))
        price_stats = distribution(spread_prices)
        point_stats = distribution(spread_points, digits=4)
        coverage = observed / total if total else None
        report.append({
            "source": source,
            "symbol": symbol,
            "timeframe": timeframe,
            "rows_total": total,
            "first_timestamp": first_timestamp,
            "latest_timestamp": latest_timestamp,
            "provenance_counts": dict(sorted(provenance.items())),
            "observed_rows": observed,
            "observed_points_unpriced_rows": unpriced,
            "unavailable_rows": unavailable,
            "observed_coverage": round(coverage, 4) if coverage is not None else None,
            "spread_price": price_stats,
            "spread_points": point_stats,
            "point_size": rounded(percentile(point_sizes, 0.50), 10),
            "recommended_fallback_spread_price": price_stats["p75"],
            "stress_spread_price": price_stats["p90"],
            "fallback_basis": "p75 observed spread for ordinary fallback; p90 for stress review; neither is a replacement for entry-tick spread",
        })
    return sorted(report, key=lambda item: (item["source"], item["symbol"], item["timeframe"]))


def execution_spread_observations() -> dict:
    path = execution_file_path()
    if not path.is_file():
        return {
            "available": False,
            "path": str(path),
            "message": "No EA execution telemetry file is available; live order-time spread evidence has not been observed yet.",
        }
    try:
        parsed = parse_execution_lines(read_tail_lines(path))
    except (OSError, UnicodeError) as exc:
        return {"available": False, "path": str(path), "message": f"execution telemetry could not be parsed: {exc}"}
    attempts = [item for item in parsed if item.get("row_type") == "attempt"]
    exits = [item for item in parsed if item.get("row_type") == "exit-intent"]
    transactions = [item for item in parsed if item.get("row_type") == "transaction"]
    attempt_spreads = [numeric(item.get("spread_points")) for item in attempts]
    attempt_spreads = [value for value in attempt_spreads if value is not None and value >= 0]
    exit_spreads = [numeric(item.get("spread_points")) for item in exits]
    exit_spreads = [value for value in exit_spreads if value is not None and value >= 0]
    stat = path.stat()
    return {
        "available": True,
        "path": str(path),
        "file_age_seconds": max(0, int(time.time() - stat.st_mtime)),
        "attempt_spread_points": distribution(attempt_spreads, digits=4),
        "exit_intent_spread_points": distribution(exit_spreads, digits=4),
        "attempt_rows": len(attempts),
        "exit_intent_rows": len(exits),
        "transaction_rows": len(transactions),
        "basis": "spread points observed by the EA around order attempts/exit intents; these are execution observations, not historical bar aggregates",
    }


def build_spread_quality_report() -> dict:
    series = spread_quality_by_series()
    total_rows = sum(item["rows_total"] for item in series)
    observed_rows = sum(item["observed_rows"] for item in series)
    unpriced_rows = sum(item["observed_points_unpriced_rows"] for item in series)
    unavailable_rows = sum(item["unavailable_rows"] for item in series)
    weak_series = [item for item in series if (item["observed_coverage"] or 0.0) < 0.80]
    return {
        "series": series,
        "totals": {
            "rows_total": total_rows,
            "observed_rows": observed_rows,
            "observed_points_unpriced_rows": unpriced_rows,
            "unavailable_rows": unavailable_rows,
            "observed_coverage": round(observed_rows / total_rows, 4) if total_rows else None,
            "series_count": len(series),
            "series_below_80pct_observed": len(weak_series),
        },
        "execution_observations": execution_spread_observations(),
        "limitations": [
            "MT5 historical bar spread is an aggregated bar value, not the bid/ask spread at the exact entry or exit tick.",
            "Observed bar spread can improve cost realism but remains an approximation for execution-sensitive labels.",
            "Rows with observed spread points but no point size are preserved as unpriced evidence and are not silently converted.",
            "Fallback spread must remain an explicit configured assumption recorded in the dataset manifest.",
        ],
        "recommended_actions": spread_recommendations(series),
    }


def spread_recommendations(series: list[dict]) -> list[str]:
    actions = []
    if not series:
        return ["Ingest broker bars before trusting spread-sensitive scalp training evidence."]
    worst = sorted(series, key=lambda item: item["observed_coverage"] or 0.0)[:3]
    for item in worst:
        coverage = item["observed_coverage"]
        if coverage is None or coverage < 0.50:
            coverage_pct = int(round((coverage or 0.0) * 100))
            if item["source"] == "mt5":
                actions.append(
                    f"Repopulate mt5 {item['symbol']} {item['timeframe']} from broker export or direct MT5 import; only "
                    f"{coverage_pct}% of rows have priced observed spread."
                )
            else:
                actions.append(
                    f"Do not use {item['source']} {item['symbol']} {item['timeframe']} as spread-sensitive execution evidence; "
                    "that public feed has no broker spread field. Prefer the MT5 series or keep fallback costs explicit."
                )
    if not actions:
        actions.append("Spread coverage is broadly usable; still treat historical bar spread as an approximation and retain high-spread stress validation.")
    actions.append("Use p75 observed spread as an explicit ordinary fallback candidate and p90 as a stress candidate; do not silently change existing training configurations.")
    return actions[:5]

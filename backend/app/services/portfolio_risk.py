"""Portfolio-level exposure and correlation visibility.

Uses the EA-reported account positions from MoneyMore_trades.json. Estimated stop risk
uses broker-reported tick value/tick size when the updated EA telemetry is available;
positions without a protective stop are counted separately instead of being assigned a
fabricated risk number.
"""

import re
from itertools import combinations

import pandas as pd

from ..db import get_setting, rows
from .trade_analytics import read_trades_file

RISK_CAP_SETTING = "portfolio_stop_risk_cap_percent"
USD_CAP_SETTING = "portfolio_max_same_direction_usd_positions"
MARGIN_CAP_SETTING = "portfolio_margin_utilization_warn_percent"


def setting_float(key: str, default: float) -> float:
    try:
        return float(get_setting(key, str(default)) or default)
    except ValueError:
        return default


def normalized_symbol(symbol: str) -> str:
    return re.sub(r"[^A-Z]", "", (symbol or "").upper())


def base_instrument(symbol: str) -> str:
    clean = normalized_symbol(symbol)
    for metal in ("XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"):
        if clean.startswith(metal):
            return metal
    if len(clean) >= 6:
        return clean[:6]
    return clean


def usd_direction(symbol: str, position_type: str) -> int:
    """Return +1 for long-USD exposure, -1 for short-USD exposure, 0 for unclear."""
    instrument = base_instrument(symbol)
    if len(instrument) < 6:
        return 0
    side = 1 if position_type == "buy" else -1 if position_type == "sell" else 0
    if not side:
        return 0
    base = instrument[:3]
    quote = instrument[3:6]
    if quote == "USD":
        return -side
    if base == "USD":
        return side
    return 0


def money_per_price_unit(position: dict) -> float | None:
    tick_value = float(position.get("tick_value") or 0.0)
    tick_size = float(position.get("tick_size") or 0.0)
    if tick_value > 0 and tick_size > 0:
        return tick_value / tick_size
    # Fallback is only meaningful for USD-quoted instruments on a USD account. It is
    # still better than silently dropping risk, but the result is marked estimated.
    instrument = base_instrument(position.get("symbol", ""))
    contract = float(position.get("contract_size") or 0.0)
    if contract > 0 and instrument.endswith("USD"):
        return contract
    return None


def position_stop_risk(position: dict) -> dict:
    volume = float(position.get("volume") or 0.0)
    open_price = float(position.get("open_price") or 0.0)
    stop = float(position.get("sl") or 0.0)
    unit_value = money_per_price_unit(position)
    result = {
        "estimated_stop_risk": None,
        "unprotected": stop <= 0 or volume <= 0 or unit_value is None,
        "estimate_method": "broker tick value" if float(position.get("tick_value") or 0) > 0 and float(position.get("tick_size") or 0) > 0 else "contract fallback",
    }
    if result["unprotected"]:
        return result
    if position.get("type") == "buy":
        distance = open_price - stop
    elif position.get("type") == "sell":
        distance = stop - open_price
    else:
        distance = 0.0
    result["estimated_stop_risk"] = max(0.0, distance * volume * unit_value)
    return result


def enrich_positions(positions: list[dict]) -> list[dict]:
    enriched = []
    for position in positions:
        risk = position_stop_risk(position)
        direction = usd_direction(position.get("symbol", ""), position.get("type", ""))
        enriched.append({
            **position,
            **risk,
            "instrument": base_instrument(position.get("symbol", "")),
            "usd_direction": direction,
            "usd_exposure": "long USD" if direction > 0 else "short USD" if direction < 0 else "non/unclear USD",
        })
    return enriched


def source_priority(symbol: str) -> str | None:
    found = rows("SELECT DISTINCT source FROM market_bars WHERE symbol=?", (symbol.upper(),))
    sources = {item["source"] for item in found}
    for source in ("mt5", "yahoo", "dukascopy", "biquote", "stooq"):
        if source in sources:
            return source
    return None


def close_series(symbol: str, timeframe: str = "H1") -> pd.Series:
    source = source_priority(symbol)
    if not source:
        return pd.Series(dtype=float)
    data = rows(
        """
        SELECT timestamp,close FROM market_bars
        WHERE symbol=? AND timeframe=? AND source=?
        ORDER BY timestamp DESC LIMIT 1500
        """,
        (symbol.upper(), timeframe, source),
    )
    if len(data) < 100:
        return pd.Series(dtype=float)
    frame = pd.DataFrame(data)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna().sort_values("timestamp")
    return frame.set_index("timestamp")["close"].pct_change().dropna()


def pairwise_return_correlations(symbols: list[str]) -> list[dict]:
    series = {symbol: close_series(symbol) for symbol in sorted(set(symbols)) if symbol}
    output = []
    for left, right in combinations(series, 2):
        if series[left].empty or series[right].empty:
            continue
        joined = pd.concat([series[left], series[right]], axis=1, join="inner").dropna()
        if len(joined) < 100:
            continue
        corr = float(joined.iloc[:, 0].corr(joined.iloc[:, 1]))
        if pd.isna(corr):
            continue
        output.append({"left": left, "right": right, "correlation": round(corr, 3), "overlap_bars": int(len(joined)), "timeframe": "H1"})
    return sorted(output, key=lambda item: abs(item["correlation"]), reverse=True)


def portfolio_overview() -> dict:
    report = read_trades_file()
    stop_risk_cap = setting_float(RISK_CAP_SETTING, 3.0)
    usd_cap = int(setting_float(USD_CAP_SETTING, 2))
    margin_warn = setting_float(MARGIN_CAP_SETTING, 30.0)
    if not report.get("available"):
        return {
            **report,
            "configured_caps": {
                "stop_risk_cap_percent": stop_risk_cap,
                "max_same_direction_usd_positions": usd_cap,
                "margin_utilization_warn_percent": margin_warn,
                "enforcement": "visibility_only",
            },
        }
    positions = enrich_positions(report.get("positions") or [])
    equity = float(report.get("equity") or 0.0)
    margin = float(report.get("margin") or 0.0)
    total_stop_risk = sum(float(item.get("estimated_stop_risk") or 0.0) for item in positions)
    unprotected = [item for item in positions if item.get("unprotected")]
    long_usd = [item for item in positions if item.get("usd_direction") == 1]
    short_usd = [item for item in positions if item.get("usd_direction") == -1]
    by_symbol = {}
    for item in positions:
        bucket = by_symbol.setdefault(item["symbol"], {"symbol": item["symbol"], "positions": 0, "volume": 0.0, "floating_profit": 0.0, "estimated_stop_risk": 0.0, "directions": set()})
        bucket["positions"] += 1
        bucket["volume"] += float(item.get("volume") or 0.0)
        bucket["floating_profit"] += float(item.get("profit") or 0.0) + float(item.get("swap") or 0.0)
        bucket["estimated_stop_risk"] += float(item.get("estimated_stop_risk") or 0.0)
        bucket["directions"].add(item.get("type") or "unknown")
    symbol_exposure = []
    for bucket in by_symbol.values():
        item = dict(bucket)
        item["directions"] = sorted(item["directions"])
        item["volume"] = round(item["volume"], 2)
        item["floating_profit"] = round(item["floating_profit"], 2)
        item["estimated_stop_risk"] = round(item["estimated_stop_risk"], 2)
        symbol_exposure.append(item)
    stop_risk_percent = total_stop_risk / equity * 100.0 if equity > 0 else None
    margin_percent = margin / equity * 100.0 if equity > 0 else None
    warnings = []
    if unprotected:
        warnings.append({"severity": "critical", "message": f"{len(unprotected)} open positions have no measurable protective stop risk; portfolio risk cannot be bounded for them."})
    if stop_risk_percent is not None and stop_risk_percent > stop_risk_cap:
        warnings.append({"severity": "critical", "message": f"Estimated stop risk {stop_risk_percent:.2f}% exceeds the {stop_risk_cap:.2f}% portfolio cap."})
    if len(long_usd) > usd_cap or len(short_usd) > usd_cap:
        direction = "long USD" if len(long_usd) > usd_cap else "short USD"
        count = max(len(long_usd), len(short_usd))
        warnings.append({"severity": "warning", "message": f"{count} same-direction {direction} positions exceed the configured cluster cap of {usd_cap}."})
    if margin_percent is not None and margin_percent > margin_warn:
        warnings.append({"severity": "warning", "message": f"Margin utilization {margin_percent:.1f}% exceeds the {margin_warn:.1f}% warning level."})
    correlations = pairwise_return_correlations([item["symbol"] for item in positions])
    for pair in correlations:
        if abs(pair["correlation"]) >= 0.75:
            warnings.append({"severity": "warning", "message": f"{pair['left']}/{pair['right']} H1 return correlation is {pair['correlation']:+.2f} over {pair['overlap_bars']} overlapping bars."})
    return {
        **report,
        "positions_enriched": positions,
        "portfolio": {
            "open_positions": len(positions),
            "estimated_stop_risk": round(total_stop_risk, 2),
            "estimated_stop_risk_percent": round(stop_risk_percent, 2) if stop_risk_percent is not None else None,
            "unprotected_positions": len(unprotected),
            "floating_profit": round(float(report.get("floating_profit") or 0.0), 2),
            "margin_utilization_percent": round(margin_percent, 2) if margin_percent is not None else None,
            "long_usd_positions": len(long_usd),
            "short_usd_positions": len(short_usd),
            "symbol_exposure": sorted(symbol_exposure, key=lambda item: item["estimated_stop_risk"], reverse=True),
            "return_correlations": correlations,
        },
        "warnings": warnings,
        "configured_caps": {
            "stop_risk_cap_percent": stop_risk_cap,
            "max_same_direction_usd_positions": usd_cap,
            "margin_utilization_warn_percent": margin_warn,
            "enforcement": "visibility_only",
        },
        "method_note": "Estimated stop risk uses broker tick value/tick size when reported by the updated EA. Positions without stops are flagged rather than assigned fabricated risk. Correlations use overlapping stored H1 returns when available.",
    }

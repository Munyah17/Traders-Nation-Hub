import json

from fastapi import APIRouter, HTTPException, Query

from ..db import row, rows
from ..services.market_data import (
    BIQUOTE_INTERVALS,
    CUSTOM_BAR_AGGREGATIONS,
    YAHOO_INTERVALS,
    fetch_biquote_ohlc,
    fetch_yahoo_ohlc,
    upsert_market_bars,
)
from ..services.synthetic_instruments import classify_symbol

router = APIRouter(prefix="/api/charts", tags=["charts"])

VALID_TIMEFRAMES = {"M1", "M2", "M3", "M4", "M5", "M6", "M10", "M12", "M15", "M20", "M30",
                    "H1", "H2", "H3", "H4", "H6", "H8", "H12", "D1", "W1", "MN1"}

PUBLIC_FEEDS = {
    "yahoo": sorted(set(YAHOO_INTERVALS) | set(CUSTOM_BAR_AGGREGATIONS)),
    "biquote": sorted(set(BIQUOTE_INTERVALS) | set(CUSTOM_BAR_AGGREGATIONS)),
}


@router.get("/symbols")
def chart_symbols() -> dict:
    coverage = rows(
        """
        SELECT source, symbol, source_symbol, timeframe,
               COUNT(*) AS bar_count,
               MIN(timestamp) AS first_timestamp,
               MAX(timestamp) AS last_timestamp
        FROM market_bars
        GROUP BY source, symbol, timeframe
        ORDER BY symbol, source, timeframe
        """
    )
    configured = set()
    for bot in rows("SELECT symbols FROM bots"):
        try:
            for item in json.loads(bot.get("symbols") or "[]"):
                if str(item).strip():
                    configured.add(str(item).strip())
        except (TypeError, ValueError):
            continue
    symbols = {}
    for item in coverage:
        entry = symbols.setdefault(item["symbol"], {"symbol": item["symbol"], "coverage": [], "configured": item["symbol"] in configured})
        entry["coverage"].append({
            "source": item["source"],
            "timeframe": item["timeframe"],
            "bar_count": item["bar_count"],
            "first_timestamp": item["first_timestamp"],
            "last_timestamp": item["last_timestamp"],
        })
    for name in sorted(configured):
        if name not in symbols:
            symbols[name] = {"symbol": name, "coverage": [], "configured": True}
    result = []
    for name in sorted(symbols):
        entry = symbols[name]
        profile = classify_symbol(name)
        if profile:
            entry["provider"] = profile.provider
            entry["family"] = profile.family
            entry["synthetic"] = True
            entry["twenty_four_seven"] = True
        result.append(entry)
    return {"symbols": result, "public_feeds": PUBLIC_FEEDS}


@router.get("/bars")
def chart_bars(
    symbol: str,
    timeframe: str,
    source: str | None = None,
    limit: int = Query(default=1000, ge=1, le=10000),
    before: str | None = None,
) -> dict:
    timeframe = timeframe.upper()
    if timeframe not in VALID_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"unsupported timeframe {timeframe}")
    if source == "live":
        if classify_symbol(symbol):
            raise HTTPException(status_code=422, detail="synthetic indices exist only on their issuing broker's feed; import terminal bars instead")
        tried = []
        records = []
        for name, fetcher in (("yahoo", fetch_yahoo_ohlc), ("biquote", fetch_biquote_ohlc)):
            try:
                records = fetcher(symbol, timeframe)
            except Exception as exc:
                tried.append(f"{name}: {exc}")
            if records:
                break
        if not records:
            raise HTTPException(status_code=404, detail=f"no public-feed bars for {symbol} {timeframe}" + (f" ({'; '.join(tried)})" if tried else ""))
        upsert_market_bars(records)
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "source": records[0]["source"],
            "bars": records[-limit:],
            "latest_timestamp": records[-1]["timestamp"],
            "total_bars": len(records),
            "fetched": True,
        }
    params: list = [symbol, timeframe]
    where = "symbol=? AND timeframe=?"
    if source:
        where += " AND source=?"
        params.append(source)
    if before:
        where += " AND timestamp<?"
        params.append(before)
    params.append(limit)
    data = list(reversed(rows(
        f"""
        SELECT source, symbol, source_symbol, timeframe, timestamp,
               open, high, low, close, volume, tick_volume,
               spread_points, spread_price, point_size, spread_provenance
        FROM market_bars
        WHERE {where}
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        tuple(params),
    )))
    latest_params = [symbol, timeframe] + ([source] if source else [])
    latest = row(
        "SELECT MAX(timestamp) AS latest, COUNT(*) AS total FROM market_bars WHERE symbol=? AND timeframe=?" + (" AND source=?" if source else ""),
        tuple(latest_params),
    ) or {}
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "bars": data,
        "latest_timestamp": latest.get("latest"),
        "total_bars": latest.get("total", 0),
    }

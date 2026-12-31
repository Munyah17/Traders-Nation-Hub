import csv
import hashlib
import io
import json
import lzma
import struct
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pandas as pd
import requests

from ..db import connect, rows

USER_AGENT = "MoneyMoreResearch/0.1 (local research and validation)"
HTTP_TIMEOUT = 25
BIQUOTE_BASE = "https://biquote.io"
YAHOO_CHART_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
DUKASCOPY_BASE = "https://datafeed.dukascopy.com/datafeed"

BIQUOTE_INTERVALS = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
    "H4": "4h",
    "D1": "1d",
}
YAHOO_INTERVALS = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
    "D1": "1d",
    "W1": "1wk",
    "MN1": "1mo",
}
YAHOO_RANGES = {
    "M1": "7d",
    "M5": "60d",
    "M15": "60d",
    "M30": "60d",
    "H1": "730d",
    "D1": "10y",
    "W1": "10y",
    "MN1": "10y",
}
CUSTOM_BAR_AGGREGATIONS = {
    "H2": ("H1", "2h"),
    "H4": ("H1", "4h"),
    "H6": ("H1", "6h"),
    "H12": ("H1", "12h"),
    "D3": ("D1", "3D"),
    "D14": ("D1", "14D"),
    "D30": ("D1", "30D"),
    "MN3": ("D1", "3MS"),
    "MN6": ("D1", "6MS"),
}


def aggregate_ohlc_records(records: list[dict], timeframe: str, rule: str) -> list[dict]:
    """Aggregate already-ingested lower-timeframe bars into custom research bars."""
    if not records:
        return []
    frame = pd.DataFrame(records)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    for column in ("open", "high", "low", "close", "volume", "tick_volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "open", "high", "low", "close"])
    frame = frame.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").set_index("timestamp")
    grouped = frame.resample(rule, label="left", closed="left").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
        "tick_volume": "sum",
    }).dropna(subset=["open", "high", "low", "close"])
    template = records[-1]
    result = []
    for stamp, item in grouped.iterrows():
        result.append({
            "source": template.get("source", ""),
            "symbol": template.get("symbol", "").upper(),
            "source_symbol": template.get("source_symbol", template.get("symbol", "")),
            "timeframe": timeframe.upper(),
            "timestamp": utc_iso(stamp),
            "open": float(item["open"]),
            "high": float(item["high"]),
            "low": float(item["low"]),
            "close": float(item["close"]),
            "volume": float(item.get("volume") or 0.0),
            "tick_volume": float(item.get("tick_volume") or 0.0),
        })
    return result

YAHOO_SYMBOL_MAP = {
    "XAUUSD": "GC=F",
    "XAU/USD": "GC=F",
    "GOLD": "GC=F",
    "XAGUSD": "SI=F",
    "SILVER": "SI=F",
    "USDJPY": "JPY=X",
    "USDCAD": "CAD=X",
    "USDCHF": "CHF=X",
    "EURJPY": "EURJPY=X",
    "GBPJPY": "GBPJPY=X",
    "EURGBP": "EURGBP=X",
    "NAS100": "^NDX",
    "US100": "^NDX",
    "USTEC": "^NDX",
    "US500": "^GSPC",
    "SPX500": "^GSPC",
    "US30": "^DJI",
    "DOW30": "^DJI",
    "UK100": "^FTSE",
    "GER40": "^GDAXI",
    "DE40": "^GDAXI",
    "JP225": "^N225",
    "BTCUSD": "BTC-USD",
    "ETHUSD": "ETH-USD",
    "USOIL": "CL=F",
    "WTIUSD": "CL=F",
    "UKOIL": "BZ=F",
    "DXY": "DX-Y.NYB",
    "USDX": "DX-Y.NYB",
}
PANDAS_RULES = {
    "M1": "1min",
    "M5": "5min",
    "M15": "15min",
    "M30": "30min",
    "H1": "1h",
    "H2": "2h",
    "H4": "4h",
    "H6": "6h",
    "H12": "12h",
    "D1": "1D",
    "D3": "3D",
    "W1": "1W",
    "D14": "14D",
    "D30": "30D",
    "MN1": "1MS",
    "MN3": "3MS",
    "MN6": "6MS",
}
DEFAULT_FRED_SERIES = {
    "DGS2": "US 2-year Treasury constant maturity yield",
    "DGS10": "US 10-year Treasury constant maturity yield",
    "DFII10": "US 10-year Treasury inflation-indexed real yield",
    "T10YIE": "US 10-year breakeven inflation rate",
    "FEDFUNDS": "Effective federal funds rate",
    "DTWEXBGS": "Nominal broad US dollar index",
    "VIXCLS": "CBOE volatility index",
    "DCOILWTICO": "West Texas Intermediate crude oil spot price",
    "CPIAUCSL": "US consumer price index",
    "UNRATE": "US unemployment rate",
    "M2SL": "US M2 money stock",
}
DEFAULT_ECB_CURRENCIES = ("USD", "GBP", "JPY", "CHF", "AUD")
DEFAULT_BLS_SERIES = {
    "CUSR0000SA0": "US CPI all items, seasonally adjusted",
    "CUSR0000SA0L1E": "US CPI less food and energy, seasonally adjusted",
    "LNS14000000": "US unemployment rate, seasonally adjusted",
    "CES0000000001": "US total nonfarm payroll employment, seasonally adjusted",
}

DATA_SOURCE_CATALOG = [
    {
        "id": "user",
        "name": "User-supplied structured materials",
        "kind": "local user data",
        "cost": "free local data supplied by the owner",
        "coverage": "timestamped market bars, macro/time-series observations, and economic events imported through the ML learning-materials workspace",
        "status": "implemented",
        "notes": "Only validated timestamped rows become training features. Documents, notes, links, and images remain reference context unless they contain supported structured tables.",
    },
    {
        "id": "mt5",
        "name": "MetaTrader 5 broker bar export",
        "kind": "broker execution data",
        "cost": "free local terminal data",
        "coverage": "exact closed bars from the configured broker/account, subject to terminal history depth and export range",
        "status": "implemented",
        "notes": "Best first-order replacement for Yahoo/proxy validation. New exports convert server time with a selectable DST-aware server-time model; validate the broker model before event-sensitive use.",
    },
    {
        "id": "biquote",
        "name": "biquote market and economic calendar API",
        "kind": "market/calendar",
        "cost": "free, no key",
        "coverage": "rolling intraday bars plus roughly 90 days back/forward calendar; H2/H6/H12 and custom daily bars are aggregated locally when possible",
        "status": "implemented",
        "notes": "Useful for current spot-market context and scheduled event risk; rolling windows are not a deep archive.",
    },
    {
        "id": "yahoo",
        "name": "Yahoo Finance chart endpoint",
        "kind": "market proxy",
        "cost": "free, no key, unofficial",
        "coverage": "about 60 days for 15-minute bars, about 2 years for hourly bars, and up to 10 years for daily/weekly/monthly bars; custom H2/H6/H12/D3+ bars are aggregated locally",
        "status": "implemented",
        "notes": "XAUUSD is proxied with COMEX gold futures (GC=F); it is correlated with spot gold but is not broker-identical data.",
    },
    {
        "id": "stooq",
        "name": "Stooq daily historical CSV",
        "kind": "market daily archive",
        "cost": "free, scripted access may require a free key or manual verification",
        "coverage": "long daily history for metals, FX, indices, and equities",
        "status": "implemented-best-effort",
        "notes": "Useful for slow regime features; not suitable for broker-specific intraday execution validation.",
    },
    {
        "id": "dukascopy",
        "name": "Dukascopy public tick datafeed",
        "kind": "market tick archive",
        "cost": "free for personal research",
        "coverage": "deep tick archive for major forex and metals instruments",
        "status": "implemented-experimental",
        "notes": "Downloads many small compressed tick files and aggregates them locally; keep date ranges modest.",
    },
    {
        "id": "fred",
        "name": "Federal Reserve Economic Data (FRED)",
        "kind": "macro indicators",
        "cost": "free CSV downloads without a key",
        "coverage": "long history for nominal/real rates, inflation expectations, dollar index, volatility, oil, labor, and liquidity series",
        "status": "implemented",
        "notes": "Release-calendar endpoints need an API key, but series CSV downloads do not.",
    },
    {
        "id": "ecb",
        "name": "European Central Bank Data Portal",
        "kind": "FX reference rates",
        "cost": "free, no key",
        "coverage": "official daily euro reference exchange rates",
        "status": "implemented",
        "notes": "Adds broad currency-strength context without depending on a broker feed.",
    },
    {
        "id": "bls-api",
        "name": "US Bureau of Labor Statistics public API",
        "kind": "macro indicators",
        "cost": "free, no key within daily limits",
        "coverage": "roughly three years of CPI, unemployment, and payroll series without registration",
        "status": "implemented",
        "notes": "Monthly series are lagged conservatively in training because observations are published after their reference period.",
    },
    {
        "id": "spdr-gld",
        "name": "SPDR Gold Shares physical holdings mirror",
        "kind": "institutional demand",
        "cost": "free CC-BY mirror of public SPDR data",
        "coverage": "daily GLD gold holdings since 2004",
        "status": "implemented",
        "notes": "ETF holdings are a slow demand/flow feature, not a short-term entry trigger; cite the mirror and underlying SPDR source.",
    },
    {
        "id": "cftc-cot",
        "name": "CFTC Commitments of Traders",
        "kind": "positioning",
        "cost": "free public data",
        "coverage": "weekly futures positioning, including gold futures",
        "status": "implemented-best-effort",
        "notes": "Weekly positioning is slow-moving and should be a regime feature, not a short-term entry trigger.",
    },
    {
        "id": "sec-13f",
        "name": "SEC EDGAR 13F holdings",
        "kind": "institutional holdings",
        "cost": "free public data",
        "coverage": "quarterly US institutional equity holdings",
        "status": "deferred",
        "notes": "Large and equity-centric; not a useful first-order dataset for XAUUSD intraday execution.",
    },
    {
        "id": "bls-calendar",
        "name": "BLS public ICS release calendar",
        "kind": "release calendar",
        "cost": "free public calendar",
        "coverage": "US labor and inflation release schedule",
        "status": "implemented-best-effort",
        "notes": "Some networks block direct BLS downloads; the biquote calendar is the default calendar source.",
    },
]


def utc_iso(value: Any) -> str:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    else:
        stamp = stamp.tz_convert("UTC")
    return stamp.isoformat().replace("+00:00", "Z")


def http_get(url: str, *, params: dict | None = None, timeout: int = HTTP_TIMEOUT) -> requests.Response:
    response = requests.get(
        url,
        params=params,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json,text/csv,text/plain,*/*"},
    )
    if response.status_code == 404:
        raise RuntimeError(f"data not found at {url}")
    if response.status_code == 429:
        raise RuntimeError(f"rate limited by {url}; retry later")
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code} from {url}: {response.text[:160]}")
    return response


def normalize_symbol_for_storage(value: str) -> str:
    """Canonicalize simple forex tickers while preserving case-sensitive broker names.

    MT5 synthetic instruments often contain spaces/punctuation and are case-sensitive
    broker symbols. Simple alphanumeric forex tickers remain uppercase for backwards
    compatibility with the historical database.
    """
    raw = str(value or "").strip()
    return raw.upper() if raw.isalnum() else raw


def normalized_bar_context(item: dict) -> tuple:
    try:
        account_login = int(item.get("account_login") or 0)
    except (TypeError, ValueError):
        account_login = 0
    return (
        str(item.get("broker_server") or "").strip(),
        str(item.get("broker_company") or "").strip(),
        account_login,
        str(item.get("server_timezone_model") or "").strip(),
    )


def context_is_known(context: tuple) -> bool:
    server, company, account_login, timezone_model = context
    return bool(server or company or account_login or timezone_model)


def upsert_market_bars_detailed(records: list[dict]) -> dict:
    """Upsert bars without erasing spread or broker-context provenance.

    The historical uniqueness key does not include broker context. To avoid silently
    mixing incompatible broker/server histories in one series, rows carrying a new
    non-empty context that conflicts with an existing non-empty context are rejected
    for that series. Blank-context public/proxy rows remain allowed, but they never
    erase an observed broker context.
    """
    detail = {
        "received": len(records),
        "written": 0,
        "rows_rejected": 0,
        "context_conflicts": 0,
        "legacy_mixed_series": 0,
        "conflict_examples": [],
    }
    if not records:
        return detail

    normalized_records = []
    for item in records:
        raw_symbol = str(item.get("symbol") or "").strip()
        copied = dict(item)
        copied["symbol"] = normalize_symbol_for_storage(raw_symbol)
        copied["source_symbol"] = str(item.get("source_symbol") or raw_symbol)
        normalized_records.append(copied)
    records = normalized_records

    prepared = []
    series_keys = sorted({(item["source"], str(item["symbol"]), str(item["timeframe"]).upper()) for item in records})
    with closing(connect()) as conn:
        existing_contexts = {}
        for series in series_keys:
            context_rows = conn.execute(
                """
                SELECT DISTINCT broker_server,broker_company,account_login,server_timezone_model
                FROM market_bars
                WHERE source=? AND symbol=? AND timeframe=?
                  AND (broker_server!='' OR broker_company!='' OR account_login!=0 OR server_timezone_model!='')
                """,
                series,
            ).fetchall()
            contexts = {
                (str(item[0] or ""), str(item[1] or ""), int(item[2] or 0), str(item[3] or ""))
                for item in context_rows
            }
            existing_contexts[series] = contexts

        rejected_series = set()
        for item in records:
            series = (item["source"], str(item["symbol"]), str(item["timeframe"]).upper())
            incoming = normalized_bar_context(item)
            existing = existing_contexts.get(series) or set()
            if len(existing) > 1:
                detail["legacy_mixed_series"] += 1
            if context_is_known(incoming) and existing and incoming not in existing:
                rejected_series.add(series)
                detail["rows_rejected"] += 1
                if len(detail["conflict_examples"]) < 5:
                    detail["conflict_examples"].append({
                        "series": {"source": series[0], "symbol": series[1], "timeframe": series[2]},
                        "incoming_context": {
                            "broker_server": incoming[0], "broker_company": incoming[1],
                            "account_login": incoming[2], "server_timezone_model": incoming[3],
                        },
                        "existing_contexts": [
                            {
                                "broker_server": context[0], "broker_company": context[1],
                                "account_login": context[2], "server_timezone_model": context[3],
                            }
                            for context in sorted(existing)
                        ][:4],
                    })
                continue
            prepared.append(item)
            if context_is_known(incoming):
                existing_contexts.setdefault(series, set()).add(incoming)
        detail["context_conflicts"] = len(rejected_series)

        if prepared:
            before = conn.total_changes
            conn.executemany(
                """
                INSERT INTO market_bars(
                    source,symbol,source_symbol,timeframe,timestamp,open,high,low,close,volume,tick_volume,
                    spread_points,spread_price,point_size,spread_provenance,
                    broker_server,broker_company,account_login,server_timezone_model,import_batch
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source,symbol,timeframe,timestamp) DO UPDATE SET
                    spread_points=COALESCE(excluded.spread_points,market_bars.spread_points),
                    spread_price=COALESCE(excluded.spread_price,market_bars.spread_price),
                    point_size=COALESCE(excluded.point_size,market_bars.point_size),
                    spread_provenance=CASE
                        WHEN excluded.spread_points IS NOT NULL OR excluded.spread_price IS NOT NULL THEN excluded.spread_provenance
                        ELSE market_bars.spread_provenance
                    END,
                    broker_server=COALESCE(NULLIF(excluded.broker_server,''),market_bars.broker_server),
                    broker_company=COALESCE(NULLIF(excluded.broker_company,''),market_bars.broker_company),
                    account_login=COALESCE(NULLIF(excluded.account_login,0),market_bars.account_login),
                    server_timezone_model=COALESCE(NULLIF(excluded.server_timezone_model,''),market_bars.server_timezone_model),
                    import_batch=COALESCE(NULLIF(excluded.import_batch,''),market_bars.import_batch)
                """,
                [
                    (
                        item["source"], str(item["symbol"]), item.get("source_symbol", item["symbol"]), str(item["timeframe"]).upper(),
                        item["timestamp"], item["open"], item["high"], item["low"], item["close"],
                        item.get("volume", 0.0), item.get("tick_volume", 0.0),
                        item.get("spread_points"), item.get("spread_price"), item.get("point_size"),
                        item.get("spread_provenance") or ("observed" if item.get("spread_points") is not None or item.get("spread_price") is not None else "unavailable"),
                        str(item.get("broker_server") or "").strip(),
                        str(item.get("broker_company") or "").strip(),
                        int(item.get("account_login") or 0),
                        str(item.get("server_timezone_model") or "").strip(),
                        str(item.get("import_batch") or "").strip(),
                    )
                    for item in prepared
                ],
            )
            conn.commit()
            detail["written"] = conn.total_changes - before
    return detail


def upsert_market_bars(records: list[dict]) -> int:
    return int(upsert_market_bars_detailed(records)["written"])


def upsert_macro_values(records: list[dict]) -> int:
    if not records:
        return 0
    with closing(connect()) as conn:
        before = conn.total_changes
        conn.executemany(
            """
            INSERT OR IGNORE INTO macro_series(source,series_id,timestamp,value,metadata)
            VALUES(?,?,?,?,?)
            """,
            [
                (
                    item["source"], item["series_id"], item["timestamp"], item.get("value"),
                    json.dumps(item.get("metadata", {}), separators=(",", ":")),
                )
                for item in records
            ],
        )
        conn.commit()
        return conn.total_changes - before


def upsert_economic_events(records: list[dict]) -> int:
    if not records:
        return 0
    with closing(connect()) as conn:
        before = conn.total_changes
        conn.executemany(
            """
            INSERT INTO economic_events(
                source,event_id,timestamp,title,country,currency,importance,actual,forecast,previous,raw
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source,event_id) DO UPDATE SET
                timestamp=excluded.timestamp,
                title=excluded.title,
                country=excluded.country,
                currency=excluded.currency,
                importance=excluded.importance,
                actual=excluded.actual,
                forecast=excluded.forecast,
                previous=excluded.previous,
                raw=excluded.raw
            """,
            [
                (
                    item["source"], item["event_id"], item["timestamp"], item.get("title", ""),
                    item.get("country", ""), item.get("currency", ""), item.get("importance", ""),
                    item.get("actual"), item.get("forecast"), item.get("previous"),
                    json.dumps(item.get("raw", {}), separators=(",", ":")),
                )
                for item in records
            ],
        )
        conn.commit()
        return conn.total_changes - before


def fetch_biquote_ohlc(symbol: str, timeframe: str, limit: int = 1000) -> list[dict]:
    selected_timeframe = timeframe.upper()
    interval = BIQUOTE_INTERVALS.get(selected_timeframe)
    if not interval:
        aggregation = CUSTOM_BAR_AGGREGATIONS.get(selected_timeframe)
        if aggregation:
            base_timeframe, rule = aggregation
            return aggregate_ohlc_records(fetch_biquote_ohlc(symbol, base_timeframe, limit), selected_timeframe, rule)
        raise RuntimeError(f"biquote does not support timeframe {timeframe}")
    payload = http_get(
        f"{BIQUOTE_BASE}/api/{symbol.upper()}/ohlc",
        params={"interval": interval, "limit": max(1, min(1000, limit))},
    ).json()
    records = []
    for bar in payload.get("bars", []):
        if bar.get("isOpen"):
            continue
        try:
            records.append({
                "source": "biquote",
                "symbol": symbol.upper(),
                "source_symbol": symbol.upper(),
                "timeframe": timeframe.upper(),
                "timestamp": utc_iso(bar["openTime"]),
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
                "volume": float(bar.get("volume") or 0.0),
                "tick_volume": float(bar.get("tickVolume") or 0.0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return records


def yahoo_symbol_for(symbol: str) -> str:
    normalized = symbol.upper().replace(".", "").replace("_", "")
    if normalized in YAHOO_SYMBOL_MAP:
        return YAHOO_SYMBOL_MAP[normalized]
    if len(normalized) == 6 and normalized.isalpha():
        # Six-letter alphabetic codes are almost always an FX pair; Yahoo
        # carries every ISO cross as CCYCCY=X (EURUSD=X, AUDJPY=X, ...).
        return f"{normalized}=X"
    return symbol.upper()


def fetch_yahoo_ohlc(symbol: str, timeframe: str, range_override: str | None = None) -> list[dict]:
    selected_timeframe = timeframe.upper()
    interval = YAHOO_INTERVALS.get(selected_timeframe)
    if not interval:
        aggregation = CUSTOM_BAR_AGGREGATIONS.get(selected_timeframe)
        if aggregation:
            base_timeframe, rule = aggregation
            return aggregate_ohlc_records(fetch_yahoo_ohlc(symbol, base_timeframe, range_override), selected_timeframe, rule)
        raise RuntimeError(f"yahoo ingestion does not support timeframe {timeframe}")
    source_symbol = yahoo_symbol_for(symbol)
    selected_range = range_override or YAHOO_RANGES.get(selected_timeframe, "1mo")
    payload = http_get(
        f"{YAHOO_CHART_BASE}/{source_symbol}",
        params={"range": selected_range, "interval": interval, "includePrePost": "false"},
    ).json()
    error = payload.get("chart", {}).get("error")
    if error:
        raise RuntimeError(f"yahoo chart error for {source_symbol}: {error.get('description', error)}")
    result = (payload.get("chart", {}).get("result") or [None])[0]
    if not result:
        raise RuntimeError(f"yahoo returned no chart result for {source_symbol}")
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    records = []
    for index, epoch in enumerate(timestamps):
        try:
            values = {
                key: quote.get(key, [])[index]
                for key in ("open", "high", "low", "close", "volume")
            }
        except IndexError:
            continue
        if any(values[key] is None for key in ("open", "high", "low", "close")):
            continue
        stamp = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        records.append({
            "source": "yahoo",
            "symbol": symbol.upper(),
            "source_symbol": source_symbol,
            "timeframe": timeframe.upper(),
            "timestamp": stamp,
            "open": float(values["open"]),
            "high": float(values["high"]),
            "low": float(values["low"]),
            "close": float(values["close"]),
            "volume": float(values.get("volume") or 0.0),
            "tick_volume": 0.0,
        })
    return records


def fetch_biquote_calendar(days_back: int = 90, days_forward: int = 30, importance: str = "medium") -> list[dict]:
    start = datetime.now(timezone.utc) - timedelta(days=max(0, days_back))
    end = datetime.now(timezone.utc) + timedelta(days=max(0, days_forward))
    payload = []
    window_start = start
    while window_start < end:
        window_end = min(window_start + timedelta(days=14), end)
        chunk = http_get(
            f"{BIQUOTE_BASE}/api/calendar",
            params={
                "from": window_start.isoformat().replace("+00:00", "Z"),
                "to": window_end.isoformat().replace("+00:00", "Z"),
                "countries": "US,EU,GB,JP,CH,AU",
                "importance": importance,
                "limit": 500,
            },
        ).json()
        if isinstance(chunk, list):
            payload.extend(chunk)
        window_start = window_end
    records = []
    for item in payload if isinstance(payload, list) else []:
        raw_id = str(item.get("id") or item.get("eventId") or "")
        if not raw_id:
            raw_id = hashlib.sha1(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()[:20]
        try:
            records.append({
                "source": "biquote-calendar",
                "event_id": raw_id,
                "timestamp": utc_iso(item["time"]),
                "title": str(item.get("name", ""))[:500],
                "country": str(item.get("countryCode", ""))[:12],
                "currency": str(item.get("currency", ""))[:12],
                "importance": str(item.get("importance", ""))[:20],
                "actual": item.get("actual"),
                "forecast": item.get("forecast"),
                "previous": item.get("previous"),
                "raw": item,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return records


def curl_text(url: str, timeout: int = 45) -> str:
    result = subprocess.run(
        ["curl", "-sS", "--max-time", str(timeout), url],
        capture_output=True,
        text=True,
        timeout=timeout + 10,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"curl exited with {result.returncode}")
    if not result.stdout.strip():
        raise RuntimeError("empty response")
    return result.stdout


def download_fred_csv(url: str) -> str:
    try:
        return curl_text(url, timeout=45)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return http_get(url, timeout=35).text


def fetch_fred_series(series_ids: list[str] | None = None) -> list[dict]:
    selected = series_ids or list(DEFAULT_FRED_SERIES)
    records = []
    errors = []
    for series_id in selected:
        if not series_id.replace("_", "").isalnum():
            errors.append(f"{series_id}: unsupported series id")
            continue
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
        try:
            text = download_fred_csv(url)
            frame = pd.read_csv(io.StringIO(text))
            if frame.shape[1] < 2:
                raise RuntimeError("unexpected FRED CSV shape")
            date_column = frame.columns[0]
            value_column = frame.columns[1]
            for date_value, raw_value in frame.tail(5000)[[date_column, value_column]].itertuples(index=False):
                if raw_value in (".", "", None):
                    continue
                try:
                    value = float(raw_value)
                except (TypeError, ValueError):
                    continue
                records.append({
                    "source": "fred",
                    "series_id": series_id,
                    "timestamp": utc_iso(date_value),
                    "value": value,
                    "metadata": {"title": DEFAULT_FRED_SERIES.get(series_id, series_id)},
                })
        except Exception as exc:  # network or source-format failure should not hide other series
            errors.append(f"{series_id}: {exc}")
    if errors and not records:
        raise RuntimeError("FRED ingestion failed: " + "; ".join(errors))
    return records


def fetch_ecb_reference_rates(currencies: list[str] | None = None, observations: int = 1500) -> list[dict]:
    records = []
    errors = []
    for currency in (currencies or list(DEFAULT_ECB_CURRENCIES)):
        key = f"D.{currency.upper()}.EUR.SP00.A"
        url = f"https://data-api.ecb.europa.eu/service/data/EXR/{key}"
        try:
            text = http_get(url, params={"format": "csvdata", "lastNObservations": observations}, timeout=35).text
            frame = pd.read_csv(io.StringIO(text))
            if "TIME_PERIOD" not in frame or "OBS_VALUE" not in frame:
                raise RuntimeError("unexpected ECB CSV shape")
            for item in frame[["TIME_PERIOD", "OBS_VALUE"]].dropna().itertuples(index=False):
                records.append({
                    "source": "ecb",
                    "series_id": f"ECB_{currency.upper()}_EUR",
                    "timestamp": utc_iso(item.TIME_PERIOD),
                    "value": float(item.OBS_VALUE),
                    "metadata": {"base": "EUR", "quote": currency.upper(), "name": "ECB euro reference rate"},
                })
        except Exception as exc:
            errors.append(f"{currency}: {exc}")
    if errors and not records:
        raise RuntimeError("ECB ingestion failed: " + "; ".join(errors))
    return records


def fetch_cftc_gold_cot(limit: int = 520, years: int = 10) -> list[dict]:
    current_year = datetime.now(timezone.utc).year
    records = []
    errors = []
    report_rows = []
    for year in range(current_year - max(1, years) + 1, current_year + 1):
        url = f"https://www.cftc.gov/files/dea/history/deacot{year}.zip"
        try:
            response = http_get(url, timeout=45)
            archive = zipfile.ZipFile(io.BytesIO(response.content))
            name = archive.namelist()[0]
            text = archive.read(name).decode("latin-1")
            reader = csv.DictReader(io.StringIO(text))
            for item in reader:
                if item.get("Market and Exchange Names", "").strip().upper() == "GOLD - COMMODITY EXCHANGE INC.":
                    report_rows.append(item)
        except Exception as exc:
            errors.append(f"{year}: {exc}")
    report_rows.sort(key=lambda item: item.get("As of Date in Form YYYY-MM-DD", ""))
    for item in report_rows[-max(1, min(520, limit)):]:
        stamp = item.get("As of Date in Form YYYY-MM-DD")
        if not stamp:
            continue
        try:
            noncomm_long = float((item.get("Noncommercial Positions-Long (All)") or "0").strip())
            noncomm_short = float((item.get("Noncommercial Positions-Short (All)") or "0").strip())
            comm_long = float((item.get("Commercial Positions-Long (All)") or "0").strip())
            comm_short = float((item.get("Commercial Positions-Short (All)") or "0").strip())
            open_interest = float((item.get("Open Interest (All)") or "0").strip())
        except (TypeError, ValueError):
            continue
        values = {
            "CFTC_GOLD_NONCOMM_NET": noncomm_long - noncomm_short,
            "CFTC_GOLD_COMM_NET": comm_long - comm_short,
            "CFTC_GOLD_OPEN_INTEREST": open_interest,
        }
        for series_id, value in values.items():
            records.append({
                "source": "cftc-cot",
                "series_id": series_id,
                "timestamp": utc_iso(stamp),
                "value": value,
                "metadata": {"market": item.get("Market and Exchange Names", "gold futures"), "report": "legacy futures only"},
            })
    if not records:
        detail = "; ".join(errors) if errors else "no gold rows in downloaded COT files"
        raise RuntimeError(f"CFTC COT ingestion failed: {detail}")
    return records


def fetch_bls_series(series_ids: list[str] | None = None, start_year: int | None = None, end_year: int | None = None) -> list[dict]:
    selected = series_ids or list(DEFAULT_BLS_SERIES)
    end_year = end_year or datetime.now(timezone.utc).year
    start_year = start_year or end_year - 2
    response = requests.post(
        "https://api.bls.gov/publicAPI/v1/timeseries/data/",
        json={"seriesid": selected, "startyear": str(start_year), "endyear": str(end_year)},
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        timeout=45,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"BLS API HTTP {response.status_code}: {response.text[:160]}")
    payload = response.json()
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError("BLS API error: " + "; ".join(payload.get("message") or [payload.get("status", "unknown")]))
    records = []
    for series in payload.get("Results", {}).get("series", []):
        series_id = series.get("seriesID", "")
        for item in series.get("data", []):
            period = item.get("period", "")
            if not period.startswith("M") or period == "M13":
                continue
            try:
                month = int(period[1:])
                year = int(item.get("year"))
                value = float(item.get("value"))
                stamp = date(year, month, 1)
            except (TypeError, ValueError):
                continue
            records.append({
                "source": "bls-api",
                "series_id": f"BLS_{series_id}",
                "timestamp": utc_iso(stamp),
                "value": value,
                "metadata": {
                    "title": DEFAULT_BLS_SERIES.get(series_id, series_id),
                    "period_name": item.get("periodName", ""),
                    "latest": item.get("latest", ""),
                },
            })
    if not records:
        raise RuntimeError("BLS API returned no usable observations")
    return records


def fetch_spdr_gold_holdings() -> list[dict]:
    text = http_get("https://uhas.com/api/spdr-csv/", timeout=35).text
    frame = pd.read_csv(io.StringIO(text), comment="#")
    required = {"date", "tonnes", "delta_tonnes", "close_usd", "premium_discount_pct"}
    if not required.issubset(frame.columns):
        raise RuntimeError("unexpected SPDR holdings CSV shape")
    records = []
    series_fields = {
        "SPDR_GLD_TONNES": "tonnes",
        "SPDR_GLD_DELTA_TONNES": "delta_tonnes",
        "SPDR_GLD_CLOSE_USD": "close_usd",
        "SPDR_GLD_PREMIUM_DISCOUNT_PCT": "premium_discount_pct",
    }
    for item in frame.dropna(subset=["date"]).itertuples(index=False):
        for series_id, field in series_fields.items():
            raw = getattr(item, field, None)
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            records.append({
                "source": "spdr-gld",
                "series_id": series_id,
                "timestamp": utc_iso(item.date),
                "value": value,
                "metadata": {
                    "title": "SPDR Gold Shares physical holdings and trading data",
                    "license": "CC-BY 4.0 via uhas.com; underlying provider SPDR Gold Trust",
                },
            })
    if not records:
        raise RuntimeError("SPDR holdings CSV returned no usable observations")
    return records


def parse_ics_datetime(value: str) -> str:
    cleaned = value.strip().split(":", 1)[-1]
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%M%S", "%Y%m%d"):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            if fmt.endswith("Z"):
                parsed = parsed.replace(tzinfo=timezone.utc)
            else:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.isoformat().replace("+00:00", "Z")
        except ValueError:
            continue
    raise ValueError(f"unsupported ICS datetime {value}")


def fetch_bls_calendar() -> list[dict]:
    text = http_get("https://www.bls.gov/schedule/news_release/bls.ics", timeout=35).text
    lines = []
    for raw in text.splitlines():
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    events = []
    current = None
    for line in lines:
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT" and current is not None:
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            current[key.split(";", 1)[0].upper()] = value
    records = []
    for event in events:
        start = event.get("DTSTART")
        title = event.get("SUMMARY", "")
        if not start or not title:
            continue
        event_id = event.get("UID") or hashlib.sha1(f"{start}|{title}".encode()).hexdigest()[:20]
        try:
            stamp = parse_ics_datetime(start)
        except ValueError:
            continue
        records.append({
            "source": "bls-calendar",
            "event_id": event_id[:80],
            "timestamp": stamp,
            "title": title[:500],
            "country": "US",
            "currency": "USD",
            "importance": "high" if any(term in title.lower() for term in ("cpi", "employment", "jobs", "payroll")) else "medium",
            "raw": event,
        })
    return records


def dukascopy_scale(symbol: str) -> float:
    normalized = symbol.upper().replace("/", "")
    if "JPY" in normalized or normalized.startswith(("XAU", "XAG")):
        return 1000.0
    return 100000.0


def fetch_dukascopy_hour(symbol: str, day: date, hour: int) -> list[tuple[int, float, float]]:
    url = (
        f"{DUKASCOPY_BASE}/{symbol.upper()}/{day.year:04d}/{day.month - 1:02d}/"
        f"{day.day:02d}/{hour:02d}h_ticks.bi5"
    )
    try:
        response = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
    except requests.RequestException:
        return []
    if response.status_code == 404 or not response.content:
        return []
    if response.status_code >= 400:
        raise RuntimeError(f"Dukascopy HTTP {response.status_code} for {day} hour {hour}")
    try:
        raw = lzma.decompress(response.content, format=lzma.FORMAT_ALONE)
    except lzma.LZMAError as exc:
        raise RuntimeError(f"could not decompress Dukascopy tick file for {day} hour {hour}") from exc
    scale = dukascopy_scale(symbol)
    ticks = []
    base_ms = hour * 3_600_000
    for offset in range(0, len(raw) - len(raw) % 20, 20):
        millis, ask_raw, bid_raw, ask_volume, bid_volume = struct.unpack(">IIIff", raw[offset:offset + 20])
        timestamp_ms = base_ms + int(millis)
        mid = (ask_raw + bid_raw) / (2.0 * scale)
        volume = max(0.0, (float(ask_volume) + float(bid_volume)) / 2.0)
        ticks.append((timestamp_ms, mid, volume))
    return ticks


def fetch_dukascopy_ohlc(symbol: str, timeframe: str, start: date, end: date, max_days: int = 7) -> list[dict]:
    rule = PANDAS_RULES.get(timeframe.upper())
    if not rule:
        raise RuntimeError(f"unsupported Dukascopy aggregation timeframe {timeframe}")
    if end < start:
        raise RuntimeError("Dukascopy end date must not precede start date")
    days = []
    current = start
    while current <= end:
        days.append(current)
        current += timedelta(days=1)
    if len(days) > max_days:
        raise RuntimeError(f"Dukascopy range is limited to {max_days} days per ingestion job")
    ticks_by_day = {}
    errors = []
    for day in days:
        day_ticks = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(fetch_dukascopy_hour, symbol, day, hour): hour for hour in range(24)}
            for future in as_completed(futures):
                try:
                    day_ticks.extend(future.result())
                except RuntimeError as exc:
                    errors.append(str(exc))
        if day_ticks:
            ticks_by_day[day] = sorted(day_ticks)
    if not ticks_by_day:
        detail = "; ".join(errors[:2]) if errors else "no ticks returned for requested dates"
        raise RuntimeError(f"Dukascopy ingestion returned no usable ticks: {detail}")
    records = []
    for day, ticks in ticks_by_day.items():
        frame = pd.DataFrame(ticks, columns=["millis", "mid", "volume"])
        day_start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        frame["timestamp"] = pd.Timestamp(day_start) + pd.to_timedelta(frame.pop("millis"), unit="ms")
        frame = frame.set_index("timestamp").sort_index()
        bars = frame["mid"].resample(rule, label="left", closed="left").ohlc()
        volume = frame["volume"].resample(rule, label="left", closed="left").sum()
        bars["volume"] = volume
        bars = bars.dropna()
        for stamp, item in bars.iterrows():
            records.append({
                "source": "dukascopy",
                "symbol": symbol.upper(),
                "source_symbol": symbol.upper(),
                "timeframe": timeframe.upper(),
                "timestamp": utc_iso(stamp),
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item.get("volume") or 0.0),
                "tick_volume": 0.0,
            })
    return records


def fetch_stooq_daily(symbol: str) -> list[dict]:
    normalized = symbol.lower().replace("/", "")
    text = http_get(f"https://stooq.com/q/d/l/?s={normalized}&i=d", timeout=35).text
    frame = pd.read_csv(io.StringIO(text))
    required = {"Date", "Open", "High", "Low", "Close"}
    if not required.issubset(frame.columns):
        raise RuntimeError("Stooq did not return CSV daily bars; it may require manual browser verification or an API key")
    records = []
    for item in frame.dropna(subset=["Date", "Open", "High", "Low", "Close"]).itertuples(index=False):
        records.append({
            "source": "stooq",
            "symbol": symbol.upper(),
            "source_symbol": normalized,
            "timeframe": "D1",
            "timestamp": utc_iso(item.Date),
            "open": float(item.Open),
            "high": float(item.High),
            "low": float(item.Low),
            "close": float(item.Close),
            "volume": float(getattr(item, "Volume", 0.0) or 0.0),
            "tick_volume": 0.0,
        })
    return records


def dataset_coverage() -> list[dict]:
    return rows(
        """
        SELECT source,symbol,source_symbol,timeframe,COUNT(*) AS bars,MIN(timestamp) AS first_timestamp,
               MAX(timestamp) AS latest_timestamp,MAX(ingested_at) AS last_ingested_at
        FROM market_bars
        GROUP BY source,symbol,source_symbol,timeframe
        ORDER BY latest_timestamp DESC
        """
    )


def macro_coverage() -> list[dict]:
    return rows(
        """
        SELECT source,series_id,COUNT(*) AS observations,MIN(timestamp) AS first_timestamp,
               MAX(timestamp) AS latest_timestamp,MAX(ingested_at) AS last_ingested_at
        FROM macro_series
        GROUP BY source,series_id
        ORDER BY source,series_id
        """
    )


def calendar_coverage() -> list[dict]:
    return rows(
        """
        SELECT source,COUNT(*) AS events,MIN(timestamp) AS first_timestamp,
               MAX(timestamp) AS latest_timestamp,MAX(ingested_at) AS last_ingested_at
        FROM economic_events
        GROUP BY source
        ORDER BY source
        """
    )


def ingest_training_pack(
    *,
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    market_sources: list[str] | None = None,
    include_macro: bool = True,
    include_calendar: bool = True,
    dukascopy_start: date | None = None,
    dukascopy_end: date | None = None,
) -> dict:
    selected = list(market_sources) if market_sources is not None else ["yahoo", "biquote"]
    results = []
    totals = {"market_bars": 0, "macro_observations": 0, "economic_events": 0, "errors": 0}
    for source in selected:
        try:
            if source == "yahoo":
                records = fetch_yahoo_ohlc(symbol, timeframe)
            elif source == "biquote":
                records = fetch_biquote_ohlc(symbol, timeframe)
            elif source == "dukascopy":
                if not dukascopy_start or not dukascopy_end:
                    end = datetime.now(timezone.utc).date() - timedelta(days=1)
                    start = end - timedelta(days=2)
                else:
                    start, end = dukascopy_start, dukascopy_end
                records = fetch_dukascopy_ohlc(symbol, timeframe, start, end)
            elif source == "stooq":
                records = fetch_stooq_daily(symbol)
            else:
                raise RuntimeError(f"unknown market source {source}")
            inserted = upsert_market_bars(records)
            totals["market_bars"] += inserted
            results.append({"source": source, "ok": True, "received": len(records), "inserted": inserted})
        except Exception as exc:
            totals["errors"] += 1
            results.append({"source": source, "ok": False, "error": str(exc)[:500]})
    if include_macro:
        macro_steps = [
            ("fred", lambda: fetch_fred_series()),
            ("ecb", lambda: fetch_ecb_reference_rates()),
            ("bls-api", lambda: fetch_bls_series()),
            ("cftc-cot", lambda: fetch_cftc_gold_cot()),
            ("spdr-gld", lambda: fetch_spdr_gold_holdings()),
        ]
        for source, loader in macro_steps:
            try:
                records = loader()
                inserted = upsert_macro_values(records)
                totals["macro_observations"] += inserted
                results.append({"source": source, "ok": True, "received": len(records), "inserted": inserted})
            except Exception as exc:
                totals["errors"] += 1
                results.append({"source": source, "ok": False, "error": str(exc)[:500]})
    if include_calendar:
        calendar_steps = [
            ("biquote-calendar", lambda: fetch_biquote_calendar()),
            ("bls-calendar", lambda: fetch_bls_calendar()),
        ]
        for source, loader in calendar_steps:
            try:
                records = loader()
                inserted = upsert_economic_events(records)
                totals["economic_events"] += inserted
                results.append({"source": source, "ok": True, "received": len(records), "inserted": inserted})
            except Exception as exc:
                totals["errors"] += 1
                results.append({"source": source, "ok": False, "error": str(exc)[:500]})
    return {"totals": totals, "results": results}

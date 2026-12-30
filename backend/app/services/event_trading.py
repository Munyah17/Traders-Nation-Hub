import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from ..db import rows

PRE_RELEASE_MINUTES = 20
POST_RELEASE_DELAY_MINUTES = 2
POST_RELEASE_WINDOW_MINUTES = 35
CONFIG_LOOKAHEAD_DAYS = 60
MAX_EVENT_RISK_PERCENT = 2.0

EVENT_SPECS = [
    {"type": "nfp", "label": "Non-Farm Payrolls", "threshold": 30.0, "inverse": False, "priority": 100},
    {"type": "cpi", "label": "US CPI inflation", "threshold": 0.1, "inverse": False, "priority": 90},
    {"type": "fomc", "label": "FOMC / Fed rate decision", "threshold": 0.05, "inverse": False, "priority": 88},
    {"type": "ppi", "label": "US PPI inflation", "threshold": 0.1, "inverse": False, "priority": 70},
    {"type": "retail-sales", "label": "US retail sales", "threshold": 0.2, "inverse": False, "priority": 65},
    {"type": "gdp", "label": "US GDP", "threshold": 0.2, "inverse": False, "priority": 60},
    {"type": "unemployment", "label": "US unemployment rate", "threshold": 0.1, "inverse": True, "priority": 55},
]

USD_QUOTE_OR_METAL_PREFIXES = ("XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "AUDUSD", "NZDUSD")
USD_BASE_PREFIXES = ("USDJPY", "USDCAD", "USDCHF")


def parse_timestamp(value: str) -> datetime:
    text = str(value or "").strip()
    if not text:
        return datetime.min.replace(tzinfo=timezone.utc)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso_z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def csv_safe(value: Any, limit: int = 80) -> str:
    text = str(value or "").replace(",", " ").replace("\n", " ").replace("|", " ").replace('"', "'").strip()
    return re.sub(r"\s+", " ", text)[:limit]


def normalized_title(title: str) -> str:
    return re.sub(r"\s+", " ", str(title or "").lower().replace("-", " ")).strip()


def classify_event(event: dict) -> dict | None:
    if str(event.get("currency", "")).upper() != "USD":
        return None
    if str(event.get("importance", "")).lower() != "high":
        return None
    title = normalized_title(event.get("title", ""))
    event_type = ""
    if title in {"nonfarm payrolls", "us nonfarm payrolls", "non farm payrolls"}:
        event_type = "nfp"
    elif "nonfarm payrolls" in title and not any(term in title for term in ("private", "adp", "productivity")):
        event_type = "nfp"
    elif "fomc" in title or "federal funds rate" in title or "fed interest rate" in title:
        event_type = "fomc"
    elif title.startswith("cpi") or "consumer price index" in title:
        event_type = "cpi"
    elif title.startswith("ppi") or "producer price index" in title:
        event_type = "ppi"
    elif "retail sales" in title:
        event_type = "retail-sales"
    elif "gdp" in title or "gross domestic product" in title:
        event_type = "gdp"
    elif title == "unemployment rate" or title.startswith("us unemployment rate"):
        event_type = "unemployment"
    if not event_type:
        return None
    if event_type == "fomc" and "press conference" in title:
        return None
    if event_type == "gdp" and "gdp sales" in title:
        return None
    if event_type in {"cpi", "ppi"}:
        # Some calendars publish CPI/PPI as an index level beside the percentage
        # rates. Index-level surprises are not comparable to percentage thresholds.
        magnitude_values = [numeric(event.get(field)) for field in ("actual", "forecast", "previous")]
        if any(value is not None and abs(value) > 50 for value in magnitude_values):
            return None
    spec = next((item for item in EVENT_SPECS if item["type"] == event_type), None)
    if not spec:
        return None
    return dict(spec)


def event_windows(event: dict) -> dict:
    release = parse_timestamp(event.get("timestamp", ""))
    pre_start = release - timedelta(minutes=PRE_RELEASE_MINUTES)
    active_start = release + timedelta(minutes=POST_RELEASE_DELAY_MINUTES)
    end = release + timedelta(minutes=POST_RELEASE_WINDOW_MINUTES)
    return {
        "release": release,
        "pre_start": pre_start,
        "active_start": active_start,
        "end": end,
    }


def event_phase(event: dict, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    windows = event_windows(event)
    if now < windows["pre_start"]:
        return "upcoming"
    if now < windows["active_start"]:
        return "pre-release-blackout"
    if now <= windows["end"]:
        return "post-release-window"
    return "expired"


def canonical_symbol(symbol: str) -> str:
    text = "".join(char for char in str(symbol or "").upper() if char.isalpha())
    if text.startswith("GOLD"):
        return "XAUUSD"
    for prefix in USD_QUOTE_OR_METAL_PREFIXES + USD_BASE_PREFIXES:
        if text.startswith(prefix):
            return prefix
    return text[:6]


def usd_sensitive_symbol(symbol: str) -> bool:
    canonical = canonical_symbol(symbol)
    return canonical in USD_QUOTE_OR_METAL_PREFIXES or canonical in USD_BASE_PREFIXES


def direction_for_symbol(symbol: str, usd_bias: str) -> str:
    canonical = canonical_symbol(symbol)
    if usd_bias not in {"strong", "weak"}:
        return "neutral"
    if canonical in USD_BASE_PREFIXES:
        return "buy" if usd_bias == "strong" else "sell"
    if canonical in USD_QUOTE_OR_METAL_PREFIXES:
        return "sell" if usd_bias == "strong" else "buy"
    return "neutral"


def numeric(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def usd_bias(event: dict, spec: dict | None = None) -> dict:
    spec = spec or classify_event(event)
    actual = numeric(event.get("actual"))
    forecast = numeric(event.get("forecast"))
    result = {
        "bias": "neutral",
        "surprise": None,
        "threshold": spec.get("threshold") if spec else None,
        "reason": "actual or forecast is unavailable",
    }
    if not spec or actual is None or forecast is None:
        return result
    surprise = actual - forecast
    result["surprise"] = surprise
    threshold = float(spec["threshold"])
    if abs(surprise) < threshold:
        result["reason"] = f"surprise {surprise:+.4g} is below the {threshold:g} activation threshold"
        return result
    positive_usd = surprise > 0
    if spec.get("inverse"):
        positive_usd = not positive_usd
    result["bias"] = "strong" if positive_usd else "weak"
    result["reason"] = (
        f"actual {actual:g} versus forecast {forecast:g} gives surprise {surprise:+.4g}; "
        f"this is treated as USD-{result['bias']} for {spec['label']}"
    )
    return result


def parse_bot_symbols(bot: dict) -> list[str]:
    try:
        values = json.loads(bot.get("symbols") or "[]")
    except (TypeError, ValueError):
        values = []
    return [str(item).strip() for item in values if str(item).strip()]


def affected_bot_symbols(bot: dict) -> list[str]:
    from .synthetic_instruments import is_synthetic_symbol

    return [
        symbol for symbol in parse_bot_symbols(bot)
        if usd_sensitive_symbol(symbol) and not is_synthetic_symbol(symbol)
    ]


def approval_for_event(bot_id: int, event: dict) -> dict | None:
    found = rows(
        """
        SELECT * FROM volatile_event_approvals
        WHERE bot_id=? AND event_source=? AND event_id=?
        ORDER BY id DESC LIMIT 1
        """,
        (bot_id, event.get("source", ""), event.get("event_id", "")),
    )
    return found[0] if found else None


def eligible_event_for_bot(bot: dict, event: dict) -> dict | None:
    if not classify_event(event):
        return None
    affected = affected_bot_symbols(bot)
    if not affected:
        return None
    approval = approval_for_event(int(bot["id"]), event)
    if approval and (not approval.get("approved") or approval.get("revoked_at")):
        return None
    configured = bool(bot.get("volatile_events_enabled"))
    if not configured and not approval:
        return None
    source = "approval" if approval else "configuration"
    approved_canonical = canonical_symbol((approval or {}).get("symbol", ""))
    approved_symbols = [symbol for symbol in affected if canonical_symbol(symbol) == approved_canonical]
    eligible_symbols = approved_symbols if approval and approved_symbols else affected
    risk_percent = float((approval or {}).get("risk_percent") or bot.get("volatile_event_risk_percent") or 2.0)
    max_spread = int((approval or {}).get("max_spread_points") or bot.get("volatile_event_max_spread_points") or 250)
    max_positions = int((approval or {}).get("max_positions") or bot.get("volatile_event_max_positions") or 1)
    return {
        "source": source,
        "approval": approval,
        "affected_symbols": affected,
        "eligible_symbols": eligible_symbols,
        "risk_percent": min(MAX_EVENT_RISK_PERCENT, risk_percent),
        "max_spread_points": min(int(bot.get("max_spread_points") or 350), max_spread),
        "max_positions": max(1, min(int(bot.get("max_positions") or 1), max_positions, 1)),
    }


def event_variant_rank(event: dict) -> int:
    """Prefer the most decision-useful variant when several rows describe one release."""
    title = normalized_title(event.get("title", ""))
    if title in {"nonfarm payrolls", "us nonfarm payrolls", "non farm payrolls", "unemployment rate", "fed interest rate decision"}:
        return 4
    if "core" in title:
        return 2
    if "m/m" in title or "mom" in title or "q/q" in title or "qoq" in title:
        return 4
    if title.startswith("retail sales"):
        return 3
    if "y/y" in title or "yoy" in title:
        return 1
    return 0


def candidate_event_for_bot(bot: dict, now: datetime | None = None) -> tuple[dict, dict] | None:
    now = now or datetime.now(timezone.utc)
    start = iso_z(now - timedelta(hours=2))
    end = iso_z(now + timedelta(days=CONFIG_LOOKAHEAD_DAYS))
    events = rows(
        """
        SELECT * FROM economic_events
        WHERE timestamp>=? AND timestamp<=? AND currency='USD' AND lower(importance)='high'
        ORDER BY timestamp ASC
        """,
        (start, end),
    )
    candidates = []
    for event in events:
        eligibility = eligible_event_for_bot(bot, event)
        if not eligibility:
            continue
        if now > event_windows(event)["end"]:
            continue
        spec = classify_event(event) or {}
        candidates.append((event, eligibility, int(spec.get("priority", 0)), event_variant_rank(event)))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (event_windows(item[0])["release"], -item[2], -item[3]))
    return candidates[0][0], candidates[0][1]


def event_control_key(event: dict) -> str:
    return hashlib.sha1(f"{event.get('source')}:{event.get('event_id')}".encode()).hexdigest()[:16]


def build_event_control(bot: dict, now: datetime | None = None) -> dict:
    result = {
        "event_mode": "off",
        "event_key": "",
        "event_title": "",
        "event_type": "",
        "event_pre_start_utc": 0,
        "event_release_utc": 0,
        "event_active_start_utc": 0,
        "event_end_utc": 0,
        "event_usd_bias": "neutral",
        "event_risk_percent": 0.0,
        "event_max_spread_points": 0,
        "event_max_positions": 0,
        "event_symbols": "",
        "event_source": "",
    }
    selected = candidate_event_for_bot(bot, now)
    if not selected:
        return result
    event, eligibility = selected
    spec = classify_event(event) or {}
    windows = event_windows(event)
    key = event_control_key(event)
    result.update({
        "event_mode": "armed",
        "event_key": key,
        "event_title": csv_safe(event.get("title", ""), 80),
        "event_type": spec.get("type", ""),
        "event_pre_start_utc": int(windows["pre_start"].timestamp()),
        "event_release_utc": int(windows["release"].timestamp()),
        "event_active_start_utc": int(windows["active_start"].timestamp()),
        "event_end_utc": int(windows["end"].timestamp()),
        "event_usd_bias": usd_bias(event, spec)["bias"],
        "event_risk_percent": round(float(eligibility["risk_percent"]), 2),
        "event_max_spread_points": int(eligibility["max_spread_points"]),
        "event_max_positions": int(eligibility["max_positions"]),
        "event_symbols": "|".join(eligibility["eligible_symbols"])[:160],
        "event_source": eligibility["source"],
    })
    return result


def market_snapshot(symbol: str) -> dict:
    canonical = canonical_symbol(symbol)
    for source in ("biquote", "yahoo"):
        bars = rows(
            """
            SELECT timestamp,open,high,low,close FROM market_bars
            WHERE source=? AND symbol=? AND timeframe='M15'
            ORDER BY timestamp DESC LIMIT 120
            """,
            (source, canonical),
        )
        if len(bars) >= 20:
            break
    else:
        bars = []
    if len(bars) < 20:
        return {"available": False, "summary": "no stored M15 market snapshot is available for this symbol"}
    bars.reverse()
    closes = [float(item["close"]) for item in bars]
    ranges = [float(item["high"]) - float(item["low"]) for item in bars]
    recent_range = sum(ranges[-14:]) / min(14, len(ranges))
    baseline = sum(ranges[-60:]) / min(60, len(ranges))
    move_4h = closes[-1] - closes[-17] if len(closes) > 17 else 0.0
    volatility_ratio = recent_range / baseline if baseline > 0 else 1.0
    latest_timestamp = bars[-1]["timestamp"]
    age_hours = max(0.0, (datetime.now(timezone.utc) - parse_timestamp(latest_timestamp)).total_seconds() / 3600.0)
    return {
        "available": True,
        "source": source,
        "latest_timestamp": latest_timestamp,
        "age_hours": round(age_hours, 1),
        "stale": age_hours > 80.0,
        "close": closes[-1],
        "move_4h": move_4h,
        "volatility_ratio": volatility_ratio,
        "summary": (
            f"{canonical} latest stored close {closes[-1]:.5f} from {latest_timestamp} ({age_hours:.1f}h old); "
            f"four-hour move {move_4h:+.5f}; recent range is {volatility_ratio:.2f}x its baseline ({source} M15)."
        ),
    }


def stored_m15_bars(symbol: str, start: datetime, end: datetime) -> tuple[str, list[dict]]:
    canonical = canonical_symbol(symbol)
    start_text = iso_z(start)
    end_text = iso_z(end)
    for source in ("yahoo", "biquote"):
        bars = rows(
            """
            SELECT timestamp,open,high,low,close FROM market_bars
            WHERE source=? AND symbol=? AND timeframe='M15' AND timestamp>=? AND timestamp<=?
            ORDER BY timestamp ASC
            """,
            (source, canonical, start_text, end_text),
        )
        if len(bars) >= 8:
            return source, bars
    return "", []


def measure_event_reaction(event: dict, symbol: str) -> dict:
    spec = classify_event(event)
    if not spec:
        return {"available": False, "reason": "unsupported event type"}
    release = event_windows(event)["release"]
    source, bars = stored_m15_bars(symbol, release - timedelta(hours=2), release + timedelta(hours=2, minutes=15))
    if len(bars) < 8:
        return {"available": False, "reason": "insufficient stored M15 bars around the release"}
    pre = [bar for bar in bars if parse_timestamp(bar["timestamp"]) < release]
    post = [bar for bar in bars if release <= parse_timestamp(bar["timestamp"]) <= release + timedelta(hours=2)]
    if len(pre) < 2 or len(post) < 4:
        return {"available": False, "reason": "insufficient pre/post-release bars around the release"}
    pre_close = float(pre[-1]["close"])
    end_close = float(post[-1]["close"])
    high = max(float(bar["high"]) for bar in post)
    low = min(float(bar["low"]) for bar in post)
    if pre_close <= 0:
        return {"available": False, "reason": "invalid pre-release close"}
    raw_end_return_pct = (end_close - pre_close) / pre_close * 100.0
    upside_pct = (high - pre_close) / pre_close * 100.0
    downside_pct = (pre_close - low) / pre_close * 100.0
    bias = usd_bias(event, spec)["bias"]
    direction = direction_for_symbol(symbol, bias)
    favorable_end_pct = raw_end_return_pct if direction == "buy" else -raw_end_return_pct if direction == "sell" else 0.0
    favorable_excursion_pct = max(0.0, upside_pct) if direction == "buy" else max(0.0, downside_pct) if direction == "sell" else 0.0
    adverse_excursion_pct = min(0.0, -downside_pct) if direction == "buy" else min(0.0, -upside_pct) if direction == "sell" else 0.0
    return {
        "available": True,
        "source": source,
        "event_timestamp": event.get("timestamp", ""),
        "title": event.get("title", ""),
        "pre_close": round(pre_close, 6),
        "end_close": round(end_close, 6),
        "bars": len(post),
        "usd_bias": bias,
        "direction": direction,
        "end_return_pct": round(raw_end_return_pct, 4),
        "range_pct": round((high - low) / pre_close * 100.0, 4),
        "favorable_end_pct": round(favorable_end_pct, 4),
        "favorable_excursion_pct": round(favorable_excursion_pct, 4),
        "adverse_excursion_pct": round(adverse_excursion_pct, 4),
        "direction_correct": direction in {"buy", "sell"} and favorable_end_pct > 0,
    }


def historical_reaction_analysis(event: dict, symbol: str, spec: dict) -> dict:
    release = event_windows(event)["release"]
    candidates = rows(
        """
        SELECT * FROM economic_events
        WHERE currency='USD' AND lower(importance)='high' AND timestamp<? AND actual IS NOT NULL AND forecast IS NOT NULL
        ORDER BY timestamp DESC LIMIT 40
        """,
        (iso_z(release),),
    )
    reactions = []
    seen_timestamps = set()
    for candidate in candidates:
        candidate_spec = classify_event(candidate)
        if not candidate_spec or candidate_spec["type"] != spec["type"]:
            continue
        if candidate.get("timestamp") in seen_timestamps:
            continue
        seen_timestamps.add(candidate.get("timestamp"))
        measured = measure_event_reaction(candidate, symbol)
        if measured.get("available") and measured.get("direction") in {"buy", "sell"}:
            reactions.append(measured)
        if len(reactions) >= 8:
            break
    if not reactions:
        return {
            "available": False,
            "samples": 0,
            "summary": "No stored historical reactions are available for this event type and symbol yet.",
            "reactions": [],
        }
    hits = sum(1 for item in reactions if item["direction_correct"])
    end_values = [float(item["favorable_end_pct"]) for item in reactions]
    range_values = [float(item["range_pct"]) for item in reactions]
    adverse_values = [float(item["adverse_excursion_pct"]) for item in reactions]
    result = {
        "available": True,
        "samples": len(reactions),
        "direction_hits": hits,
        "hit_rate": round(hits / len(reactions) * 100.0, 1),
        "median_favorable_end_pct": round(median(end_values), 4),
        "average_favorable_end_pct": round(sum(end_values) / len(end_values), 4),
        "median_range_pct": round(median(range_values), 4),
        "max_range_pct": round(max(range_values), 4),
        "median_adverse_excursion_pct": round(median(adverse_values), 4),
        "reactions": reactions[:5],
    }
    result["summary"] = (
        f"Stored reaction evidence for {len(reactions)} prior {spec['label']} release(s) on {canonical_symbol(symbol)}: "
        f"direction mapped correctly in {hits}/{len(reactions)} ({result['hit_rate']}%), median two-hour favorable return "
        f"{result['median_favorable_end_pct']:+.3f}%, median two-hour range {result['median_range_pct']:.3f}%, "
        f"median adverse excursion {result['median_adverse_excursion_pct']:.3f}%."
    )
    return result


def analyze_event(event: dict, symbol: str = "XAUUSD", include_history: bool = True) -> dict:
    spec = classify_event(event)
    if not spec:
        raise ValueError("event is not a supported high-impact USD volatile event")
    windows = event_windows(event)
    phase = event_phase(event)
    bias = usd_bias(event, spec)
    direction = direction_for_symbol(symbol, bias["bias"])
    snapshot = market_snapshot(symbol)
    actual = numeric(event.get("actual"))
    forecast = numeric(event.get("forecast"))
    previous = numeric(event.get("previous"))
    surprise = bias.get("surprise")
    history = (
        historical_reaction_analysis(event, symbol, spec)
        if include_history
        else {"available": False, "samples": 0, "summary": "Historical reaction evidence is omitted from list responses.", "reactions": []}
    )
    confidence = 0.35
    if bias["bias"] != "neutral" and surprise is not None:
        confidence = min(0.78, 0.56 + min(0.20, abs(float(surprise)) / max(float(spec["threshold"]), 0.0001) * 0.04))
    if history.get("available") and int(history.get("samples") or 0) >= 3 and float(history.get("hit_rate") or 0.0) < 50.0:
        confidence = min(confidence, 0.45)
    if phase in {"upcoming", "pre-release-blackout"} and actual is None:
        positive_effect = "weakens" if spec.get("inverse") else "supports"
        negative_effect = "supports" if spec.get("inverse") else "weakens"
        scenario_text = (
            f"Conditional plan: a positive surprise above {spec['threshold']:g} usually {positive_effect} USD, "
            f"while a negative surprise usually {negative_effect} USD. USD strength is normally bearish for XAUUSD/EURUSD and bullish for USD-base pairs; USD weakness reverses that mapping. "
            "No event direction is tradable until the actual release is published."
        )
    elif bias["bias"] == "neutral":
        scenario_text = f"The release is not tradable by the deterministic event gate: {bias['reason']}."
    else:
        scenario_text = (
            f"Release outcome: {bias['reason']}. For {canonical_symbol(symbol)}, the deterministic mapping is {direction.upper()} "
            "after spread, slippage, and closed-bar confirmation checks."
        )
    warnings = [
        "NFP and other high-impact releases can spread, gap, requote, or reverse violently; the event gate uses reduced risk rather than increased risk.",
        "The first tradable signal is delayed until after the release and still requires the EA's normal closed-bar setup, so this is a confirmation mode rather than a spike-chasing mode.",
        "Public calendar data can lag or be revised. If actual/forecast values are missing or the surprise is small, the gate remains neutral.",
    ]
    if snapshot.get("available") and snapshot.get("stale"):
        warnings.append(f"Stored market data is approximately {snapshot.get('age_hours')}h old; refresh market ingestion before relying on the snapshot.")
    if history.get("available") and int(history.get("samples") or 0) < 3:
        warnings.append("Historical reaction evidence has fewer than three usable samples; treat it as context, not statistical proof.")
    if not history.get("available"):
        warnings.append("Historical reaction evidence is unavailable or too thin for this event type/symbol, so approval relies mainly on scenario logic and current market context.")
    explanation = " ".join([
        f"{spec['label']} is classified as a high-impact USD event at {iso_z(windows['release'])}.",
        scenario_text,
        snapshot.get("summary", ""),
        history.get("summary", "") if history.get("available") else "",
    ]).strip()
    return {
        "event_type": spec["type"],
        "event_label": spec["label"],
        "title": event.get("title", ""),
        "timestamp": event.get("timestamp", ""),
        "phase": phase,
        "windows": {key: iso_z(value) for key, value in windows.items()},
        "actual": actual,
        "forecast": forecast,
        "previous": previous,
        "surprise": surprise,
        "threshold": spec["threshold"],
        "usd_bias": bias["bias"],
        "symbol": canonical_symbol(symbol),
        "symbol_direction": direction,
        "confidence": round(confidence, 2),
        "tradable": phase == "post-release-window" and direction in {"buy", "sell"},
        "market_snapshot": snapshot,
        "historical_reactions": history,
        "explanation": explanation,
        "warnings": warnings,
    }


def public_event(event: dict) -> dict:
    spec = classify_event(event)
    if not spec:
        return {}
    analysis = analyze_event(event, "XAUUSD", include_history=False)
    return {
        "source": event.get("source", ""),
        "event_id": event.get("event_id", ""),
        "timestamp": event.get("timestamp", ""),
        "title": event.get("title", ""),
        "country": event.get("country", ""),
        "currency": event.get("currency", ""),
        "importance": event.get("importance", ""),
        "actual": event.get("actual"),
        "forecast": event.get("forecast"),
        "previous": event.get("previous"),
        "event_type": spec["type"],
        "event_label": spec["label"],
        "priority": spec["priority"],
        "phase": analysis["phase"],
        "windows": analysis["windows"],
        "usd_bias": analysis["usd_bias"],
        "tradable_now": analysis["tradable"],
        "summary": analysis["explanation"],
    }


def list_volatile_events(days_back: int = 7, days_forward: int = 45) -> list[dict]:
    now = datetime.now(timezone.utc)
    start = iso_z(now - timedelta(days=max(0, days_back)))
    end = iso_z(now + timedelta(days=max(1, days_forward)))
    events = rows(
        """
        SELECT * FROM economic_events
        WHERE timestamp>=? AND timestamp<=? AND currency='USD' AND lower(importance)='high'
        ORDER BY timestamp ASC
        """,
        (start, end),
    )
    best_variants = {}
    for event in events:
        spec = classify_event(event)
        if not spec:
            continue
        key = (event.get("timestamp", ""), spec["type"])
        rank = event_variant_rank(event)
        if key not in best_variants or rank > best_variants[key][0]:
            best_variants[key] = (rank, event)
    deduped = sorted((item[1] for item in best_variants.values()), key=lambda item: item.get("timestamp", ""))
    return [item for item in (public_event(event) for event in deduped) if item]


MT5_DEAL_TIME_FORMAT = "%Y.%m.%d %H:%M:%S"
EVENT_TRADE_TAG = "|EV"


def parse_mt5_time(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, MT5_DEAL_TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def compute_event_outcomes() -> dict:
    """Attribute real closed/open trades to approved volatile events.

    Primary attribution: the EA tags event-window entries with "|EV" in the
    order comment, which survives into the deal history. Secondary inference:
    entries inside the event's active window on a USD-sensitive symbol.
    Deal timestamps are terminal server time, so window inference is
    approximate; tagged attribution is exact regardless of server offset.
    """
    from .trade_analytics import trades_overview

    overview = trades_overview()
    approvals = rows(
        """
        SELECT * FROM volatile_event_approvals
        WHERE approved=1 AND revoked_at IS NULL
        ORDER BY event_timestamp DESC
        """
    )
    result = {
        "available": bool(overview.get("available")),
        "events": [],
        "totals": {"events_with_trades": 0, "tagged_trades": 0, "net_profit": 0.0, "wins": 0, "losses": 0},
        "note": "",
    }
    if not overview.get("available"):
        result["note"] = "No trades report yet. Outcomes appear once the EA reports account history from a running terminal."
        return result
    if not approvals:
        result["note"] = "No approved events yet. Approve an event in the Event Trading tab to begin measuring event outcomes."
        return result

    trips = overview.get("round_trips", [])
    for trip in trips:
        trip["_open_dt"] = parse_mt5_time(trip.get("open_time", ""))
        trip["_comment"] = str(trip.get("comment") or "")

    def summarize(group):
        closed = [t for t in group if t.get("closed")]
        net = sum(float(t.get("profit") or 0) for t in group)
        return {
            "trades": len(group),
            "closed": len(closed),
            "net_profit": round(net, 2),
            "wins": len([t for t in closed if float(t.get("profit") or 0) > 0]),
            "losses": len([t for t in closed if float(t.get("profit") or 0) < 0]),
            "entries": [
                {
                    "position_id": t["position_id"],
                    "symbol": t.get("symbol", ""),
                    "direction": t.get("direction", ""),
                    "volume": t.get("volume"),
                    "open_time": t.get("open_time", ""),
                    "close_time": t.get("close_time", ""),
                    "profit": t.get("profit"),
                    "closed": bool(t.get("closed")),
                }
                for t in sorted(group, key=lambda item: item.get("open_time", ""))
            ],
        }

    contexts = []
    for approval in approvals:
        event = {
            "source": approval.get("event_source", ""),
            "event_id": approval.get("event_id", ""),
            "timestamp": approval.get("event_timestamp", ""),
            "title": approval.get("event_title", ""),
        }
        spec = classify_event(event) or {}
        contexts.append({
            "approval": approval,
            "event": event,
            "spec": spec,
            "windows": event_windows(event),
            "symbol": canonical_symbol(approval.get("symbol", "")),
            "exact_tag": EVENT_TRADE_TAG + event_control_key(event)[:6],
            "priority": int(spec.get("priority", 0)),
        })
    attributed = {index: {"tagged": [], "inferred": []} for index in range(len(contexts))}

    def best_context(indices: list[int]) -> int | None:
        if not indices:
            return None
        return max(indices, key=lambda index: (contexts[index]["priority"], contexts[index]["event"].get("timestamp", "")))

    for trip in trips:
        trip_symbol = canonical_symbol(trip.get("symbol", ""))
        exact_indices = []
        legacy_indices = []
        inferred_indices = []
        for index, context in enumerate(contexts):
            symbol = context["symbol"]
            symbol_match = not symbol or trip_symbol == symbol
            if not symbol_match:
                continue
            if context["exact_tag"] in trip["_comment"]:
                exact_indices.append(index)
                continue
            if trip["_open_dt"] is None:
                continue
            windows = context["windows"]
            in_window = windows["active_start"] <= trip["_open_dt"] <= windows["end"]
            near_window = windows["pre_start"] - timedelta(hours=3) <= trip["_open_dt"] <= windows["end"] + timedelta(hours=3)
            if EVENT_TRADE_TAG in trip["_comment"] and near_window:
                legacy_indices.append(index)
            elif in_window and usd_sensitive_symbol(trip.get("symbol", "")):
                inferred_indices.append(index)
        exact_index = best_context(exact_indices)
        legacy_index = best_context(legacy_indices)
        inferred_index = best_context(inferred_indices)
        if exact_index is not None:
            attributed[exact_index]["tagged"].append(trip)
        elif legacy_index is not None:
            attributed[legacy_index]["tagged"].append(trip)
        elif inferred_index is not None:
            attributed[inferred_index]["inferred"].append(trip)

    events_out = []
    for index, context in enumerate(contexts):
        approval = context["approval"]
        spec = context["spec"]
        tagged_summary = summarize(attributed[index]["tagged"])
        inferred_summary = summarize(attributed[index]["inferred"])
        net = tagged_summary["net_profit"] + inferred_summary["net_profit"]
        events_out.append({
            "event_source": approval.get("event_source", ""),
            "event_id": approval.get("event_id", ""),
            "event_title": approval.get("event_title", ""),
            "event_type": spec.get("type", ""),
            "event_label": spec.get("label", approval.get("event_title", "")),
            "event_timestamp": approval.get("event_timestamp", ""),
            "symbol": context["symbol"],
            "risk_percent": approval.get("risk_percent"),
            "approved_at": approval.get("approved_at", ""),
            "tagged": tagged_summary,
            "window_inferred": inferred_summary,
            "net_profit": round(net, 2),
        })
        total_trades = tagged_summary["trades"] + inferred_summary["trades"]
        if total_trades:
            result["totals"]["events_with_trades"] += 1
            result["totals"]["tagged_trades"] += tagged_summary["trades"]
            result["totals"]["net_profit"] = round(result["totals"]["net_profit"] + net, 2)
            result["totals"]["wins"] += tagged_summary["wins"] + inferred_summary["wins"]
            result["totals"]["losses"] += tagged_summary["losses"] + inferred_summary["losses"]

    events_out.sort(key=lambda item: item["event_timestamp"], reverse=True)
    result["events"] = events_out
    if not result["totals"]["events_with_trades"]:
        result["note"] = "Approved events exist, but no attributed trades yet. Event-window entries are tagged with |EV plus an event key by the current EA build; untagged trades are inferred by time window (approximate, terminal server time) and overlapping releases are attributed only to the highest-priority event."
    return result

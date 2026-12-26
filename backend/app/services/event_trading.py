import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import rows

PRE_RELEASE_MINUTES = 20
POST_RELEASE_DELAY_MINUTES = 2
POST_RELEASE_WINDOW_MINUTES = 35
CONFIG_LOOKAHEAD_DAYS = 60
MAX_EVENT_RISK_PERCENT = 0.50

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
    return [symbol for symbol in parse_bot_symbols(bot) if usd_sensitive_symbol(symbol)]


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
    risk_percent = float((approval or {}).get("risk_percent") or bot.get("volatile_event_risk_percent") or 0.25)
    max_spread = int((approval or {}).get("max_spread_points") or bot.get("volatile_event_max_spread_points") or 250)
    max_positions = int((approval or {}).get("max_positions") or bot.get("volatile_event_max_positions") or 1)
    return {
        "source": source,
        "approval": approval,
        "affected_symbols": affected,
        "eligible_symbols": eligible_symbols,
        "risk_percent": min(MAX_EVENT_RISK_PERCENT, float(bot.get("max_risk_percent") or MAX_EVENT_RISK_PERCENT), risk_percent),
        "max_spread_points": min(int(bot.get("max_spread_points") or 350), max_spread),
        "max_positions": max(1, min(int(bot.get("max_positions") or 1), max_positions, 1)),
    }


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
        candidates.append((event, eligibility, int(spec.get("priority", 0))))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (event_windows(item[0])["release"], -item[2]))
    return candidates[0][0], candidates[0][1]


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
    key = hashlib.sha1(f"{event.get('source')}:{event.get('event_id')}".encode()).hexdigest()[:16]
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
    return {
        "available": True,
        "source": source,
        "latest_timestamp": bars[-1]["timestamp"],
        "close": closes[-1],
        "move_4h": move_4h,
        "volatility_ratio": volatility_ratio,
        "summary": (
            f"{canonical} latest stored close {closes[-1]:.5f}; four-hour move {move_4h:+.5f}; "
            f"recent range is {volatility_ratio:.2f}x its baseline ({source} M15)."
        ),
    }


def analyze_event(event: dict, symbol: str = "XAUUSD") -> dict:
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
    confidence = 0.35
    if bias["bias"] != "neutral" and surprise is not None:
        confidence = min(0.78, 0.56 + min(0.20, abs(float(surprise)) / max(float(spec["threshold"]), 0.0001) * 0.04))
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
    explanation = " ".join([
        f"{spec['label']} is classified as a high-impact USD event at {iso_z(windows['release'])}.",
        scenario_text,
        snapshot.get("summary", ""),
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
        "explanation": explanation,
        "warnings": warnings,
    }


def public_event(event: dict) -> dict:
    spec = classify_event(event)
    if not spec:
        return {}
    analysis = analyze_event(event, "XAUUSD")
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
    return [item for item in (public_event(event) for event in events) if item]

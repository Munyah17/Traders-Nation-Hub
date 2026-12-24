import json
import os
import urllib.error
import urllib.request
from typing import Any

HIGH_IMPACT_TERMS = {
    "fomc": 0.0,
    "cpi": 0.0,
    "nfp": 0.0,
    "nonfarm": 0.0,
    "interest rate": 0.2,
    "central bank": 0.3,
    "war": 0.2,
    "emergency": 0.0,
    "crash": 0.0,
}
RISK_OFF_TERMS = {"inflation", "recession", "default", "crisis", "geopolitical", "tariff", "sanction"}
RISK_ON_TERMS = {"growth", "rate cut", "stimulus", "peace", "strong earnings", "liquidity"}


def deterministic_decision(symbol: str, timeframe: str, context: str) -> dict[str, Any]:
    text = context.lower()
    matched_high = [term for term in HIGH_IMPACT_TERMS if term in text]
    risk_off = sum(1 for term in RISK_OFF_TERMS if term in text)
    risk_on = sum(1 for term in RISK_ON_TERMS if term in text)
    if matched_high:
        multiplier = min(HIGH_IMPACT_TERMS[term] for term in matched_high)
        action = "block" if multiplier == 0 else "reduce-risk"
        confidence = 0.72
    elif risk_off > risk_on:
        multiplier = 0.5
        action = "reduce-risk"
        confidence = 0.58
    elif risk_on > risk_off:
        multiplier = 0.85
        action = "allow"
        confidence = 0.55
    else:
        multiplier = 0.75
        action = "allow-cautious"
        confidence = 0.5
    rationale = (
        f"Embedded decision engine evaluated public context for {symbol} {timeframe}. "
        f"high_impact={matched_high or 'none'}; risk_off_terms={risk_off}; risk_on_terms={risk_on}. "
        "This is a guardrail decision, not a profit prediction."
    )
    return {
        "mode": "embedded-rules",
        "action": action,
        "confidence": confidence,
        "risk_multiplier": multiplier,
        "ai_bias": "neutral",
        "news_block": multiplier == 0,
        "rationale": rationale,
    }


def openai_compatible_decision(symbol: str, timeframe: str, context: str) -> dict[str, Any] | None:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    model = os.environ.get("AI_MODEL", "").strip()
    if not api_key or not model:
        return None
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    system = (
        "You are a trading risk governor. Return only JSON with keys action, confidence, "
        "risk_multiplier, ai_bias, news_block, rationale. Never claim certainty or guaranteed profit. "
        "risk_multiplier must be between 0 and 1; ai_bias must be neutral, long_only, short_only, or blocked."
    )
    user = (
        f"Symbol: {symbol}\nTimeframe: {timeframe}\nPublic context/news/economic notes:\n{context or 'No extra context supplied.'}\n"
        "Decide whether automated trading should be allowed, reduced, or blocked right now."
    )
    request = urllib.request.Request(
        base_url + "/chat/completions",
        data=json.dumps({
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode())
        content = payload["choices"][0]["message"]["content"]
        parsed = json.loads(content)
    except (OSError, urllib.error.URLError, KeyError, ValueError, IndexError):
        return None
    multiplier = max(0.0, min(1.0, float(parsed.get("risk_multiplier", 0.5))))
    bias = str(parsed.get("ai_bias", "neutral"))
    if bias not in {"neutral", "long_only", "short_only", "blocked"}:
        bias = "neutral"
    return {
        "mode": "openai-compatible",
        "action": str(parsed.get("action", "allow-cautious"))[:40],
        "confidence": max(0.0, min(1.0, float(parsed.get("confidence", 0.5)))),
        "risk_multiplier": multiplier,
        "ai_bias": bias,
        "news_block": bool(parsed.get("news_block", multiplier == 0)),
        "rationale": str(parsed.get("rationale", "External AI returned no rationale."))[:2000],
    }


def analyze(symbol: str, timeframe: str, context: str) -> dict[str, Any]:
    external = openai_compatible_decision(symbol, timeframe, context)
    if external:
        return external
    return deterministic_decision(symbol, timeframe, context)

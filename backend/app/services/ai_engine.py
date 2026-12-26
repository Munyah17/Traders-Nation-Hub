import json
from typing import Any

from .ai_providers import AIProviderError, complete_chat, resolve_provider_config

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

VALID_ACTIONS = {"allow", "allow-cautious", "reduce-risk", "block"}
VALID_BIASES = {"neutral", "long_only", "short_only", "blocked"}

SYSTEM_PROMPT = (
    "You are a trading risk governor for an automated system. Return only JSON with keys: "
    "action, confidence, risk_multiplier, ai_bias, news_block, rationale. "
    "action must be one of allow, allow-cautious, reduce-risk, block. "
    "risk_multiplier must be a number between 0 and 1. "
    "confidence must be a number between 0 and 1. "
    "ai_bias must be one of neutral, long_only, short_only, blocked. "
    "news_block must be true or false. "
    "Never claim certainty or guaranteed profit. Numerical risk enforcement happens outside your control."
)


class DecisionRejected(ValueError):
    pass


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


def extract_json_object(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        lines = [line for line in lines if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise DecisionRejected("response contained no JSON object")
        try:
            parsed = json.loads(text[start : end + 1])
        except ValueError as exc:
            raise DecisionRejected(f"response JSON did not parse: {exc}") from exc
    if not isinstance(parsed, dict):
        raise DecisionRejected("response JSON was not an object")
    return parsed


def validate_decision(parsed: dict) -> tuple[dict[str, Any], list[str]]:
    corrections = []
    action = str(parsed.get("action", "")).strip().lower()
    if action not in VALID_ACTIONS:
        raise DecisionRejected(f"invalid action {action!r}")
    raw_multiplier = parsed.get("risk_multiplier")
    try:
        multiplier = float(raw_multiplier)
    except (TypeError, ValueError) as exc:
        raise DecisionRejected("risk_multiplier missing or not numeric") from exc
    if multiplier < 0.0 or multiplier > 1.0:
        corrections.append(f"risk_multiplier {multiplier} clamped to [0,1]")
        multiplier = max(0.0, min(1.0, multiplier))
    try:
        confidence = float(parsed.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
        corrections.append("confidence not numeric; defaulted to 0.5")
    confidence = max(0.0, min(1.0, confidence))
    bias = str(parsed.get("ai_bias", "neutral")).strip().lower()
    if bias not in VALID_BIASES:
        corrections.append(f"ai_bias {bias!r} corrected to neutral")
        bias = "neutral"
    news_block = parsed.get("news_block")
    if not isinstance(news_block, bool):
        news_block = multiplier == 0.0
        corrections.append("news_block missing or non-boolean; derived from risk_multiplier")
    rationale = str(parsed.get("rationale", "External AI returned no rationale."))[:2000]
    if action == "block" and multiplier > 0.0:
        multiplier = 0.0
        corrections.append("action block forces risk_multiplier to 0")
    decision = {
        "action": action,
        "confidence": confidence,
        "risk_multiplier": multiplier,
        "ai_bias": bias,
        "news_block": news_block,
        "rationale": rationale,
    }
    return decision, corrections


def build_user_prompt(symbol: str, timeframe: str, context: str) -> str:
    return (
        f"Symbol: {symbol}\nTimeframe: {timeframe}\n"
        f"Public context/news/economic notes:\n{context or 'No extra context supplied.'}\n"
        "Decide whether automated trading should be allowed, reduced, or blocked right now."
    )


def external_decision(symbol: str, timeframe: str, context: str) -> dict[str, Any] | None:
    config = resolve_provider_config()
    if not config:
        return None
    try:
        raw = complete_chat(config, SYSTEM_PROMPT, build_user_prompt(symbol, timeframe, context))
        parsed = extract_json_object(raw)
        decision, corrections = validate_decision(parsed)
    except (AIProviderError, DecisionRejected) as exc:
        fallback = deterministic_decision(symbol, timeframe, context)
        fallback["fallback"] = True
        fallback["fallback_reason"] = f"{config.provider}/{config.model}: {exc}"[:400]
        fallback["provider"] = config.provider
        fallback["model"] = config.model
        return fallback
    decision["mode"] = "external-ai"
    decision["provider"] = config.provider
    decision["model"] = config.model
    decision["fallback"] = False
    if corrections:
        decision["corrections"] = corrections
    return decision


def analyze(symbol: str, timeframe: str, context: str) -> dict[str, Any]:
    external = external_decision(symbol, timeframe, context)
    if external:
        return external
    decision = deterministic_decision(symbol, timeframe, context)
    decision["fallback"] = False
    decision["provider"] = ""
    decision["model"] = ""
    return decision

"""Deriv and Weltrade SyntX synthetic-instrument identification.

Synthetic indices are provider-generated price series (RNG/algorithm-driven),
not real markets: they trade 24/7, carry provider-set spreads, and are
unaffected by economic-calendar events. Classification is name-based from the
MT5 symbol/description/path; nothing here assumes availability - availability
must be verified against the connected account's symbol list first.

Family references (accessed 2026-12-30):
- https://deriv.com/markets/synthetic/
- https://www.weltrade.com/trading/syntx-instruments/
- https://help.weltrade.com/en/articles/15588064-syntx-indices-complete-guide
"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SyntheticInfo:
    provider: str          # 'deriv' | 'weltrade' | 'other'
    family: str            # canonical family key
    family_label: str      # display name
    spike_driven: bool     # sharp jumps dominate the price path
    needs_sub_bar_resolution: bool  # OHLC under-resolves; want M1/tick data
    fixed_step: bool       # fixed increment moves (near-constant jump size)
    directional_bias: str  # 'up' | 'down' | '' structural drift direction
    note: str = ""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


# family key -> (family_label, spike_driven, needs_sub_bar, fixed_step, bias, note)
DERIV_FAMILIES = {
    "volatility": ("Volatility Index", False, False, False, "", "constant target volatility; cleanest family for statistical characterization"),
    "volatility_hf": ("Volatility (1s) Index", False, True, False, "", "one-second tick cadence; higher-frequency sibling of the standard volatility index"),
    "boom": ("Boom Index", True, True, False, "up", "gradual drift with upward spikes on an average tick cadence"),
    "crash": ("Crash Index", True, True, False, "down", "gradual drift with downward spikes on an average tick cadence"),
    "jump": ("Jump Index", True, True, False, "", "symmetric jumps averaging ~30x baseline volatility every ~20 minutes"),
    "step": ("Step Index", False, False, True, "", "fixed 0.1-0.5 step per tick; expected to be near-unmodelable as a directional edge"),
    "multi_step": ("Multi Step Index", False, False, True, "", "mostly 0.1 steps with less frequent larger steps"),
    "skew_step": ("Skew Step Index", False, True, True, "", "asymmetric step sizes and probabilities; 80-90% small, 10-20% sharp"),
    "range_break": ("Range Break Index", True, True, False, "", "ranging market with boundary breaks every ~100-200 boundary hits"),
    "dex": ("DEX Index", True, True, False, "", "spikes or drops every ~10-25 minutes on average"),
    "drift_switch": ("Drift Switch Index", False, False, False, "", "switches between bullish, bearish, and sideways regimes ~10-30 minutes"),
    "volatility_switch": ("Volatility Switch Index", False, False, False, "", "volatility level (10/50/100%) switches every ~5-60 minutes"),
    "hybrid": ("Hybrid Index", True, True, False, "", "crash/boom-style behavior with a ~20% volatility boost"),
    "trek": ("Trek Index", False, False, False, "up", "small moves with skew toward larger moves in the named direction"),
    "daily_reset": ("Daily Reset Index", False, False, False, "", "bull/bear trend that resets to a baseline each day"),
    "basket": ("Currency Basket", False, False, False, "", "synthetic currency basket; still provider-generated, not a real FX feed"),
}

WELTRADE_FAMILIES = {
    "fx_vol": ("FX Vol.", False, False, False, "", "fixed yearly volatility 20-99%; Weltrade's plain volatility series"),
    "sfx_vol": ("SFX Vol.", True, True, False, "", "FX Vol. plus a price spike roughly every 30 minutes"),
    "painx": ("PainX", True, True, False, "up", "continuous up drift with sudden drops every ~400-1200 ticks; buy-side instrument"),
    "gainx": ("GainX", True, True, False, "down", "continuous down drift with sudden jumps every ~400-1200 ticks; sell-side instrument"),
    "flipx": ("FlipX", False, False, True, "", "50/50 direction flip per step at a fixed step size"),
    "switchx": ("SwitchX", False, False, False, "", "regime-switching variant"),
}

_DERIV_PATTERNS = [
    (re.compile(r"\bvolatility\s+\d+\s+1s\b|\bvolatility\s+hf\b"), "volatility_hf"),
    (re.compile(r"\bvolatility\s+switch\b"), "volatility_switch"),
    (re.compile(r"\bvolatility\s+\d+"), "volatility"),
    (re.compile(r"\bboom\s*\d*\b"), "boom"),
    (re.compile(r"\bcrash\s*\d*\b"), "crash"),
    (re.compile(r"\bjump\s*\d*\b"), "jump"),
    (re.compile(r"\bmulti\s*step\b"), "multi_step"),
    (re.compile(r"\bskew\s*step\b"), "skew_step"),
    (re.compile(r"\bstep\s*(index)?\s*\d*\b"), "step"),
    (re.compile(r"\brange\s*break\b"), "range_break"),
    (re.compile(r"\bdex\s*\d+\b"), "dex"),
    (re.compile(r"\bdrift\s*switch\b"), "drift_switch"),
    (re.compile(r"\bhybrid\b"), "hybrid"),
    (re.compile(r"\btrek\b"), "trek"),
    (re.compile(r"\bdaily\s*reset|bullish\s*market\s*index|bearish\s*market\s*index"), "daily_reset"),
    (re.compile(r"\b(aud|eur|gbp|usd|gold)\s*basket\b"), "basket"),
]

_WELTRADE_PATTERNS = [
    (re.compile(r"\bsfx\s*vol\b"), "sfx_vol"),
    (re.compile(r"\bfx\s*vol\b"), "fx_vol"),
    (re.compile(r"\bpainx\b"), "painx"),
    (re.compile(r"\bgainx\b"), "gainx"),
    (re.compile(r"\bflipx\b"), "flipx"),
    (re.compile(r"\bswitchx\b"), "switchx"),
]


def classify_symbol(symbol: str, description: str = "", path: str = "") -> SyntheticInfo | None:
    """Return SyntheticInfo for a synthetic-index-looking instrument, else None.

    Ordinary forex, metals, equities, futures and crypto names must not match:
    the patterns require explicit synthetic-family vocabulary.
    """
    name = _norm(symbol)
    desc = _norm(description)
    path_n = _norm(path)
    haystack = f"{name} {desc}"
    if "syntx" in haystack or "syntx" in path_n:
        provider_hint = "weltrade"
    elif "deriv" in haystack or "derived" in path_n:
        provider_hint = "deriv"
    else:
        provider_hint = ""
    for pattern, family in _WELTRADE_PATTERNS:
        if pattern.search(haystack):
            label, spike, sub_bar, fixed, bias, note = WELTRADE_FAMILIES[family]
            return SyntheticInfo("weltrade", family, label, spike, sub_bar, fixed, bias, note)
    for pattern, family in _DERIV_PATTERNS:
        if pattern.search(haystack):
            # 'Volatility 75' style names are also resold by other brokers; only
            # call it Deriv when deriv/derived context exists or the provider is unknown.
            label, spike, sub_bar, fixed, bias, note = DERIV_FAMILIES[family]
            provider = "deriv" if provider_hint != "weltrade" else "weltrade"
            return SyntheticInfo(provider, family, label, spike, sub_bar, fixed, bias, note)
    if re.search(r"\bsynthetic\b|\bsynthetic\s+index\b", haystack + " " + path_n):
        return SyntheticInfo(provider_hint or "other", "unclassified", "Synthetic (unclassified)", True, True, False, "", "synthetic-looking name with no recognized family")
    return None


def is_synthetic_symbol(symbol: str, description: str = "", path: str = "") -> bool:
    return classify_symbol(symbol, description, path) is not None


def symbols_profile(symbols: list) -> dict:
    """Annotate a bot's symbol list with provider/family metadata and notes.

    Read-only classification: it never assumes a symbol exists on the connected
    terminal. Availability must be verified against the live account.
    """
    profile = {}
    notes = []
    for raw in symbols or []:
        symbol = str(raw or "").strip()
        if not symbol:
            continue
        info = classify_symbol(symbol)
        if info is None:
            profile[symbol] = {"synthetic": False}
            continue
        entry = {
            "synthetic": True,
            "provider": info.provider,
            "family": info.family,
            "family_label": info.family_label,
            "spike_driven": info.spike_driven,
            "needs_sub_bar_resolution": info.needs_sub_bar_resolution,
            "fixed_step": info.fixed_step,
            "directional_bias": info.directional_bias,
        }
        profile[symbol] = entry
        notes.append(
            f"{symbol}: {info.family_label} ({info.provider}) - synthetic symbols are provider-generated, "
            "trade 24/7, and are exempt from economic-event gating; verify the symbol exists on the connected account."
        )
        if info.needs_sub_bar_resolution:
            notes.append(f"{symbol}: jump/spike behavior is under-resolved by OHLC bars; prefer M1 or tick data for feasibility work.")
    if notes:
        notes.append("No synthetic symbol was verified on this terminal during the 2026-12-30 audit; confirm availability before enabling a bot.")
    return {"symbols": profile, "notes": notes}

"""Stress scenarios for the portfolio check: per-symbol shocks in the shape `quant_foundation` and `live_evidence` already consume
({scenario: {symbol: return}}), built from a market move, sector moves and a stock gap (research only, no network, no database).

A scenario is an ASSUMPTION about how bad a day could be, not a forecast: the defaults below are round numbers (index down 5, 10, 20%, a sector crash,
a stock-specific gap), chosen to span a bad day to a crash, not fitted to any history. Return of a stock = beta x market + its sector's shock + the gap,
limited to -100% .. +100%. It is linear, so it is right for shares and futures and WRONG for options (gamma and vega make their loss non-linear):
an exposure of any other kind raises ValueError instead of being left out, because leaving it out would understate the loss.
Every symbol needs a beta and a sector; a missing one raises (assuming beta 1 would understate a high-beta book).
"""
from __future__ import annotations

import math
from collections.abc import Mapping

KINDS = ("EQUITY", "FUTURE")
DEFAULT_SCENARIOS: dict[str, dict] = {
    "market_down_5": {"market": -0.05},
    "market_down_10": {"market": -0.10},
    "market_down_20": {"market": -0.20},
    "sector_crash_15": {"market": -0.03, "sector_all": -0.15},
    "stock_gap_down_10": {"gap": -0.10},
}


def _shock(value, name: str) -> float:
    """The value as a float, or ValueError unless it is a finite return between -1 and 1."""
    number = float(value)
    if not math.isfinite(number) or not -1.0 <= number <= 1.0:
        raise ValueError(f"{name} must be a finite number between -1 and 1, got {value!r}")
    return number


def shocks(exposures: Mapping[str, Mapping], scenarios: Mapping[str, Mapping] | None = None) -> dict[str, dict[str, float]]:
    """{scenario: {symbol: return}}. `exposures`: {symbol: {"beta": float, "sector": str, "kind": "EQUITY"|"FUTURE"}}.
    A scenario may hold "market", "gap", "sectors" ({sector: shock}) and "sector_all" (a shock for every sector)."""
    scenarios = DEFAULT_SCENARIOS if scenarios is None else scenarios
    if not exposures:
        raise ValueError("no exposures")
    if not scenarios:
        raise ValueError("no scenarios")
    for symbol, e in exposures.items():
        if e.get("kind") not in KINDS:
            raise ValueError(f"{symbol}: kind {e.get('kind')!r} is not linear (EQUITY or FUTURE only); options need their own stress")
        if not e.get("sector"):
            raise ValueError(f"{symbol}: no sector")
        beta = e.get("beta")
        if isinstance(beta, bool) or not isinstance(beta, (int, float)) or not math.isfinite(beta):
            raise ValueError(f"{symbol}: no beta")
    out: dict[str, dict[str, float]] = {}
    for name, s in scenarios.items():
        market, gap, every = (_shock(s.get(k, 0.0), f"{name}.{k}") for k in ("market", "gap", "sector_all"))
        by_sector = {k: _shock(v, f"{name}.sectors.{k}") for k, v in (s.get("sectors") or {}).items()}
        out[str(name)] = {sym: max(-1.0, min(1.0, float(e["beta"]) * market + by_sector.get(e["sector"], 0.0) + every + gap)) for sym, e in exposures.items()}
    return out


def portfolio_pnl(weights: Mapping[str, float], shocked: Mapping[str, Mapping[str, float]]) -> dict[str, float]:
    """Portfolio return under each scenario (weights as fractions of capital; short is negative). A weight with no shock raises."""
    if not all(math.isfinite(float(w)) for w in weights.values()):
        raise ValueError("every weight must be a finite number")
    out = {}
    for name, per_symbol in shocked.items():
        missing = set(weights) - set(per_symbol)
        if missing:
            raise ValueError(f"{name}: no shock for {sorted(missing)}")
        out[name] = sum(float(w) * per_symbol[sym] for sym, w in weights.items())
    return out


def breaches(pnl: Mapping[str, float], max_loss: float) -> dict[str, float]:
    """Scenarios whose loss is larger than `max_loss` (a positive fraction of capital, e.g. 0.10)."""
    if not math.isfinite(max_loss) or max_loss <= 0:
        raise ValueError("max_loss must be a positive finite fraction")
    return {k: v for k, v in pnl.items() if v < -max_loss}

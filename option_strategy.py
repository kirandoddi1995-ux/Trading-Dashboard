"""Pay-off and Greeks of a position made of several option and futures legs: a calculator on typed numbers (no network, no database, no orders).

At expiry a leg is worth its intrinsic value, so the pay-off is a set of straight lines: the extremes and break-evens are found exactly at the strikes and on the two outer slopes, not read off a grid.
Greeks use `iv_surface.black_scholes_greeks` at the volatility typed for each leg. Charges are not included. Stock options and futures held to expiry are settled in SHARES in India: the page says so.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from iv_surface import black_scholes_greeks, black_scholes_price

KINDS = ("CE", "PE", "FUT")
JUMPS = (-20, -10, -5, 5, 10, 20)          # % a share can open away after bad or good news


def clean(legs: Sequence[Mapping[str, Any]]) -> list[dict[str, float | str]]:
    """The legs as kind, sign (+1 bought, -1 sold), strike (the traded price for a future), premium (0 for a future), units. Anything missing or impossible is a ValueError naming the leg."""
    out: list[dict[str, float | str]] = []
    for n, leg in enumerate(legs, start=1):
        kind, side = str(leg.get("kind") or "").upper(), str(leg.get("side") or "").upper()
        if kind not in KINDS or side not in ("BUY", "SELL"):
            raise ValueError(f"leg {n}: choose CE, PE or FUT and BUY or SELL")
        numbers = {}
        for name in ("strike", "premium", "units"):
            value = leg.get(name)
            value = 0.0 if name == "premium" and kind == "FUT" else value
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or (value == 0 and name != "premium"):
                raise ValueError(f"leg {n}: {name} must be a positive number")
            numbers[name] = float(value)
        out.append({"kind": kind, "sign": 1.0 if side == "BUY" else -1.0, **numbers})
    if not out:
        raise ValueError("add at least one leg")
    return out


def at_expiry(legs: Sequence[Mapping[str, Any]], price: float) -> float:
    """Profit in rupees of cleaned legs if the underlying settles at `price`."""
    total = 0.0
    for leg in legs:
        k = leg["strike"]
        value = max(price - k, 0.0) if leg["kind"] == "CE" else max(k - price, 0.0) if leg["kind"] == "PE" else price - k
        total += leg["sign"] * leg["units"] * (value - leg["premium"])
    return total


def summary(legs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """{"net_premium" (paid positive), "max_profit", "max_loss" (a positive number), "breakevens"}. None for a profit or loss without limit above the highest strike."""
    strikes = sorted({leg["strike"] for leg in legs})
    corners = [0.0, *strikes]
    values = [at_expiry(legs, p) for p in corners]
    slope = sum(leg["sign"] * leg["units"] for leg in legs if leg["kind"] != "PE")          # rupees per rupee above the last strike
    breakevens = []
    for (p1, v1), (p2, v2) in zip(zip(corners, values), zip(corners[1:], values[1:])):
        if v1 * v2 < 0:
            breakevens.append(p1 + (p2 - p1) * v1 / (v1 - v2))
    breakevens += [p for p, v in zip(corners, values) if v == 0]
    if slope != 0 and values[-1] / slope < 0:
        breakevens.append(corners[-1] - values[-1] / slope)
    return {"net_premium": sum(leg["sign"] * leg["units"] * leg["premium"] for leg in legs), "max_profit": None if slope > 0 else max(values), "max_loss": None if slope < 0 else max(-min(values), 0.0),
            "breakevens": sorted({round(b, 2) for b in breakevens})}


def curve(legs: Sequence[Mapping[str, Any]], spot: float, *, width: float = 0.2, points: int = 81) -> list[tuple[float, float]]:
    """(price, profit) pairs around the spot for a chart, the strikes included so its corners are true."""
    grid = {round(spot * (1 - width + 2 * width * i / (points - 1)), 2) for i in range(points)}
    return [(p, at_expiry(legs, p)) for p in sorted(grid | {leg["strike"] for leg in legs if abs(leg["strike"] / spot - 1) <= width})]


def jumps(legs: Sequence[Mapping[str, Any]], spot: float, days: float, volatility_pct: float, moves: Sequence[float] = JUMPS) -> list[dict[str, float]]:
    """What the position gains or loses in rupees against now if the underlying opens the next day this many % away: each option worth its model price at the same volatility with a day less, a future its price."""
    if not (spot > 0 and days > 0 and volatility_pct > 0):
        raise ValueError("spot, days and volatility must be above zero")

    def worth(price: float, left: float) -> float:
        """The whole position at a price with so many days left."""
        total = 0.0
        for leg in legs:
            k, kind = leg["strike"], leg["kind"]
            if kind == "FUT":
                value = price - k
            elif left > 0:
                value = black_scholes_price(price, k, left / 365.0, volatility_pct / 100.0, option_type=kind)
            else:
                value = max(price - k, 0.0) if kind == "CE" else max(k - price, 0.0)
            total += leg["sign"] * leg["units"] * value
        return total
    now = worth(spot, days)
    return [{"opens %": float(m), "price": spot * (1 + m / 100.0), "result": worth(spot * (1 + m / 100.0), days - 1.0) - now} for m in moves]


def greeks(legs: Sequence[Mapping[str, Any]], spot: float, days: float, volatility_pct: float) -> dict[str, float]:
    """Whole-position delta (in units), gamma, rupees gained per volatility point and rupees gained per day of waiting, all at one volatility."""
    if not (spot > 0 and days > 0 and volatility_pct > 0):
        raise ValueError("spot, days and volatility must be above zero")
    total = {"delta": 0.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    for leg in legs:
        size = leg["sign"] * leg["units"]
        if leg["kind"] == "FUT":
            total["delta"] += size
            continue
        g = black_scholes_greeks(spot, leg["strike"], days / 365.0, volatility_pct / 100.0, option_type=leg["kind"])
        for name in total:
            total[name] += size * g[name]
    return total

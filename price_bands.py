"""NSE price-band simulator for replays: where a stock may trade today, and whether a fill was possible (research only, no orders).

WHY: a backtest that fills a buy at the open of a stock locked at its upper circuit, or a new F&O position in a ban-period stock, books profit nobody could take.
`fill_check` answers for one bar and one side, with a reason, so a replay can count the refused fills instead of hiding them.

Band: today's limits are the previous close +/- band %, rounded to the 0.05 tick (upper down, lower up, as the exchange does). Bands are 2, 5, 10 or 20 %;
`None` means no fixed band (F&O stocks and indices have dynamic ones): then only the other checks run. The band of a given day is a fact the caller supplies;
it is never guessed here.
LOCK: a bar that traded only at the upper limit (Low at or above it) cannot be bought; one that traded only at the lower limit (High at or below it) cannot be sold.
OUT_OF_BAND: a bar with a price outside the limits is bad data or a wrong band, never a fill.
BAN: a new F&O position in a stock in the ban period is not allowed (closing one is: `opening=False`).
SERIES: trade-for-trade series (BE, BZ, and the other non-EQ series) cannot be squared off the same day, so an intraday replay refuses them.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

BANDS = (2, 5, 10, 20)
TICK = 0.05
INTRADAY_SERIES = ("EQ",)
REASONS = ("OK", "OUT_OF_BAND", "UPPER_LOCK", "LOWER_LOCK", "BAN", "SERIES", "NO_VOLUME")


def _positive(value, name: str) -> float:
    """The value as a float, or ValueError unless it is finite and above zero."""
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")
    return number


def band_limits(prev_close: float, band_pct: float | None) -> tuple[float, float] | None:
    """(lower, upper) for the day, or None for no fixed band. A band other than 2, 5, 10 or 20 raises ValueError."""
    if band_pct is None:
        return None
    if band_pct not in BANDS:
        raise ValueError(f"band must be one of {BANDS} or None, got {band_pct!r}")
    prev = _positive(prev_close, "prev_close")
    units = round(prev / TICK, 6)                       # work in ticks so 0.05 steps never meet float error
    upper = math.floor(round(units * (1 + band_pct / 100), 6)) * TICK
    lower = math.ceil(round(units * (1 - band_pct / 100), 6)) * TICK
    return round(lower, 2), round(upper, 2)


def fill_check(side: str, bar: Mapping[str, float], prev_close: float, band_pct: float | None, *, series: str = "EQ", banned: bool = False,
               opening: bool = True, intraday: bool = False) -> tuple[bool, str]:
    """(fillable, reason) for a BUY or SELL on this bar. `bar` needs Open, High, Low, Close (and Volume when present, zero meaning no trade)."""
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL")
    high, low = _positive(bar["High"], "High"), _positive(bar["Low"], "Low")
    for name in ("Open", "Close"):
        _positive(bar[name], name)
    if high < low:
        raise ValueError("bar High is below Low")
    if bar.get("Volume") is not None:
        volume = float(bar["Volume"])
        if not math.isfinite(volume):
            raise ValueError("bar Volume is not finite")
        if volume <= 0:
            return False, "NO_VOLUME"
    limits = band_limits(prev_close, band_pct)
    if limits is not None:
        lower, upper = limits
        if any(float(bar[k]) > upper + 1e-9 or float(bar[k]) < lower - 1e-9 for k in ("Open", "High", "Low", "Close")):
            return False, "OUT_OF_BAND"
        if side == "BUY" and low >= upper - 1e-9:
            return False, "UPPER_LOCK"
        if side == "SELL" and high <= lower + 1e-9:
            return False, "LOWER_LOCK"
    if banned and opening:
        return False, "BAN"
    if intraday and series not in INTRADAY_SERIES:
        return False, "SERIES"
    return True, "OK"


def summarise(reasons: list[str]) -> dict[str, int]:
    """Count of each reason (every reason present, so a zero is shown, never hidden)."""
    unknown = set(reasons) - set(REASONS)
    if unknown:
        raise ValueError(f"unknown reasons {sorted(unknown)}")
    return {r: reasons.count(r) for r in REASONS}

"""Price guard for daily bars: flag bars that cannot be real, and back-adjust raw prices for splits/bonuses.

WHY (7 Dec 2026 swing replay): the baseline's mean was +29% against a median of -0.25% (implied SD ~3,700%),
so a few bad rows set the comparator and one check was uninformative. `bar_flags` finds such bars so a
replay can veto the windows that contain them, and report how many it vetoed instead of hiding them.

WHAT IS FLAGGED (per bar, any one is enough; thresholds are constants below, not tuned on outcomes):
  INVALID  a price that is missing, non-finite or not above zero
  RANGE    High / Low above MAX_RANGE inside one bar (a wrong low or high; NSE price bands stop a real
           bar well short of 2x)
  JUMP     Open or Close at least MAX_MOVE times, or at most 1 / MAX_MOVE of the previous Close
  RATIO    Open and Close both sit within RATIO_TOL of one common split / bonus / consolidation ratio
           of the previous Close (an unadjusted corporate action looks like this)
Upstox daily history is already back-adjusted by the provider at fetch time (equity_stage2_maturation
`basis_events`), so on that feed a flag means bad data or an adjustment the provider missed. A real move
of 2x in a day is essentially absent from NIFTY 500 members but not impossible: the veto is therefore
reported by count (never silent) and its bias is a stated limit of every study that uses it.

`adjustment_factor` / `back_adjust` are for RAW sources (e.g. exchange Bhavcopy). Dividends are not
adjusted (a price-only series, like the replays). Ratios are never inferred: the caller names the action.

Only numpy, pandas and the standard library; no network, no database.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

MAX_RANGE = 2.0          # High / Low inside one bar
MAX_MOVE = 2.0           # Open or Close vs the previous Close, either direction
RATIO_TOL = 0.03         # relative tolerance around a known corporate-action ratio
# Price ratios an unadjusted action leaves behind: bonus 1:1 .5, 2:3 .6, 1:2 .667, 2:1 .333, 3:1 .25;
# splits 1/4, 1/5, 1/10, 1/20; consolidations 2x, 3x, 5x, 10x.
KNOWN_RATIOS = (0.667, 0.6, 0.5, 0.333, 0.25, 0.2, 0.1, 0.05, 2.0, 3.0, 5.0, 10.0)
PRICES = ("Open", "High", "Low", "Close")
REASONS = ("INVALID", "RANGE", "JUMP", "RATIO")        # priority order of `reason_at`


def _common_ratio(move_open: pd.Series, move_close: pd.Series) -> pd.Series:
    """True where Open and Close are BOTH within RATIO_TOL (relative) of the SAME KNOWN_RATIOS entry; NaN is False."""
    hit = pd.Series(False, index=move_open.index)
    for ratio in KNOWN_RATIOS:
        hit |= ((move_open / ratio - 1).abs() <= RATIO_TOL) & ((move_close / ratio - 1).abs() <= RATIO_TOL)
    return hit


def bar_flags(bars: pd.DataFrame) -> pd.DataFrame:
    """One boolean column per reason (REASONS), indexed like `bars` (Open, High, Low, Close required)."""
    prices = bars[list(PRICES)].apply(pd.to_numeric, errors="coerce").astype(float)
    invalid = ~(np.isfinite(prices) & prices.gt(0)).all(axis=1)
    valid = prices.where(~invalid, axis=0)
    high, low = valid["High"], valid["Low"]
    prev = valid["Close"].shift(1)
    move_open, move_close = valid["Open"] / prev, valid["Close"] / prev
    jump = (move_open.ge(MAX_MOVE) | move_open.le(1 / MAX_MOVE)
            | move_close.ge(MAX_MOVE) | move_close.le(1 / MAX_MOVE))
    ratio = _common_ratio(move_open, move_close)
    flags = pd.DataFrame({"INVALID": invalid, "RANGE": (high / low).gt(MAX_RANGE),
                          "JUMP": jump, "RATIO": ratio}, index=bars.index)
    return flags.fillna(False).astype(bool)


def reason_at(flags: pd.DataFrame, position: int) -> str | None:
    """The first reason (REASONS order) that flags the bar at `position`, else None."""
    row = flags.iloc[position]
    return next((reason for reason in REASONS if row[reason]), None)


def first_suspect(bars: pd.DataFrame, first: int, last: int, *, lookback: int = 0,
                  flags: pd.DataFrame | None = None) -> tuple[int, str] | None:
    """(position, reason) of the first flagged bar among positions first-lookback .. last (inclusive,
    clipped to the frame), else None. Pass `flags` (bar_flags(bars)) to reuse it across many windows;
    without it only the needed slice, plus the bar before it, is evaluated."""
    low = max(0, int(first) - max(0, int(lookback)))
    high = min(len(bars) - 1, int(last))
    if len(bars) == 0 or low > high:
        return None
    if flags is None:
        base = max(0, low - 1)                       # the previous Close the first bar is compared with
        local = bar_flags(bars.iloc[base:high + 1])
        offset = base
    else:
        local, offset = flags, 0
    for position in range(low, high + 1):
        reason = reason_at(local, position - offset)
        if reason:
            return position, reason
    return None


def _factor(value) -> float:
    """A positive finite float, else ValueError (a bad factor must never reach the prices)."""
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"adjustment factor must be a positive finite number, got {value!r}")
    return number


def adjustment_factor(kind: str, *, a: float | None = None, b: float | None = None,
                      old_fv: float | None = None, new_fv: float | None = None) -> float:
    """Multiplier for prices BEFORE the ex-date (volume is divided by it).

    BONUS a:b (a new shares for every b held): b / (a + b), so 1:1 gives 0.5.
    SPLIT / CONSOLIDATION old_fv -> new_fv (face value per share): new_fv / old_fv, so 10 -> 2 gives 0.2.
    """
    name = str(kind).strip().upper()
    if name == "BONUS":
        if a is None or b is None or float(a) <= 0 or float(b) <= 0:
            raise ValueError("BONUS needs a > 0 and b > 0 (a new shares for every b held)")
        return _factor(float(b) / (float(a) + float(b)))
    if name in ("SPLIT", "CONSOLIDATION"):
        if old_fv is None or new_fv is None or float(old_fv) <= 0:
            raise ValueError(f"{name} needs old_fv > 0 and new_fv")
        return _factor(float(new_fv) / float(old_fv))
    raise ValueError(f"unknown corporate action kind {kind!r}")


def _day(value) -> pd.Timestamp:
    """The ex-date as a tz-naive midnight Timestamp; an unreadable date raises ValueError."""
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError(f"unreadable ex-date {value!r}")
    return stamp.tz_localize(None).normalize() if stamp.tzinfo else stamp.normalize()


def back_adjust(bars: pd.DataFrame, actions: Iterable[Mapping]) -> pd.DataFrame:
    """A copy of `bars` with every bar BEFORE an action's ex-date adjusted by that action.

    Each action: {"ex_date": date-like, "factor": float} or {"ex_date": ..., "kind": ..., plus the
    adjustment_factor arguments}. Actions compound; a bar on or after the ex-date is untouched.
    Open/High/Low/Close are multiplied by the factor, Volume divided by it; OI is left as is.
    A missing or unreadable ex-date or factor raises ValueError (never a silent skip).
    """
    out = bars.copy()
    days = pd.DatetimeIndex(out.index)
    days = (days.tz_localize(None) if days.tz is not None else days).normalize()
    multiplier = pd.Series(1.0, index=out.index)
    for action in actions:
        if not isinstance(action, Mapping) or action.get("ex_date") is None:
            raise ValueError(f"corporate action without an ex-date: {action!r}")
        ex_date = _day(action["ex_date"])
        if "factor" in action:
            factor = _factor(action["factor"])
        else:
            factor = adjustment_factor(action.get("kind", ""), a=action.get("a"), b=action.get("b"),
                                       old_fv=action.get("old_fv"), new_fv=action.get("new_fv"))
        multiplier = multiplier.where(~(days < ex_date), multiplier * factor)
    for column in PRICES:
        out[column] = out[column] * multiplier
    if "Volume" in out:
        out["Volume"] = out["Volume"] / multiplier
    return out


def summarise_vetoes(reasons: Sequence[str]) -> dict[str, int]:
    """Counts per reason, in REASONS order, for a report (a veto is never silent)."""
    return {reason: sum(r == reason for r in reasons) for reason in REASONS if any(r == reason for r in reasons)}

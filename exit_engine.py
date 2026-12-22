"""Long-only exit rules replayed on bars (research and replay only: nothing here places an order or feeds a score).

Rules (from the 20 Dec 2026 gap list; every number is a named constant of `ExitRules`, not tuned on outcomes):
  * initial stop given by the caller; the stop only ever RATCHETS UP (max of every candidate and the previous stop)
  * Chandelier: highest high since entry minus `chandelier_mult` x ATR
  * break-even: at +`breakeven_r` R the stop is at least entry plus round-trip cost
  * lock: at +`lock_r` R the stop is at least entry + 1R; tight trail: at +`tight_r` R the stop is at least high - `tight_mult` x ATR
  * partial: `partial_frac` of the position is booked at +`partial_r` R; the rest runs on the trail
  * time stop: after `time_stop_bars` bars with the best profit under `time_stop_min_r` R, exit at the close
No look-ahead: the stop used on bar t is the one set after bar t-1 closed. A bar that gaps through the stop fills at its OPEN, not at the stop.
A bar that touches both stop and target counts as the stop (worst case). A bar with bad numbers raises ValueError: nothing is skipped silently.
Limit (stated): long only, one position, bar-close information only; intraday order of High and Low inside a bar is unknown.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

NEEDED = ("Open", "High", "Low", "Close", "ATR")


@dataclass(frozen=True)
class ExitRules:
    chandelier_mult: float = 3.0
    breakeven_r: float = 1.0
    lock_r: float = 2.0
    tight_r: float = 3.0
    tight_mult: float = 0.75
    partial_r: float = 2.0
    partial_frac: float = 0.5
    cost_pct: float = 0.0                      # round-trip cost as a fraction of entry (0.003 = 0.3%)
    time_stop_bars: int | None = None
    time_stop_min_r: float = 0.5

    def __post_init__(self) -> None:
        """Refuse any rule value that is not finite, positive and in order."""
        for name in ("chandelier_mult", "tight_mult", "breakeven_r", "lock_r", "tight_r", "partial_r"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive finite number, got {value!r}")
        if not 0 < self.partial_frac < 1:
            raise ValueError("partial_frac must be between 0 and 1")
        if not (self.breakeven_r < self.lock_r < self.tight_r):
            raise ValueError("need breakeven_r < lock_r < tight_r")
        if not math.isfinite(self.cost_pct) or not 0 <= self.cost_pct < 0.1:
            raise ValueError("cost_pct must be a fraction in [0, 0.1)")
        if self.time_stop_bars is not None and (isinstance(self.time_stop_bars, bool) or not isinstance(self.time_stop_bars, int) or self.time_stop_bars < 1):
            raise ValueError("time_stop_bars must be a whole number of at least 1")
        if not math.isfinite(self.time_stop_min_r):
            raise ValueError("time_stop_min_r must be finite")


def _check(bars: pd.DataFrame, entry: float, stop: float) -> None:
    """Refuse anything that could make a replay quietly wrong."""
    if not isinstance(bars, pd.DataFrame) or bars.empty:
        raise ValueError("bars must be a non-empty DataFrame")
    missing = [c for c in NEEDED if c not in bars.columns]
    if missing:
        raise ValueError(f"bars lack columns {missing}")
    for value, name in ((entry, "entry"), (stop, "stop")):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a positive finite number")
    if stop >= entry:
        raise ValueError("stop must be below entry (long only)")
    frame = bars[list(NEEDED)].apply(pd.to_numeric, errors="coerce")
    if not (frame.notna().all().all() and (frame > 0).all().all() and np.isfinite(frame).all().all()):
        raise ValueError("bars hold a missing, non-finite or non-positive Open/High/Low/Close/ATR")
    if ((frame["High"] < frame[["Open", "Close", "Low"]].max(axis=1)) | (frame["Low"] > frame[["Open", "Close", "High"]].min(axis=1))).any():
        raise ValueError("a bar has High below, or Low above, its own prices")


def simulate_long(bars: pd.DataFrame, entry: float, stop: float, rules: ExitRules | None = None) -> dict:
    """Replay one long position through `bars` (the first bar is the first one held). Returns the average exit price, `r_multiple` (average
    exit minus entry, in units of the initial risk, before costs), the reason, bars held, whether the partial was booked and on which bar (1 = the first held, None when not)."""
    rules = rules or ExitRules()
    _check(bars, entry, stop)
    risk = entry - stop
    current, highest, remaining, booked, partial = float(stop), float(entry), 1.0, 0.0, None
    target = entry + rules.partial_r * risk
    held = 0
    for held, (o, h, l, c, a) in enumerate(bars[list(NEEDED)].astype(float).itertuples(index=False, name=None), start=1):
        if l <= current:
            fill = min(o, current)
            return _done(entry, risk, booked + remaining * fill, "GAP_STOP" if o < current else "STOP", held, partial)
        if partial is None and h >= target:
            booked, remaining, partial = booked + rules.partial_frac * max(o, target), remaining - rules.partial_frac, held
        highest = max(highest, h)
        gain = (highest - entry) / risk
        current = _next_stop(current, highest, gain, entry, risk, a, rules)
        if rules.time_stop_bars is not None and held >= rules.time_stop_bars and gain < rules.time_stop_min_r:
            return _done(entry, risk, booked + remaining * c, "TIME", held, partial)
    return _done(entry, risk, booked + remaining * float(bars["Close"].iloc[-1]), "OPEN", held, partial)


def _next_stop(current: float, highest: float, gain: float, entry: float, risk: float, atr: float, rules: ExitRules) -> float:
    """The stop after a bar closes: the highest of every candidate, so it can only rise."""
    candidates = [current, highest - rules.chandelier_mult * atr]
    if gain >= rules.breakeven_r:
        candidates.append(entry * (1 + rules.cost_pct))
    if gain >= rules.lock_r:
        candidates.append(entry + risk)
    if gain >= rules.tight_r:
        candidates.append(highest - rules.tight_mult * atr)
    return max(candidates)


def _done(entry: float, risk: float, average_exit: float, reason: str, held: int, partial: int | None) -> dict:
    """The result row of `simulate_long`."""
    return {"exit_price": average_exit, "r_multiple": (average_exit - entry) / risk, "reason": reason, "bars_held": held, "partial_booked": partial is not None, "partial_bar": partial}


def compare(bars: pd.DataFrame, entry: float, stop: float, variants: dict[str, ExitRules]) -> dict[str, dict]:
    """The same trade under several rule sets (for a pre-registered exit comparison); names are the caller's."""
    return {name: simulate_long(bars, entry, stop, rules) for name, rules in variants.items()}


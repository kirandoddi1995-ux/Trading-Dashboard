"""Exit rules for a long or a short trade, replayed on bars (research and replay only: nothing here places an order or feeds a score).

Rules (from the 20 Dec 2026 gap list; every number is a named constant of `ExitRules`, not tuned on outcomes):
  * initial stop given by the caller; the stop only ever RATCHETS UP (max of every candidate and the previous stop)
  * Chandelier: highest high since entry minus `chandelier_mult` x ATR
  * break-even: at +`breakeven_r` R the stop is at least entry plus round-trip cost
  * lock: at +`lock_r` R the stop is at least entry + 1R; tight trail: at +`tight_r` R the stop is at least high - `tight_mult` x ATR
  * partial: `partial_frac` of the position is booked at +`partial_r` R; the rest runs on the trail
  * quick profit (off by default): the whole trade is sold when it reaches +`fast_r` R within the first `fast_bars` bars
  * closing stop (`hard_mult` set): the stop counts only when a bar CLOSES at or below it, sold at that close; a hard stop sits (`hard_mult` - 1) x the initial risk lower for a crash inside the day
  * average exit (`average_exit`): once +`breakeven_r` R has been reached, a close below the bar's `AVERAGE` column ends the trade at that close
  * results (needs a `RESULTS` column, true on the last bar that closes before a results announcement): `results_mult` lifts the stop at that close to the close minus so many ATRs; `results_exit` ends the trade at that close
  * time stop: after `time_stop_bars` bars with the best profit under `time_stop_min_r` R, exit at the close
A short trade is the same trade in a mirror: its prices are negated, so highs become lows and every rule above works the other way round (`simulate_short`).
No look-ahead: the stop used on bar t is the one set after bar t-1 closed. A bar that gaps through the stop fills at its OPEN, not at the stop.
A bar that touches both stop and target counts as the stop (worst case). A bar with bad numbers raises ValueError: nothing is skipped silently.
Limit (stated): one position, bar-close information only; intraday order of High and Low inside a bar is unknown.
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
    fast_r: float | None = None
    fast_bars: int = 1
    hard_mult: float | None = None
    average_exit: bool = False
    results_mult: float | None = None
    results_exit: bool = False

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
        if self.fast_r is not None and not (math.isfinite(self.fast_r) and self.fast_r > 0):
            raise ValueError("fast_r must be a positive finite number")
        if isinstance(self.fast_bars, bool) or not isinstance(self.fast_bars, int) or self.fast_bars < 1:
            raise ValueError("fast_bars must be a whole number of at least 1")
        if self.results_mult is not None and not (math.isfinite(self.results_mult) and self.results_mult > 0):
            raise ValueError("results_mult must be a positive finite number")
        if self.hard_mult is not None and not (math.isfinite(self.hard_mult) and self.hard_mult > 1):
            raise ValueError("hard_mult must be above 1")
        if not math.isfinite(self.time_stop_min_r):
            raise ValueError("time_stop_min_r must be finite")


def _check(bars: pd.DataFrame, entry: float, stop: float, rules: ExitRules, side: float = 1.0) -> None:
    """Refuse anything that could make a replay quietly wrong."""
    needed = NEEDED + (("AVERAGE",) if rules.average_exit else ())
    if not isinstance(bars, pd.DataFrame) or bars.empty:
        raise ValueError("bars must be a non-empty DataFrame")
    missing = [c for c in (*needed, *(("RESULTS",) if rules.results_exit or rules.results_mult else ())) if c not in bars.columns]
    if missing:
        raise ValueError(f"bars lack columns {missing}")
    for value, name in ((entry, "entry"), (stop, "stop")):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a positive finite number")
    if (entry - stop) * side <= 0:
        raise ValueError("stop must be below entry for a long trade and above it for a short one")
    frame = bars[list(needed)].apply(pd.to_numeric, errors="coerce")
    if not (frame.notna().all().all() and (frame > 0).all().all() and np.isfinite(frame).all().all()):
        raise ValueError(f"bars hold a missing, non-finite or non-positive {'/'.join(needed)}")
    if ((frame["High"] < frame[["Open", "Close", "Low"]].max(axis=1)) | (frame["Low"] > frame[["Open", "Close", "High"]].min(axis=1))).any():
        raise ValueError("a bar has High below, or Low above, its own prices")


def simulate_long(bars: pd.DataFrame, entry: float, stop: float, rules: ExitRules | None = None) -> dict:
    """Replay one long position through `bars` (the first bar is the first one held). Returns the average exit price, `r_multiple` (average
    exit minus entry, in units of the initial risk, before costs), the reason, bars held, whether the partial was booked and on which bar (1 = the first held, None when not),
    and `fills`: (bar, fraction of the position, price) of every exit, the mark at the last close of an open trade included. A trade that opened past its stop also gives that `stop_level`."""
    rules = rules or ExitRules()
    _check(bars, entry, stop, rules)
    return _run(bars, entry, stop, rules, 1.0)


def simulate_short(bars: pd.DataFrame, entry: float, stop: float, rules: ExitRules | None = None) -> dict:
    """The same for a short position (stop above the entry): the trail follows the lowest low down, profits are bought back lower, and `r_multiple` is still positive for a gain."""
    rules = rules or ExitRules()
    _check(bars, entry, stop, rules, -1.0)
    mirror = pd.DataFrame({"Open": -bars["Open"], "High": -bars["Low"], "Low": -bars["High"], "Close": -bars["Close"], "ATR": bars["ATR"]})
    if rules.average_exit:
        mirror["AVERAGE"] = -bars["AVERAGE"]
    if "RESULTS" in bars:
        mirror["RESULTS"] = bars["RESULTS"]
    out = _run(mirror, -entry, -stop, rules, -1.0)
    level = {"stop_level": -out["stop_level"]} if "stop_level" in out else {}
    return out | level | {"exit_price": -out["exit_price"], "reason": out["reason"].replace("BELOW", "ABOVE"), "fills": [(bar, part, -price) for bar, part, price in out["fills"]]}


def _run(bars: pd.DataFrame, entry: float, stop: float, rules: ExitRules, side: float) -> dict:
    """The replay itself, on checked prices: as they are for a long trade (`side` 1), negated for a short one (-1)."""
    risk = entry - stop
    current, highest, booked = float(stop), float(entry), []
    target = entry + rules.partial_r * risk
    slack = 0.0 if rules.hard_mult is None else (rules.hard_mult - 1.0) * risk
    averages = bars["AVERAGE"].astype(float).to_numpy() if rules.average_exit else None
    due = bars["RESULTS"].to_numpy(dtype=bool) if rules.results_exit or rules.results_mult else None
    held = 0
    for held, (o, h, l, c, a) in enumerate(bars[list(NEEDED)].astype(float).itertuples(index=False, name=None), start=1):
        if l <= current - slack:
            fill = min(o, current - slack)
            out = _done(entry, risk, booked, fill, "GAP_STOP" if o < current - slack else "STOP", held)
            return out | {"stop_level": current - slack} if o < current - slack else out
        if rules.fast_r is not None and held <= rules.fast_bars and h >= entry + rules.fast_r * risk:
            return _done(entry, risk, booked, max(o, entry + rules.fast_r * risk), "QUICK_PROFIT", held)
        if not booked and h >= target:
            booked = [(held, rules.partial_frac, max(o, target))]
        if slack and c <= current:
            return _done(entry, risk, booked, c, "CLOSED_BELOW_STOP", held)
        highest = max(highest, h)
        gain = (highest - entry) / risk
        if averages is not None and gain >= rules.breakeven_r and c < averages[held - 1]:
            return _done(entry, risk, booked, c, "CLOSED_BELOW_AVERAGE", held)
        if due is not None and due[held - 1]:
            if rules.results_exit:
                return _done(entry, risk, booked, c, "OUT_BEFORE_RESULTS", held)
            current = max(current, c - (rules.results_mult or 0.0) * a)
        current = _next_stop(current, highest, gain, entry, risk, a, rules, side)
        if rules.time_stop_bars is not None and held >= rules.time_stop_bars and gain < rules.time_stop_min_r:
            return _done(entry, risk, booked, c, "TIME", held)
    return _done(entry, risk, booked, float(bars["Close"].iloc[-1]), "OPEN", held)


def _next_stop(current: float, highest: float, gain: float, entry: float, risk: float, atr: float, rules: ExitRules, side: float) -> float:
    """The stop after a bar closes: the highest of every candidate, so it can only rise."""
    candidates = [current, highest - rules.chandelier_mult * atr]
    if gain >= rules.breakeven_r:
        candidates.append(entry * (1 + side * rules.cost_pct))
    if gain >= rules.lock_r:
        candidates.append(entry + risk)
    if gain >= rules.tight_r:
        candidates.append(highest - rules.tight_mult * atr)
    return max(candidates)


def _done(entry: float, risk: float, booked: list, price: float, reason: str, held: int) -> dict:
    """The result row: what is still held leaves at `price` on bar `held`."""
    fills = booked + [(held, 1.0 - sum(part for _, part, _ in booked), price)]
    average_exit = sum(part * at for _, part, at in fills)
    return {"exit_price": average_exit, "r_multiple": (average_exit - entry) / risk, "reason": reason, "bars_held": held, "partial_booked": bool(booked), "partial_bar": booked[0][0] if booked else None, "fills": fills}


def compare(bars: pd.DataFrame, entry: float, stop: float, variants: dict[str, ExitRules], *, short: bool = False) -> dict[str, dict]:
    """The same trade under several rule sets (for a pre-registered exit comparison); names are the caller's."""
    replay = simulate_short if short else simulate_long
    return {name: replay(bars, entry, stop, rules) for name, rules in variants.items()}

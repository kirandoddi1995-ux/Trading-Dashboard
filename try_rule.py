"""Try a rule of your own on one stock's old prices: with every nearby setting at once, against simply holding the stock, and against chance.

The idea of trying many settings at once is that of vectorbt; none of its code is used. Pure: no network, nothing kept, no signal.
Failure model (written before the code):
- Among 64 settings one always looks good: the best of the first half is shown with what it did in the second, and luck is asked for the best of all 64, not for one.
- A rule that is mostly in the market earns what the market earned: it stands beside holding the stock over the same days.
- A signal seen at the close cannot be traded at that close: bought and sold at the next opening price, with the cost of each side.
- Settings with long averages begin later: all begin on the same day, after the longest one is known.
- A split the provider has not put right looks like a crash: the history begins after the last such step."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

import price_picture

YEAR, WARM_UP, LEAST, NEAR, MOST_STEP = 252, 201, 500, 20, 0.45          # sessions a year; sessions before the first decision; fewest after it; shifts too near to the true days; a larger step in a day is a split
FALL_DAYS = 5
RULES: dict[str, dict[str, Any]] = {
    "Two averages: in while the short one is above the long one": {"first": ("Short average, days", (5, 10, 15, 20, 30, 40, 50, 60)), "second": ("Long average, days", (80, 100, 120, 140, 150, 160, 180, 200)), "start": (50, 200)},
    "New high: in above the highest price of some days, out below the lowest": {"first": ("Highest of, days", (10, 20, 30, 40, 55, 80, 120, 200)), "second": ("Lowest of, days", (5, 10, 15, 20, 30, 40, 55, 80)), "start": (20, 10)},
    "RSI: in when it is low, out when it is high": {"first": ("Buy below", (15, 20, 25, 30, 35, 40, 45, 50)), "second": ("Sell above", (52, 55, 60, 65, 70, 75, 80, 85)), "start": (30, 70)},
    "After a fall: in when it fell so much in five days, out after some days": {"first": ("Fell by, %", (2, 3, 4, 5, 6, 8, 10, 12)), "second": ("Hold, days", (1, 2, 3, 5, 10, 15, 20, 40)), "start": (5, 5)},
}


def usable(bars: pd.DataFrame) -> pd.DataFrame:
    """The bars after the last step that no trading day can make. ValueError when too few are left."""
    whole = bars[["Open", "High", "Low", "Close"]].astype(float).dropna()
    step = whole["Close"].pct_change().abs()
    broken = np.flatnonzero(step.to_numpy() > MOST_STEP)
    whole = whole.iloc[broken[-1]:] if len(broken) else whole
    if len(whole) < WARM_UP + LEAST:
        raise ValueError(f"only {len(whole)} usable days; at least {WARM_UP + LEAST} are needed, about three years")
    return whole


def _hold(enter: np.ndarray, leave: np.ndarray) -> np.ndarray:
    """In from the first `enter` to the next `leave`; when both are true one is out."""
    marks = np.where(leave, 0.0, np.where(enter, 1.0, np.nan))
    return pd.Series(marks).ffill().fillna(0.0).to_numpy() > 0


def inside(rule: str, bars: pd.DataFrame, first: float, second: float) -> np.ndarray:
    """Whether the rule wants the stock, as known at each day's close."""
    close, kind = bars["Close"], list(RULES).index(rule)
    if kind == 0:
        return (close.rolling(int(first)).mean() > close.rolling(int(second)).mean()).to_numpy()
    if kind == 1:
        return _hold((close > bars["High"].rolling(int(first)).max().shift()).to_numpy(), (close < bars["Low"].rolling(int(second)).min().shift()).to_numpy())
    if kind == 2:
        rsi = price_picture.rsi(close).to_numpy()
        return _hold(rsi < first, rsi > second)
    fell, left, out = (close / close.shift(FALL_DAYS) - 1.0).to_numpy() <= -first / 100.0, 0, np.zeros(len(close), dtype=bool)
    for d in range(len(close)):
        left = int(second) if not left and fell[d] else left
        out[d] = left > 0
        left = max(left - 1, 0)
    return out


def grid(rule: str) -> list[tuple[float, float]]:
    """All pairs of settings."""
    return [(a, b) for a in RULES[rule]["first"][1] for b in RULES[rule]["second"][1]]


def _yearly(logs: np.ndarray, days: int) -> np.ndarray:
    """Growth a year in % from summed logarithms."""
    return (np.exp(logs * YEAR / days) - 1.0) * 100.0


def _deepest(curve: np.ndarray) -> float:
    """The deepest fall from a top in %."""
    whole = np.r_[1.0, curve]          # from the money it began with
    return float((1.0 - whole / np.maximum.accumulate(whole)).max() * 100.0)


def shifted(held: np.ndarray, steps: np.ndarray) -> np.ndarray:
    """(settings x shifts): the summed steps each setting would have had with its own days in the market moved along the calendar by every possible number of sessions."""
    return np.fft.irfft(np.conj(np.fft.rfft(held.astype(float), axis=1)) * np.fft.rfft(steps), n=len(steps), axis=1)


def sides(held: np.ndarray) -> np.ndarray:
    """(settings x shifts): purchases and sales of each shifted series, first and last day included. Moving along the calendar keeps the changes of a ring; a holding that then lies over the end is sold there and bought at the beginning."""
    ring = (held != np.roll(held, 1, axis=1)).sum(axis=1, keepdims=True)
    first = np.roll(held[:, ::-1], 1, axis=1)          # what stands on the first day after a shift by k: held[-k]
    last = held[:, ::-1]                               # and on the last: held[-1 - k]
    return ring + 2.0 * (first & last)


def judge(rule: str, bars: pd.DataFrame, chosen: tuple[float, float], side_pct: float, find: Callable[..., np.ndarray] = inside) -> dict[str, Any]:
    """Everything the page shows about one rule on one stock. `side_pct`: cost of one purchase or sale in %."""
    whole = usable(bars)
    pairs = grid(rule)
    pairs = pairs if chosen in pairs else [*pairs, chosen]
    opened = whole["Open"].to_numpy()
    steps = np.log(np.r_[opened[1:], whole["Close"].iloc[-1]] / opened)[WARM_UP:]          # from each opening price to the next; the last to the close
    held = np.stack([np.r_[False, find(rule, whole, *p)[:-1]][WARM_UP:] for p in pairs])
    turns = np.abs(np.diff(held.astype(int), axis=1, prepend=0)).astype(float)
    turns[:, -1] += held[:, -1]          # what is still held is sold at the end
    side = -np.log1p(-side_pct / 100.0)
    days, half = len(steps), len(steps) // 2
    lines = held * steps - turns * side
    holding = steps.copy()
    holding[[0, -1]] -= side
    totals, mine = lines.sum(axis=1), pairs.index(chosen)
    chance = shifted(held, steps)[:, NEAR:days - NEAR] - sides(held)[:, NEAR:days - NEAR] * side
    early = int(np.argmax(lines[:, :half].sum(axis=1)))
    second = _yearly(lines[:, half:].sum(axis=1), days - half)
    index = whole.index[WARM_UP:]
    curves = pd.DataFrame({"Your rule": np.exp(np.cumsum(lines[mine])), "Holding the stock": np.exp(np.cumsum(holding))}, index=index)
    best = int(np.argmax(totals))
    return {"from": index[0].date(), "to": index[-1].date(), "tried": len(pairs), "years": days / YEAR,
            "yours": float(_yearly(totals[mine], days)), "holding": float(_yearly(holding.sum(), days)), "your_fall": _deepest(curves["Your rule"].to_numpy()), "holding_fall": _deepest(curves["Holding the stock"].to_numpy()),
            "trades": int(np.ceil(turns[mine].sum() / 2)), "in_market_pct": float(held[mine].mean() * 100.0), "luck_pct": float((chance[mine] >= totals[mine] - 1e-9).mean() * 100.0),
            "better_than_holding": int((totals > holding.sum()).sum()), "best": pairs[best], "best_yearly": float(_yearly(totals[best], days)), "best_luck_pct": float((chance.max(axis=0) >= totals[best] - 1e-9).mean() * 100.0),
            "half_from": index[half].date(), "first_best": pairs[early], "first_best_then": float(second[early]), "holding_then": float(_yearly(holding[half:].sum(), days - half)), "place_then": int((second > second[early]).sum()) + 1,
            "table": pd.DataFrame({"first": [p[0] for p in pairs], "second": [p[1] for p in pairs], "against": _yearly(totals, days) - _yearly(holding.sum(), days), "yearly": _yearly(totals, days)}), "curves": curves}


def in_words(found: dict[str, Any]) -> str:
    """The answer in plain sentences."""
    ahead = found["yours"] - found["holding"]
    lead = f"Your rule made {found['yours']:+.1f}% a year, holding the stock {found['holding']:+.1f}%: " + ("about the same." if abs(ahead) < 0.5 else f"{abs(ahead):.1f} points a year {'better' if ahead > 0 else 'worse'}.")
    if not found["trades"]:
        return "With these settings the rule never bought. Choose others."
    luck = f"The same number of days in the market, but at other times, did as well or better in {found['luck_pct']:.0f} of 100 tries."
    if ahead <= 0:
        return f"{lead} {luck} Nothing here speaks for the rule."
    if found["luck_pct"] > 5 or found["best_luck_pct"] > 5:
        return f"{lead} {luck} The best of all {found['tried']} settings could be luck in {found['best_luck_pct']:.0f} of 100 cases. That is no proof: luck explains it."
    if found["first_best_then"] <= found["holding_then"]:
        return f"{lead} {luck} But the setting that was best in the first half did worse than holding in the second. That is no proof."
    return f"{lead} {luck} That is worth a longer look, not money: it is one stock and one past. The program's own tests ask for a hundred stocks, fixed rules and unseen years."

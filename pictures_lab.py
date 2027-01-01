"""PREREG37: the rules in sixteen trading pictures that were not tested here yet, on daily bars of about 500 Indian stocks. Rules fixed in PREREG37_SIXTEEN_PICTURES_2026-12-30.md.

`--check` says what the data is like, no result; `--study` is the registered look, once. The bars come from `indicator_lab.py --read`, the only step with keys.
Failure model (written before the code):
- A drawn line knows its turning points at once; a trader knows them two days later. A top or bottom counts only from the second evening after it.
- A gap, zone or level "holds" in a picture because the picture was drawn afterwards: only the first return is taken, and only on its own evening.
- A pattern without fixed numbers can be made to fit anything: every number stands in the rules file, and halving or raising each length must not turn the result (RULES holds them; the fixed shares, such as 10% or 61.8%, belong to what the pattern is).
- A volume average with today in it hides a burst: today is left out.
- Buying and selling volume apart ("delta") is not in daily bars. The absorption rule is a stand-in and is called one.
- Shares cannot be sold short over night: a pattern of a fall is a warning, judged on doing less than the average stock.
- With fewer draws than 1 / level no rule could pass: DRAWS is above it, and a test holds that.
- Companies that failed are missing: a rule that buys what has fallen looks better than it was.
- The log is public: means and counts only, no stock."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import classics_lab as cl
import critic
import indicator_lab as il
import scans_lab as sl
import technical_indicators as ti

log = logging.getLogger("pictures_lab")
VERSION, LEVEL, DRAWS = "prereg37-v1", 0.05 / 2**17, 4_000_000
Array = np.ndarray
Bars = Mapping[str, pd.Series]
Signal = tuple[Array, Array]          # (buy tonight?, sell tonight?)
KNOWN = 2          # sessions until a turning point is known


# ---------------------------------------------------------------- pieces
def _begins(x: pd.Series | Array) -> Array:
    """The evenings on which something is true and was not the evening before."""
    x = np.asarray(x, dtype=bool)
    return x & ~np.r_[False, x[:-1]]


def _never(b: Bars) -> Array:
    return np.zeros(len(b["c"]), dtype=bool)


def busy(b: Bars, window: int = 20, times: float = 1.5) -> Array:
    """Volume of at least `times` its average of the window before today."""
    return (b["v"] >= times * sl._mean(b["v"], window).shift()).to_numpy()


def green(b: Bars) -> Array:
    return (b["c"] > b["o"]).to_numpy()


def turns(x: Array, *, top: bool) -> tuple[Array, Array, Array, Array]:
    """For each evening the last two turning points known by then: (day, price) of the newest and (day, price) of the one before; day -1 and a blank price where there is none. A top is above the two days before it and not passed by the two after it, so of two equal days the first counts."""
    y = x if top else -x
    n = len(y)
    at = np.array([], dtype=int)
    if n > 2 * KNOWN:
        mid = y[KNOWN:n - KNOWN]
        at = np.flatnonzero((mid > y[KNOWN - 1:n - KNOWN - 1]) & (mid > y[KNOWN - 2:n - KNOWN - 2]) & (mid >= y[KNOWN + 1:n - KNOWN + 1]) & (mid >= y[KNOWN + 2:])) + KNOWN
    seen = np.searchsorted(at, np.arange(n) - KNOWN, side="right")
    days, prices = np.r_[-1, -1, at], np.r_[np.nan, np.nan, x[at]]
    return days[seen + 1], prices[seen + 1], days[seen], prices[seen]


def _line(d1: Array, p1: Array, d0: Array, p0: Array) -> tuple[Array, Array]:
    """(where the line through two points stands tonight, its slope a session)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        slope = np.where(d1 > d0, (p1 - p0) / np.maximum(d1 - d0, 1), np.nan)
    return p1 + slope * (np.arange(len(d1)) - d1), slope


def first_return(b: Bars, made: Array, low: Array, high: Array, keep: int) -> Array:
    """A zone (low, high) made on an evening: the first later session, within `keep`, whose low reaches it, if it closes green and above the zone's bottom. A newer zone takes the place of an older one."""
    l, c, up = b["l"].to_numpy(), b["c"].to_numpy(), green(b)
    out, zone = np.zeros(len(l), dtype=bool), None
    for d in range(len(l)):
        if zone and d - zone[0] > keep:
            zone = None
        if zone and l[d] <= zone[2]:
            out[d] = up[d] and c[d] > zone[1]
            zone = None
        if made[d]:
            zone = (d, low[d], high[d])
    return out


# ---------------------------------------------------------------- the rules
def fast_cross(b: Bars, short: int, long: int, length: int) -> Signal:
    """9 over 21 with RSI: the averages cross upwards, the close is above both, RSI above 50; out when they cross back."""
    a, z = ti.ema(b["c"], short), ti.ema(b["c"], long)
    return _begins(a > z) & ((b["c"] > a) & (ti.rsi(b["c"], length) > 50.0)).to_numpy(), _begins(a < z)


def busy_cross(b: Bars, short: int, long: int, window: int) -> Signal:
    """20 over 50 on heavy volume; out when they cross back."""
    a, z = ti.ema(b["c"], short), ti.ema(b["c"], long)
    return _begins(a > z) & busy(b, window), _begins(a < z)


def pull_back(b: Bars, short: int, long: int, ago: int) -> Signal:
    """A strong rise: the short average above the long one, both higher and farther apart than `ago` sessions before; the low reaches the short one and the day closes green above it. Out at a close below the long one."""
    a, z = sl._mean(b["c"], short), sl._mean(b["c"], long)
    strong = (a > z) & (a > a.shift(ago)) & (z > z.shift(ago)) & (a - z > (a - z).shift(ago))
    return (strong & (b["l"] <= a) & (b["c"] > a)).to_numpy() & green(b), (b["c"] < z).to_numpy()


def three_averages(b: Bars, short: int, long: int) -> Signal:
    """The 9 exponential above the 21 weighted above the 21 volume-weighted average, from the first such evening; out when the first falls below the last."""
    weight = np.arange(1.0, long + 1)
    fast = ti.ema(b["c"], short)
    middle = b["c"].rolling(long, min_periods=long).apply(lambda x: float(x @ weight) / weight.sum(), raw=True)
    slow = sl._mean(b["c"] * b["v"], long) / sl._mean(b["v"], long)
    return _begins((fast > middle) & (middle > slow)), (fast < slow).to_numpy()


def five_yes(b: Bars, short: int, long: int, length: int) -> Signal:
    """Volume above its average, close above the volume-weighted price of `short` sessions, RSI above 50, close above the short above the long average, ADX above 25: the first evening on which all say yes. Out at a close below the long average."""
    a, z = ti.ema(b["c"], short), ti.ema(b["c"], long)
    paid = sl._mean((b["h"] + b["l"] + b["c"]) / 3 * b["v"], short) / sl._mean(b["v"], short)
    yes = (b["c"] > paid) & (ti.rsi(b["c"], length) > 50.0) & (b["c"] > a) & (a > z) & (ti.adx(b["h"], b["l"], b["c"], length)[f"ADX_{length}"] > 25.0)
    return _begins((yes & (b["v"] > sl._mean(b["v"], short).shift())).to_numpy()), (b["c"] < z).to_numpy()


def flag(b: Bars, pole: int, rest: int, **_: int) -> Signal:
    """Not in RULES: the check of 1 January 2027 found too few trades for a verdict. Flag or pennant: a rise of 10% or more in `pole` sessions, a rest that gives back at most half of it, a close above the rest's highest price."""
    c = b["c"]
    foot, peak = c.shift(rest + pole + 1), c.shift(rest + 1)
    low, high = b["l"].shift().rolling(rest, min_periods=rest).min(), b["h"].shift().rolling(rest, min_periods=rest).max()
    calm = (peak >= 1.10 * foot) & (low >= peak - 0.5 * (peak - foot)) & (high - low <= 0.5 * (peak - foot))
    return _begins(calm & (c > high)), _never(b)


def triangle(b: Bars, window: int, **_: int) -> Signal:
    """Falling tops and rising bottoms, the last two of each known and not older than the window; the first close above the line through the tops."""
    t1, a1, t0, a0 = turns(b["h"].to_numpy(), top=True)
    u1, z1, u0, z0 = turns(b["l"].to_numpy(), top=False)
    line, _slope = _line(t1, a1, t0, a0)
    today = np.arange(len(t1))
    shape = (a1 < a0) & (z1 > z0) & (np.minimum(t0, u0) >= np.maximum(today - window, 0))
    return _begins(shape & (b["c"].to_numpy() > line)), _never(b)


def wedge(b: Bars, window: int, **_: int) -> Signal:
    """Rising wedge: rising tops and faster rising bottoms; the first close below the line through the bottoms. A warning."""
    t1, a1, t0, a0 = turns(b["h"].to_numpy(), top=True)
    u1, z1, u0, z0 = turns(b["l"].to_numpy(), top=False)
    over, slow = _line(t1, a1, t0, a0)
    under, fast = _line(u1, z1, u0, z0)
    today = np.arange(len(t1))
    shape = (slow > 0) & (fast > slow) & (over > under) & (np.minimum(t0, u0) >= np.maximum(today - window, 0))
    return _begins(shape & (b["c"].to_numpy() < under)), _never(b)


def structure(b: Bars, window: int, **_: int) -> Signal:
    """Break of structure: the last two bottoms rise, and the close passes the last known top, not older than the window."""
    t1, a1, _t, _a = turns(b["h"].to_numpy(), top=True)
    _u, z1, _v, z0 = turns(b["l"].to_numpy(), top=False)
    c = b["c"].to_numpy()
    return (z1 > z0) & (t1 >= np.maximum(np.arange(len(c)) - window, 0)) & (c > a1) & (np.r_[np.nan, c[:-1]] <= a1), _never(b)


def value_gap(b: Bars, keep: int, **_: int) -> Signal:
    """Fair value gap: the low stands above the high of two sessions ago, by 0.5% or more; bought at the first return into the gap."""
    under = b["h"].shift(2)
    return first_return(b, (b["l"] >= 1.005 * under).to_numpy(), under.to_numpy(), b["l"].to_numpy(), keep), _never(b)


def demand(b: Bars, keep: int, usual: int, **_: int) -> Signal:
    """Demand zone or order block: the last red candle before a green one whose body is at least twice the usual body and which closes above the red one's high; bought at the first return into the red candle's range."""
    body = (b["c"] - b["o"]).abs()
    made = green(b) & ((body >= 2 * sl._mean(body, usual).shift()) & (b["c"].shift() < b["o"].shift()) & (b["c"] > b["h"].shift())).to_numpy()
    return first_return(b, made, b["l"].shift().to_numpy(), b["h"].shift().to_numpy(), keep), _never(b)


def sweep(b: Bars, window: int, mean: int, **_: int) -> Signal:
    """Liquidity sweep: above the long average, the low dips under the lowest low of the window before, and the day closes back above it."""
    floor = b["l"].shift().rolling(window, min_periods=window).min()
    return ((b["l"] < floor) & (b["c"] > floor) & (b["c"] > sl._mean(b["c"], mean))).to_numpy() & green(b), _never(b)


def fibonacci(b: Bars, window: int, **_: int) -> Signal:
    """The highest price of the window came after its lowest and lies 10% or more above it; the low comes back to between half and 61.8% of that rise, for the first time since that highest price, and the day closes green above the 61.8% line."""
    h, l = b["h"].shift(), b["l"].shift()
    top, foot = h.rolling(window, min_periods=window).max(), l.rolling(window, min_periods=window).min()
    after = h.rolling(window, min_periods=window).apply(np.argmax, raw=True) > l.rolling(window, min_periods=window).apply(np.argmin, raw=True)
    half, deep = top - 0.5 * (top - foot), top - 0.618 * (top - foot)
    reached = after & (top >= 1.10 * foot) & (b["l"] <= half)
    swing = (top != top.shift()).cumsum()          # another highest price is another rise; a first return that was not bought uses it up
    first = reached & (reached.astype(int).groupby(swing).cumsum() == 1)
    return (first & (b["c"] > deep)).to_numpy() & green(b), _never(b)


def busiest_price(b: Bars, window: int, bins: int = 24) -> Array:
    """The price at which most was traded in the window before today: each session's volume at its middle price, in `bins` equal steps between the window's lowest and highest middle price."""
    n = len(b["c"])
    out = np.full(n, np.nan)
    if n <= window:
        return out
    price = np.lib.stride_tricks.sliding_window_view(((b["h"] + b["l"] + b["c"]) / 3).to_numpy(), window)[:-1]
    volume = np.lib.stride_tricks.sliding_window_view(b["v"].to_numpy(dtype=float), window)[:-1]
    low, high = price.min(axis=1), price.max(axis=1)
    step = np.where(high > low, (high - low) / bins, 1.0)
    place = np.clip(((price - low[:, None]) / step[:, None]).astype(int), 0, bins - 1)
    rows = np.arange(len(place))[:, None]
    total = np.bincount((rows * bins + place).ravel(), weights=np.nan_to_num(volume).ravel(), minlength=len(place) * bins).reshape(-1, bins)
    out[window:] = np.where(high > low, low + (total.argmax(axis=1) + 0.5) * step, low)
    return out


def volume_profile(b: Bars, window: int, **_: int) -> Signal:
    """Coming from above, the low reaches the busiest price of the window, and the day closes green above it."""
    busiest = busiest_price(b, window)
    before = np.r_[np.nan, b["l"].to_numpy()[:-1]]
    return (before > busiest) & (b["l"].to_numpy() <= busiest) & (b["c"].to_numpy() > busiest) & green(b), _never(b)


def absorption(b: Bars, window: int, **_: int) -> Signal:
    """A stand-in for "VWAP band, delta and absorption": the low reaches two spreads under the volume-weighted price of the window, volume is heavy, the body is at most a third of the day's range, and the close is in its upper half."""
    price = (b["h"] + b["l"] + b["c"]) / 3
    paid = sl._mean(price * b["v"], window) / sl._mean(b["v"], window)
    spread = (sl._mean(price**2 * b["v"], window) / sl._mean(b["v"], window) - paid**2).clip(lower=0.0) ** 0.5
    span = b["h"] - b["l"]
    return ((b["l"] <= paid - 2 * spread) & ((b["c"] - b["o"]).abs() <= span / 3) & (b["c"] >= b["l"] + span / 2) & (span > 0)).to_numpy() & busy(b, window), _never(b)


RULES: dict[str, tuple[Callable[..., Signal], int, dict[str, int]]] = {          # rule, side (1 bought, -1 a warning), settings; with `sessions` it is kept that long, without until its own exit
    "9 over 21 average with RSI": (fast_cross, 1, {"short": 9, "long": 21, "length": 14}),
    "20 over 50 average on heavy volume": (busy_cross, 1, {"short": 20, "long": 50, "window": 20}),
    "pull back in a strong rise": (pull_back, 1, {"short": 20, "long": 50, "ago": 5}),
    "9, 21 weighted, 21 volume-weighted average": (three_averages, 1, {"short": 9, "long": 21}),
    "five indicators say yes": (five_yes, 1, {"short": 20, "long": 50, "length": 14}),
    "triangle": (triangle, 1, {"window": 60, "sessions": 20}),
    "rising wedge breaks down": (wedge, -1, {"window": 60, "sessions": 20}),
    "break of structure": (structure, 1, {"window": 60, "sessions": 20}),
    "fair value gap": (value_gap, 1, {"keep": 20, "sessions": 20}),
    "demand zone": (demand, 1, {"keep": 40, "usual": 20, "sessions": 20}),
    "liquidity sweep": (sweep, 1, {"window": 20, "mean": 200, "sessions": 20}),
    "Fibonacci 50 to 61.8%": (fibonacci, 1, {"window": 60, "sessions": 20}),
    "volume profile, busiest price": (volume_profile, 1, {"window": 60, "sessions": 20}),
    "volume-weighted band with absorption (stand-in)": (absorption, 1, {"window": 20, "sessions": 20})}


# ---------------------------------------------------------------- the look
def held(market: cl.Market, name: str, chosen: Mapping[str, int], late: int = 0) -> Array:
    """(evenings x stocks) what is kept from the next opening price on."""
    rule, bars = RULES[name][0], sl.view(market)
    own = {k: v for k, v in chosen.items() if k != "sessions"}
    return il.holdings(market, "", dict(chosen), late=late, signal=lambda rows, s: rule(bars(rows, s), **own))


def study(market: cl.Market) -> dict[str, Any]:
    """All rules with their variants, judged together."""
    step, average = il.returns(market)
    months: dict[str, pd.Series] = {}
    variants: dict[str, dict[str, pd.Series]] = {}
    described: dict[str, dict[str, Any]] = {}
    for name, (_, side, chosen) in RULES.items():
        def net(hold: Array, side: int = side) -> pd.Series:
            found = il.money(market, hold, step, average)
            return side * found["made"] - found["cost"]
        hold = held(market, name, chosen)
        base, done = il.money(market, hold, step, average), il.trades(market, hold, average)
        without = hold.copy()
        without[:, int(np.argmax(side * base["gave"]))] = False
        months[name] = side * base["made"] - base["cost"]
        variants[name] = {"one day later": net(held(market, name, chosen, late=1)), "twice the cost": side * base["made"] - 2 * base["cost"], "without its best stock": net(without),
                          **{what: net(held(market, name, s)) for what, s in critic.settings(chosen).items()}}
        gross = done["against"] + 200.0 * cl.SIDE
        described[name] = {"before_cost": round(float((side * base["made"]).mean()), 4), "cost": round(float(base["cost"].mean()), 4), "trades": len(done), "rose_pct": round(float((done["result"] + 200.0 * cl.SIDE > 0).mean() * 100), 1),
                           "beat_average_pct": round(float((gross > 0).mean() * 100), 1), "a_trade_against_average_before_cost": round(float(gross.mean()), 3), "sessions_held": round(float(done["sessions"].mean()), 1),
                           "stocks_held": round(float(hold.sum(axis=1).mean()), 1), "a_year": round(il.a_year(market, base["whole"]), 2), "average_stock_a_year": round(il.a_year(market, np.r_[0.0, average[:-1]]), 2)}
        log.info("%s done", name)
    return {"version": VERSION, "months": len(next(iter(months.values()))), "judged": cl.look(months, variants, described, LEVEL, DRAWS)}


def check(market: cl.Market) -> dict[str, Any]:
    """What the data is like and how often each rule spoke; no result."""
    seen, flat = cl.check(market), np.zeros(len(market.index))
    counts = {name: len(il.trades(market, held(market, name, chosen), flat)) for name, (_, _, chosen) in RULES.items()}
    return seen | {"trades": counts, "ready": bool(seen["ready"] and min(counts.values()) >= il.LEAST_TRADES)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    for name, words in (("check", "what the data is like, no result"), ("study", "the registered look: once")):
        which.add_argument(f"--{name}", action="store_true", help=words)
    parser.add_argument("--bars", type=Path, default=Path("bars.parquet"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if os.environ.get("DATABASE_URL") or os.environ.get("UPSTOX_ANALYTICS_TOKEN"):
            raise RuntimeError("this step needs no key")
        whole = pd.read_parquet(args.bars)
        market = cl.Market({s: b.droplevel("stock") for s, b in whole.groupby(level="stock")})
        seen = check(market)
        if args.study and not seen["ready"]:
            raise RuntimeError("the data does not meet the rules' demands before the look")
        print(json.dumps(study(market) if args.study else seen, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

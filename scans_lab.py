"""PREREG35: the scans of a stock-screening website that were not tested yet, with plain settings, on daily bars of about 500 Indian stocks. Rules fixed in PREREG35_SCANS_2026-12-30.md.

`--check` says what the data is like, no result; `--study` is the registered look, once. The bars come from `indicator_lab.py --read`, the only step with keys.
Failure model (written before the code):
- A new high measured with today's own bar in the window can never be broken: today is left out, and `--check` counts how often each scan spoke.
- The chart of a week shows the running week: its RSI is worked out from the weeks that are over and today's close, never from Friday's.
- A week's high counts only on the week's last evening; that it is the last one is known from the calendar, not from prices.
- A scan that warns of a fall is judged on doing less than the average stock, not on rising.
- What a day after a narrow day does is a trade inside that day: another cost, and no night.
- That the next day moves more is not a gain: it is judged beside the usual day of the same stock and says no direction.
- With fewer draws than 1 / level no scan could pass, however good: DRAWS is above it, and a test holds that.
- Companies that failed are missing: a scan that buys what has fallen looks better than it was. A pass there is no proof.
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
import technical_indicators as ti
import test_lab as tl

log = logging.getLogger("scans_lab")
VERSION, LEVEL, DRAWS = "prereg35-v1", 0.05 / 2**15, 1_000_000
LEAST_TRADES, YEAR = 500, 252
Array = np.ndarray
Bars = Mapping[str, pd.Series]


# ---------------------------------------------------------------- one stock without gaps: the evenings on which a scan names it
def _crosses(x: pd.Series, level: float, up: bool) -> Array:
    """The evenings on which a line goes through a level."""
    before = x.shift()
    return ((x > level) & (before <= level) if up else (x < level) & (before >= level)).to_numpy()


def _mean(x: pd.Series, length: int) -> pd.Series:
    """The plain average of whole windows."""
    return x.rolling(length, min_periods=length).mean()


def weekly_rsi(c: pd.Series, week: Array, length: int) -> pd.Series:
    """RSI of the weekly closes as a chart shows it each evening: the weeks that are over, and the running week up to today."""
    last = np.r_[week[1:] != week[:-1], True]
    closes = pd.Series(c.to_numpy()[last])
    step = closes.diff()
    gain, loss = ti._rma(step.clip(lower=0.0), length).to_numpy(), ti._rma(-step.clip(upper=0.0), length).to_numpy()
    n = np.cumsum(last) - last          # how many weeks were over before this one
    whole = n >= 1
    past = np.where(whole, n - 1, 0)
    move = c.to_numpy() - closes.to_numpy()[past]
    up, down = (gain[past] * (length - 1) + np.maximum(move, 0.0)) / length, (loss[past] * (length - 1) + np.maximum(-move, 0.0)) / length
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(up + down > 0, 100.0 * up / (up + down), 50.0)
    return pd.Series(np.where(whole & np.isfinite(up + down), out, np.nan))


def weak_rsi(b: Bars, length: int, mean: int, **_: int) -> Array:
    """RSI falls below 40 while the stock is under its average: a warning."""
    return _crosses(ti.rsi(b["c"], length), 40.0, False) & (b["c"] < _mean(b["c"], mean)).to_numpy()


def oversold(b: Bars, length: int, mean: int, **_: int) -> Array:
    """RSI below 35 above the long average."""
    return ((ti.rsi(b["c"], length) < 35.0) & (b["c"] > _mean(b["c"], mean))).to_numpy()


def very_strong(b: Bars, length: int, **_: int) -> Array:
    """RSI above 75."""
    return (ti.rsi(b["c"], length) > 75.0).to_numpy()


def week_and_day(b: Bars, length: int, **_: int) -> Array:
    """The weekly RSI above 60 and the daily one going through 60."""
    return _crosses(ti.rsi(b["c"], length), 60.0, True) & (weekly_rsi(b["c"], b["week"].to_numpy(), length) > 60.0).to_numpy()


def in_order(b: Bars, long: int, **_: int) -> Array:
    """Close above the 20-, 50-, 150- and 200-day averages, and each above the next longer one; `long` is the longest, the others keep their share of it."""
    lines = [b["c"], *(_mean(b["c"], max(int(round(long * part)), 2)) for part in (0.10, 0.25, 0.75, 1.0))]
    return np.logical_and.reduce([(a > z).to_numpy() for a, z in zip(lines, lines[1:], strict=False)])


def year_high(b: Bars, window: int, **_: int) -> Array:
    """A close above every high of the window before today."""
    return (b["c"] > b["h"].shift().rolling(window, min_periods=window).max()).to_numpy()


def week_high(b: Bars, weeks: int, **_: int) -> Array:
    """On a week's last evening: its close above every high of the weeks before, on at least one and a half times their usual volume."""
    week, ends = b["week"].to_numpy(), b["ends"].to_numpy(dtype=bool)
    one = pd.DataFrame({"h": b["h"].to_numpy(), "v": b["v"].to_numpy(), "c": b["c"].to_numpy()}).groupby(week).agg({"h": "max", "v": "sum", "c": "last"})
    spoke = (one["c"] > one["h"].shift().rolling(weeks, min_periods=weeks).max()) & (one["v"] >= 1.5 * one["v"].shift().rolling(weeks, min_periods=weeks).mean())
    return ends & spoke.reindex(week).to_numpy(dtype=bool)


def gap_held(b: Bars, **_: int) -> Array:
    """Opened more than 2% above the last close and closed above its open."""
    return ((b["o"] > 1.02 * b["c"].shift()) & (b["c"] > b["o"])).to_numpy()


def narrow(b: Bars, window: int, **_: int) -> Array:
    """The next day's central pivot range is the narrowest of the last `window`: the close stands near the middle of the day's range."""
    width = (2 * b["c"] - b["h"] - b["l"]).abs() / (b["h"] + b["l"] + b["c"])
    return (width <= width.rolling(window, min_periods=window).min()).to_numpy()


def _trend(b: Bars, mean: int) -> tuple[Array, Array]:
    """(rising, falling): close, short average and long average in order; the short one is 0.4 of the long."""
    short, long = _mean(b["c"], max(int(round(mean * 0.4)), 2)), _mean(b["c"], mean)
    return ((b["c"] > short) & (short > long)).to_numpy(), ((b["c"] < short) & (short < long)).to_numpy()


def narrow_rising(b: Bars, window: int, mean: int, **_: int) -> Array:
    """A narrow range in a rise."""
    return narrow(b, window) & _trend(b, mean)[0]


def narrow_falling(b: Bars, window: int, mean: int, **_: int) -> Array:
    """A narrow range in a fall."""
    return narrow(b, window) & _trend(b, mean)[1]


Scan = Callable[..., Array]
KEPT: dict[str, tuple[Scan, int, dict[str, int]]] = {          # scan, side (1 bought, -1 a warning), settings; `sessions` is how long it is kept
    "RSI falls below 40 under the 50-day average": (weak_rsi, -1, {"length": 14, "mean": 50, "sessions": 20}),
    "RSI below 35 above the 200-day average": (oversold, 1, {"length": 14, "mean": 200, "sessions": 20}),
    "RSI above 75": (very_strong, 1, {"length": 14, "sessions": 20}),
    "weekly RSI above 60, daily goes through 60": (week_and_day, 1, {"length": 14, "sessions": 20}),
    "averages in order": (in_order, 1, {"long": 200, "sessions": 20}),
    "new one-year high": (year_high, 1, {"window": 252, "sessions": 20}),
    "20-week high with volume": (week_high, 1, {"weeks": 20, "sessions": 20}),
    "gap up that held": (gap_held, 1, {"sessions": 5})}
NEXT_DAY: dict[str, tuple[Scan, int, dict[str, int]]] = {
    "narrow range in a rise, next day up": (narrow_rising, 1, {"window": 10, "mean": 50}),
    "narrow range in a fall, next day down": (narrow_falling, -1, {"window": 10, "mean": 50})}
MOVES_MORE, WIDE = "narrow range, next day moves more", {"window": 10, "usual": 20}


# ---------------------------------------------------------------- the market
def view(market: cl.Market) -> Callable[[Array, int], Bars]:
    """(rows, stock) -> its bars, the number of each day's week, and whether the day is the market's last of that week."""
    week = (market.index.to_period("W").start_time.asi8 // (7 * 86_400 * 10**9)) if market.index.unit == "ns" else pd.factorize(market.index.to_period("W"))[0]
    ends, volume = np.r_[week[1:] != week[:-1], False], market.f["V"].to_numpy(dtype=float)

    def bars(rows: Array, s: int) -> Bars:
        return {"o": pd.Series(market.o[rows, s]), "h": pd.Series(market.h[rows, s]), "l": pd.Series(market.l[rows, s]), "c": pd.Series(market.c[rows, s]), "v": pd.Series(volume[rows, s]),
                "week": pd.Series(week[rows]), "ends": pd.Series(ends[rows])}
    return bars


def held(market: cl.Market, scan: Scan, chosen: Mapping[str, int], late: int = 0) -> Array:
    """(evenings x stocks) what is kept from the next opening price on."""
    bars = view(market)
    return il.holdings(market, "", {"sessions": chosen["sessions"]}, late=late, signal=lambda rows, s: (scan(bars(rows, s), **chosen), np.zeros(len(rows), dtype=bool)))


def named(market: cl.Market, scan: Scan, chosen: Mapping[str, int]) -> Array:
    """(evenings x stocks) which of the 500 a scan names, whatever is held."""
    bars, out = view(market), np.zeros(market.c.shape, dtype=bool)
    for s in np.flatnonzero(market.all.any(axis=0)):
        for rows in cl.pieces(market, s):
            if len(rows) > il.WARM:
                spoke = scan(bars(rows, s), **chosen)
                spoke[:il.WARM] = False
                out[rows, s] = spoke
    return out & market.all


def next_day(market: cl.Market, pick: Array, side: int, late: int = 0) -> dict[str, Any]:
    """In at the next opening price, out at that day's close. By month in %: `made` before cost against the average of the 500 on the same day, `cost`; `gave`: each stock's part in the judged months; `described`: trades there, how many rose, how many went the scan's way against the average, the average trade, trades a day, and what the money and the average stock made a year."""
    ahead, n = 1 + late, len(pick)
    bought = np.zeros(pick.shape, dtype=bool)
    bought[ahead:] = pick[:-ahead] & market.moves.open[ahead:]
    yesterday = np.vstack([np.zeros((1, pick.shape[1]), dtype=bool), market.all[:-1]])
    day = np.where(np.isfinite(market.c), market.moves.day, 0.0)
    many = np.maximum((yesterday & np.isfinite(market.c)).sum(axis=1), 1)
    average = np.where(yesterday, day, 0.0).sum(axis=1) / many
    part = 1.0 / np.maximum(bought.sum(axis=1), il.LEAST_HELD)
    over = side * np.where(bought, day - average[:, None], 0.0) * part[:, None]
    month = market.index.to_period("M")
    judged = (month >= pd.Period(cl.JUDGED[0])) & (month <= pd.Period(cl.JUDGED[1]))
    if n != len(judged):
        raise ValueError("another market")
    cost = tl.SAME_DAY_COST * bought.sum(axis=1) * part
    inside = bought & np.asarray(judged)[:, None]
    own, beside = day[inside], side * (day - average[:, None])[inside]
    line = side * np.where(bought, day, 0.0).sum(axis=1) * part - cost
    found = {"trades": int(inside.sum()), "rose_pct": round(float((own > 0).mean() * 100), 1), "beat_average_pct": round(float((beside > 0).mean() * 100), 1), "a_trade_against_average_before_cost": round(float(beside.mean() * 100), 3),
             "stocks_held": round(float(bought.sum(axis=1).mean()), 1), "a_year": round(il.a_year(market, line), 2), "average_stock_a_year": round(il.a_year(market, average), 2)} if inside.any() else {"trades": 0}
    return {"made": market.by_month(over.sum(axis=1)), "cost": market.by_month(cost), "gave": over[judged].sum(axis=0), "described": found}


def wider(market: cl.Market, window: int, usual: int, without: int | None = None) -> tuple[pd.Series, int, int]:
    """(by month: how much more of its usual day a stock moves after a narrow range than the average of the 500 on the same day, in % of a usual day; the stock that adds most; how many days)."""
    span = pd.DataFrame((market.h - market.l) / market.o)
    ratio = (span / span.shift().rolling(usual, min_periods=usual).mean()).to_numpy()
    pick, inside = named(market, narrow, {"window": window}), market.all.copy()
    if without is not None:
        pick[:, without] = False
    tomorrow = np.vstack([ratio[1:], np.full((1, ratio.shape[1]), np.nan)])
    good = np.isfinite(tomorrow)
    pick, inside = pick & good, inside & good
    count, all_ = pick.sum(axis=1), np.maximum(inside.sum(axis=1), 1)
    average = np.where(inside, tomorrow, 0.0).sum(axis=1) / all_
    over = np.where(pick, tomorrow - average[:, None], 0.0) / np.maximum(count, 1)[:, None]
    month = pd.PeriodIndex(np.r_[market.index[1:].to_period("M"), market.index[-1:].to_period("M")])          # by the day that moves
    spoke = count > 0
    line = (pd.Series(over.sum(axis=1)[spoke], index=month[spoke]).groupby(level=0).mean() * 100.0).loc[cl.JUDGED[0]:cl.JUDGED[1]]
    judged = np.asarray((month >= pd.Period(cl.JUDGED[0])) & (month <= pd.Period(cl.JUDGED[1])))
    use = judged & spoke
    days = pd.Series(1, index=month[use]).groupby(level=0).sum()          # a day weighs what it weighs in its month's mean
    return line, int(np.argmax((over[use] / days.reindex(month[use]).to_numpy()[:, None]).sum(axis=0))), int(pick[judged].sum())


# ---------------------------------------------------------------- the look
def study(market: cl.Market) -> dict[str, Any]:
    """All scans with their variants, judged together."""
    step, average = il.returns(market)
    months: dict[str, pd.Series] = {}
    variants: dict[str, dict[str, pd.Series]] = {}
    described: dict[str, dict[str, Any]] = {}
    for name, (scan, side, chosen) in KEPT.items():
        def net(hold: Array, side: int = side) -> pd.Series:
            found = il.money(market, hold, step, average)
            return side * found["made"] - found["cost"]
        hold = held(market, scan, chosen)
        base, done = il.money(market, hold, step, average), il.trades(market, hold, average)
        without = hold.copy()
        without[:, int(np.argmax(side * base["gave"]))] = False
        months[name] = side * base["made"] - base["cost"]
        variants[name] = {"one day later": net(held(market, scan, chosen, late=1)), "twice the cost": side * base["made"] - 2 * base["cost"], "without its best stock": net(without),
                          **{what: net(held(market, scan, s)) for what, s in critic.settings(chosen).items()}}
        gross = done["against"] + 200.0 * cl.SIDE
        described[name] = {"before_cost": round(float((side * base["made"]).mean()), 4), "cost": round(float(base["cost"].mean()), 4), "trades": len(done), "rose_pct": round(float((done["result"] + 200.0 * cl.SIDE > 0).mean() * 100), 1),
                           "beat_average_pct": round(float((gross > 0).mean() * 100), 1), "a_trade_against_average_before_cost": round(float(gross.mean()), 3), "stocks_held": round(float(hold.sum(axis=1).mean()), 1),
                           "a_year": round(il.a_year(market, base["whole"]), 2), "average_stock_a_year": round(il.a_year(market, np.r_[0.0, average[:-1]]), 2)}
        log.info("%s done", name)
    for name, (scan, side, chosen) in NEXT_DAY.items():
        pick = named(market, scan, chosen)
        base = next_day(market, pick, side)
        without = pick.copy()
        without[:, int(np.argmax(base["gave"]))] = False
        after = lambda p, late=0, side=side: (lambda m: m["made"] - m["cost"])(next_day(market, p, side, late))          # noqa: E731
        months[name] = base["made"] - base["cost"]
        variants[name] = {"one day later": after(pick, 1), "twice the cost": base["made"] - 2 * base["cost"], "without its best stock": after(without), **{what: after(named(market, scan, s)) for what, s in critic.settings(chosen).items()}}
        described[name] = {"before_cost": round(float(base["made"].mean()), 4), "cost": round(float(base["cost"].mean()), 4), **base["described"]}
        log.info("%s done", name)
    line, best, n = wider(market, **WIDE)
    months[MOVES_MORE] = line
    variants[MOVES_MORE] = {"without its best stock": wider(market, **WIDE, without=best)[0], **{what: wider(market, **s)[0] for what, s in critic.settings(WIDE).items()}}
    described[MOVES_MORE] = {"days": n, "unit": "% of the stock's usual day; no cost, no direction"}
    return {"version": VERSION, "months": len(line), "judged": cl.look(months, variants, described, LEVEL, DRAWS)}


def check(market: cl.Market) -> dict[str, Any]:
    """What the data is like and how often each scan spoke; no result."""
    seen, flat = cl.check(market), np.zeros(len(market.index))
    counts = {name: len(il.trades(market, held(market, scan, chosen), flat)) for name, (scan, _, chosen) in KEPT.items()}
    line, _, days = wider(market, **WIDE)
    counts |= {name: next_day(market, named(market, scan, chosen), side)["described"]["trades"] for name, (scan, side, chosen) in NEXT_DAY.items()} | {MOVES_MORE: days}
    return seen | {"trades": counts, "months_moves_more": len(line), "ready": bool(seen["ready"] and min(counts.values()) >= LEAST_TRADES and len(line) == seen["months"])}          # a month without a word would be a gap in the table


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

"""PREREG36: the 9 EMA with price action in 90 versions on all F&O stocks. Rules fixed in PREREG36_NINE_EMA_2026-12-30.md.

`--check`: how many stocks and trades in the last three months of the period; no result. `--study`: the registered look, once. Needs DATABASE_URL (which stocks) and UPSTOX_ANALYTICS_TOKEN; one-minute bars are read (GET), never stored or printed; no order.
Failure model (written before the code):
- A candle is used only when it is over: entries come one minute after its end. A turning point counts two candles after itself. A test changes the future and wants the same trades.
- A purchase and a short sale are one rule upside down: prices are turned round, so a slip in one shows in both; tested.
- Stop and target in the same minute: the stop counts. A minute (or day) that opens beyond the stop is left at its opening price, never at the better stop.
- Leaving "when a candle closes across the average" may not use that candle's own prices: it is left one minute after its end (daily: at the next open), and never later than the end.
- 90 versions: the best one looks good by luck. All are judged together, and the log says every one, not the best.
- Daily trades rise with the market: the average stock over the same days is taken off.
- A trade of the last days of a stretch has no end: daily trades need HOLD + 1 further sessions, and the averages 50 candles before the first one. So daily trades are missing at both ends of the period and are judged on DAILY_MONTHS.
- A session one stock did not have must not turn its move over two days into one of the average's days (`Market`).
- The log is public: counts, shares and means only, no stock."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import alert_rule_study as past
import buy_hour as bh
import critic
import picture_lab as pl
import ranked_lists as rl
import test_lab as tl

log = logging.getLogger("ema_lab")
VERSION, LEVEL, DRAWS = "prereg36-v1", 0.05 / 2**16 / 2, 3_000_000          # half of the lab's part for the versions within the day, half for the daily ones
LENGTH, OTHERS, TREND = 9, (5, 14), (21, 50)
SIZES, DAILY = (3, 5, 15, 60), pl.DAY          # minutes of a candle; a whole session
ENTRIES = ("touch", "touch and candle", "touch in a trend", "cross", "break and return", "turn")
EXITS = ("twice the risk", "close across", "end")
SLOPE, RECENT, REWARD = 3, 12, 2.0
COST, DAILY_COST, DAILY_RISK, HOLD = pl.COST, 0.40, (0.005, 0.12), 20
LEAST_A_MONTH, LEAST_STOCKS = pl.LEAST_A_MONTH, 150
MONTHS = pd.period_range(pl.FIRST, pl.LAST, freq="M")
DAILY_MONTHS = pd.period_range("2022-04", "2024-12", freq="M")          # before it the averages have no 50 days, after it a trade has no 21 further sessions
Array = np.ndarray
Version = tuple[int, str, str]          # minutes of the candle, entry, exit
VERSIONS: tuple[Version, ...] = tuple((size, entry, way) for size in (*SIZES, DAILY) for entry in ENTRIES for way in EXITS)
COLUMNS = ("day", "side", "made", "later", "lot")


# ---------------------------------------------------------------- signals
def _before(x: Array, by: int = 1) -> Array:
    """The values `by` candles earlier; blank at the beginning."""
    return np.r_[np.full(by, np.nan), x[:-by]] if by < len(x) else np.full(len(x), np.nan)


def _broke(k: Mapping[str, Array]) -> Array:
    """Did one of the RECENT candles before this one close above the last top known at that time?"""
    tops, n = pl.lows(-k["H"]), len(k["C"])
    known = np.searchsorted(tops, np.arange(n) - pl.TURN, side="right") - 1
    level = np.where(known >= 0, k["H"][tops[np.maximum(known, 0)]] if len(tops) else np.nan, np.nan)
    broke = (k["C"] > level) & (_before(k["C"]) <= level)
    total = np.cumsum(np.r_[0, broke])
    at = np.arange(n)
    return total[at] - total[np.maximum(at - RECENT, 0)] > 0


def entries(k: Mapping[str, Array], fair: Array | None, length: int = LENGTH) -> dict[str, Array]:
    """{entry: at the close of which candles one buys}. `fair`: the day's average price at each close, None for daily candles. Every line looks backwards only."""
    o, h, l, c = (k[x] for x in "OHLC")
    line, body = pl.average(c, length), np.abs(c - o)
    o1, h1, l1, c1 = (_before(x) for x in (o, h, l, c))
    green = c > o
    touch = (line > _before(line, SLOPE)) & (c1 > _before(line)) & (l <= line) & (c > line) & green
    engulfing = (c1 < o1) & (o <= c1) & (c >= o1)
    hammer = (np.minimum(o, c) - l >= 2 * body) & (h - np.maximum(o, c) <= body)
    middle, slow = (pl.average(c, n) for n in TREND)
    trend = (line > middle) & (middle > slow) & (True if fair is None else c > fair)
    out = {"touch": touch, "touch and candle": touch & (engulfing | hammer | (c > h1)), "touch in a trend": touch & trend, "cross": (c1 < _before(line)) & (c > line) & green & (c > h1),
           "break and return": touch & _broke(k), "turn": (h1 < _before(line)) & (c > h1)}
    warm = np.arange(len(c)) >= TREND[1]
    return {name: np.asarray(on, dtype=bool) & warm for name, on in out.items()}


def fair_price(days: pl.Days, size: int) -> Array:
    """The day's average price by rupees traded, at the end of every candle."""
    volume = days["V"]
    whole = np.cumsum((days["H"] + days["L"] + days["C"]) / 3.0 * volume, axis=1) / np.maximum(np.cumsum(volume, axis=1), 1e-9)
    return whole[:, np.minimum(np.arange(0, pl.DAY, size) + size, pl.DAY) - 1].ravel()


# ---------------------------------------------------------------- trades within the day, all days of a stock at once
def leave(days: pl.Days, day: Array, begun: Array, side: Array, stop: Array, goal: Array, until: Array) -> Array:
    """The result in % before cost of each trade: entered at the opening price of minute `begun`, left at the stop, the goal, or the opening price of minute `until`. Blank when it cannot be entered."""
    if not len(day):
        return np.array([], dtype=float)
    o, h, l = (days[x][day] for x in "OHL")
    row, minute, s = np.arange(len(day)), np.arange(pl.DAY)[None, :], side[:, None]
    entry = o[row, begun]
    risk = (entry - stop) * side / entry
    held = (minute >= begun[:, None]) & (minute < until[:, None])
    stopped = held & ((np.where(s > 0, l, h) - stop[:, None]) * s <= 0)
    reached = held & ((np.where(s > 0, h, l) - goal[:, None]) * s >= 0)
    hit = stopped | reached
    j, any_hit = hit.argmax(axis=1), hit.any(axis=1)
    opened = o[row, j]
    at_stop = np.where((opened - stop) * side <= 0, opened, stop)
    at_goal = np.where((opened - goal) * side >= 0, opened, goal)
    price = np.where(any_hit, np.where(stopped[row, j], at_stop, at_goal), o[row, until])
    good = (risk >= pl.RISK[0]) & (risk <= pl.RISK[1]) & (begun < until)
    return np.where(good, (price / entry - 1.0) * 100.0 * side, np.nan)


def _left(k: Mapping[str, Array], size: int, length: int, side: int) -> Array:
    """For every candle the minute at which one leaves because a LATER candle of the same day closes across the average; the end when none does."""
    turned = pl.turned(k, side)
    a_day = -(-pl.DAY // size)
    across = (turned["C"] < pl.average(turned["C"], length)).reshape(-1, a_day)
    end = np.minimum((np.arange(a_day) + 1) * size + 1, pl.OUT)
    minute = np.where(across, end[None, :], pl.OUT)
    after = np.minimum.accumulate(minute[:, ::-1], axis=1)[:, ::-1]
    return np.c_[after[:, 1:], np.full(len(after), pl.OUT)].ravel()


def within_day(days: pl.Days, size: int, length: int, lot: Array) -> dict[tuple[str, str], dict[str, Array]]:
    """{(entry, exit): its trades}: the first signal of each session that can be entered. `lot`: a side drawn for each session."""
    k, a_day = pl.candles(days, size), -(-pl.DAY // size)
    fair, found, left = fair_price(days, size), {}, {}
    for side in (1, -1):
        turned = pl.turned(k, side)
        found[side] = entries(turned, side * fair, length)
        found[side, "stop"] = side * np.minimum(turned["L"], np.nan_to_num(_before(turned["L"]), nan=np.inf))
        left[side] = _left(k, size, length, side)
    minute = (np.arange(len(k["C"])) % a_day + 1) * size + 1
    allowed = (minute > pl.FROM) & (minute <= pl.UNTIL + 1)
    out = {}
    for entry in ENTRIES:
        n = np.concatenate([np.flatnonzero(found[s][entry] & allowed) for s in (1, -1)])
        side = np.concatenate([np.full(int((found[s][entry] & allowed).sum()), s) for s in (1, -1)])
        order = np.argsort(n, kind="stable")
        n, side = n[order], side[order]
        day, begun = n // a_day, minute[n]
        stop = np.where(side > 0, found[1, "stop"][n], found[-1, "stop"][n])
        price = days["O"][day, begun]
        risk = (price - stop) * side / price
        can = (risk >= pl.RISK[0]) & (risk <= pl.RISK[1])
        n, side, day, begun, stop, price = (x[can] for x in (n, side, day, begun, stop, price))
        _, first = np.unique(day, return_index=True)
        n, side, day, begun, stop, price = (x[first] for x in (n, side, day, begun, stop, price))
        far, drawn = np.abs(price - stop), lot[day]
        end, across = np.full(len(day), pl.OUT), np.where(side > 0, left[1][n], left[-1][n])
        for way in EXITS:
            goal, until = (price + side * REWARD * far if way == EXITS[0] else side * np.inf), across if way == EXITS[1] else end
            late, late_until = np.minimum(begun + size, pl.OUT), np.where(side > 0, left[1][n + 1], left[-1][n + 1]) if way == EXITS[1] else end          # no signal is in a day's last candle
            lot_until = np.where(drawn > 0, left[1][n], left[-1][n]) if way == EXITS[1] else end
            out[entry, way] = {"day": day, "side": side, "made": leave(days, day, begun, side, stop, goal, until), "later": leave(days, day, late, side, stop, goal, late_until),
                               "lot": leave(days, day, begun, drawn, price - drawn * far, price + drawn * REWARD * far if way == EXITS[0] else drawn * np.inf, lot_until)}
    return out


# ---------------------------------------------------------------- trades over days
def one_daily(d: Mapping[str, Array], across: Array, begun: int, side: int, stop: float, way: str) -> tuple[float, int, bool] | None:
    """(result in % before cost, the session it ends in, whether at that session's open) of a trade entered at the open of session `begun`; None when it is not entered."""
    entry = d["O"][begun]
    far = (entry - stop) * side
    if not DAILY_RISK[0] <= far / entry <= DAILY_RISK[1]:
        return None
    goal = entry + side * REWARD * far if way == EXITS[0] else side * np.inf
    for i in range(begun, begun + HOLD + 1):
        opened, worst, best = d["O"][i], d["L" if side > 0 else "H"][i], d["H" if side > 0 else "L"][i]
        price, at_open = None, True
        if i > begun and ((opened - stop) * side <= 0 or (opened - goal) * side >= 0 or i == begun + HOLD or (way == EXITS[1] and across[i - 1])):
            price = opened
        elif (worst - stop) * side <= 0:
            price, at_open = stop, False
        elif (best - goal) * side >= 0:
            price, at_open = goal, False
        if price is not None:
            return float((price / entry - 1.0) * 100.0 * side), i, at_open
    return None


def over_days(days: pl.Days, length: int, lot: Array) -> dict[tuple[str, str], list[tuple]]:
    """{(entry, exit): [(session of the entry, side, result, its end, at the open?, the same one day later, with a side by lot)]}, one trade at a time."""
    k = pl.candles(days, DAILY)
    d = {"O": days["O"][:, 0], "H": days["H"].max(axis=1), "L": days["L"].min(axis=1)}
    found, across, stops = {}, {}, {}
    for side in (1, -1):
        turned = pl.turned(k, side)
        found[side], across[side] = entries(turned, None, length), turned["C"] < pl.average(turned["C"], length)
        stops[side] = side * np.minimum(turned["L"], np.nan_to_num(_before(turned["L"]), nan=np.inf))
    out: dict[tuple[str, str], list[tuple]] = {}
    for entry in ENTRIES:
        signals = sorted((int(n), s) for s in (1, -1) for n in np.flatnonzero(found[s][entry]))
        for way in EXITS:
            rows, free = [], 0
            for n, side in signals:
                begun = n + 1
                if begun < free or begun + HOLD + 1 >= len(d["O"]):
                    continue
                stop = float(stops[side][n])
                made = one_daily(d, across[side], begun, side, stop, way)
                if made is None:
                    continue
                other, far = int(lot[begun]), abs(d["O"][begun] - stop)
                rows.append((begun, side, *made, one_daily(d, across[side], begun + 1, side, stop, way), (other, one_daily(d, across[other], begun, other, d["O"][begun] - other * far, way))))
                free = made[1] + (not made[2])          # a trade that ended at an open leaves room for one at that very open
            out[entry, way] = rows
    return out


# ---------------------------------------------------------------- all stocks
def stock(stretches: Sequence[tuple[pl.Days, Sequence[dt.date]]], name: str) -> tuple[dict[tuple[int, Version], pd.DataFrame], dict[tuple[int, Version], list[tuple]], pd.DataFrame]:
    """(trades within the day by (length, version), daily trades with dates, its opening and closing price by date) of one stock."""
    inner: dict[tuple[int, Version], list] = {}
    outer: dict[tuple[int, Version], list] = {}
    prices = []
    for part, (days, dates) in enumerate(stretches):
        lot = np.random.default_rng([pl.SEED, part, *name.encode()]).choice([1, -1], size=len(dates))
        when = np.array(dates, dtype="datetime64[D]")
        prices.append(pd.DataFrame({"open": days["O"][:, 0], "close": days["C"][:, -1], "part": part}, index=when))
        for length in (LENGTH, *OTHERS):
            for size in SIZES:
                for (entry, way), t in within_day(days, size, length, lot).items():
                    inner.setdefault((length, (size, entry, way)), []).append(pd.DataFrame(t | {"day": when[t["day"]]}, columns=COLUMNS))
            for (entry, way), rows in over_days(days, length, lot).items():
                outer.setdefault((length, (DAILY, entry, way)), []).extend((name, when, *row) for row in rows)
    return {key: pd.concat(found, ignore_index=True) for key, found in inner.items()}, outer, pd.concat(prices) if prices else pd.DataFrame()


class Market:
    """What the average of all stocks did from one opening price to another, or to a close."""

    def __init__(self, prices: Mapping[str, pd.DataFrame]) -> None:
        """From each stock's opening and closing prices; a step over a missing session or a break between two stretches is no move."""
        opened, closed, part = (pd.DataFrame({name: p[what] for name, p in prices.items()}).sort_index() for what in ("open", "close", "part"))          # one calendar for all
        step = (opened.shift(-1) / opened - 1.0).where(part.shift(-1) == part).mean(axis=1).fillna(0.0)
        self.level, self.within = (1.0 + step).cumprod().shift(1, fill_value=1.0), (closed / opened - 1.0).mean(axis=1)

    def moved(self, begun: Any, end: Any, at_open: bool) -> float:
        """The average's move in % from the open of `begun` to the open of `end`, or to its close."""
        return float((self.level[end] / self.level[begun] * (1.0 if at_open else 1.0 + self.within[end]) - 1.0) * 100.0)


def against(rows: Sequence[tuple], market: Market) -> pd.DataFrame:
    """The daily trades with the average stock taken off."""
    out = []
    for name, when, begun, side, made, end, at_open, later, (other, lot) in rows:
        off = lambda s, first, x: None if x is None else x[0] - s * market.moved(when[first], when[x[1]], x[2])          # noqa: B023, E731
        out.append((name, when[begun], side, off(side, begun, (made, end, at_open)), off(side, begun + 1, later), off(other, begun, lot)))
    return pd.DataFrame(out, columns=("stock", *COLUMNS)).astype({"later": float, "lot": float})


def gather(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], first: dt.date, last: dt.date) -> tuple[dict[tuple[int, Version], pd.DataFrame], dict[str, int]]:
    """({(length, version): trades with their stock}, counts), one stock after the other."""
    inner: dict[tuple[int, Version], list] = {}
    outer: dict[tuple[int, Version], list] = {}
    prices, count = {}, {"stocks": 0, "sessions": 0, "left_out": 0, "months": 0, "unread": 0}
    for n, (name, key) in enumerate(keys.items(), 1):
        parts = [read(key, a, b) for a, b in past.months(first, last)]
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        if good := [p for p in parts if p is not None and not p.empty]:
            bars = pd.concat(good).sort_index()
            stretches, left = pl.sessions(bars[~bars.index.duplicated()])
            count["left_out"] += left
            if stretches:
                count["stocks"] += 1
                count["sessions"] += sum(len(dates) for _, dates in stretches)
                a, b, prices[name] = stock(stretches, name)
                for version, t in a.items():
                    inner.setdefault(version, []).append(t.astype({"side": "int8", "made": "float32", "later": "float32", "lot": "float32"}).assign(stock=np.int16(n)))
                for version, rows in b.items():
                    outer.setdefault(version, []).extend(rows)
        if n % 10 == 0:
            log.info("%s of %s stocks", n, len(keys))
    market = Market(prices)
    trades = {version: pd.concat(found, ignore_index=True) for version, found in inner.items()}
    return trades | {version: against(rows, market) for version, rows in outer.items()}, count


# ---------------------------------------------------------------- the look
def cost_of(version: Version) -> float:
    """Both ways, in %."""
    return DAILY_COST if version[0] == DAILY else COST


def by_month(t: pd.DataFrame, months: pd.PeriodIndex, what: str = "made") -> pd.DataFrame:
    """Mean and number of the trades of every one of these months."""
    return t[what].groupby(pd.PeriodIndex(t["day"], freq="M")).agg(["mean", "count"]).reindex(months)


def name_of(version: Version) -> str:
    """A version in words."""
    size, entry, way = version
    return f"{'daily' if size == DAILY else f'{size} minutes'} | {entry} | {way}"


def described(t: pd.DataFrame, cost: float) -> dict[str, Any]:
    """A version's plain figures, before cost unless said."""
    mean = lambda x: round(float(x.mean()), 3) if x.notna().any() else None          # noqa: E731
    a_stock = t.groupby("stock")["made"].mean() - cost
    return {"trades": len(t), "before_cost": mean(t["made"]), "gain_pct": round(float((t["made"] > cost).mean() * 100), 1), "bought": mean(t["made"][t["side"] > 0]), "sold": mean(t["made"][t["side"] < 0]), "side_by_lot": mean(t["lot"]), "one_candle_later": mean(t["later"]),
            "stocks_with_gain_pct": round(float((a_stock > 0).mean() * 100), 1), "years": {str(y): round(float(v), 3) for y, v in t["made"].groupby(pd.DatetimeIndex(t["day"]).year).mean().items()}}


def judge(trades: Mapping[tuple[int, Version], pd.DataFrame], versions: Sequence[Version], months: pd.PeriodIndex) -> dict[Version, dict[str, Any]]:
    """The versions of one group, judged together on the same months; what is described uses those months too."""
    kept = {(n, v): t[pd.PeriodIndex(t["day"], freq="M").isin(months)] for (n, v), t in trades.items() if v in versions and len(t)}
    out, series = {}, {}
    for version in versions:
        t = kept.get((LENGTH, version))
        if t is None or t.empty:
            out[version] = {"status": "TOO FEW", "trades": 0, "fewest_a_month": 0}
            continue
        counted = by_month(t, months)
        fewest = int(counted["count"].fillna(0).min())
        out[version] = {"status": "TOO FEW", "fewest_a_month": fewest} | described(t, cost_of(version))
        if fewest >= LEAST_A_MONTH:
            series[version] = counted["mean"] - cost_of(version)
    if not series:
        return out
    x = np.column_stack([m.to_numpy(dtype=float) for m in series.values()])
    luck, t_value, early = tl.chance_of_luck(x, DRAWS), tl.t_of(x), months <= pd.Period(pl.HALF)
    for n, (version, m) in enumerate(series.items()):
        t, cost = kept[LENGTH, version], cost_of(version)
        halves = [float(m[early].mean()), float(m[~early].mean())]
        best = t.groupby("stock")["made"].sum().idxmax()
        other = {f"the average of {k}": by_month(kept[k, version], months)["mean"] - cost for k in OTHERS if (k, version) in kept}
        second = critic.review(m, {"one candle later": by_month(t, months, "later")["mean"] - cost, "twice the cost": m - cost, "without its best stock": by_month(t[t["stock"] != best], months)["mean"] - cost, **other})
        good = luck[n] <= LEVEL and min(halves) > 0 and second["holds"] and len(other) == len(OTHERS)
        out[version] |= {"status": "CANDIDATE" if good else "NOT SHOWN", "month_after_cost": round(float(m.mean()), 3), "t": round(float(t_value[n]), 2), "chance_of_luck": round(float(luck[n]), 7), "halves": [round(h, 3) for h in halves], "critic": critic.shown(second)}
    return out


def look(trades: Mapping[tuple[int, Version], pd.DataFrame]) -> dict[str, Any]:
    """The registered look: the versions within the day together, the daily ones together."""
    inner = judge(trades, [v for v in VERSIONS if v[0] != DAILY], MONTHS)
    return {name_of(v): x for v, x in (inner | judge(trades, [v for v in VERSIONS if v[0] == DAILY], DAILY_MONTHS)).items()}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="how many stocks and trades, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import requests
    try:
        repo, today = fl.Db(url), dt.datetime.now(rl.ed.IST).date()
        keys = past.stock_keys(repo, today)
        names = sorted(s for s in bh.usual_value(repo, today) if s in keys)
        if len(names) < LEAST_STOCKS:
            raise RuntimeError(f"only {len(names)} stocks have a usual traded value")
        trades, count = gather({s: keys[s] for s in names}, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), pl.CHECK_FROM if args.check else pl.FIRST, pl.LAST)
        print(json.dumps({"version": VERSION, **count}, sort_keys=True))
        if args.check:
            for version in VERSIONS:
                print(json.dumps({name_of(version): len(trades.get((LENGTH, version), ()))}))
        elif count["unread"] > past.MAX_UNREAD * count["months"]:
            print(json.dumps({"status": "NO VERDICT"}))
        else:
            for version, said in look(trades).items():          # a line each: one long line would be cut in the log
                print(json.dumps({version: said}, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""PREREG29: do the two trading pictures the owner was sent work on the largest Indian stocks, and what are the hours of the day like? Rules fixed in PREREG29_TWO_PICTURES_2026-12-29.md.

`--check`: how often the pictures come, in the last three months of the period; no result. `--study`: the registered look, once. Needs DATABASE_URL (which stocks are the most traded) and UPSTOX_ANALYTICS_TOKEN; one-minute bars are read (GET), never stored or printed; no order.
Failure model (written before the code):
- A turning point is known only when later candles have shown it: it counts from TURN candles after itself, never earlier (public code marks it at the candle itself, which no trader can). A test changes the future and wants the same trades.
- A candle of four hours or one hour that is not over yet is not read.
- A purchase and a sale are the same rule upside down: prices are turned round, so a slip in one shows in both; tested.
- Stop and target in the same minute: the stop counts. A minute that opens beyond the stop is left at its opening price.
- The picture draws a perfect case. All cases count here, also those that never get to the target.
- A bar of a day that must stay closed: the period is fixed here and no later month is asked for.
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
import ranked_lists as rl
import test_lab as tl

log = logging.getLogger("picture_lab")
VERSION = "prereg29-v1"
FIRST, LAST, CHECK_FROM, HALF = dt.date(2022, 1, 3), dt.date(2025, 1, 31), dt.date(2024, 11, 1), "2023-06"
DAY, OUT, FROM, UNTIL = 375, 355, 15, 315          # minutes of a session; out at 15:10; signals from 9:30 to 14:30
TURN, COST, RISK = 2, 0.20, (0.002, 0.03)          # candles on each side of a turning point; % for both ways; smallest and largest distance of the stop
FAST, SLOW, EQUAL, LOWS, WAIT, RETEST, REWARD = 9, 15, 0.0015, 60, 40, 12, 4.0
ZONE_AGE, BUSY = 35, 20
RULES = ("sweep and cross", "three timeframes")
LEVEL, DRAWS, LEAST_A_MONTH, MAX_JUMP, SEED = 0.05 / 2**9, 200_000, 20, 0.20, 20281229
WINDOWS = {"09:15-09:45": (0, 30), "09:45-11:00": (30, 105), "11:00-12:00": (105, 165), "12:00-13:00": (165, 225), "13:00-14:00": (225, 285), "14:00-15:00": (285, 345), "15:00-15:30": (345, 375)}
Days = dict[str, np.ndarray]          # O, H, L, C, V: one row a session, one column a minute


# ---------------------------------------------------------------- candles
def candles(days: Days, size: int) -> dict[str, np.ndarray]:
    """All candles of `size` minutes one after the other; each session begins anew at 9:15 and its last candle may be shorter."""
    at = np.arange(0, DAY, size)
    return {"O": days["O"][:, at].ravel(), "H": np.maximum.reduceat(days["H"], at, axis=1).ravel(), "L": np.minimum.reduceat(days["L"], at, axis=1).ravel(),
            "C": days["C"][:, np.minimum(at + size, DAY) - 1].ravel(), "V": np.add.reduceat(days["V"], at, axis=1).ravel()}


def turned(k: Mapping[str, np.ndarray], side: int) -> dict[str, np.ndarray]:
    """The candles as they are (side 1) or upside down (side -1): a sale is a purchase there."""
    return dict(k) if side > 0 else {"O": -k["O"], "H": -k["L"], "L": -k["H"], "C": -k["C"], "V": k["V"]}


def lows(l: np.ndarray) -> np.ndarray:
    """Where the low is the lowest of itself and TURN candles on each side. Known only TURN candles later."""
    n = len(l)
    if n < 2 * TURN + 1:
        return np.array([], dtype=int)
    around = np.lib.stride_tricks.sliding_window_view(l, 2 * TURN + 1)
    return np.flatnonzero((l[TURN:n - TURN] == around.min(axis=1)) & (l[TURN:n - TURN] < around[:, :TURN].min(axis=1))) + TURN


def average(c: np.ndarray, length: int) -> np.ndarray:
    """The exponential average, begun at the first close."""
    return pd.Series(c).ewm(span=length, adjust=False).mean().to_numpy()


# ---------------------------------------------------------------- picture 1: the 9 and 15 averages and the sweep, five-minute candles
def sweep_and_cross(k: Mapping[str, np.ndarray]) -> list[tuple[int, float, float]]:
    """[(candle at whose end the purchase is decided, stop, target as a multiple of the risk)] of the first picture."""
    h, l, c = k["H"], k["L"], k["C"]
    fast, slow, bottoms, tops, out, free = average(c, FAST), average(c, SLOW), lows(l), lows(-h), [], 0
    for s in range(LOWS, len(c) - 1):
        known = np.searchsorted(bottoms, s - TURN, side="right")
        if s < free or known < 2:
            continue
        a, b = bottoms[known - 2], bottoms[known - 1]
        level = min(l[a], l[b])
        if s - a > LOWS or abs(l[a] - l[b]) > EQUAL * abs(c[s]) or not (l[s] < level and max(c[s], c[s + 1]) > level) or l[b + 1:s].min(initial=np.inf) < level:
            continue
        top = np.searchsorted(tops, s - TURN, side="right")
        if not top:
            continue
        shift, begun = h[tops[top - 1]], s + (c[s] <= level)
        crossed = broken = False
        for z in range(begun, min(s + WAIT, len(c) - 1)):
            if z > s and l[z] < l[s]:
                break
            crossed |= bool(fast[z] > slow[z] and fast[z - 1] <= slow[z - 1])
            broken |= bool(c[z] > shift)
            if not (crossed and broken and fast[z] > slow[z]):
                continue
            for r in range(z + 1, min(z + 1 + RETEST, len(c))):
                if fast[r] <= slow[r] or l[r] < l[s]:
                    break
                if l[r] <= fast[r] and c[r] > slow[r]:
                    out.append((r, float(l[z + 1:r + 1].min()), REWARD))
                    free = r
                    break
            break
    return out


# ---------------------------------------------------------------- picture 2: trend on 4 hours, structure on 1 hour, entry on 15 minutes
def rising(k: Mapping[str, np.ndarray], n: int) -> bool:
    """Do the last two known tops and the last two known bottoms rise, by the end of candle n?"""
    tops, bottoms = lows(-k["H"][:n + 1]), lows(k["L"][:n + 1])
    return bool(len(tops) > 1 and len(bottoms) > 1 and k["H"][tops[-1]] > k["H"][tops[-2]] and k["L"][bottoms[-1]] > k["L"][bottoms[-2]])


def zones(k: Mapping[str, np.ndarray]) -> list[tuple[int, float, float]]:
    """[(hour whose close broke a known top on heavy volume, bottom, top of the zone it left behind)]: the newest gap between three candles of the way up, or else the last falling candle before it. A break downwards ends all zones: (hour, nan, nan)."""
    o, h, l, c, v = (k[x] for x in "OHLCV")
    tops, bottoms, out, broken_top, broken_bottom = lows(-h), lows(l), [], -1, -1
    for n in range(BUSY, len(c)):
        top, bottom = np.searchsorted(tops, n - TURN, side="right"), np.searchsorted(bottoms, n - TURN, side="right")
        if bottom and bottoms[bottom - 1] != broken_bottom and c[n] < l[bottoms[bottom - 1]]:
            broken_bottom = bottoms[bottom - 1]
            out.append((n, np.nan, np.nan))
        if not top or tops[top - 1] == broken_top or c[n] <= h[tops[top - 1]]:
            continue
        broken_top = tops[top - 1]
        if v[n] <= v[n - BUSY:n].mean():
            continue
        start = broken_top + int(np.argmin(l[broken_top:n + 1]))
        gaps = [i for i in range(start + 1, n) if l[i + 1] > h[i - 1] and c[i] > o[i]]
        red = [i for i in range(max(start - 3, 0), n) if c[i] < o[i]]
        if gaps:
            out.append((n, float(h[gaps[-1] - 1]), float(l[gaps[-1] + 1])))
        elif red:
            out.append((n, float(l[red[-1]]), float(h[red[-1]])))
    return out


def three_timeframes(quarter: Mapping[str, np.ndarray], hour: Mapping[str, np.ndarray], four: Mapping[str, np.ndarray]) -> list[tuple[int, float, float]]:
    """[(15-minute candle at whose end the purchase is decided, stop, target as a price)] of the second picture."""
    found, out = zones(hour), []
    ends = [n for n, _, _ in found]
    used = -1
    for q in range(1, len(quarter["C"])):
        day, minute = q // 25, (q % 25 + 1) * 15
        whole_hours, whole_fours = day * 7 + min(minute // 60 + (minute == DAY), 7), day * 2 + (1 if minute >= 240 else 0) + (minute == DAY)
        i = int(np.searchsorted(ends, whole_hours - 1, side="right")) - 1
        if i < 0 or i == used or np.isnan(found[i][1]):
            continue
        n, bottom, top = found[i]
        if whole_hours - 1 - n > ZONE_AGE or (hour["C"][n:whole_hours] < bottom).any():
            continue
        l, c = quarter["L"][q], quarter["C"][q]
        if not (l <= top and c > bottom and c > quarter["H"][q - 1]) or not rising(four, whole_fours - 1):
            continue
        stop, goal = min(bottom, l), float(hour["H"][n:whole_hours].max())
        if goal - c >= c - stop > 0:
            out.append((q, float(stop), goal))
            used = i
    return out


# ---------------------------------------------------------------- the trade
def follow(days: Days, day: int, begun: int, side: int, stop: float, goal: float) -> float | None:
    """The result in % before cost of a trade entered at the opening price of minute `begun`; None when it is not entered. Prices are the true ones."""
    o, h, l = (days[x][day] for x in "OHL")
    entry = o[begun]
    if (entry - stop) * side <= 0 or (goal - entry) * side <= 0 or not RISK[0] <= abs(entry - stop) / entry <= RISK[1]:
        return None
    worst, best = (l, h) if side > 0 else (h, l)
    stopped, reached = (worst[begun:OUT] - stop) * side <= 0, (best[begun:OUT] - goal) * side >= 0
    hit = np.flatnonzero(stopped | reached)
    price = o[OUT]
    if len(hit):
        j = begun + int(hit[0])
        price = (o[j] if (o[j] - stop) * side <= 0 else stop) if stopped[hit[0]] else max(o[j], goal) if side > 0 else min(o[j], goal)
    return float((price / entry - 1.0) * 100.0 * side)


def cases(days: Days) -> dict[str, list[tuple[int, int, int, int, float, float]]]:
    """{rule: [(session, minute of the entry, minutes of its candle, side, stop, goal)]}: the first of a rule on each session."""
    out: dict[str, list] = {r: [] for r in RULES}
    five, quarter, hour, four = (candles(days, m) for m in (5, 15, 60, 240))
    for side in (1, -1):
        for n, stop, reward in sweep_and_cross(turned(five, side)):
            out[RULES[0]].append((n // 75, (n % 75 + 1) * 5 + 1, 5, side, side * stop, reward))
        for n, stop, goal in three_timeframes(*(turned(k, side) for k in (quarter, hour, four))):
            out[RULES[1]].append((n // 25, (n % 25 + 1) * 15 + 1, 15, side, side * stop, side * goal))
    for rule, found in out.items():
        first: dict[int, tuple] = {}
        for x in sorted(x for x in found if FROM < x[1] <= UNTIL + 1):
            first.setdefault(x[0], x)
        out[rule] = list(first.values())
    return out


def results(days: Days, dates: Sequence[dt.date], name: str) -> dict[str, list[dict[str, Any]]]:
    """Every trade of one stock with what is described beside it: one candle later, and with a side drawn by lot."""
    out: dict[str, list] = {r: [] for r in RULES}
    for r, rule in enumerate(RULES):
        for day, begun, size, side, stop, goal in cases(days)[rule]:
            entry = days["O"][day][begun]
            risk = abs(entry - stop)
            aim = entry + side * goal * risk if r == 0 else goal
            made = follow(days, day, begun, side, stop, aim)
            if made is None:
                continue
            lot = 1 if np.random.default_rng([SEED, r, day, *name.encode()]).integers(0, 2) else -1
            out[rule].append({"when": dates[day], "side": side, "made": made, "later": follow(days, day, begun + size, side, stop, aim),
                              "lot": follow(days, day, begun, lot, entry - lot * risk, entry + lot * abs(aim - entry))})
    return out


def hours(days: Days, before: np.ndarray) -> pd.DataFrame:
    """One line a session and window: size of the move, share of the volume, and the move counted in the direction the day had until then (for the first window: of the night)."""
    o, c, v = days["O"], days["C"], days["V"]
    rows = []
    for name, (a, b) in WINDOWS.items():
        move = (c[:, b - 1] / o[:, a] - 1.0) * 100.0
        so_far = o[:, a] / (o[:, 0] if a else before) - 1.0
        rows.append(pd.DataFrame({"window": name, "size": np.abs(move), "a_minute": np.abs(move) / np.sqrt(b - a), "volume": 100.0 * v[:, a:b].sum(axis=1) / v.sum(axis=1), "on": move * np.sign(so_far), "went_on": np.where((so_far != 0) & (move != 0), 100.0 * (move * so_far > 0), np.nan)}))
    return pd.concat(rows)


def sessions(bars: pd.DataFrame) -> tuple[list[tuple[Days, list[dt.date]]], int]:
    """([usable sessions as arrays, in stretches without a jump of the price], sessions left out). A split that is not put right would look like a fall: the averages begin anew after it."""
    whole, left, stretches, last = [], 0, [], None
    for when, raw in bars.groupby(pd.DatetimeIndex(bars.index).date):
        table = past.day_table(raw, DAY) if len(raw) and when.weekday() < 5 else None
        if table is None:
            left += 1
            continue
        if last is not None and abs(table["Open"].iloc[0] / last - 1.0) > MAX_JUMP:
            stretches.append(whole)
            whole = []
        whole.append((when, table))
        last = float(table["Close"].iloc[-1])
    out = []
    for part in [*stretches, whole]:
        if part:
            out.append(({short: np.stack([t[n].to_numpy(dtype=float) for _, t in part]) for short, n in zip("OHLCV", ("Open", "High", "Low", "Close", "Volume"), strict=True)}, [d for d, _ in part]))
    return out, left


def gather(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], first: dt.date, last: dt.date) -> tuple[dict[str, list], pd.DataFrame, dict[str, int]]:
    """(all trades, the hours by window, counts) of all stocks, one after the other."""
    trades: dict[str, list] = {r: [] for r in RULES}
    count, clock = {"stocks": 0, "sessions": 0, "left_out": 0, "months": 0, "unread": 0}, []
    for n, (name, key) in enumerate(keys.items(), 1):
        parts = [read(key, a, b) for a, b in past.months(first, last)]
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        good = [p for p in parts if p is not None and not p.empty]
        if good:
            bars = pd.concat(good).sort_index()
            stretches, left = sessions(bars[~bars.index.duplicated()])
            count["left_out"] += left
            count["stocks"] += 1
            for days, dates in stretches:
                count["sessions"] += len(dates)
                for rule, found in results(days, dates, name).items():
                    trades[rule] += found
                clock.append(hours(days, np.r_[np.nan, days["C"][:-1, -1]]).groupby("window", sort=False).agg(["sum", "count"]))
        if n % 10 == 0:
            log.info("%s of %s stocks", n, len(keys))
    return trades, sum(clock[1:], clock[0]) if clock else pd.DataFrame(), count


# ---------------------------------------------------------------- the look
def look(trades: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """The registered look at both rules together."""
    tables = {rule: pd.DataFrame(found) for rule, found in trades.items()}
    months = pd.period_range(FIRST, LAST, freq="M")
    by_month, out = {}, {}
    for rule, t in tables.items():
        counted = t.groupby(pd.PeriodIndex(pd.to_datetime(t["when"]), freq="M"))["made"].agg(["mean", "size"]).reindex(months) if len(t) else pd.DataFrame({"mean": np.nan, "size": 0}, index=months)
        if counted["size"].fillna(0).min() < LEAST_A_MONTH:
            out[rule] = {"status": "TOO FEW", "trades": len(t), "fewest_a_month": int(counted["size"].fillna(0).min())}
        else:
            by_month[rule] = counted["mean"] - COST
    if not by_month:
        return out
    x = pd.DataFrame(by_month)
    luck, t_value, early = tl.chance_of_luck(x.to_numpy(), DRAWS), tl.t_of(x.to_numpy()), x.index <= pd.Period(HALF)
    for n, rule in enumerate(x.columns):
        t, halves = tables[rule], [float(x[rule][early].mean()), float(x[rule][~early].mean())]
        mean = lambda s: round(float(s.dropna().mean()), 4)
        out[rule] = {"status": "CANDIDATE" if luck[n] <= LEVEL and min(halves) > 0 else "NOT SHOWN", "month_after_cost": round(float(x[rule].mean()), 4), "t": round(float(t_value[n]), 2), "chance_of_luck": round(float(luck[n]), 6), "halves": [round(h, 4) for h in halves],
                     "described": {"trades": len(t), "a_trade_before_cost": mean(t["made"]), "one_candle_later": mean(t["later"].astype(float)), "side_by_lot": mean(t["lot"].astype(float)), "gain_after_cost_pct": round(float((t["made"] > COST).mean() * 100), 1),
                                   "bought": mean(t["made"][t["side"] > 0]), "sold": mean(t["made"][t["side"] < 0]), "years": {str(y): round(float(v), 4) for y, v in t.groupby(pd.to_datetime(t["when"]).dt.year)["made"].mean().items()}}}
    return out


def clock_table(clock: pd.DataFrame) -> dict[str, Any]:
    """The hours of the day as means."""
    names = {"size": "move_pct", "a_minute": "speed", "volume": "volume_share_pct", "on": "went_on_by_pct", "went_on": "went_on_share_pct"}
    return {w: {new: round(float(clock.loc[w, (old, "sum")] / clock.loc[w, (old, "count")]), 4) for old, new in names.items()} for w in clock.index}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="how often do the pictures come? no result")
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
        names = bh.most_traded({s: v for s, v in bh.usual_value(repo, today).items() if s in keys})
        if len(names) < bh.STOCKS:
            raise RuntimeError(f"only {len(names)} stocks have a usual traded value")
        trades, clock, count = gather({s: keys[s] for s in names}, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), CHECK_FROM if args.check else FIRST, LAST)
        said: dict[str, Any] = {"version": VERSION, **count}
        if args.check:
            said["trades"] = {r: len(t) for r, t in trades.items()}
        elif count["unread"] > past.MAX_UNREAD * count["months"]:
            said["status"] = "NO VERDICT"
        else:
            said |= {"look": look(trades), "hours": clock_table(clock)}
        print(json.dumps(said, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

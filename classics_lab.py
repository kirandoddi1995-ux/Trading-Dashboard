"""PREREG31: the Turtle rules, and Microsoft Qlib's 158 price measures with a learning model, on large Indian stocks. Rules fixed in PREREG31_TURTLE_AND_QLIB_2026-12-29.md.

`--check`: what the data is like, no result. `--study`: the registered look, once. Needs DATABASE_URL (share codes) and UPSTOX_ANALYTICS_TOKEN; daily bars are read (GET), never stored or printed; no order.
Failure model (written before the code):
- A rule that only buys earns whatever the market earns: every result counts against the average large stock over the same days.
- A break is seen while it happens: the purchase is made at the broken price, or at the opening price when that is higher, never lower.
- Purchase and stop on the same day: the order is not known from daily bars, so the stop counts.
- A position carried into a day leaves at the first line it meets: at the opening price when that is already beyond one, else at the higher of the two.
- A week with a holiday must not hold two sets of ten with the whole money: the old ten leave when the new ones come.
- A measure of tonight must not hold tomorrow: a test changes the future and wants the same measures. The model of a year is taught on weeks whose outcome was known before that year began.
- A split the provider missed would look like a break: a step outside `reason_guesses.JUMP` ends the stock's position at the last good close and its history begins anew.
- A number of settings can always be found that worked: `critic` asks for the same result one day later and with every setting halved and raised by half.
- The log is public: means and counts only, no stock."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import critic
import month_model as mm
import ranked_lists as rl
import reason_guesses as rg
import test_lab as tl
import touch_model as tm

log = logging.getLogger("classics_lab")
VERSION = "prereg31-v1"
JUDGED, HALF, LEVEL, DRAWS = ("2016-01", "2025-01"), "2020-06", 0.05 / 2**11, 400_000
SIDE = 0.0020                                                            # a purchase or a sale of shares that are kept overnight: 0.40% both ways, as PREREG9
UNIT, UNITS, STOP, N_DAYS, HALF_N = 0.0002, 4, 2.0, 20, 0.5              # the account's risk on one N a unit; most units a stock; stop in N; days of N; step to the next unit in N
SYSTEMS = {"turtle, system 1": {"entry": 20, "exit": 10}, "turtle, system 2": {"entry": 55, "exit": 20}}
SAFE = 55                                                                # system 1 skips a break after a good one, but never this one
WINDOWS, WEEK, TEN, TAUGHT_FROM = (5, 10, 20, 30, 60), 5, 10, "2012-07"
MODEL = {"learning_rate": 0.2, "max_leaf_nodes": 210, "max_depth": 8, "l2_regularization": 580.9768, "max_iter": 1000, "early_stopping": True, "n_iter_no_change": 50, "random_state": 20291229}
SHOWN, SESSIONS, LEAST_STOCKS, SEED = 52, (235, 252), 60, 20281231
Frame = pd.DataFrame


class Market:
    """The bars as arrays: one row a session, one column a stock."""

    def __init__(self, bars: Mapping[str, Frame]) -> None:
        """Prices on which nothing was traded are blank."""
        f = rg.frames(bars)
        for short, name in (("H", "High"), ("L", "Low")):
            f[short] = pd.DataFrame({s: b[name].astype(float) for s, b in sorted(bars.items())}).reindex(f["C"].index)
        whole = f["O"].notna() & f["C"].notna() & (f["H"] >= f["L"]) & (f["L"] > 0)
        self.f = {k: v.where(whole) for k, v in f.items()}
        self.f["V"] = f["V"].where(whole).fillna(0.0).where(whole)
        self.step, value = rg.moves(self.f)["step"], self.f["C"] * self.f["V"]
        inside = mm.members(self.f["C"], value, mm.rankings(self.step.index))
        group = tl.groups(value, inside)
        self.index, self.all, self.large = self.step.index, group["all"].to_numpy(), group["large"].to_numpy()
        self.o, self.h, self.l, self.c = (self.f[k].to_numpy(dtype=float) for k in "OHLC")
        self.moves = tl.Moves(self.step, {"open": self.f["O"], "close": self.f["C"]}, group["all"])
        gain = self.step.to_numpy(dtype=float)
        yesterday = np.vstack([np.zeros((1, self.large.shape[1]), dtype=bool), self.large[:-1]])
        with np.errstate(invalid="ignore"):
            self.average = np.nan_to_num(np.array([np.nanmean(g[w]) if (w & np.isfinite(g)).any() else 0.0 for g, w in zip(gain, yesterday, strict=True)]))
            self.average_day = np.nan_to_num(np.array([np.nanmean(g[w]) if (w & np.isfinite(g)).any() else 0.0 for g, w in zip(self.c / self.o - 1.0, yesterday, strict=True)]))

    def by_month(self, made: np.ndarray) -> pd.Series:
        """A line of sessions summed by month, in %, the judged months only."""
        month = self.index.to_period("M")
        return (pd.Series(made, index=month).groupby(level=0).sum() * 100.0).loc[JUDGED[0]:JUDGED[1]]


# ---------------------------------------------------------------- the Turtle rules
def true_range(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    """N at the end of each day: begun as the mean of the first N_DAYS true ranges, then 19 parts old and 1 part new."""
    before = np.r_[c[0], c[:-1]]
    spans = np.maximum(h, before) - np.minimum(l, before)
    out = np.full(len(c), np.nan)
    if len(c) >= N_DAYS:
        out[N_DAYS - 1] = spans[:N_DAYS].mean()
        for n in range(N_DAYS, len(c)):
            out[n] = (out[n - 1] * (N_DAYS - 1) + spans[n]) / N_DAYS
    return out


def turtle_stock(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray, may: np.ndarray, average: np.ndarray, average_day: np.ndarray, entry: int, leave: int, skips: bool, late: int = 0, ends: bool = False) -> tuple[np.ndarray, np.ndarray, list[tuple[int, float]]]:
    """One stock without gaps. (what it made against the average large stock a session, before cost; cost; each ended trade: its last row and its result after cost, per rupee bought). `ends`: a price jump follows, so what is still held is sold at the last close. `may`: large on the evening before. `late`: sessions between the break and the purchase, then at the opening price."""
    n = len(c)
    made, cost, ended = np.zeros(n), np.zeros(n), []
    size, high, low = true_range(h, l, c), pd.Series(h), pd.Series(l)
    top, safe, bottom = (x.shift().to_numpy() for x in (high.rolling(entry).max(), high.rolling(max(SAFE, entry)).max(), low.rolling(leave).min()))
    units: list[tuple[float, float]] = []          # (price, shares for one rupee of account)
    stop = last_fill = 0.0
    paid = won = 0.0
    shadow: list[float] | None = None          # the break that was seen last: [price, N]; it lost when it went 2 N against it before the exit
    good_before, waiting = False, -1
    for d in range(1, n):
        if not (np.isfinite(top[d]) and np.isfinite(bottom[d]) and size[d - 1] > 0):
            continue
        # the break seen last, traded or not
        if shadow is not None:
            loses = shadow[0] - STOP * shadow[1]
            if l[d] <= loses and loses >= bottom[d]:
                good_before, shadow = False, None
            elif l[d] < bottom[d]:
                good_before, shadow = min(o[d], bottom[d]) > shadow[0], None
        begun = h[d] > top[d] and shadow is None
        skipped = skips and good_before
        if begun:
            shadow = [max(o[d], top[d]), size[d - 1]]
            if l[d] <= shadow[0] - STOP * shadow[1]:
                good_before, shadow = False, None
        fresh = 0.0
        if not units:
            price = None
            if late:
                if waiting == d:
                    price, waiting = o[d], -1
                elif waiting < d and may[d] and ((begun and not skipped) or (skips and h[d] > safe[d])):
                    waiting = d + late
            elif may[d] and begun and not skipped:
                price = max(o[d], top[d])
            elif may[d] and skips and h[d] > safe[d]:
                price = max(o[d], safe[d])
            if price is not None:
                units, last_fill, stop, won, paid = [(price, UNIT / size[d - 1])], price, price - STOP * size[d - 1], 0.0, 0.0
                fresh = price
        old = [] if fresh else list(units)
        out = o[d] if old and (o[d] <= stop or o[d] < bottom[d]) else None
        while out is None and units and len(units) < UNITS and h[d] >= last_fill + HALF_N * size[d - 1]:
            price = max(o[d], last_fill + HALF_N * size[d - 1])
            units.append((price, UNIT / size[d - 1]))
            last_fill, stop = price, price - STOP * size[d - 1]
        if not units:
            continue
        new = units[len(old):]
        if out is None:
            out = max([stop] * bool(l[d] <= stop) + [bottom[d]] * bool(old and l[d] < bottom[d]), default=None)
        if out is None and ends and d == n - 1:
            out = c[d]
        end = c[d] if out is None else out
        today = sum(q * (end - c[d - 1]) for _, q in old) + sum(q * (end - p) for p, q in new)
        beside = sum(q for _, q in old) * c[d - 1] * average[d] + sum(q * p for p, q in new) * average_day[d]
        fee = SIDE * (sum(q * p for p, q in new) + (sum(q for _, q in units) * end if out is not None else 0.0))
        made[d], cost[d] = today - beside, fee
        won, paid = won + today - beside - fee, paid + sum(q * p for p, q in new)
        if out is not None:
            ended.append((d, won / paid))
            units = []
    return made, cost, ended


def pieces(market: Market, stock: int) -> list[np.ndarray]:
    """The rows of one stock on which it traded, cut where the price jumped."""
    rows = np.flatnonzero(np.isfinite(market.c[:, stock]))
    if not len(rows):
        return []
    ratio = market.c[rows[1:], stock] / market.c[rows[:-1], stock]
    return np.split(rows, np.flatnonzero((ratio < rg.JUMP[0]) | (ratio > rg.JUMP[1])) + 1)


def turtle(market: Market, entry: int, exit: int, *, skips: bool, late: int = 0) -> tuple[pd.Series, pd.Series, list[float]]:
    """(by month before cost against the average large stock, cost, every trade that ended in the judged months) of one system over all stocks."""
    month = market.index.to_period("M")
    judged = (month >= pd.Period(JUDGED[0])) & (month <= pd.Period(JUDGED[1]))
    made, cost, ended = np.zeros(len(market.index)), np.zeros(len(market.index)), []
    may = np.vstack([np.zeros((1, market.large.shape[1]), dtype=bool), market.large[:-1]])
    for s in np.flatnonzero(market.large.any(axis=0)):
        parts = pieces(market, s)
        for k, rows in enumerate(parts):
            if len(rows) > max(entry, SAFE):
                a, b, trades = turtle_stock(market.o[rows, s], market.h[rows, s], market.l[rows, s], market.c[rows, s], may[rows, s], market.average[rows], market.average_day[rows], entry, exit, skips, late, ends=k + 1 < len(parts))
                made[rows] += a
                cost[rows] += b
                ended += [result for d, result in trades if judged[rows[d]]]
    return market.by_month(made), market.by_month(cost), ended


# ---------------------------------------------------------------- Qlib's measures
def measures(f: Mapping[str, Frame], rows: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Qlib's "Alpha158" on the given evenings: (evenings x stocks x 158, names). The volume-weighted price of a day is not in daily bars: the mean of high, low and close stands for it. A window with a day missing is blank."""
    o, h, l, c, v = (f[k] for k in "OHLCV")
    tiny, before, out = 1e-12, c.shift(), {}
    upper, lower, span = np.maximum(o, c), np.minimum(o, c), h - l + tiny
    out |= {"KMID": (c - o) / o, "KLEN": (h - l) / o, "KMID2": (c - o) / span, "KUP": (h - upper) / o, "KUP2": (h - upper) / span, "KLOW": (lower - l) / o, "KLOW2": (lower - l) / span, "KSFT": (2 * c - h - l) / o, "KSFT2": (2 * c - h - l) / span,
            "OPEN0": o / c, "HIGH0": h / c, "LOW0": l / c, "VWAP0": (h + l + c) / 3.0 / c}
    busy, change, volume_change = np.log(v + 1.0), c - before, v - v.shift()
    ratio, busy_ratio = c / before, np.log(v / v.shift().where(v.shift() > 0) + 1.0)
    weighted = (ratio - 1.0).abs() * v
    there = c.notna() & before.notna()
    up, down = (change > 0).astype(float).where(there), (change < 0).astype(float).where(there)
    kept = {name: x.to_numpy(dtype=np.float32)[rows] for name, x in out.items()}
    for d in WINDOWS:
        roll = lambda x, d=d: x.rolling(d, min_periods=d)
        slope, fit, rest = line(c.to_numpy(dtype=float), d)
        highest, lowest = place(h.to_numpy(dtype=float), d, True), place(l.to_numpy(dtype=float), d, False)
        top, bottom = roll(h).max(), roll(l).min()
        moved, volume_moved = roll(change.abs()).sum() + tiny, roll(volume_change.abs()).sum() + tiny
        gain, loss = roll(change.clip(lower=0)).sum() / moved, roll((-change).clip(lower=0)).sum() / moved
        more, less = roll(volume_change.clip(lower=0)).sum() / volume_moved, roll((-volume_change).clip(lower=0)).sum() / volume_moved
        found = {"ROC": c.shift(d) / c, "MA": roll(c).mean() / c, "STD": roll(c).std() / c, "BETA": slope / c, "RSQR": fit, "RESI": rest / c, "MAX": top / c, "MIN": bottom / c, "QTLU": roll(c).quantile(0.8) / c, "QTLD": roll(c).quantile(0.2) / c,
                 "RANK": roll(c).rank(pct=True), "RSV": (c - bottom) / (top - bottom + tiny), "IMAX": highest / d, "IMIN": lowest / d, "IMXD": (highest - lowest) / d, "CORR": roll(c).corr(busy), "CORD": roll(ratio).corr(busy_ratio),
                 "CNTP": roll(up).mean(), "CNTN": roll(down).mean(), "CNTD": roll(up).mean() - roll(down).mean(), "SUMP": gain, "SUMN": loss, "SUMD": gain - loss, "VMA": roll(v).mean() / (v + tiny), "VSTD": roll(v).std() / (v + tiny),
                 "WVMA": roll(weighted).std() / (roll(weighted).mean() + tiny), "VSUMP": more, "VSUMN": less, "VSUMD": more - less}
        kept |= {f"{name}{d}": np.asarray(x, dtype=np.float32)[rows] for name, x in found.items()}
        log.info("measures of %s sessions done", d)
    x = np.stack(list(kept.values()), axis=2)
    x[~np.isfinite(x)] = np.nan
    return x, list(kept)


def line(c: np.ndarray, d: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(slope, share explained, distance of the last value) of a straight line through each window of d closes."""
    slope, fit, rest = (np.full(c.shape, np.nan) for _ in range(3))
    if len(c) >= d:
        w = np.lib.stride_tricks.sliding_window_view(c, d, axis=0)
        x = np.arange(d) - (d - 1) / 2.0
        mean = w.mean(axis=2)
        b = (w @ x) / (x @ x)
        spread = ((w - mean[:, :, None]) ** 2).sum(axis=2)
        slope[d - 1:], rest[d - 1:] = b, w[:, :, -1] - (mean + b * x[-1])
        fit[d - 1:] = np.divide(b * b * (x @ x), spread, out=np.full(spread.shape, np.nan), where=spread > 0)
    return slope, fit, rest


def place(x: np.ndarray, d: int, highest: bool) -> np.ndarray:
    """At which day of each window (1 the oldest, d tonight) the highest or lowest value stands; of equals the first."""
    out = np.full(x.shape, np.nan)
    if len(x) >= d:
        w = np.lib.stride_tricks.sliding_window_view(x if highest else -x, d, axis=0)
        whole = np.isfinite(w).all(axis=2)
        out[d - 1:] = np.where(whole, np.where(np.isfinite(w), w, -np.inf).argmax(axis=2) + 1.0, np.nan)
    return out


def weeks(index: pd.DatetimeIndex) -> np.ndarray:
    """The last session of each week that has WEEK + 2 sessions after it."""
    last = np.flatnonzero(np.r_[index.to_period("W")[1:] != index.to_period("W")[:-1], False])
    return last[last + WEEK + 2 < len(index)]


def picks(market: Market, x: np.ndarray, evenings: np.ndarray) -> np.ndarray:
    """The model's word for each evening and stock, blank before the judged months: one model a year, taught on all weeks whose outcome was known before it began, the last SHOWN of them only to tell when to stop."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    came = np.where(market.all[evenings], market.moves.held(WEEK)[evenings], np.nan)
    ranked = pd.DataFrame(came).rank(axis=1, pct=True).to_numpy() - 0.5
    said, year = np.full(came.shape, np.nan), market.index[evenings].year.to_numpy()
    begin = pd.Timestamp(TAUGHT_FROM)
    for now in range(int(JUDGED[0][:4]), int(JUDGED[1][:4]) + 1):
        first = int(np.searchsorted(market.index, pd.Timestamp(now, 1, 1)))
        known = np.flatnonzero((evenings + 1 + WEEK < first) & (market.index[evenings] >= begin))
        taught, shown = known[:-SHOWN], known[-SHOWN:]
        rows = lambda part: (np.isfinite(ranked[part]))
        a, b = rows(taught), rows(shown)
        model = HistGradientBoostingRegressor(**MODEL).fit(x[taught][a], ranked[taught][a], X_val=x[shown][b], y_val=ranked[shown][b])
        asked = np.flatnonzero(year == now)
        mine = market.large[evenings[asked]] & np.isfinite(x[asked]).any(axis=2)
        part = np.full(mine.shape, np.nan)
        part[mine] = model.predict(x[asked][mine])
        said[asked] = part
        log.info("%s: taught on %s lines, %s rounds", now, int(a.sum()), model.n_iter_)
    return said


def ten_a_week(market: Market, said: np.ndarray, evenings: np.ndarray, *, late: int = 0, sessions: int = WEEK) -> tuple[pd.Series, pd.Series, float]:
    """(by month before cost against the average large stock, cost, share of the ten that are new each week): the ten best of each week's end, kept `sessions` sessions; when that is longer than a week, a part of the money each."""
    level, n = market.moves.level, len(market.index)
    made, cost, before, fresh = np.zeros(n), np.zeros(n), set(), []
    for k, evening in enumerate(evenings):
        following = evenings[k + 1] + 1 + late if k + 1 < len(evenings) else n - 1
        row, begun = np.where(market.moves.open[min(evening + 1 + late, n - 1)], said[k], np.nan), evening + 1 + late
        mine = np.flatnonzero(np.isfinite(row))
        if len(mine) < LEAST_STOCKS:
            continue
        ten = mine[np.argsort(-row[mine], kind="stable")[:TEN]]
        end = min(begun + sessions, n - 1, following if sessions <= WEEK else n - 1)
        beside = np.flatnonzero(market.large[evening])
        curve = lambda s, a=begun, b=end: np.diff((level[a:b + 1, s] / level[a, s]).mean(axis=1))
        part = min(WEEK / sessions, 1.0)
        made[begun:end] += (curve(ten) - curve(beside)) * part
        new = len(set(ten) - before) / TEN if sessions == WEEK else 1.0          # what stays is neither sold nor bought again
        fresh.append(new)
        cost[begun] += 2.0 * SIDE * new * part
        before = set(ten)
    return market.by_month(made), market.by_month(cost), float(np.mean(fresh)) if fresh else 0.0


# ---------------------------------------------------------------- the look
def look(months: Mapping[str, pd.Series], variants: Mapping[str, Mapping[str, pd.Series]], described: Mapping[str, Mapping[str, Any]], level: float | None = None, draws: int | None = None) -> dict[str, Any]:
    """The registered look at all rules together; `level` and `draws` are a later test's own."""
    table = pd.DataFrame(months)
    luck, t, early, out = tl.chance_of_luck(table.to_numpy(), draws or DRAWS), tl.t_of(table.to_numpy()), table.index <= pd.Period(HALF), {}
    for n, name in enumerate(table.columns):
        halves, asked = [float(table[name][early].mean()), float(table[name][~early].mean())], critic.review(table[name], variants[name])
        good = luck[n] <= (level or LEVEL) and min(halves) > 0 and asked["holds"]
        out[name] = {"status": "CANDIDATE" if good else "NOT SHOWN", "a_month": round(float(table[name].mean()), 4), "t": round(float(t[n]), 2), "chance_of_luck": round(float(luck[n]), 6), "halves": [round(h, 4) for h in halves], "critic": critic.shown(asked), "described": dict(described[name])}
    return out


def study(market: Market) -> dict[str, Any]:
    """All rules with their variants, then the look."""
    months, variants, described = {}, {}, {}
    for name, chosen in SYSTEMS.items():
        skips = name.endswith("1")
        net = lambda s, late=0, skips=skips: (lambda r: r[0] - r[1])(turtle(market, **s, skips=skips, late=late))
        made, cost, ended = turtle(market, **chosen, skips=skips)
        months[name], variants[name] = made - cost, {"one day later": net(chosen, 1), **{what: net(s) for what, s in critic.settings(chosen).items()}}
        described[name] = {"before_cost": round(float(made.mean()), 4), "cost": round(float(cost.mean()), 4), "trades": len(ended), "trades_with_gain": round(float(np.mean(np.array(ended) > 0)), 3), "a_trade_pct": round(float(np.mean(ended)) * 100, 3)}
        log.info("%s done", name)
    evenings = weeks(market.index)
    x, names = measures(market.f, evenings)
    if len(names) != 158:
        raise RuntimeError(f"{len(names)} measures")
    said = picks(market, x, evenings)
    name = "qlib, ten a week"
    made, cost, new = ten_a_week(market, said, evenings)
    months[name], net = made - cost, lambda **how: (lambda r: r[0] - r[1])(ten_a_week(market, said, evenings, **how))
    variants[name] = {"one day later": net(late=1), "kept half a week": net(sessions=2), "kept a week and a half": net(sessions=8)}
    came = np.where(np.isfinite(said), market.moves.held(WEEK)[evenings], np.nan)
    ranks = [pd.Series(a).corr(pd.Series(b), method="spearman") for a, b in zip(said, came, strict=True) if np.isfinite(a).sum() >= LEAST_STOCKS]
    described[name] = {"before_cost": round(float(made.mean()), 4), "cost": round(float(cost.mean()), 4), "new_each_week": round(new, 3), "rank_correlation": round(float(np.nanmean(ranks)), 4), "weeks": len(ranks)}
    return {"version": VERSION, "months": len(months[name]), "judged": look(months, variants, described)}


def check(market: Market) -> dict[str, Any]:
    """What the data is like; no result."""
    month = market.index.to_period("M")
    judged = np.flatnonzero((month >= pd.Period(JUDGED[0])) & (month <= pd.Period(JUDGED[1])))
    stocks, years = (market.large & np.isfinite(market.c))[judged].sum(axis=1), pd.Series(1, index=market.index.year).groupby(level=0).sum().loc[2012:2024]
    evenings = weeks(market.index)
    return {"months": int(month[judged].nunique()), "large_fewest": int(stocks.min()), "weeks": len(evenings), "members_first_week_taught": int(market.all[evenings[market.index[evenings] >= pd.Timestamp(TAUGHT_FROM)][0]].sum()), "sessions_by_year": {int(y): int(n) for y, n in years.items()},
            "ready": bool(month[judged].nunique() == 109 and stocks.min() >= 95 and len(years) == 13 and years.between(*SESSIONS).all())}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import nse_industry
    import share_codes
    from momentum_paper import upstox_loader
    try:
        members = share_codes.current(nse_industry.members(), share_codes.read(fl.Db(url), dt.datetime.now(rl.ed.IST).date()))
        bars = tm.read({s: "NSE_EQ|" + row["isin"] for s, row in members.items()}, lambda last, days: upstox_loader(token, today=last, days=days))
        if max(b.index[-1] for b in bars.values()) > pd.Timestamp(tm.LAST):
            raise RuntimeError(f"the bars go past {tm.LAST}: sealed")
        market = Market(bars)
        seen = check(market)
        if args.study and not seen["ready"]:
            raise RuntimeError("the data does not meet the rules' demands before the look")
        print(json.dumps(seen if args.check else study(market), sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

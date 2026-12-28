"""PREREG25: the chance that a distance is touched within 1, 5 and 20 sessions, against two simple ways. Rules fixed in PREREG25_CHANCE_OF_A_TOUCH_2026-12-28.md.

`--check`: what the data is like, no result. `--study`: the registered look, once. Needs UPSTOX_ANALYTICS_TOKEN; daily bars are read (GET), never stored; prints counts and shares, never a price or a stock.
Failure model (written before the code):
- It could know its own future: inputs end at the close, a year learns only from windows that had ended before it, `own_year` counts only windows that ended by tonight (each tested by changing the future).
- A day that must stay closed: LAST is the last day asked of the provider.
- An unhandled split is a touch of everything: a step outside JUMP blanks every window it lies in; a mad high or low is replaced and counted.
- Right on average and wrong for every kind of stock or in most years: judged by the chance said, by year and by fifth.
- Days beside each other share their windows and all stocks fall together: the two simple ways are beaten by months, in blocks, or not at all.
- Fifty million chances do not fit in memory: a year at a time, only sums are kept."""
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

import range_model as rm
import ranked_lists as rl
import reason_guesses as rg
import stock_ranges as sr

log = logging.getLogger("touch_model")
VERSION = "prereg25-v1"
START, LAST = dt.date(2011, 9, 1), dt.date(2025, 2, 28)
DISTANCES, SIDES = (0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.20), ("up", "down")
EDGES, LEAST_CASES, LEAST_GROUPS = np.arange(0.05, 1.0, 0.1), 1000, 6
NEAR, NEAR_YEAR, NEAR_FIFTH = 4.0, 6.0, 4.0
MONTHS = {1: rm.MONTHS, 5: rm.MONTHS, 20: rm.MONTHS - 1}          # no window of 20 sessions begun in February 2025 is over by the 28th
BLOCKS, SEED, POINTS = (3, 6, 12), 20261229, (0.05, 99.95)
SESSIONS, MIN_SHARE, WAYS = (244, 252), 0.95, ("forecast", "own_year", "textbook")
TABLE = np.linspace(0.0, 1.0, 101)          # the points of the live table
Frame = pd.DataFrame


def _within(x: Frame, low: float, high: float) -> Frame:
    """True where a figure lies between the two, ends included."""
    return (x >= low) & (x <= high)


def market(bars: Mapping[str, Frame]) -> tuple[dict[str, Frame], dict[str, int]]:
    """({C, H, L: one row a session, a stock's day without a bar standing still; move: its daily log moves, blank over a jump}, what was put right)."""
    keep = rg.frames(bars)["C"]
    close = keep.ffill()
    wide = {a: pd.DataFrame({s: b[n].astype(float) for s, b in sorted(bars.items())}).reindex(index=keep.index, columns=keep.columns) for a, n in (("O", "Open"), ("H", "High"), ("L", "Low"))}
    body = wide["O"].where(wide["O"] > 0).where(keep.notna())
    body = body.where(_within(body / close, *rl.JUMP))
    top, foot = close.where(~(body > close), body), close.where(~(body < close), body)
    high, low = wide["H"].where(keep.notna()), wide["L"].where(keep.notna())
    fine = {"H": _within(high / close, 1.0 - 1e-9, rl.JUMP[1]), "L": _within(low / close, rl.JUMP[0], 1.0 + 1e-9)}
    ratio = close / close.shift()
    move = np.log(ratio.where(_within(ratio, *rl.JUMP)))
    mended = {"wrong highs": int((high.notna() & ~fine["H"]).sum().sum()), "wrong lows": int((low.notna() & ~fine["L"]).sum().sum()), "jumps": int((ratio.notna() & move.isna()).sum().sum())}
    return {"C": close, "H": high.where(fine["H"], top), "L": low.where(fine["L"], foot), "move": move}, mended


def excursions(m: Mapping[str, Frame], sessions: int) -> dict[str, np.ndarray]:
    """{side: how far, in logs, the price went that way within the next `sessions`}; blank when a day of the window is not known."""
    known = rm.ahead(m["move"], sessions).notna()
    top, foot = m["H"].rolling(sessions, min_periods=sessions).max().shift(-sessions), m["L"].rolling(sessions, min_periods=sessions).min().shift(-sessions)
    return {"up": np.log(top / m["C"]).where(known).clip(lower=0.0).to_numpy(), "down": np.log(m["C"] / foot).where(known).clip(lower=0.0).to_numpy()}


def far(distance: float, side: str) -> float:
    """A distance of the price in logs."""
    return float(np.log1p(distance) if side == "up" else -np.log1p(-distance))


def simple(m: Mapping[str, Frame], gone: Mapping[str, np.ndarray], sessions: int) -> Callable[[str, float], dict[str, np.ndarray]]:
    """A function (side, distance) -> {way: its chances, one row a session} for the two ways the forecast must beat."""
    from statistics import NormalDist
    spread = (m["move"].rolling(20, min_periods=20).std() * np.sqrt(sessions)).to_numpy()
    grid = np.linspace(0.0, 8.0, 8001)
    normal = np.array([2.0 * (1.0 - NormalDist().cdf(z)) for z in grid])

    def ways(side: str, distance: float) -> dict[str, np.ndarray]:
        """Both ways for one distance."""
        d = far(distance, side)
        hit = pd.DataFrame(np.where(np.isfinite(gone[side]), (gone[side] >= d).astype(float), np.nan))
        with np.errstate(divide="ignore", invalid="ignore"):
            z = np.where(spread > 0, d / spread, np.nan)
        return {"own_year": hit.shift(sessions).rolling(rm.YEAR, min_periods=rm.YEAR).mean().to_numpy(), "textbook": np.where(np.isfinite(z), np.interp(np.nan_to_num(z, nan=8.0), grid, normal), np.nan)}
    return ways


def chance(past: np.ndarray, x: np.ndarray) -> np.ndarray:
    """The share of the sorted `past` that is at least `x`."""
    return 1.0 - np.searchsorted(past, x, side="left") / len(past)


def one_horizon(m: Mapping[str, Frame], sessions: int) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """({"groups", "years", "fifths": sums of chances said and of touches; "months": squared errors of the three ways; "distances"}, the live table and counts)."""
    days, y, gone = m["C"].index, rm.ahead(m["move"], sessions).to_numpy(), excursions(m, sessions)
    x = rm.inputs(m["move"], m["C"].notna())
    base, ways = x[..., rm.OWN.index(rm.BASE)], simple(m, gone, sessions)
    known = np.isfinite(x).all(axis=2) & (base > 0)
    ended = known & np.isfinite(y) & np.isfinite(gone["up"]) & np.isfinite(gone["down"])
    judged, sums, left = np.asarray((days >= rm.FIRST) & (days <= rm.LAST)), [], 0
    both = {(side, d): ways(side, d) for side in SIDES for d in DISTANCES}
    ready = known & np.all([np.isfinite(both[key][way]) for key in both for way in WAYS[1:]], axis=0)
    for year in sorted(set(days[judged].year)):
        start, before = int(np.argmax(days.year == year)), ended.copy()
        before[max(start - sessions, 0):] = False          # a window that ends in the new year has not ended before it
        weights, _, _ = rm.learn(x[before], y[before])
        past, size = rm.expected(x[before], weights), rm.expected(x, weights)
        table = {side: np.sort(gone[side][before] / past) for side in SIDES}
        now = ready & (judged & (days.year == year))[:, None]
        left += int((now & ~ended).sum())
        rows = now & ended
        row = np.nonzero(rows)[0]
        month, tonight = days[row].to_period("M"), size[rows]
        fifth = np.ceil(pd.Series(tonight).groupby(row).rank(pct=True, method="first") * 5).astype(int).to_numpy()
        for (side, d), others in both.items():
            hit = (gone[side][rows] >= far(d, side)).astype(float)
            said = chance(table[side], far(d, side) / tonight)
            middle = (said >= EDGES[0]) & (said < EDGES[-1])
            sums.append(pd.DataFrame({"side": side, "distance": d, "year": int(year), "month": month, "fifth": fifth, "group": np.digitize(said, EDGES), "middle": middle, "n": 1, "said": said, "hit": hit, "forecast": (said - hit) ** 2, **{w: (others[w][rows] - hit) ** 2 for w in WAYS[1:]}})
                        .groupby(["side", "distance", "year", "month", "fifth", "group", "middle"], observed=True).sum().reset_index())
        log.info("%s sessions, %s done", sessions, year)
    everything = pd.concat(sums, ignore_index=True)
    fixed = rm.expected(x, np.array(sr.LEARNT[sessions][0]))          # the expected size the app stores every morning
    old = ended & (np.arange(len(days)) < int(np.argmax(days.year == rm.LAST.year)) - sessions)[:, None]
    live = {side: [round(float(v), 4) for v in np.quantile(gone[side][old] / fixed[old], TABLE)] for side in SIDES}
    add = lambda by, some: some.groupby(by)[["n", "said", "hit"]].sum()
    middle = everything[everything["middle"]]
    march = middle[middle["month"] == pd.Period("2020-03")]
    return ({"groups": add(["side", "group"], middle), "years": add(["side", "year"], middle), "fifths": add(["side", "fifth"], middle), "months": everything.groupby("month")[["n", *WAYS]].sum(), "distances": add(["side", "distance"], everything), "march": add(["side"], march)},
            {"live": live, "left_out": left, "cases": int(everything["n"].sum() / len(both))})


def judge(s: Mapping[str, Frame], months: int = rm.MONTHS) -> dict[str, Any]:
    """The four registered demands on one horizon."""
    off = lambda t: (t["hit"] - t["said"]) / t["n"] * 100.0
    groups = s["groups"][s["groups"]["n"] >= LEAST_CASES]
    often = all((off(groups).loc[side].abs() <= NEAR).all() and len(groups.loc[side]) >= LEAST_GROUPS for side in SIDES if side in groups.index.get_level_values(0)) and set(groups.index.get_level_values(0)) == set(SIDES)
    years = off(s["years"]).unstack("side").reindex(rm.FULL_YEARS)
    fifths = off(s["fifths"]).unstack("side")
    lost = s["months"][list(WAYS)].div(s["months"]["n"], axis=0).sort_index()
    if len(lost) != months:
        raise RuntimeError(f"{len(lost)} months to judge, not {months}")
    better, beats = {}, []
    for way in WAYS[1:]:
        gain = lost[way] - lost["forecast"]
        low, high = rl.interval(gain.to_numpy(), BLOCKS, SEED, POINTS)
        halves = [float(gain[gain.index < rm.HALF.to_period("M")].mean()), float(gain[gain.index >= rm.HALF.to_period("M")].mean())]
        better[way] = {"gain_pct": round(float(gain.mean() / lost[way].mean() * 100), 2), "interval": [low, high], "halves": halves}
        beats.append(low > 0 and min(halves) > 0)
    in_years, in_fifths = bool((years.abs() <= NEAR_YEAR).sum().ge(rm.GOOD_YEARS).all()), bool((fifths.abs() <= NEAR_FIFTH).all().all() and fifths.shape == (rm.FIFTHS, 2))
    shown = lambda t: {f"{a} {b}": [int(r["n"]), round(r["said"] / r["n"] * 100, 1), round(r["hit"] / r["n"] * 100, 1)] for (a, b), r in t.iterrows()}
    return {"PASSED": bool(often and in_years and in_fifths and all(beats)), "as_often_as_said": bool(often), "years": in_years, "fifths": in_fifths, "better": [bool(b) for b in beats], "against": better,
            "described": {k: shown(s[k]) for k in ("groups", "years", "fifths", "distances")} | {"march_2020": {side: [round(float(r["said"] / r["n"] * 100), 1), round(float(r["hit"] / r["n"] * 100), 1)] for side, r in s["march"].iterrows()}}}


def check(m: Mapping[str, Frame], mended: Mapping[str, int]) -> dict[str, Any]:
    """What the data is like; no touch is counted."""
    days = m["C"].index
    by_year = {str(y): int((days.year == y).sum()) for y in range(2012, 2025)}
    judged = days[(days >= rm.FIRST) & (days <= rm.LAST)]
    ready = m["move"].notna().rolling(rm.YEAR, min_periods=rm.YEAR).sum().ge(rm.YEAR)
    return {"version": VERSION, "sessions_by_year": by_year, "first": str(days[0].date()), "last": str(days[-1].date()), "months": len(judged.to_period("M").unique()), "ready": all(SESSIONS[0] <= by_year[str(y)] <= SESSIONS[1] for y in rm.FULL_YEARS),
            "stocks_with_a_year": {str(y): int(ready[days.year == y].sum(axis=1).median()) for y in rm.FULL_YEARS}, **mended}


def study(m: Mapping[str, Frame]) -> dict[str, Any]:
    """The registered look."""
    out: dict[str, Any] = {"version": VERSION}
    for sessions in rm.HORIZONS:
        sums, beside = one_horizon(m, sessions)
        out[str(sessions)] = judge(sums, MONTHS[sessions]) | beside
    return out


def read(keys: Mapping[str, str], load: Callable[[dt.date, int], Callable[[str], Frame]]) -> dict[str, Frame]:
    """Each stock's daily bars from START to LAST, in two requests: the provider gives at most ten years at once."""
    middle = dt.date(2018, 6, 30)

    def part(last: dt.date, days: int) -> dict[str, Frame]:
        """The bars of one period. A company listed later answers with nothing, and that is no failure: the answers are counted, for each period alone."""
        one, answered = load(last, days), []

        def noted(key: str) -> Frame:
            """One stock's bars, counted when they came."""
            bars = one(key)
            answered.append(key)
            return bars
        out = rg.read_all(keys, noted, pause=0.3)
        if len(answered) < MIN_SHARE * len(keys):
            raise RuntimeError(f"only {len(answered)} of {len(keys)} requests up to {last} were answered")
        return out
    late, early = part(LAST, (LAST - middle).days - 1), part(middle, (middle - START).days)
    log.info("%s stocks have bars, %s of them before July 2018", len(late), len(early))
    out = {s: pd.concat([early[s], bars]) if s in early else bars for s, bars in late.items()}
    out = {s: b[~b.index.duplicated(keep="last")].sort_index() for s, b in out.items()}
    if any(b.index[-1].date() > LAST for b in out.values()):
        raise RuntimeError("a day after the last allowed one was sent")
    return out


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
        keys = {s: "NSE_EQ|" + row["isin"] for s, row in members.items()}
        m, mended = market(read(keys, lambda last, days: upstox_loader(token, today=last, days=days)))
        found = check(m, mended)
        if args.study and not (found["ready"] and found["months"] == rm.MONTHS):
            raise RuntimeError(f"no look: the sessions are not complete: {found['sessions_by_year']}")
        print(json.dumps(found if args.check else study(m), sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

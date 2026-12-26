"""PREREG17: a range for each stock's move over 1, 5 and 20 sessions, right 8 times in 10, against two simple ways. Rules fixed in PREREG17_RANGE_FORECAST_2026-12-26.md.

`--check`: what the data is like, no result. `--study`: the registered look, once. Reads the files `month_model.py` has kept and the exchange's list of ex-dates; no database, no order; prints counts and shares, never a price.
Failure model (written before the code):
- The range could know its own future: inputs end at the close, a year learns only from moves that had ended before it (both tested by changing the future).
- An ex-date read as a fall would widen every range: the corrected moves of PREREG11 and 12 are used; a day that cannot be read blanks every window it touches.
- One figure for all could be right on average and wrong for every kind of stock: judged by fifths of width too.
- Days beside each other share their moves and all stocks fall together: only months are compared, in blocks.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import month_model as mm
import nse_fundamental_load as nse
import ranked_lists as rl
import results_hold as rh

log = logging.getLogger("range_model")
VERSION = "prereg17-v1"
HORIZONS, OWN, MARKET, BASE, YEAR = (1, 5, 20), (5, 20, 60, 250), (5, 20), 60, 250
LOW, HIGH, NORMAL, LEAST = 0.10, 0.90, 1.2816, 0.25
FIRST, LAST, HALF, MONTHS = pd.Timestamp("2016-01-01"), pd.Timestamp("2025-02-28"), pd.Timestamp("2020-08-01"), 110
BLOCKS, SEED, POINTS = (3, 6, 12), 20270601, (0.4, 99.6)
RIGHT, NEAR, FULL_YEARS, GOOD_YEARS, FIFTHS, BIG = (77.0, 83.0), (74.0, 86.0), range(2016, 2025), 7, 5, 5.0
Frame = pd.DataFrame


def inputs(move: Frame, now: Frame) -> np.ndarray:
    """(sessions, stocks, 6): the usual daily move of the stock over OWN sessions and of the day's stocks (`now`) over MARKET sessions, known at the close."""
    size = move.abs()
    own = {n: size.rolling(n, min_periods=n).mean() for n in OWN}
    whole = [np.repeat(own[n].where(now).mean(axis=1).to_numpy()[:, None], move.shape[1], axis=1) for n in MARKET]
    return np.stack([*(own[n].to_numpy() for n in OWN), *whole], axis=2)


def ahead(move: Frame, sessions: int) -> Frame:
    """The move from this close to the one `sessions` later; blank when a day of it is not known."""
    return move.rolling(sessions, min_periods=sessions).sum().shift(-sessions)


def learn(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float, float]:
    """(weights, low point, high point) from rows of inputs and the moves that followed."""
    base = x[:, OWN.index(BASE)]
    weights = np.linalg.lstsq(x / base[:, None], np.abs(y) / base, rcond=None)[0]
    low, high = np.quantile(y / expected(x, weights), (LOW, HIGH))
    return weights, float(low), float(high)


def expected(x: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """The expected size of the move."""
    return np.maximum(x @ weights, LEAST * x[..., OWN.index(BASE)])


def simple(move: Frame, sessions: int) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """{way: (low end, high end)} of the two ways the forecast must beat."""
    past = move.rolling(sessions, min_periods=sessions).sum().rolling(YEAR, min_periods=YEAR)
    spread = (NORMAL * np.sqrt(sessions) * move.rolling(20, min_periods=20).std()).to_numpy()
    return {"own_year": (past.quantile(LOW).to_numpy(), past.quantile(HIGH).to_numpy()), "textbook": (-spread, spread)}


def penalty(y: np.ndarray, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """The pinball loss of both ends, in % of price."""
    one = lambda end, point: np.maximum(point * (y - end), (point - 1.0) * (y - end))
    return (one(low, LOW) + one(high, HIGH)) * 100.0


def cases(move: Frame, now: Frame, sessions: int) -> tuple[Frame, dict[int, list[float]], int]:
    """(one row a stock and day judged: day, y and both ends of every way, {year: what was learnt for it}, cases left out for a missing day of the move)."""
    days, x, y = move.index, inputs(move, now), ahead(move, sessions).to_numpy()
    ways = simple(move, sessions)
    known = now.to_numpy() & np.isfinite(x).all(axis=2) & (x[..., OWN.index(BASE)] > 0)          # to learn from: also days on which a simple way has no range yet
    ready = known & np.all([np.isfinite(e) for pair in ways.values() for e in pair], axis=0)
    use, parts, learnt = known & np.isfinite(y), [], {}
    judged = np.asarray((days >= FIRST) & (days <= LAST))
    for year in sorted(set(days[judged].year)):
        start = int(np.argmax(days.year == year))
        before = use.copy()
        before[max(start - sessions, 0):] = False          # a move that ends in the new year has not ended before it
        weights, low, high = learn(x[before], y[before])
        learnt[int(year)] = [round(float(w), 4) for w in (*weights, low, high)]
        rows = ready & use & (judged & (days.year == year))[:, None]
        size = expected(x[rows], weights)
        parts.append(pd.DataFrame({"day": days[np.nonzero(rows)[0]], "y": y[rows], "low": size * low, "high": size * high, **{f"{way}_{end}": e[rows] for way, pair in ways.items() for end, e in zip(("low", "high"), pair)}}))
    return pd.concat(parts, ignore_index=True), learnt, int((ready & ~np.isfinite(y) & judged[:, None]).sum())


def judge(rows: Frame, months: int = MONTHS) -> dict[str, Any]:
    """The three registered demands on one horizon, and what is described beside them."""
    y, month = rows["y"], rows["day"].dt.to_period("M")
    inside = y.between(rows["low"], rows["high"]) * 100.0
    width = rows["high"] - rows["low"]
    fifth = np.ceil(width.groupby(rows["day"]).rank(pct=True, method="first") * FIFTHS).astype(int)
    years, by_fifth = inside.groupby(rows["day"].dt.year).mean(), inside.groupby(fifth).mean()
    lost = Frame({way: penalty(y.to_numpy(), rows[f"{p}low"].to_numpy(), rows[f"{p}high"].to_numpy()) for way, p in (("forecast", ""), ("own_year", "own_year_"), ("textbook", "textbook_"))}).groupby(month).mean()
    if len(lost) != months:
        raise RuntimeError(f"{len(lost)} months to judge, not {months}")
    near = lambda s: s.between(*NEAR)
    better, sharper = {}, []
    for way in ("own_year", "textbook"):
        gain = lost[way] - lost["forecast"]
        low, high = rl.interval(gain.to_numpy(), BLOCKS, SEED, POINTS)
        halves = [float(gain[gain.index < HALF.to_period("M")].mean()), float(gain[gain.index >= HALF.to_period("M")].mean())]
        better[way] = {"gain_pct_of_penalty": float(gain.mean() / lost[way].mean() * 100.0), "interval": [low, high], "halves": halves, "months_better": float((gain > 0).mean() * 100.0), "inside": float(y.between(rows[f"{way}_low"], rows[f"{way}_high"]).mean() * 100.0), "width": float((rows[f"{way}_high"] - rows[f"{way}_low"]).median() * 100.0)}
        sharper.append(low > 0 and min(halves) > 0)
    right = RIGHT[0] <= inside.mean() <= RIGHT[1] and int(near(years.reindex(FULL_YEARS)).sum()) >= GOOD_YEARS
    kinds = bool(near(by_fifth).all()) and len(by_fifth) == FIFTHS
    far = (y.abs() * 100.0 > BIG).groupby(fifth).mean() * 100.0
    return {"PASSED": bool(right and kinds and all(sharper)), "right": bool(right), "kinds": kinds, "sharper": [bool(s) for s in sharper], "cases": len(rows), "inside": float(inside.mean()), "years": {str(k): float(v) for k, v in years.items()},
            "fifths": [float(v) for v in by_fifth], "against": better, "width": float(width.median() * 100.0), "moved_over_5": [float(v) for v in far], "ended_higher": float((y > 0).mean() * 100.0), "march_2020": float(inside[month == pd.Period("2020-03")].mean())}


def study(step: Frame, inside: Frame) -> dict[str, Any]:
    """The registered look."""
    used = inside.columns[inside.any()]
    move = np.log1p(step[used])
    now = inside[used].reindex(move.index).shift().ffill().eq(True)
    out: dict[str, Any] = {"version": VERSION}
    for sessions in HORIZONS:
        rows, learnt, missing = cases(move, now, sessions)
        out[str(sessions)] = {**judge(rows), "learnt": learnt, "left_out": missing}
        log.info("%s sessions done", sessions)
    return out


def check(step: Frame, inside: Frame) -> dict[str, Any]:
    """What the data is like; no result."""
    now = inside.reindex(step.index).shift().ffill().eq(True)
    judged = (step.index >= FIRST) & (step.index <= LAST)
    gaps = pd.Series(step.index[1:] - step.index[:-1], index=step.index[1:]).dt.days
    return {"sessions": int(judged.sum()), "sessions_by_year": {str(y): int((step.index.year == y).sum()) for y in range(2012, 2025)}, "long_gaps": {str(d.date()): int(n) for d, n in gaps[gaps > 4].items()}, "months": len(set(step.index[judged].to_period("M"))), "stocks_a_day": float(now[judged].sum(axis=1).mean()), "blank_moves": int((step.isna() & now)[judged].sum().sum()), "last_day": str(step.index[-1].date()),
            "over_a_third": int((step.abs().where(now)[judged] > rh.BIG).sum().sum())}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs the kept files and the exchange's list of ex-dates."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--folder", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        ready: tuple[Any, Mapping[str, Frame], Frame, Frame, Any] = mm.ready(nse.make_get(ep.make_opener()), args.folder)
        out = (check if args.check else study)(ready[2], ready[3])
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

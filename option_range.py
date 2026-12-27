"""PREREG19: does PREREG17's range get better when it also knows what option prices expect? Rules fixed in PREREG19_OPTIONS_IN_THE_RANGE_2026-12-27.md.

`--collect MINUTES`: the option figure of every stock and session from the exchange's old F&O files, a quarter a file. `--check`: what the data is like, no result. `--study`: the registered look, once.
Reads the exchange's public files (GET) and the price files `month_model.py` has kept; no database, no order; prints counts, shares and intervals, never a price.
Failure model (written before the code):
- An option not traded that day carries a computed or an old price: only traded contracts count, and only strikes where both call and put were.
- The forecast could know its own future: a year learns only from cases whose move had ended before it (tested by changing the future).
- A gain could come from learning on large stocks alone, not from the options: the old inputs learnt from the same cases must be beaten too.
- Stocks change symbols and symbols change hands: the company of the day decides (`month_model.Companies.find`).
- A file that is missing or changed must not pass for a day without options: it stops the run. A session the exchange itself has no file for is named and left out for all ranges; too many, and there is no look. A quarter that broke off is not kept.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import fo_chain as fc
import month_model as mm
import nse_fundamental_load as nse
import range_model as rm
import ranked_lists as rl
import results_hold as rh

log = logging.getLogger("option_range")
VERSION = "prereg19-v1.1"
FILES = (dt.date(2012, 9, 3), dt.date(2024, 12, 31))
FIRST, LAST, HALF, MONTHS = pd.Timestamp("2016-01-01"), pd.Timestamp("2024-12-31"), pd.Timestamp("2020-07-01"), 108
ASK_AGAIN = 2                                             # times a damaged file is asked for again
MOST_MISSING = 0.01                                       # share of the judged sessions without any figure
USUAL_LEFT, LEAST_LEFT, NEAR, STRIKES, SANE = 7, 2, 0.05, 3, (0.05, 3.0)
A_YEAR = 252
DAILY = math.sqrt(2.0 / math.pi / A_YEAR)                 # a year's volatility -> the usual size of one day's move
SEED, WORTH, FIFTHS = 20270701, 1.0, 5
OLD = {"kind": "INSTRUMENT", "symbol": "SYMBOL", "expiry": "EXPIRY_DT", "strike": "STRIKE_PR", "type": "OPTION_TYP", "close": "CLOSE", "settle": "SETTLE_PR", "traded": "CONTRACTS"}
NEW = {"kind": "FinInstrmTp", "symbol": "TckrSymb", "expiry": "FininstrmActlXpryDt", "strike": "StrkPric", "type": "OptnTp", "close": "ClsPric", "settle": "SttlmPric", "traded": "TtlTradgVol"}
KINDS = {"FUTSTK": "future", "STF": "future", "OPTSTK": "option", "STO": "option"}
TIME_UP = 3                                               # exit code: the rest needs another run
Frame = pd.DataFrame


# ---------------------------------------------------------------- the files
def day_figures(rows: rh.Rows, day: dt.date) -> list[dict[str, Any]]:
    """[{symbol, iv, left (days to the expiry used), strikes}] of every stock with a usable option figure in the day's file."""
    names = NEW if "FinInstrmTp" in rows[0] else OLD
    if missing := [c for c in names.values() if c not in rows[0]]:
        raise RuntimeError(f"the file of {day} has no {missing}")
    forward: dict[tuple[str, dt.date], float] = {}
    traded: dict[tuple[str, dt.date], dict[float, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    read_day = dt.date.fromisoformat if names is NEW else lambda text: dt.datetime.strptime(text.title(), "%d-%b-%Y").date()
    try:
        for r in rows:
            if (kind := KINDS.get(r[names["kind"]].strip())) is None:
                continue
            key = (r[names["symbol"]].strip(), read_day(r[names["expiry"]].strip()))
            if kind == "future":
                forward[key] = float(r[names["settle"]] or 0)
            elif float(r[names["traded"]] or 0) > 0 and (price := float(r[names["close"]] or 0)) > 0:
                traded[key][float(r[names["strike"]])][r[names["type"]].strip()] = price
    except (ValueError, AttributeError) as exc:
        raise RuntimeError(f"the file of {day} holds a figure that cannot be read ({type(exc).__name__})") from None
    out = []
    for symbol in sorted({s for s, _ in traded}):
        left = {expiry: (expiry - day).days for s, expiry in traded if s == symbol}
        near = sorted(e for e, n in left.items() if n >= LEAST_LEFT)
        for expiry in (*[e for e in near if left[e] >= USUAL_LEFT][:1], *near):          # the usual one, else the nearest that has a strike to use
            if (found := volatility(forward.get((symbol, expiry), 0.0), left[expiry], traded[symbol, expiry])):
                out.append({"symbol": symbol, "iv": found[0], "left": left[expiry], "strikes": found[1]})
                break
    return out


def volatility(forward: float, left: int, prices: Mapping[float, Mapping[str, float]]) -> tuple[float, int] | None:
    """(the volatility a year that the calls and puts nearest the forward price stand for, strikes used); None when no strike can say."""
    if forward <= 0:
        return None
    pairs = sorted((k for k, both in prices.items() if {"CE", "PE"} <= set(both) and abs(k / forward - 1.0) <= NEAR), key=lambda k: abs(k - forward))[:STRIKES]
    if not pairs:
        return None
    strikes, price, call = (np.array(x) for x in zip(*[(k, prices[k][t], t == "CE") for k in pairs for t in ("CE", "PE")]))
    each = fc.implied_vols(forward, strikes, left / 365.0, price, call).reshape(-1, 2).mean(axis=1)          # blank when either side of a strike has none
    good = each[np.isfinite(each) & (each >= SANE[0]) & (each <= SANE[1])]
    return (float(good.mean()), len(good)) if len(good) else None


def _rows(get: rh.Get, day: dt.date) -> rh.Rows | None:
    """The day's F&O file, None when the exchange has none. A download can arrive damaged and be whole a minute later: asked again before it stops the run."""
    for _ in range(ASK_AGAIN):
        try:
            return rh._file(get, *rh.FUTURES, day)
        except RuntimeError as exc:
            log.warning("asked again: %s", exc)
    return rh._file(get, *rh.FUTURES, day)


def collect(get: rh.Get, folder: Path, sessions: pd.DatetimeIndex, minutes: float, clock: Callable[[], float] = time.monotonic) -> bool:
    """One file a quarter for the sessions of FILES; what is there is left alone. False when the time was up before the end."""
    folder.mkdir(parents=True, exist_ok=True)
    began, days = clock(), sessions[(sessions >= pd.Timestamp(FILES[0])) & (sessions <= pd.Timestamp(FILES[1]))]
    for quarter in days.to_period("Q").unique():
        if (path := folder / f"{quarter}.parquet").exists():
            continue
        parts, sessions_read = [], 0
        for stamp in days[days.to_period("Q") == quarter]:
            if clock() - began > minutes * 60:
                log.info("the time is up in %s", quarter)
                return False
            if (rows := _rows(get, stamp.date())) is None:
                log.warning("the exchange has no F&O file for the session %s", stamp.date())
                continue
            sessions_read += 1
            parts += [{**r, "day": stamp} for r in day_figures(rows, stamp.date())]
        if not parts:
            raise RuntimeError(f"no option figure in the whole of {quarter}")
        found = pd.DataFrame(parts)
        part = path.with_suffix(".part")
        found.to_parquet(part)
        part.replace(path)
        log.info("%s: %s sessions, %.0f stocks a day", quarter, sessions_read, len(found) / sessions_read)
    return True


def table(folder: Path, companies: mm.Companies) -> tuple[Frame, Frame, dict[str, int]]:
    """(the option volatility a year: one row a session, one column a company; all rows with their company; symbols no price file knows and how often)."""
    rows = pd.concat([pd.read_parquet(p) for p in sorted(folder.glob("*.parquet"))], ignore_index=True)
    rows["company"] = [companies.find({"day": str(day.date()), "symbol": symbol}) for day, symbol in zip(rows["day"], rows["symbol"])]
    unknown = rows.loc[rows["company"].isna(), "symbol"].value_counts().to_dict()
    rows = rows.dropna(subset="company")
    if (twice := rows.duplicated(["day", "company"])).any():
        raise RuntimeError(f"two option figures for one company on one day: {rows.loc[twice, 'symbol'].unique()[:5]}")
    return rows.pivot(index="day", columns="company", values="iv").sort_index(), rows, unknown


# ---------------------------------------------------------------- the ranges
def learn(x: np.ndarray, base: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float, float]:
    """`range_model.learn` for any inputs: (weights, low point, high point)."""
    weights = np.linalg.lstsq(x / base[:, None], np.abs(y) / base, rcond=None)[0]
    low, high = np.quantile(y / size(x, base, weights), (rm.LOW, rm.HIGH))
    return weights, float(low), float(high)


def size(x: np.ndarray, base: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """The expected size of the move."""
    return np.maximum(x @ weights, rm.LEAST * base)


def cases(move: Frame, now: Frame, iv: Frame, sessions: int) -> tuple[Frame, dict[int, dict[str, list[float]]]]:
    """(one row a stock and day judged: day, y, both ends of every range, the options' expected size over ours; {year: what was learnt})."""
    days, own, y = move.index, rm.inputs(move, now), rm.ahead(move, sessions).to_numpy()
    daily = iv.reindex(index=days, columns=move.columns) * DAILY
    whole = np.repeat(daily.where(now).mean(axis=1).to_numpy()[:, None], move.shape[1], axis=1)
    options = np.stack([daily.to_numpy(), whole], axis=2)
    base = own[..., rm.OWN.index(rm.BASE)]
    known = now.to_numpy() & np.isfinite(own).all(axis=2) & (base > 0) & np.isfinite(y)
    has = known & np.isfinite(options).all(axis=2)
    inputs = {"both": np.concatenate([own, options], axis=2), "ours_same": own, "options": options}
    judged = np.asarray((days >= FIRST) & (days <= LAST))
    parts, learnt = [], {}
    for year in sorted(set(days[judged].year)):
        ended = np.zeros_like(known)
        ended[:max(int(np.argmax(days.year == year)) - sessions, 0)] = True          # a move that ends in the new year has not ended before it
        rows = has & (judged & (days.year == year))[:, None]
        weights, low, high = rm.learn(own[known & ended], y[known & ended])          # PREREG17, unchanged
        ours = rm.expected(own[rows], weights)
        ends = {"ours": (ours * low, ours * high)}
        learnt[int(year)] = {"ours": [round(float(w), 4) for w in (*weights, low, high)]}
        sizes = {}
        for way, x in inputs.items():
            weights, low, high = learn(x[has & ended], base[has & ended], y[has & ended])
            sizes[way] = size(x[rows], base[rows], weights)
            ends[way] = (sizes[way] * low, sizes[way] * high)
            learnt[int(year)][way] = [round(float(w), 4) for w in (*weights, low, high)]
        plain = rm.NORMAL * math.sqrt(sessions / A_YEAR) * iv.reindex(index=days, columns=move.columns).to_numpy()[rows]
        ends["as_they_come"] = (-plain, plain)
        parts.append(Frame({"day": days[np.nonzero(rows)[0]], "y": y[rows], "gap": sizes["options"] / ours, **{f"{way}_{end}": e for way, pair in ends.items() for end, e in zip(("low", "high"), pair)}}))
    return pd.concat(parts, ignore_index=True), learnt


def judge(rows: Frame, months: int = MONTHS) -> dict[str, Any]:
    """The four registered demands on `both` at one horizon, and what is described beside them."""
    y, month, year = rows["y"], rows["day"].dt.to_period("M"), rows["day"].dt.year
    ways = ("ours", "ours_same", "options", "as_they_come", "both")
    inside = Frame({way: y.between(rows[f"{way}_low"], rows[f"{way}_high"]) * 100.0 for way in ways})
    lost = Frame({way: rm.penalty(y.to_numpy(), rows[f"{way}_low"].to_numpy(), rows[f"{way}_high"].to_numpy()) for way in ways}).groupby(month).mean()
    if len(lost) != months:
        raise RuntimeError(f"{len(lost)} months to judge, not {months}")
    near = lambda s: s.between(*rm.NEAR)
    cut = lambda s: np.ceil(s.groupby(rows["day"]).rank(pct=True, method="first") * FIFTHS).astype(int)
    fifths = inside["both"].groupby(cut(rows["both_high"] - rows["both_low"])).mean()
    years = inside.groupby(year).mean()

    def against(better: str, other: str) -> dict[str, Any]:
        """How much less `better` loses than `other`."""
        gain = lost[other] - lost[better]
        low, high = rl.interval(gain.to_numpy(), rm.BLOCKS, SEED, rm.POINTS)
        return {"gain_pct_of_penalty": float(gain.mean() / lost[other].mean() * 100.0), "interval": [low, high], "halves": [float(gain[gain.index < HALF.to_period("M")].mean()), float(gain[gain.index >= HALF.to_period("M")].mean())],
                "months_better": float((gain > 0).mean() * 100.0)}
    found = {other: against("both", other) for other in ("ours", "ours_same")}
    right = rm.RIGHT[0] <= inside["both"].mean() <= rm.RIGHT[1] and int(near(years["both"]).sum()) >= rm.GOOD_YEARS
    kinds = bool(near(fifths).all()) and len(fifths) == FIFTHS
    sharper = all(v["interval"][0] > 0 and min(v["halves"]) > 0 for v in found.values())
    worth = found["ours"]["gain_pct_of_penalty"] >= WORTH
    march = month == pd.Period("2020-03")
    by_gap = {str(k): {way: float(v) for way, v in line.items()} | {"gap": float(g)} for (k, line), g in zip(inside.groupby(cut(rows["gap"])).mean().iterrows(), rows["gap"].groupby(cut(rows["gap"])).median())}
    return {"PASSED": bool(right and kinds and sharper and worth), "right": bool(right), "kinds": kinds, "sharper": bool(sharper), "worth": bool(worth), "cases": len(rows), "stocks_a_day": float(rows.groupby("day").size().mean()),
            "inside": {way: float(v) for way, v in inside.mean().items()}, "years": {str(k): {way: float(v) for way, v in line.items()} for k, line in years.iterrows()}, "fifths": [float(v) for v in fifths], "both_against": found,
            "described_against_ours": {way: against(way, "ours") for way in ("options", "as_they_come")}, "width": {way: float((rows[f"{way}_high"] - rows[f"{way}_low"]).median() * 100.0) for way in ways}, "by_gap": by_gap,
            "march_2020": {way: float(v) for way, v in inside[march].mean().items()} | {"cases": int(march.sum())}}


def _ready(step: Frame, inside: Frame) -> tuple[Frame, Frame]:
    """(log moves, whether the stock is one of the month's), as in `range_model.study`."""
    used = inside.columns[inside.any()]
    move = np.log1p(step[used])
    return move, inside[used].reindex(move.index).shift().ffill().eq(True)


def study(step: Frame, inside: Frame, iv: Frame) -> dict[str, Any]:
    """The registered look."""
    move, now = _ready(step, inside)
    out: dict[str, Any] = {"version": VERSION}
    for sessions in rm.HORIZONS:
        rows, learnt = cases(move, now, iv, sessions)
        out[str(sessions)] = {**judge(rows), "learnt": learnt}
        log.info("%s sessions done", sessions)
    return out


def check(step: Frame, inside: Frame, iv: Frame, rows: Frame, unknown: Mapping[str, int]) -> dict[str, Any]:
    """What the data is like; no result."""
    move, now = _ready(step, inside)
    days = move.index[(move.index >= pd.Timestamp(FILES[0])) & (move.index <= pd.Timestamp(FILES[1]))]
    mine = iv.reindex(index=days, columns=move.columns).where(now.loc[days])
    size_now = move.abs().rolling(rm.BASE, min_periods=rm.BASE).mean().loc[days]
    ratio, count = mine * DAILY / size_now, mine.notna().sum(axis=1)
    year = lambda s, how: {str(y): round(float(getattr(v, how)()), 3) for y, v in s.groupby(s.index.year)}
    left, later = rows["left"].clip(upper=40), count[count.index >= FIRST]
    return {"sessions": len(days), "sessions_without_any": [str(d.date()) for d in count.index[count == 0]], "stocks_usual_day": year(count, "median"), "stocks_fewest_day": year(count, "min"), "figure_over_past_move": year(ratio.stack().droplevel(1), "median"),
            "figure_over_past_move_10_90": [round(float(v), 2) for v in ratio.stack().quantile([0.1, 0.9])], "days_left": {str(k): int(n) for k, n in left.value_counts().sort_index().items()}, "strikes": {str(k): int(n) for k, n in rows["strikes"].value_counts().items()},
            "unknown_symbols": dict(list(unknown.items())[:30]), "march_2020_fewest": int(count.loc["2020-03"].min()), "ready": bool(all(v >= 100 for k, v in year(count, "median").items() if int(k) >= 2016) and (later == 0).mean() <= MOST_MISSING)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs the kept price files; `--check` and `--study` also the kept option figures."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--collect", type=float, metavar="MINUTES", help="the option figures that are not there yet")
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    parser.add_argument("--folder", type=Path, default=Path("old_options"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        get = nse.make_get(ep.make_opener())
        if args.collect is not None:
            return 0 if collect(get, args.folder, mm.tables(args.prices)[1]["close"].index, args.collect) else TIME_UP
        companies, _, step, inside, _ = mm.ready(get, args.prices)
        iv, rows, unknown = table(args.folder, companies)
        seen = check(step, inside, iv, rows, unknown)
        if args.study and not seen["ready"]:
            raise RuntimeError("the data does not meet the rules' demands before the look")
        out = seen if args.check else study(step, inside, iv)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

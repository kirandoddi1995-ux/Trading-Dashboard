"""PREREG20: thousands of tests at once of one question: which ten stocks go up or down next? Rules fixed in PREREG20_TEST_LAB_2026-12-27.md.

`--check`: what the data is like, never a result. `--study`: the registered look, once. Reads the price files month-model.yml keeps and the option figures option-range.yml keeps, and the exchange's list of ex-dates (GET); no database; prints counts, shares and means, never a price.
Failure model (written before the code):
- With thousands of tests luck finds winners: they are chosen in years before 2019 and judged in the years after, against the best of as many lucky ones.
- What is known only later slips into a signal: every signal uses rows up to its own evening, the trade begins at the next open; a test changes the future and wants the same choice.
- The models learn from cases that had not ended: a year's model takes only cases sold before that year; tested.
- A split taken for a fall: returns come from `results_hold.returns`; on a day it cannot read, the night counts as the average stock's.
- A stock locked at its limit at the open cannot be had: opened 4.5% or more away, it is not traded.
- Trading eats the result: cost on what is really bought and sold. A purchase keeps its number of shares until it is sold: weights held level day by day would trade for nothing and flatter jumpy stocks.
- A price of the years judged reaches the search: the last session of the search counts nothing that ends at the next open.
- The names of tests that were not chosen must not leak from the years judged: only counts are printed.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import month_model as mm
import nse_fundamental_load as nse
import option_range as om
import results_hold as rh

log = logging.getLogger("test_lab")

VERSION = "prereg20-v1"
SEARCH, JUDGED, HALF = ("2013-01", "2018-12"), ("2019-01", "2025-01"), "2021-12"
TEN, LARGE, AWAY_AT_OPEN = 10, 100, 0.045
HOLDS = {"same day": 0, "1 session": 1, "5 sessions": 5, "20 sessions": 20}
SAME_DAY_COST, LARGE_SIDE, OTHER_SIDE, SHORT_SIDE = 0.0020, 0.0025, 0.0050, 0.0020
SIDES = {"bought of 500": ("all", 1), "bought of large": ("large", 1), "short of large": ("large", -1)}
CHOSEN, LEAST_T, LEAST_SESSIONS = 20, 2.0, 200
LEVEL, DRAWS, BLOCKS, SEED = 0.025, 10_000, (3, 6, 12), 20270820
FROM_OPTIONS = ("option_swings", "option_over_past", "option_change")
Frame = pd.DataFrame


# ---------------------------------------------------------------- what is known each evening
def signals(step: Frame, t: Mapping[str, Frame], iv: Frame, now: Frame) -> dict[str, Frame]:
    """{signal: one row an evening, one column a stock}, blank where it cannot be known. `now`: the 500 of each evening; they alone are the market, so that no later member counts before its time."""
    move, value = np.log1p(step), t["value"].fillna(0.0)
    level, inside_day = move.fillna(0.0).cumsum().where(move.notna()), np.log(t["close"] / t["open"])
    night = move - inside_day
    last = lambda x, n, least=None: x.rolling(n, min_periods=least or n)
    past = {n: last(move, n, n - n // 20).sum() for n in (2, 3, 5, 10, 21, 63, 105, 231)}
    market = _market(step, now)
    swing, busy = last(step, 126, 115).std(), value / last(value, 126).median().where(lambda x: x > 0)
    tie = last(step, 126, 115).corr(market) * swing.div(last(market, 126).std(), axis=0)
    share, share_5 = t["share"], last(t["share"], 5, 3).mean()
    share_126, up = last(share, 126, 90).mean(), (step > 0).astype(float).where(step.notna())
    count = up.fillna(0.0).cumsum()
    run = count - count.where(up != 1.0).ffill().fillna(0.0)          # rises in a row up to tonight
    option = iv.reindex(index=step.index, columns=step.columns)
    return {"move_1": step, **{f"move_{n}": past[n] for n in (2, 3, 5, 10, 21, 63)}, "move_half_year": past[105].shift(21), "move_year": past[231].shift(21),
            "day_part": inside_day, "night_part": night, "day_part_21": last(inside_day, 21, 18).sum(), "night_part_21": last(night, 21, 18).sum(),
            **{f"from_mean_{n}": level - last(level, n, n - n // 20).mean() for n in (20, 50, 200)}, "from_high_20": level - last(level, 20, 18).max(),
            "from_high_year": level - last(level, 252, 240).max(), "from_low_year": level - last(level, 252, 240).min(),
            "swings_20": last(step, 20, 18).std(), "swings_126": swing, "swings_now": last(step, 5).std() / last(step, 63, 58).std().where(lambda x: x > 0),
            "best_day_21": last(step, 21, 18).max(), "worst_day_21": last(step, 21, 18).min(), "up_days_14": last(up, 14, 12).mean(), "run_up": run.where(step.notna()),
            "lopsided_63": last(step, 63, 58).skew(), "tie_to_market": tie, "own_move_21": past[21] - tie.mul(last(np.log1p(market), 21).sum(), axis=0),
            "busy_1": busy, "busy_5": last(busy, 5, 4).mean(), "busy_21": last(busy, 21, 18).mean(), "size": last(value, 126).median(),
            "hard_to_trade": last(step.abs() / value.where(value > 0), 126, 115).mean(), "delivered_1": share - share_126, "delivered_5": share_5 - share_126,
            "delivered_21": last(share, 21, 15).mean() - share_126, "busy_with_move": np.sign(step) * busy, "delivered_with_move": past[5] * share_5 / share_126.where(share_126 > 0),
            "month_a_year_ago": last(move, 21, 18).sum().shift(231), "price": t["close"].ffill(),
            "option_swings": option, "option_over_past": option / last(step, 63, 58).std().where(lambda x: x > 0), "option_change": option - last(option, 5, 3).mean().shift(1)}


def _market(step: Frame, now: Frame) -> pd.Series:
    """What the average stock of the 500 made each session, the 500 as of the evening before."""
    return step.where(now.shift(fill_value=False)).mean(axis=1).fillna(0.0)


def scenarios(step: Frame, now: Frame) -> dict[str, pd.Series]:
    """{scenario: does it hold tonight?} from the average stock of the 500."""
    market = _market(step, now)
    level, swing = np.log1p(market).cumsum(), market.rolling(20).std()
    above, calm = level > level.rolling(200).mean(), swing <= swing.rolling(252).median()
    known = level.rolling(200).mean().notna() & swing.rolling(252).median().notna()
    return {"always": pd.Series(True, index=step.index), "above its mean": above & known, "below its mean": ~above & known, "calm": calm & known, "wild": ~calm & known, "after a fall": market < -0.01, "after a rise": market > 0.01}


def groups(value: Frame, inside: Frame) -> dict[str, Frame]:
    """{group: which stocks belong to it tonight}: the ranking of the last month's end holds until the next one."""
    usual = value.fillna(0.0).rolling(mm.HALF_YEAR, min_periods=mm.HALF_YEAR).median().loc[inside.index].where(inside)
    large = usual.rank(axis=1, ascending=False, method="first") <= LARGE
    return {name: x.reindex(value.index).ffill().eq(True) for name, x in (("all", inside), ("large", large))}


# ---------------------------------------------------------------- what the stocks did
class Moves:
    """What each stock made from open to close (`day`), its level at each open (`level`, 1 at the start), and whether it could be bought at the open (`open`)."""

    def __init__(self, step: Frame, t: Mapping[str, Frame], now: Frame) -> None:
        """All as plain arrays: one row a session, one column a stock."""
        in_day = np.log(t["close"] / t["open"]).fillna(0.0)
        night = np.log1p(step) - in_day
        mean = np.log1p(np.expm1(night).where(now.shift().eq(True)).mean(axis=1))
        night = night.where(night.notna() | t["close"].ffill().isna(), mean, axis=0)
        self.day = np.expm1(in_day).to_numpy()
        self.open = (t["open"].notna() & (np.expm1(night).abs() < AWAY_AT_OPEN)).to_numpy()
        self.level = np.exp((night.fillna(0.0).cumsum() + in_day.cumsum() - in_day).to_numpy())
        self.gain = np.diff(self.level, axis=0, append=self.level[-1:])          # to the next open

    def held(self, sessions: int) -> np.ndarray:
        """What a stock chosen tonight makes: in at the next open, out at the close (0) or `sessions` opens later. Blank at the end."""
        out = np.full(self.day.shape, np.nan)
        if sessions == 0:
            out[:-1] = self.day[1:]
        else:
            out[:-1 - sessions] = self.level[1 + sessions:] / self.level[1:-sessions] - 1.0
        return out


def choose(x: np.ndarray, group: np.ndarray, highest: bool) -> np.ndarray:
    """The TEN stocks of the group at one end of a signal, each evening; none on an evening with fewer than 3 x TEN known."""
    marks = np.where(group & np.isfinite(x), -x if highest else x, np.inf)
    order = np.argsort(marks, axis=1, kind="stable")[:, :TEN]
    out = np.zeros(x.shape, dtype=bool)
    np.put_along_axis(out, order, True, axis=1)
    return out & (np.isfinite(marks).sum(axis=1) >= 3 * TEN)[:, None]


def sessions_result(pick: np.ndarray, moves: Moves, average: Mapping[bool, np.ndarray], sessions: int, side: int, a_side: np.ndarray) -> np.ndarray:
    """After cost, by session: what the money in the chosen stocks made against the average stock of their group. `pick`: chosen the evening before. `average`: of the group by session, {True: open to close, False: open to open}. `a_side`: cost of one side by stock and session."""
    bought = np.zeros(pick.shape, dtype=np.float32)
    bought[1:] = pick[:-1] & moves.open[1:]
    bought /= TEN
    if sessions == 0:
        return side * ((bought * moves.day).sum(axis=1) - bought.sum(axis=1) * average[True]) - SAME_DAY_COST * bought.sum(axis=1)
    shares = np.cumsum(bought / moves.level, axis=0, dtype=np.float64)          # a share: what 1 rupee bought at the start
    shares[sessions:] -= shares[:-sessions].copy()
    shares /= sessions
    traded = np.abs(np.diff(shares, axis=0, prepend=0.0)) * moves.level          # a stock chosen again is kept, not sold and bought back
    return side * ((shares * moves.gain).sum(axis=1) - (shares * moves.level).sum(axis=1) * average[False]) - (traded * a_side).sum(axis=1)


def average_of(group: np.ndarray, moves: Moves) -> dict[bool, np.ndarray]:
    """What the average stock of the group (as of the evening before) made in each session."""
    use = np.zeros(group.shape, dtype=bool)
    use[1:] = group[:-1]
    many = np.maximum(use.sum(axis=1), 1)
    return {True: (use * moves.day).sum(axis=1) / many, False: (use * (moves.gain / moves.level)).sum(axis=1) / many}


# ---------------------------------------------------------------- the tests
def t_of(x: np.ndarray) -> np.ndarray:
    """Mean over its standard error, by column; 0 for a column that never moves."""
    spread = x.std(axis=0, ddof=1)
    return np.divide(x.mean(axis=0) * math.sqrt(len(x)), spread, out=np.zeros(x.shape[1:]), where=spread > 1e-12)


def drawn(months: int, block: int, draws: int, seed: int) -> np.ndarray:
    """Rows of a circular block bootstrap: one line a draw."""
    starts = np.random.default_rng(seed).integers(0, months, size=(draws, math.ceil(months / block)))
    return ((starts[:, :, None] + np.arange(block)).reshape(draws, -1)[:, :months]) % months


def chance_of_luck(x: np.ndarray, draws: int | None = None) -> np.ndarray:
    """For each column the chance that the best of as many tests worth nothing looks as good, months drawn in blocks, all tests together; the largest over the block lengths."""
    draws, seen, flat, out = draws or DRAWS, t_of(x), x - x.mean(axis=0), np.zeros(x.shape[1])
    for block in BLOCKS:
        best = np.array([t_of(flat[rows]).max() for rows in drawn(len(x), block, draws, SEED)])
        out = np.maximum(out, (1 + (best[:, None] >= seen).sum(axis=0)) / (draws + 1))
    return out


def run_all(known: Mapping[str, Frame], states: Mapping[str, pd.Series], member: Mapping[str, Frame], moves: Moves) -> tuple[Frame, dict[tuple[str, ...], int]]:
    """(every test's result by month in %, on how many sessions of the search each one bought). A test's name: signal, end, side, held, scenario."""
    index = member["all"].index
    month, searched = index.to_period("M"), (index >= SEARCH[0]) & (index.to_period("M") <= pd.Period(SEARCH[1]))
    first = np.flatnonzero(np.r_[True, month[1:] != month[:-1]])
    group = {name: x.to_numpy() for name, x in member.items()}
    average = {name: average_of(x, moves) for name, x in group.items()}
    dear, short = np.where(group["large"], LARGE_SIDE, OTHER_SIDE), np.full(index.size, SHORT_SIDE)[:, None]
    results, traded, last = {}, {}, int(np.flatnonzero(searched)[-1])
    for signal, x in known.items():
        for end in ("highest", "lowest"):
            for side_name, (group_name, side) in SIDES.items():
                pick = choose(x.to_numpy(), group[group_name], end == "highest")
                for scenario, holds in states.items():
                    now = pick & holds.to_numpy()[:, None]
                    n = int((now[:-1] & moves.open[1:]).any(axis=1)[searched[1:]].sum())
                    for held, sessions in HOLDS.items():
                        name = (signal, end, side_name, held, scenario)
                        by_session = sessions_result(now, moves, average[group_name], sessions, side, dear if side > 0 else short)
                        by_session[last] *= sessions == 0          # what ends at the first open of the years judged is not for the search
                        results[name], traded[name] = np.add.reduceat(by_session, first) * 100.0, n
        log.info("%s done", signal)
    out = pd.DataFrame(results, index=month[first])
    out.columns = pd.MultiIndex.from_tuples(results)
    return out, traded


def best_of_search(search: Frame, traded: Mapping[tuple[str, ...], int]) -> list[tuple[str, ...]]:
    """The tests that go on to be judged: the best of each signal, end and side, then the CHOSEN best of these."""
    order = pd.Series(t_of(search.to_numpy()), index=search.columns).sort_values(ascending=False, kind="stable")
    seen, out = set(), []
    for name, t in order.items():
        if t < LEAST_T or len(out) == CHOSEN:
            break
        if traded[name] >= LEAST_SESSIONS and name[:3] not in seen:
            seen.add(name[:3])
            out.append(name)
    return out


# ---------------------------------------------------------------- the two models
def _sum_model(x: np.ndarray, y: np.ndarray) -> Callable[[np.ndarray], np.ndarray]:
    """A weighted sum of the 44 ranks; a signal that is not known counts as the middle."""
    x = np.nan_to_num(x[:, :-4])
    weights = np.linalg.solve(x.T @ x / len(x) + mm.PENALTY * np.eye(x.shape[1]), x.T @ y / len(x))
    return lambda new: np.nan_to_num(new[:, :-4]) @ weights


def _tree_model(x: np.ndarray, y: np.ndarray) -> Callable[[np.ndarray], np.ndarray]:
    """Decision trees, each correcting the ones before it; the last four columns are the market's states."""
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=200, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=2000, l2_regularization=1.0, early_stopping=False, random_state=SEED).fit(x, y).predict


MODELS: dict[str, Callable[..., Callable[[np.ndarray], np.ndarray]]] = {"weighted sum": _sum_model, "decision trees": _tree_model}


def model_scores(ranks: np.ndarray, member: np.ndarray, after: np.ndarray, index: pd.DatetimeIndex, sessions: int, build: Callable[..., Callable[[np.ndarray], np.ndarray]]) -> np.ndarray:
    """Each stock's score each evening of the years judged. A year's model learns only from evenings whose stocks were sold before that year began."""
    out = np.full(member.shape, np.nan, dtype=np.float32)
    use = member & np.isfinite(after)
    order = pd.DataFrame(np.where(use, after, np.nan)).rank(axis=1, pct=True).to_numpy() - 0.5
    first = index.searchsorted(pd.Timestamp(SEARCH[0]))
    for year in range(int(JUDGED[0][:4]), int(JUDGED[1][:4]) + 1):
        start = index.searchsorted(pd.Timestamp(year, 1, 1))
        rows = slice(first, start - sessions - 1)          # chosen on t, in at t+1, out at t+1+sessions, which must lie before `start`
        mine, end = use[rows], index.searchsorted(pd.Timestamp(year + 1, 1, 1))
        if not mine.any():
            raise RuntimeError(f"no cases to learn from before {year}")
        predict = build(ranks[rows][mine], order[rows][mine])
        out[start:end][member[start:end]] = predict(ranks[start:end][member[start:end]])
    return out


def ranked(x: Frame, now: Frame) -> np.ndarray:
    """The place among the evening's stocks, -0.5 to 0.5; blank where not known."""
    return (x.where(now).rank(axis=1, pct=True) - 0.5).to_numpy(dtype=np.float32)


# ---------------------------------------------------------------- the look
def hit(pick: np.ndarray, made: np.ndarray, group: np.ndarray, side: int, use: np.ndarray, open_next: np.ndarray) -> dict[str, float]:
    """How often the chosen stocks went the called way, and how often further that way than the average stock, in % of all choices traded."""
    could = np.zeros(pick.shape, dtype=bool)
    could[:-1] = open_next[1:]
    chosen = pick & could & np.isfinite(made) & use[:, None]
    known = group & np.isfinite(made)
    average = np.where(known, made, 0.0).sum(axis=1, keepdims=True) / np.maximum(known.sum(axis=1, keepdims=True), 1)
    right, ahead = (side * made > 0)[chosen], (side * (made - average) > 0)[chosen]
    return {"choices": int(chosen.sum()), "went_the_way": round(float(right.mean() * 100.0), 1), "beat_the_average": round(float(ahead.mean() * 100.0), 1)} if len(right) else {"choices": 0}


def verdicts(table: Frame) -> dict[str, dict[str, Any]]:
    """The registered judgement of one family: one column a test, one row a month."""
    luck, t = chance_of_luck(table.to_numpy()), t_of(table.to_numpy())
    early = table.index <= pd.Period(HALF)
    out = {}
    for n, name in enumerate(table.columns):
        halves = [float(table[name][early].mean()), float(table[name][~early].mean())]
        out[name] = {"a_month": round(float(table[name].mean()), 3), "t": round(float(t[n]), 2), "chance_of_luck": round(float(luck[n]), 4), "halves": [round(h, 3) for h in halves],
                     "status": "CANDIDATE" if luck[n] <= LEVEL and min(halves) > 0 else "NOT SHOWN"}
    return out


def study(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    member = groups(t["value"], inside)
    known, states = signals(step, t, iv, member["all"]), scenarios(step, member["all"])
    moves, index = Moves(step, t, member["all"]), step.index
    results, traded = run_all(known, states, member, moves)
    search, judged = results.loc[SEARCH[0]:SEARCH[1]], results.loc[JUDGED[0]:JUDGED[1]]
    names = best_of_search(search, traded)
    family = {" | ".join(n): judged[n] for n in names}
    in_judged = np.asarray((index.to_period("M") >= pd.Period(JUDGED[0])) & (index.to_period("M") <= pd.Period(JUDGED[1])))
    made = {h: moves.held(h) for h in HOLDS.values()}
    group = {name: x.to_numpy() for name, x in member.items()}
    hits = {}
    for signal, end, side_name, held, scenario in names:
        group_name, side = SIDES[side_name]
        pick = choose(known[signal].to_numpy(), group[group_name], end == "highest") & states[scenario].to_numpy()[:, None]
        hits[f"{signal} | {end} | {side_name} | {held} | {scenario}"] = hit(pick, made[HOLDS[held]], group[group_name], side, in_judged, moves.open)
    if names:
        family["mean of the chosen"] = sum(judged[n] / search[n].std() for n in names) / len(names)
    ranks = np.stack([ranked(x, member["all"]) for x in known.values()] + [np.repeat(states[s].to_numpy(dtype=np.float32)[:, None], step.shape[1], axis=1) for s in ("above its mean", "calm", "after a fall", "after a rise")], axis=2)
    month = index.to_period("M")
    first, average = np.flatnonzero(np.r_[True, month[1:] != month[:-1]]), average_of(group["large"], moves)
    for kind, build in MODELS.items():
        for held, sessions in HOLDS.items():
            score = model_scores(ranks, group["all"], made[sessions], index, sessions, build)
            for side in (1, -1):
                name, pick = f"{kind} | {'bought' if side > 0 else 'short'} | {held}", choose(score, group["large"], side > 0)
                by_session = sessions_result(pick, moves, average, sessions, side, np.full((len(index), 1), LARGE_SIDE if side > 0 else SHORT_SIDE))
                family[name] = pd.Series(np.add.reduceat(by_session, first) * 100.0, index=month[first]).loc[JUDGED[0]:JUDGED[1]]
                hits[name] = hit(pick, made[sessions], group["large"], side, in_judged, moves.open)
            log.info("%s, %s done", kind, held)
    seen, later = t_of(search.to_numpy()), t_of(judged.to_numpy())
    flat = search.to_numpy() - search.to_numpy().mean(axis=0)
    luck = [int((t_of(flat[rows]) >= LEAST_T).sum()) for rows in drawn(len(flat), BLOCKS[0], 200, SEED)]
    good = seen >= LEAST_T
    out = verdicts(pd.DataFrame(family))
    return {"version": VERSION, "tests": int(results.shape[1]), "months": [len(search), len(judged)], "judged": {name: v | hits.get(name, {}) for name, v in out.items()},
            "found": {"looked_good_in_search": int(good.sum()), "luck_alone_middle": float(np.median(luck)), "luck_alone_19_of_20_below": float(np.percentile(luck, 95)), "of_these_later_above_0": int((good & (later > 0)).sum()),
                      "of_these_later_good": int((good & (later >= LEAST_T)).sum()), "all_later_good": int((later >= LEAST_T).sum())}}


def check(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame) -> dict[str, Any]:
    """What the data is like; no result."""
    member = groups(t["value"], inside)
    known = signals(step, t, iv, member["all"])
    states, month = scenarios(step, member["all"]), step.index.to_period("M")
    spans = {name: np.asarray((month >= pd.Period(a)) & (month <= pd.Period(b))) for name, (a, b) in (("search", SEARCH), ("judged", JUDGED))}
    whole = spans["search"] | spans["judged"]
    share = {n: float((x.notna() & (g := member["large" if n in FROM_OPTIONS else "all"]))[whole].sum().sum() / g[whole].sum().sum()) for n, x in known.items()}
    holds = {s: {name: float(x[use].mean()) for name, use in spans.items()} for s, x in states.items()}
    shut = 1.0 - Moves(step, t, member["all"]).open[whole][member["all"].to_numpy()[whole]].mean()
    return {"sessions": {name: int(use.sum()) for name, use in spans.items()}, "months": {name: int(month[use].nunique()) for name, use in spans.items()}, "stocks": {name: int(g[whole].sum(axis=1).min()) for name, g in member.items()},
            "signals": len(known), "known": {n: round(v, 3) for n, v in share.items()}, "scenarios": {s: {name: round(v, 3) for name, v in x.items()} for s, x in holds.items()}, "not_traded_at_open": round(float(shut), 4),
            "ready": bool(all(v >= (0.6 if n in FROM_OPTIONS else 0.9) for n, v in share.items()) and all(v >= 0.05 for x in holds.values() for v in x.values()) and [int(month[use].nunique()) for use in spans.values()] == [72, 73])}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs the kept price files and option figures."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    parser.add_argument("--options", type=Path, default=Path("old_options"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        companies, t, step, inside, _ = mm.ready(nse.make_get(ep.make_opener()), args.prices)
        iv = om.table(args.options, companies)[0]
        if max(step.index[-1], iv.index[-1]) > pd.Timestamp(mm.PRICES[1]):
            raise RuntimeError(f"the files go past {mm.PRICES[1]}: sealed")
        used = inside.columns[inside.any()]          # a stock never among the 500 is never chosen
        step, t, inside = step[used], {k: x[used] for k, x in t.items()}, inside[used]
        seen = check(step, t, inside, iv)
        if args.study and not seen["ready"]:
            raise RuntimeError("the data does not meet the rules' demands before the look")
        out = seen if args.check else study(step, t, inside, iv)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

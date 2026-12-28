"""PREREG28: does pair trading earn after costs on the largest Indian stocks? Rules fixed in PREREG28_PAIR_TRADING_2026-12-28.md.

`--check`: what the data is like, never a result. `--study`: the registered look, once. Needs DATABASE_URL (today's share codes) and UPSTOX_ANALYTICS_TOKEN; daily bars are read (GET), never stored; no order; prints counts, shares and means, never a price or a name.
Failure model (written before the code):
- A pair known to have come back is chosen afterwards: pairs, middle and spread of a month come from the 252 sessions up to its last evening; a test changes the future and wants the same pairs.
- The price of the signal is not the price of the trade: seen at a close, traded at the next open; a stock that opens 4.5% or more away or not at all is not entered.
- Companies that failed are missing from today's list, and a pair with one of them would have lost most: the look can say no, but a yes would need the whole market of those years.
- Two trades each way and a new contract every month eat the result: SIDE on every purchase and sale, ROLL for every month held.
- The few pairs that never come back are the risk: they are held to the end of their half year and count in full.
- A split or bonus taken for a gap: a step outside `reason_guesses.JUMP` counts as the average stock's, as in PREREG20 (`test_lab.Moves`).
- Luck: random pairs from the same stocks are traded by the same rule beside it.
- Six months' pairs run side by side: a month's result is that of all of them together, and months are drawn in blocks.
"""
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

import month_model as mm
import ranked_lists as rl
import reason_guesses as rg
import test_lab as tl
import touch_model as tm

log = logging.getLogger("pair_lab")

VERSION = "prereg28-v1.1"
PAIRS, YEAR, TRADED, HALF_YEAR, AWAY = 20, 252, 250, 126, 2.0
LEAST_STOCKS, SESSIONS = 60, (235, 252)          # sessions a year: the guard of PREREG12 and 20 for these years
SIDE, ROLL = 0.0010, 0.0010 / 21          # of a stock's value: every purchase or sale; every session held (a new contract each month)
FIRST_PAIRS, LAST_PAIRS, JUDGED, HALF = "2012-10", "2024-12", ("2013-04", "2025-01"), "2018-12"
LEVEL, DRAWS, SEED, RANDOM_RUNS = 0.05 / 2**8, 200_000, 20281228, 200
Frame = pd.DataFrame


# ---------------------------------------------------------------- which pairs
def closeness(logs: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Rule "closest": the summed squared gap of the two prices, both begun at 1; small is good (Gatev, Goetzmann and Rouwenhorst)."""
    x = np.exp(logs - logs[0])
    return ((x[:, i] - x[:, j]) ** 2).sum(axis=0)


def pull_back(logs: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Rule "returns most surely": how strongly the gap went back towards its middle from one evening to the next (t of the slope of its change on its place); the most negative is good."""
    gap = logs[:, i] - logs[:, j]
    place, change = gap[:-1] - gap[:-1].mean(axis=0), np.diff(gap, axis=0)
    change = change - change.mean(axis=0)
    size = (place**2).sum(axis=0)
    slope = np.divide((place * change).sum(axis=0), size, out=np.zeros(size.shape), where=size > 1e-12)
    rest = ((change - slope * place) ** 2).sum(axis=0) / (len(place) - 2)
    return np.divide(slope * np.sqrt(size), np.sqrt(rest), out=np.zeros(size.shape), where=rest > 1e-18)


RULES: dict[str, Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]] = {"closest": closeness, "returns most surely": pull_back}


def once_each(order: Sequence[int], i: np.ndarray, j: np.ndarray, most: int = PAIRS) -> list[int]:
    """The first `most` pairs of an order in which no stock comes twice."""
    used, out = set(), []
    for k in order:
        if i[k] not in used and j[k] not in used:
            used |= {i[k], j[k]}
            out.append(int(k))
            if len(out) == most:
                break
    return out


class Market:
    """What is known and what the stocks did, as plain arrays: one row a session, one column a stock."""

    def __init__(self, step: Frame, t: Mapping[str, Frame], inside: Frame) -> None:
        """`inside`: the stocks of each month's end that trade enough (`month_model.members`)."""
        group = tl.groups(t["value"], inside)
        self.moves, self.index = tl.Moves(step, t, group["all"]), step.index
        self.large = group["large"].to_numpy()
        self.there = t["close"].notna().to_numpy()
        self.opened = t["open"].notna().to_numpy()
        self.log_close = np.log(self.moves.level * (1.0 + self.moves.day))
        self.evenings = [int(n) for n in step.index.get_indexer(mm.rankings(step.index)) if pd.Period(FIRST_PAIRS) <= step.index[n].to_period("M") <= pd.Period(LAST_PAIRS)]

    def stocks(self, evening: int) -> np.ndarray:
        """The stocks a pair of this evening may hold."""
        year = slice(evening - YEAR + 1, evening + 1)
        return np.flatnonzero(self.large[evening] & self.there[evening] & (self.there[year].sum(axis=0) >= TRADED))

    def pairs(self, evening: int, order: Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]) -> list[tuple[int, int, float, float]]:
        """[(stock, stock, middle of the gap, its spread)] chosen on this evening by an order of all pairs, the lowest first."""
        mine = self.stocks(evening)
        logs = self.log_close[evening - YEAR + 1:evening + 1][:, mine]
        i, j = np.triu_indices(len(mine), 1)
        chosen = once_each(np.argsort(order(logs, i, j), kind="stable").tolist(), i, j)
        gap = logs[:, i[chosen]] - logs[:, j[chosen]]
        return [(int(mine[i[k]]), int(mine[j[k]]), float(gap[:, n].mean()), float(gap[:, n].std(ddof=1))) for n, k in enumerate(chosen)]


def tables(bars: Mapping[str, Frame]) -> tuple[Frame, dict[str, Frame], Frame]:
    """(returns, {open, close, value}, the stocks of each month's end) from daily bars; a step outside `reason_guesses.JUMP` is blank."""
    f = rg.frames(bars)
    t = {"open": f["O"], "close": f["C"], "value": f["C"] * f["V"]}
    return rg.moves(f)["step"], t, mm.members(t["close"], t["value"], mm.rankings(t["close"].index))


# ---------------------------------------------------------------- what a pair makes
def trade(market: Market, pair: tuple[int, int, float, float], evening: int, gross: np.ndarray, cost: np.ndarray) -> list[tuple[int, float, bool]]:
    """Trade one pair for the half year after `evening`; adds what it made, and what it cost (line 0: purchases and sales, line 1: new contracts), per rupee in both stocks together, to the sessions. [(sessions held, result after cost, did it come back?)]."""
    a, b, middle, spread = pair
    level, ended, end = market.moves.level, [], len(market.moves.level) - 2          # the last close after which something can still be done
    last = min(evening + HALF_YEAR, end)
    place = (market.log_close[evening:, a] - market.log_close[evening:, b] - middle) / spread
    held: tuple[int, int] | None = None          # (entered at this open, 1: the first stock is bought)
    leaving = back = False          # what was once decided is done at the first open of both, whatever the gap does meanwhile
    for now in range(evening, end + 1):
        z, both_open = place[now - evening], bool(market.opened[now + 1, a] and market.opened[now + 1, b])
        if held is None:
            if now >= last:
                break
            if abs(z) >= AWAY and market.moves.open[now + 1, a] and market.moves.open[now + 1, b]:
                held, leaving = (now + 1, -1 if z > 0 else 1), False
            continue
        begun, side = held
        if not leaving and (z * side >= 0 or now >= last):
            leaving, back = True, bool(z * side >= 0)
        if not leaving or not (both_open or now == end):
            continue
        out = now + 1
        one, two = level[begun:out + 1, a] / level[begun, a], level[begun:out + 1, b] / level[begun, b]
        made, paid = side * (np.diff(one) - np.diff(two)) / 2.0, np.zeros((2, out - begun))
        paid[1] = ROLL
        paid[0, 0] += SIDE
        paid[0, -1] += SIDE * (one[-1] + two[-1]) / 2.0
        gross[begun:out] += made
        cost[:, begun:out] += paid
        ended.append((out - begun, float(made.sum() - paid.sum()), back))
        held = None
    return ended


def run(market: Market, order: Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]) -> tuple[pd.Series, pd.Series, pd.Series, list[tuple[int, float, bool]]]:
    """(made before cost, cost of purchases and sales, cost of new contracts; by month in % of the money set aside for all pairs, whether they trade or not; every trade)."""
    gross, cost, ended = np.zeros(len(market.index)), np.zeros((2, len(market.index))), []
    for evening in market.evenings:
        for pair in market.pairs(evening, order):
            ended += trade(market, pair, evening, gross, cost)
    month, share = market.index.to_period("M"), 100.0 / (PAIRS * HALF_YEAR / 21)
    by = lambda x: (pd.Series(x, index=month).groupby(level=0).sum() * share).loc[JUDGED[0]:JUDGED[1]]
    return by(gross), by(cost[0]), by(cost[1]), ended


def by_chance(seed: int) -> Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]:
    """An order of the pairs that knows nothing."""
    rng = np.random.default_rng(seed)
    return lambda logs, i, j: rng.random(len(i))


# ---------------------------------------------------------------- the look
def study(market: Market) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    results, described = {}, {}
    for name, order in RULES.items():
        made, sides, rolls, ended = run(market, order)
        paid = sides + rolls
        results[name] = made - paid
        worst = (made - paid).cumsum()
        described[name] = {"before_cost_a_month": round(float(made.mean()), 4), "cost_a_month": round(float(paid.mean()), 4), "with_twice_the_cost_a_side": round(float((made - 2.0 * sides - rolls).mean()), 4),
                           "nothing_left_at_a_side": round(float((made - rolls).mean() / sides.mean() * SIDE * 100.0), 3), "trades": len(ended), "came_back": round(float(np.mean([x[2] for x in ended])), 3), "sessions_held": float(np.median([x[0] for x in ended])),
                           "trades_with_gain": round(float(np.mean([x[1] > 0 for x in ended])), 3), "a_trade": round(float(np.mean([x[1] for x in ended]) * 100.0), 3), "deepest_fall": round(float((worst - worst.cummax().clip(lower=0.0)).min()), 2),
                           "years": {str(y): round(float(v), 2) for y, v in (made - paid).groupby((made - paid).index.year).sum().items()}}
        log.info("%s done", name)
    table = pd.DataFrame(results)
    luck, t, early = tl.chance_of_luck(table.to_numpy(), DRAWS), tl.t_of(table.to_numpy()), table.index <= pd.Period(HALF)
    random = []
    for n in range(RANDOM_RUNS):
        made, sides, rolls, _ = run(market, by_chance(SEED + n))
        random.append(float((made - sides - rolls).mean()))
    judged = {}
    for n, name in enumerate(table.columns):
        mean, halves = float(table[name].mean()), [float(table[name][early].mean()), float(table[name][~early].mean())]
        judged[name] = {"a_month": round(mean, 4), "t": round(float(t[n]), 2), "chance_of_luck": round(float(luck[n]), 6), "halves": [round(h, 4) for h in halves], "better_than_random_runs": round(float(np.mean(np.asarray(random) < mean)), 3),
                        "status": "CANDIDATE" if luck[n] <= LEVEL and min(halves) > 0 else "NOT SHOWN"} | described[name]
    return {"version": VERSION, "months": len(table), "judged": judged, "random_a_month": {"middle": round(float(np.median(random)), 4), "lowest": round(min(random), 4), "highest": round(max(random), 4)}}


def check(market: Market) -> dict[str, Any]:
    """What the data is like; no result."""
    stocks = [len(market.stocks(e)) for e in market.evenings]
    pairs = {name: min(len(market.pairs(e, order)) for e in market.evenings) for name, order in RULES.items()}
    month = market.index.to_period("M")
    sessions = pd.Series(1, index=market.index.year).groupby(level=0).sum().loc[2012:2024]
    whole = len(sessions) == 13 and bool(sessions.between(*SESSIONS).all())          # a year with lost days would stretch every window
    months = int(month[(month >= pd.Period(JUDGED[0])) & (month <= pd.Period(JUDGED[1]))].nunique())
    kept = [len({frozenset(p[:2]) for p in market.pairs(a, closeness)} & {frozenset(p[:2]) for p in market.pairs(b, closeness)}) for a, b in zip(market.evenings, market.evenings[1:], strict=False)]
    return {"evenings": len(market.evenings), "months": months, "stocks": {"fewest": min(stocks), "middle": float(np.median(stocks))}, "pairs_fewest": pairs, "same_pairs_next_month": round(float(np.mean(kept)) / PAIRS, 3), "sessions_by_year": {int(y): int(n) for y, n in sessions.items()},
            "ready": bool(min(stocks) >= LEAST_STOCKS and min(pairs.values()) == PAIRS and months == 142 and whole)}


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
        step, t, inside = tables(tm.read(keys, lambda last, days: upstox_loader(token, today=last, days=days)))
        if step.index[-1] > pd.Timestamp(tm.LAST):
            raise RuntimeError(f"the bars go past {tm.LAST}: sealed")
        market = Market(step, t, inside)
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

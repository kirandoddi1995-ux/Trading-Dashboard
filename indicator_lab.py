"""PREREG34: four well-known chart rules on daily bars of about 500 Indian stocks, with the usual settings: averages cross, Supertrend, ADX, the engulfing candle. Rules fixed in PREREG34_FOUR_INDICATORS_2026-12-29.md.

Three steps: `--read` (the only one with keys) puts the daily bars into a file on this machine; `--check` says what the data is like, no result; `--study` is the registered look, once.
Failure model (written before the code):
- A rule that only buys earns whatever the market earns: every result counts against the average stock over the same days.
- A signal of today's close cannot be bought at today's close: in and out at the next opening price.
- An indicator that has just begun gives a false cross: no purchase in the first WARM bars, and none across a price jump.
- Few stocks held would make one stock the whole result: at most a LEAST_HELD-th of the money in one.
- `Moves.gain` is a step of levels, not a share (the mistake of PREREG32): returns are divided by the level.
- One lucky setting, day or stock: `critic` asks for all of them.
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
import technical_indicators as ti
import test_lab as tl

log = logging.getLogger("indicator_lab")
VERSION, LEVEL, DRAWS = "prereg34-v1", 0.05 / 2**14, 400_000
WARM, LEAST_HELD, LEAST_TRADES, YEAR = 200, 20, 500, 252
RULES: dict[str, dict[str, int]] = {"averages cross": {"short": 20, "long": 50}, "supertrend": {"length": 10, "factor": 3}, "adx": {"length": 14, "level": 25}, "engulfing candle": {"mean": 200, "sessions": 20}}
Array = np.ndarray


# ---------------------------------------------------------------- one stock without gaps: (buy tonight?, sell tonight?)
def _turned(up: Array) -> tuple[Array, Array]:
    """The evenings on which a line that is 1 (up), -1 (down) or blank turns up, and those on which it turns down."""
    before = np.r_[np.nan, up[:-1]]
    return (up == 1) & (before == -1), (up == -1) & (before == 1)


def averages_cross(o: pd.Series, h: pd.Series, l: pd.Series, c: pd.Series, short: int, long: int) -> tuple[Array, Array]:
    """The short exponential average against the long one."""
    gap = ti.ema(c, short) - ti.ema(c, long)
    return _turned(np.where(gap.isna(), np.nan, np.where(gap > 0, 1.0, -1.0)))


def supertrend(o: pd.Series, h: pd.Series, l: pd.Series, c: pd.Series, length: int, factor: float) -> tuple[Array, Array]:
    """The Supertrend's direction."""
    return _turned(ti.supertrend(h, l, c, length, factor)[f"SUPERTd_{length}_{float(factor)}"].to_numpy(dtype=float))


def adx(o: pd.Series, h: pd.Series, l: pd.Series, c: pd.Series, length: int, level: int) -> tuple[Array, Array]:
    """+DI against -DI, bought only in a trend that is strong enough."""
    found = ti.adx(h, l, c, length)
    gap = found[f"DMP_{length}"] - found[f"DMN_{length}"]
    up, down = _turned(np.where(gap.isna(), np.nan, np.where(gap > 0, 1.0, -1.0)))
    return up & (found[f"ADX_{length}"] > level).to_numpy(), down


def engulfing(o: pd.Series, h: pd.Series, l: pd.Series, c: pd.Series, mean: int, sessions: int) -> tuple[Array, Array]:
    """A green candle whose body covers the red one before, above the long average. It has no selling signal: `sessions` ends it."""
    red_before, green = c.shift() < o.shift(), c > o
    covers = (o <= c.shift()) & (c >= o.shift())
    return (red_before & green & covers & (c > c.rolling(mean, min_periods=mean).mean())).to_numpy(), np.zeros(len(c), dtype=bool)


SIGNALS: dict[str, Callable[..., tuple[Array, Array]]] = {"averages cross": averages_cross, "supertrend": supertrend, "adx": adx, "engulfing candle": engulfing}


def held_evenings(buy: Array, sell: Array, sessions: int | None = None) -> Array:
    """The evenings after which the stock is held: from a purchase to the sale, or for `sessions`; a signal while it is held changes nothing."""
    out, d, n = np.zeros(len(buy), dtype=bool), 0, len(buy)
    ends = np.flatnonzero(sell)
    for start in np.flatnonzero(buy):
        if start < d:
            continue
        later = ends[np.searchsorted(ends, start, side="right"):]
        d = min(start + sessions, n) if sessions else (int(later[0]) if len(later) else n)
        out[start:d] = True
    return out


def holdings(market: cl.Market, rule: str, chosen: Mapping[str, float], *, late: int = 0, signal: Callable[[Array, int], tuple[Array, Array]] | None = None) -> Array:
    """(evenings x stocks) whether a stock is held from the next opening price on. Bought only while it is one of the 500 and opens near its last close. `signal`: (rows, stock) -> (buy, sell), for a rule that is not in SIGNALS."""
    n = len(market.index)
    out = np.zeros(market.c.shape, dtype=bool)
    can = np.zeros(market.c.shape, dtype=bool)
    can[:n - 1 - late] = market.all[:n - 1 - late] & market.moves.open[1 + late:]
    warm = max(WARM, chosen.get("mean", 0))
    for s in np.flatnonzero(market.all.any(axis=0)):
        for rows in cl.pieces(market, s):
            if len(rows) <= warm:
                continue
            buy, sell = signal(rows, s) if signal else SIGNALS[rule](*(pd.Series(x[rows, s]) for x in (market.o, market.h, market.l, market.c)), **chosen)
            buy = buy & can[rows, s]
            buy[:warm] = False
            mine = held_evenings(buy, sell, chosen.get("sessions"))
            out[rows, s] = mine
    # a session on which the stock was not traded does not end a position
    before = np.zeros(out.shape[1], dtype=bool)
    traded = np.isfinite(market.c)
    for d in range(n):
        out[d] = np.where(traded[d], out[d], before)
        before = out[d]
    if late:          # by sessions of the market, not of the stock: the opening price that was looked at above
        out = np.vstack([np.zeros((late, out.shape[1]), dtype=bool), out[:-late]])
    out[-2:] = False          # no opening price to leave at any more
    return out


# ---------------------------------------------------------------- the money
def returns(market: cl.Market) -> tuple[Array, Array]:
    """(what each stock made from the opening price after an evening to the one after that; the average of the 500 on that evening)."""
    level = market.moves.level
    step = np.zeros(level.shape)
    step[:-2] = level[2:] / level[1:-1] - 1.0
    n = market.all.sum(axis=1)
    return step, np.divide(np.where(market.all, step, 0.0).sum(axis=1), n, out=np.zeros(len(n)), where=n > 0)


def money(market: cl.Market, hold: Array, step: Array, average: Array) -> dict[str, Any]:
    """By month in %: `made` before cost against the average stock, `cost`; by session: `whole`, what the money made after cost. And what each stock gave in the judged months."""
    part = 1.0 / np.maximum(hold.sum(axis=1), LEAST_HELD)
    before = np.vstack([np.zeros((1, hold.shape[1]), dtype=bool), hold[:-1]])
    bought, sold = (hold & ~before).sum(axis=1), (before & ~hold).sum(axis=1)
    sale = np.r_[0.0, part[:-1]]          # a sale is of the part it had
    cost = cl.SIDE * (bought * part + sold * sale)
    own = np.where(hold, step, 0.0)
    over = np.where(hold, step - average[:, None], 0.0) * part[:, None]
    month = market.index.to_period("M")
    judged = np.r_[((month >= pd.Period(cl.JUDGED[0])) & (month <= pd.Period(cl.JUDGED[1])))[1:], False]          # by the session on which it is earned
    next_day = lambda x: np.r_[0.0, x[:-1]]          # noqa: E731  what an evening decides is earned on the next session
    return {"made": market.by_month(next_day(over.sum(axis=1))), "cost": market.by_month(next_day(cost)), "whole": next_day(own.sum(axis=1) * part - cost), "gave": over[judged].sum(axis=0)}


def trades(market: cl.Market, hold: Array, average: Array) -> pd.DataFrame:
    """One row a trade that ended in the judged months: result after cost, the same against the average stock over the same sessions, sessions held; in %."""
    level, path = market.moves.level, np.r_[1.0, np.cumprod(1.0 + average)]          # path[d]: the average stock at the opening price after evening d
    month, rows = market.index.to_period("M"), []
    edge = np.diff(np.vstack([np.zeros((1, hold.shape[1]), dtype=int), hold.astype(int), np.zeros((1, hold.shape[1]), dtype=int)]), axis=0)
    for s in np.flatnonzero(hold.any(axis=0)):
        for a, b in zip(np.flatnonzero(edge[:, s] == 1), np.flatnonzero(edge[:, s] == -1), strict=True):
            if pd.Period(cl.JUDGED[0]) <= month[b + 1] <= pd.Period(cl.JUDGED[1]):
                gain = level[b + 1, s] / level[a + 1, s] - 1.0
                rows.append((100.0 * (gain - 2 * cl.SIDE), 100.0 * (gain - 2 * cl.SIDE - (path[b] / path[a] - 1.0)), b - a))
    return pd.DataFrame(rows, columns=["result", "against", "sessions"])


def a_year(market: cl.Market, line: Array) -> float:
    """Growth a year in % over the judged months."""
    month = market.index.to_period("M")
    mine = line[(month >= pd.Period(cl.JUDGED[0])) & (month <= pd.Period(cl.JUDGED[1]))]
    return float((np.prod(1.0 + mine) ** (YEAR / len(mine)) - 1.0) * 100.0)


# ---------------------------------------------------------------- the look
def other_settings(chosen: Mapping[str, int]) -> dict[str, dict[str, float]]:
    """Each setting halved and raised by half; the Supertrend's factor is no number of days and need not be whole."""
    out: dict[str, dict[str, float]] = {what: dict(s) for what, s in critic.settings(chosen).items()}
    if "factor" in chosen:
        out |= {"factor halved": {**chosen, "factor": chosen["factor"] * 0.5}, "factor raised by half": {**chosen, "factor": chosen["factor"] * 1.5}}
    return out


def study(market: cl.Market) -> dict[str, Any]:
    """All four rules with their variants, judged together."""
    step, average = returns(market)
    months, variants, described = {}, {}, {}
    for rule, chosen in RULES.items():
        hold = holdings(market, rule, chosen)
        base = money(market, hold, step, average)
        net = lambda h: (lambda m: m["made"] - m["cost"])(money(market, h, step, average))          # noqa: E731
        without = hold.copy()
        without[:, int(np.argmax(base["gave"]))] = False
        months[rule] = base["made"] - base["cost"]
        variants[rule] = {"one day later": net(holdings(market, rule, chosen, late=1)), "twice the cost": base["made"] - 2 * base["cost"], "without its best stock": net(without),
                          **{what: net(holdings(market, rule, s)) for what, s in other_settings(chosen).items()}}
        done = trades(market, hold, average)
        described[rule] = {"before_cost": round(float(base["made"].mean()), 4), "cost": round(float(base["cost"].mean()), 4), "trades": len(done), "with_gain_pct": round(float((done["result"] > 0).mean() * 100), 1), "a_trade": round(float(done["result"].mean()), 3),
                           "a_trade_against_average": round(float(done["against"].mean()), 3), "sessions_held": round(float(done["sessions"].mean()), 1), "stocks_held": round(float(hold.sum(axis=1).mean()), 1),
                           "a_year": round(a_year(market, base["whole"]), 2), "average_stock_a_year": round(a_year(market, np.r_[0.0, average[:-1]]), 2)}
        log.info("%s done", rule)
    table = pd.DataFrame(months)
    luck, t, early, out = tl.chance_of_luck(table.to_numpy(), DRAWS), tl.t_of(table.to_numpy()), table.index <= pd.Period(cl.HALF), {}
    for n, rule in enumerate(table.columns):
        halves, asked = [float(table[rule][early].mean()), float(table[rule][~early].mean())], critic.review(table[rule], variants[rule])
        good = luck[n] <= LEVEL and min(halves) > 0 and asked["holds"]
        out[rule] = {"status": "CANDIDATE" if good else "NOT SHOWN", "a_month": round(float(table[rule].mean()), 4), "t": round(float(t[n]), 2), "chance_of_luck": round(float(luck[n]), 6), "halves": [round(h, 4) for h in halves], "critic": critic.shown(asked), "described": described[rule]}
    return {"version": VERSION, "months": len(table), "judged": out}


def check(market: cl.Market) -> dict[str, Any]:
    """What the data is like and how often each rule buys; no result."""
    seen = cl.check(market)
    counts = {rule: len(trades(market, holdings(market, rule, chosen), np.zeros(len(market.index)))) for rule, chosen in RULES.items()}
    return seen | {"trades": counts, "ready": bool(seen["ready"] and min(counts.values()) >= LEAST_TRADES)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    for name, words in (("read", "the daily bars into the file; needs the keys"), ("check", "what the data is like, no result"), ("study", "the registered look: once")):
        which.add_argument(f"--{name}", action="store_true", help=words)
    parser.add_argument("--bars", type=Path, default=Path("bars.parquet"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.read:
            import funds_lab
            funds_lab.read(args.bars)
            return 0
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

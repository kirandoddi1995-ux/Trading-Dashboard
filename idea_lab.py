"""PREREG44: every night 5,000 ideas made by chance, searched in one part of the years, and the single best one judged in the other. Rules in PREREG44_IDEA_TESTER_2027-01-02.md.

`python idea_lab.py --folder members --night 2027-01-03 --out found.json`: needs no key; the folder is what `small_money.py --read` has filled. Prints counts and the one idea that was judged, never a price or a stock.
Failure model (written before the code):
- With thousands of ideas luck finds winners: only the best of the search is judged, in years the search never saw, and no other idea's judging months are worked out.
- A signal that knows its own purchase day: every measure uses rows up to its own evening, the trade begins at the next opening price; a test changes the future and wants the same choice.
- The night between the last searching and the first judging session would belong to both: what ends at that opening price is not counted in the search.
- A new high measured with its own day can never happen: the level is taken from the days before.
- Today's companies flatter everything: the members of each date; a stock that stops leaves at its last close.
- Few stocks would make one stock the whole result: at most a LEAST_HELD-th of the money in one.
- A night that is repeated must give the same answer: the date is the only seed.
- After the agreed end of the search nothing is searched any more.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import classics_lab as cl
import indicator_lab as il
import ranked_lists as rl
import small_money as sm
from brain import SEARCH_ENDS

log = logging.getLogger("idea_lab")
VERSION, IDEAS = "prereg44-v2", 5000
SEARCH, JUDGE = ("2014-02", "2019-12"), ("2020-01", "2025-01")
COST, HOLDS, LEAST_HELD, LEAST_BUYS, LEAST_MEAN = 0.0025, (2, 5, 10, 20, 60), 20, 300, 10
BLOCKS, SEED, POINTS = (3, 6, 12), 20270144, (0.1, 99.9)
Array, Frame = np.ndarray, pd.DataFrame


class Panel:
    """The market as frames (sessions x stocks) and every condition and measure, each worked out once when first asked for."""

    def __init__(self, market: cl.Market, gone: Array) -> None:
        """`gone`: from when on a stock is no longer held."""
        self.market, self.gone, self.inside = market, gone, market.all
        self.o, self.h, self.l, self.c, self.v = (market.f[k].astype(float) for k in ("O", "H", "L", "C", "V"))
        self.step, self.average = il.returns(market)
        self.can = np.zeros(self.inside.shape, dtype=bool)
        self.can[:-1] = self.inside[:-1] & market.moves.open[1:]
        self.month = market.index.to_period("M")
        self._kept: dict[str, Any] = {}

    def _once(self, key: str, make: Callable[[], Any]) -> Any:
        """Worked out the first time."""
        if key not in self._kept:
            self._kept[key] = make()
        return self._kept[key]

    def holds(self, say: str, where: Callable[[Panel], Any]) -> Array:
        """(sessions x stocks) where a condition holds."""
        return self._once(f"condition {say}", lambda: np.broadcast_to(np.asarray(where(self), dtype=bool), self.can.shape))

    def mean(self, n: int) -> Frame:
        """The plain average of n closes."""
        return self._once(f"mean{n}", lambda: self.c.rolling(n, min_periods=n).mean())

    def ema(self, n: int) -> Frame:
        """The exponential average."""
        return self._once(f"ema{n}", lambda: self.c.ewm(span=n, adjust=False, min_periods=n).mean())

    def rsi(self, n: int) -> Frame:
        """RSI."""
        def make() -> Frame:
            """Wilder's averages of rises and falls."""
            move = self.c.diff()
            up, down = (x.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() for x in (move.clip(lower=0.0), -move.clip(upper=0.0)))
            return 100.0 * up / (up + down).where(up + down > 0)
        return self._once(f"rsi{n}", make)

    def made(self, n: int) -> Frame:
        """The change of price over n sessions."""
        return self._once(f"made{n}", lambda: self.c / self.c.shift(n) - 1.0)

    def top(self, n: int) -> Frame:
        """The highest price of the n sessions before today."""
        return self._once(f"top{n}", lambda: self.h.shift().rolling(n, min_periods=n).max())

    def bottom(self, n: int) -> Frame:
        """The lowest price of the n sessions before today."""
        return self._once(f"bottom{n}", lambda: self.l.shift().rolling(n, min_periods=n).min())

    def wide(self, n: int) -> Frame:
        """The mean range of a day, in parts of the price."""
        return self._once(f"wide{n}", lambda: ((self.h - self.l) / self.c).rolling(n, min_periods=n).mean())

    @cached_property
    def busy(self) -> Frame:
        """Volume in times of its mean of the 20 sessions before."""
        return self.v / self.v.shift().rolling(20, min_periods=20).mean().where(lambda x: x > 0)

    @cached_property
    def shock(self) -> Frame:
        """The day's move less the average member's, in its usual sizes of the 60 days before, where volume was at least twice the usual; 0 on any other day. What news looks like in prices."""
        step = self.made(1)
        own = step.where((step + 1.0 >= rl.JUMP[0]) & (step + 1.0 <= rl.JUMP[1]))          # a split not put right is no news
        own = own.sub(own.where(self.inside).mean(axis=1), axis=0)
        usual = own.shift().rolling(60, min_periods=60).std()
        return (own / usual.where(usual > 0)).where(self.busy >= 2.0, 0.0).fillna(0.0)

    def shocked(self, size: float, days: int, up: bool) -> Frame:
        """Whether such a day of at least `size` was among the last `days` sessions."""
        return self._once(f"shock{size}{days}{up}", lambda: (self.shock if up else -self.shock).rolling(days, min_periods=1).max() >= size)

    @cached_property
    def traded(self) -> Frame:
        """The usual rupees of a day."""
        return (self.c * self.v).rolling(60, min_periods=60).mean()

    def rank(self, key: str, x: Frame) -> Frame:
        """The place among that evening's members, 0 to 1, the highest 1."""
        return self._once(f"rank {key}", lambda: x.where(self.inside).rank(axis=1, pct=True))

    def mood(self, n: int) -> Array:
        """Whether the average member's line stands above its own average of n sessions."""
        def make() -> Array:
            """The line up to the evening: what an evening decides is earned two openings later."""
            known = pd.Series(np.cumprod(1.0 + np.r_[0.0, 0.0, self.average[:-2]]))
            return (known > known.rolling(n, min_periods=n).mean()).to_numpy()
        return self._once(f"mood{n}", make)


Condition = tuple[str, Callable[[Panel], Any]]          # what it says, and where it holds


def conditions() -> dict[str, list[Condition]]:
    """{family: its conditions}. An idea takes at most one of a family."""
    out: dict[str, list[Condition]] = {
        "average": [(f"price {side} its {n}-day average", lambda p, n=n, up=up: p.c > p.mean(n) if up else p.c < p.mean(n)) for n in (20, 50, 100, 200) for side, up in (("above", True), ("below", False))],
        "cross": [*[(f"the {a}-day EMA above the {b}-day EMA", lambda p, a=a, b=b: p.ema(a) > p.ema(b)) for a, b in ((9, 21), (20, 50), (50, 200))],
                  *[(f"the {a}-day EMA crosses above the {b}-day EMA today", lambda p, a=a, b=b: (p.ema(a) > p.ema(b)) & (p.ema(a).shift() <= p.ema(b).shift())) for a, b in ((9, 21), (20, 50), (50, 200))]],
        "rsi": [*[(f"RSI(14) above {x}", lambda p, x=x: p.rsi(14) > x) for x in (50, 60, 70, 80)], *[(f"RSI(14) below {x}", lambda p, x=x: p.rsi(14) < x) for x in (50, 40, 30)], *[(f"RSI(2) below {x}", lambda p, x=x: p.rsi(2) < x) for x in (5, 10, 20)]],
        "level": [*[(f"close above every price of the last {n} days", lambda p, n=n: p.c > p.top(n)) for n in (20, 63, 126, 252)], *[(f"close below every price of the last {n} days", lambda p, n=n: p.c < p.bottom(n)) for n in (20, 63)],
                  *[(f"within {x}% of the one-year high", lambda p, x=x: p.c > p.top(252) * (1 - x / 100)) for x in (5, 10, 20)], ("more than 30% under the one-year high", lambda p: p.c < p.top(252) * 0.7)],
        "strength": [(f"among the {words} {cut}% of the last {n} days", lambda p, n=n, cut=cut, up=up: (p.rank(f"made{n}", p.made(n)) > 1 - cut / 100) if up else (p.rank(f"made{n}", p.made(n)) <= cut / 100))
                     for n in (20, 63, 126, 252) for cut in (10, 20, 30) for words, up in (("strongest", True), ("weakest", False))],
        "candle": [("bullish engulfing candle", lambda p: (p.c > p.o) & (p.c.shift() < p.o.shift()) & (p.c > p.o.shift()) & (p.o < p.c.shift())), ("bearish engulfing candle", lambda p: (p.c < p.o) & (p.c.shift() > p.o.shift()) & (p.c < p.o.shift()) & (p.o > p.c.shift())),
                   ("hammer", lambda p: (np.minimum(p.o, p.c) - p.l > 2 * (p.c - p.o).abs()) & (p.h - np.maximum(p.o, p.c) < 0.3 * (p.h - p.l)) & (p.h > p.l)),
                   ("shooting star", lambda p: (p.h - np.maximum(p.o, p.c) > 2 * (p.c - p.o).abs()) & (np.minimum(p.o, p.c) - p.l < 0.3 * (p.h - p.l)) & (p.h > p.l)),
                   ("inside day", lambda p: (p.h < p.h.shift()) & (p.l > p.l.shift())), ("close in the top tenth of the day", lambda p: p.c > p.h - 0.1 * (p.h - p.l)), ("close in the bottom tenth of the day", lambda p: p.c < p.l + 0.1 * (p.h - p.l)),
                   ("opened 1% or more above the last close", lambda p: p.o >= 1.01 * p.c.shift()), ("opened 1% or more below the last close", lambda p: p.o <= 0.99 * p.c.shift()),
                   ("rose 3% or more today", lambda p: p.made(1) >= 0.03), ("fell 3% or more today", lambda p: p.made(1) <= -0.03),
                   ("three rises in a row", lambda p: (p.made(1) > 0) & (p.made(1).shift() > 0) & (p.made(1).shift(2) > 0)), ("three falls in a row", lambda p: (p.made(1) < 0) & (p.made(1).shift() < 0) & (p.made(1).shift(2) < 0))],
        "volume": [*[(f"volume at least {x:g} times the usual", lambda p, x=x: p.busy >= x) for x in (1.5, 2.0, 3.0)], ("volume under 0.6 times the usual", lambda p: p.busy < 0.6)],
        "news": [(f"{words} at least {size} times its usual on heavy volume {when}", lambda p, size=size, n=n, up=up: p.shocked(size, n, up)) for size in (2, 3, 4) for n, when in ((1, "today"), (3, "in the last 3 days")) for words, up in (("rose", True), ("fell", False))],
        "calm": [("the last 5 days much calmer than the last 20", lambda p: p.wide(5) < 0.7 * p.wide(20)), ("the last 5 days much wilder than the last 20", lambda p: p.wide(5) > 1.3 * p.wide(20)),
                 ("one of the calm third of stocks", lambda p: p.rank("wide60", p.wide(60)) <= 1 / 3), ("one of the wild third of stocks", lambda p: p.rank("wide60", p.wide(60)) > 2 / 3)],
        "size": [("one of the most traded fifth", lambda p: p.rank("traded", p.traded) > 0.8), ("one of the less traded half", lambda p: p.rank("traded", p.traded) <= 0.5)],
        "mood": [(f"the whole market {side} its {n}-day average", lambda p, n=n, up=up: p.mood(n)[:, None] == up) for n in (50, 200) for side, up in (("above", True), ("below", False))]}
    return out


MEASURES: dict[str, Callable[[Panel], Frame]] = {
    **{f"change over {n} days": (lambda p, n=n: p.made(n)) for n in (5, 20, 63, 126, 252)}, "change over 252 days without the last 20": lambda p: (1.0 + p.made(252)) / (1.0 + p.made(20)) - 1.0, "RSI(14)": lambda p: p.rsi(14), "RSI(2)": lambda p: p.rsi(2),
    "distance to the one-year high": lambda p: p.c / p.top(252), "distance to the 200-day average": lambda p: p.c / p.mean(200), "distance to the 20-day average": lambda p: p.c / p.mean(20), "volume against the usual": lambda p: p.busy,
    "range of 20 days": lambda p: p.wide(20), "range of 60 days": lambda p: p.wide(60), "rupees traded": lambda p: p.traded, "where the day closed in its range": lambda p: (p.c - p.l) / (p.h - p.l).where(p.h > p.l)}


def draw(night: dt.date, many: int = IDEAS) -> list[dict[str, Any]]:
    """The night's ideas, all different: {"kind": "rule", "of": [(family, number)], "hold"} or {"kind": "mix", "of": [(measure, weight)], "hold", "places"}."""
    rng, families, out, seen = np.random.default_rng(int(f"{night:%Y%m%d}")), conditions(), [], set()
    names, measures = list(families), list(MEASURES)
    while len(out) < many:
        hold = int(rng.choice(HOLDS))
        if len(out) % 2:
            of = sorted((measures[i], int(rng.choice((-2, -1, 1, 2)))) for i in rng.choice(len(measures), int(rng.integers(2, 6)), replace=False))
            one = {"kind": "mix", "of": of, "hold": hold, "places": int(rng.choice((20, 50)))}
        else:
            of = sorted((names[i], int(rng.integers(len(families[names[i]])))) for i in rng.choice(len(names), int(rng.integers(1, 5)), replace=False))
            one = {"kind": "rule", "of": of, "hold": hold}
        if (key := json.dumps(one)) not in seen:
            seen.add(key)
            out.append(one)
    return out


def words(idea: Mapping[str, Any]) -> str:
    """The idea as a sentence."""
    if idea["kind"] == "rule":
        families = conditions()
        return "Buy when: " + "; ".join(families[f][n][0] for f, n in idea["of"]) + f". Hold {idea['hold']} sessions."
    parts = ", ".join(f"{'high' if w > 0 else 'low'} {name}{' (double weight)' if abs(w) == 2 else ''}" for name, w in idea["of"])
    return f"Every {idea['hold']} sessions buy the {idea['places']} stocks with the best mix of: {parts}."


def bought(panel: Panel, idea: Mapping[str, Any]) -> Array:
    """(evenings x stocks) what is ordered for the next opening price."""
    if idea["kind"] == "rule":
        families, out = conditions(), panel.can.copy()
        for family, n in idea["of"]:
            out &= panel.holds(*families[family][n])
        return out
    score = sum(w * panel.rank(f"measure {name}", MEASURES[name](panel)).to_numpy() for name, w in idea["of"])
    score = np.where(panel.can & np.isfinite(score), score, -np.inf)
    out = np.zeros(score.shape, dtype=bool)
    for d in range(0, len(score), idea["hold"]):
        best = np.argsort(-score[d], kind="stable")[:idea["places"]]
        out[d, best] = np.isfinite(score[d, best])
    return out


def months(panel: Panel, orders: Array, hold: int, span: tuple[str, str], *, late: int = 0, cost: float = COST, known: int | None = None) -> tuple[pd.Series, float, int]:
    """(the monthly lead over the average member after cost, in %, for the months of `span`; how many stocks were held on average, how many purchases were made in them). `late`: bought that many sessions later. `known`: nothing that ends at the opening price of this session or later is counted."""
    held = orders
    if late:          # the later opening price must be one that can be had
        held = np.vstack([np.zeros((late, orders.shape[1]), dtype=bool), orders[:-late]]) & panel.can
    total = np.cumsum(held, axis=0, dtype=np.int32)
    total[hold:] -= np.cumsum(held, axis=0, dtype=np.int32)[:-hold]
    keep = (total > 0) & ~panel.gone
    keep[-2:] = False
    part = 1.0 / np.maximum(keep.sum(axis=1), LEAST_HELD)
    before = np.vstack([np.zeros((1, keep.shape[1]), dtype=bool), keep[:-1]])
    new = (keep & ~before).sum(axis=1)
    paid = cost * (new * part + (before & ~keep).sum(axis=1) * np.r_[0.0, part[:-1]])
    over = np.where(keep, panel.step - panel.average[:, None], 0.0).sum(axis=1) * part - paid
    if known is not None:
        over[max(known - 2, 0):] = 0.0          # an evening's gain ends two openings later
    line = pd.Series(np.r_[0.0, over[:-1]], index=panel.month).groupby(level=0).sum().loc[span[0]:span[1]] * 100.0          # what an evening decides is earned from the next session on
    here = (panel.month >= pd.Period(span[0])) & (panel.month <= pd.Period(span[1]))
    return line, float(keep[here].sum(axis=1).mean()), int(new[here].sum())


def strength(line: pd.Series) -> float:
    """The mean over its standard error; minus infinity unless both halves are above 0."""
    x, half = line.to_numpy(), len(line) // 2
    swing = x.std(ddof=1)
    return float(x.mean() / swing * len(x) ** 0.5) if swing > 0 and min(x[:half].mean(), x[half:].mean()) > 0 else -np.inf


def search(panel: Panel, ideas: Sequence[Mapping[str, Any]]) -> tuple[Mapping[str, Any] | None, dict[str, Any]]:
    """(the best idea of the searching months or None, what was seen of it). The judging months are not worked out here."""
    here = np.asarray((panel.month >= pd.Period(SEARCH[0])) & (panel.month <= pd.Period(SEARCH[1])))
    end = int(np.flatnonzero(here)[-1]) + 1
    best, seen, enough = None, {"strength": -np.inf}, 0
    for idea in ideas:
        orders = bought(panel, idea)
        orders = np.where(np.arange(len(orders))[:, None] < end, orders, False)
        if orders[here].sum() < LEAST_BUYS:          # fewer orders than that cannot give enough purchases
            continue
        line, held, many = months(panel, orders, idea["hold"], SEARCH, known=end)
        if held < LEAST_MEAN or many < LEAST_BUYS:          # an order for a stock that is held already buys nothing
            continue
        enough += 1
        if (found := strength(line)) > seen["strength"]:
            best, seen = idea, {"strength": found, "lead": float(line.mean()), "buys": many, "held": held, "months": len(line)}
    return best, seen | {"enough": enough}


def judge(panel: Panel, idea: Mapping[str, Any]) -> dict[str, Any]:
    """The registered look at the night's one idea."""
    orders, hold = bought(panel, idea), idea["hold"]
    line, held, many = months(panel, orders, hold, JUDGE)
    x, half = line.to_numpy(), len(line) // 2
    low = rl.interval(x, BLOCKS, SEED, POINTS)[0]
    halves = [float(x[:half].mean()), float(x[half:].mean())]
    double, later = (float(months(panel, orders, hold, JUDGE, **how)[0].mean()) for how in ({"cost": 2 * COST}, {"late": 1}))
    passed = low > 0 and min(halves) > 0 and double > 0 and later > 0
    return {"status": "PASSED" if passed else "NOT SHOWN", "lead": float(x.mean()), "lowest": low, "halves": halves, "twice the cost": double, "one session later": later, "held": held, "buys": many, "months": len(x), "months ahead": int((x > 0).sum())}


def night(panel: Panel, day: dt.date, many: int = IDEAS) -> dict[str, Any]:
    """One night, ready to be stored."""
    best, seen = search(panel, draw(day, many))
    short = lambda x: {k: [round(v, 3) for v in y] if isinstance(y, list) else round(y, 3) if isinstance(y, float) else y for k, y in x.items()}          # noqa: E731
    out: dict[str, Any] = {"version": VERSION, "night": day.isoformat(), "tested": many, "enough": seen["enough"]}
    if best is None:
        return out | {"idea": None, "status": "NOTHING TO JUDGE"}
    found = judge(panel, best)
    return out | {"idea": json.loads(json.dumps(best)), "words": words(best), "status": found["status"], "search": short({k: v for k, v in seen.items() if k != "enough"}), "judged": short(found)}


def panel_of(folder: Path) -> Panel:
    """The members of each date, from the folder `small_money.py --read` has filled; nothing after its END."""
    _, _, inside, _, _ = sm.inputs(folder)
    whole = pd.read_parquet(folder / "bars.parquet")
    market = cl.Market({s: b.droplevel("stock").loc[:sm.END] for s, b in whole.groupby(level="stock")})
    return Panel(market, sm.settle(market, inside))


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("members"))
    parser.add_argument("--night", type=dt.date.fromisoformat, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if os.environ.get("DATABASE_URL") or os.environ.get("UPSTOX_ANALYTICS_TOKEN"):
            raise RuntimeError("this step needs no key")
        if args.night > SEARCH_ENDS:
            found = {"version": VERSION, "night": args.night.isoformat(), "status": "THE SEARCH IS OVER"}
        else:
            found = night(panel_of(args.folder), args.night)
    except Exception as exc:
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    args.out.write_text(json.dumps(found, sort_keys=True), encoding="utf-8")
    print(json.dumps(found, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

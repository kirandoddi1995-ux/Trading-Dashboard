"""PREREG32: four fund strategies of the project Carm1ne6/quant-strategies and Qlib that were listed but not tested, on large Indian stocks. Rules fixed in PREREG32_FOUR_FUND_RULES_2026-12-29.md.

Three steps: `--read` (the only one with keys) puts the daily bars into a file on this machine; `--check` says what the data is like, no result; `--study` is the registered look, once. The last two run beside the borrowed formulas and refuse to start when a key is there.
Failure model (written before the code):
- A list that is bought anew each week pays more than it earns (PREREG31): here only the CHANGES worst are replaced, as Qlib itself trades.
- Calm stocks look good when the market falls and bad when it rises: the low-beta rule counts against the same share of the average stock and a fixed interest on the rest.
- A share of a sector's move is not the stock's own: the residual rule holds each stock against its industry and is counted without the market.
- A held stock that leaves the large ones has no score any more: it goes first.
- One stock can carry a result: `critic` asks for the same rule without the stock that gave most.
- The log is public: means and counts only, no stock."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import classics_lab as cl
import critic
import nse_industry
import reason_guesses as rg
import test_lab as tl
import touch_model as tm

log = logging.getLogger("funds_lab")
VERSION, LEVEL, DRAWS = "prereg32-v1", 0.05 / 2**12, 400_000
HELD, CHANGES, LEAST = 20, 2, 60                                       # stocks held; most of them replaced at one time; fewest large stocks with a score
YEAR, LONG, LEAST_LONG, OVER, SHRINK, INTEREST = 252, 1260, 750, 3, 0.6, 0.065          # beta: spread over a year, togetherness over five years of 3-day steps, 0.6 of it and 0.4 of 1; interest a year on money not invested
WINDOW, OPEN, CLOSE_LONG, CLOSE_SHORT, FAST = 60, 1.25, 0.5, 0.75, 252 / 30          # the residual rule's own figures
FUTURE_SIDE, FUTURE_ROLL = 0.0010, 0.0010 / 21                         # as PREREG28: a stock future bought or sold; one session held
LEAST_PEERS, SLOTS, TRIED = 5, 100, 420                                 # stocks an industry needs; parts of the money of the residual rule; sessions the check works the formulas out on
Result = tuple[pd.Series, pd.Series, dict[str, Any]]


# ---------------------------------------------------------------- a list of which only the worst are replaced
def replace(held: Collection[int], score: np.ndarray, most: int, changes: int) -> tuple[list[int], list[int]]:
    """(sold, bought), the way Qlib's TopkDropoutStrategy chooses: the best new ones beside the held ones; what then stands among the last `changes` is sold; a held stock without a score stands last."""
    mark = np.where(np.isfinite(score), score, -np.inf)
    last = sorted(held, key=lambda s: -mark[s])
    order = [s for s in np.argsort(-mark, kind="stable") if np.isfinite(score[s]) and s not in set(held)]
    fresh = order[:changes + most - len(last)]
    worst = sorted([*last, *fresh], key=lambda s: -mark[s])[-changes:] if changes else []
    sold = [s for s in last if s in worst]
    return sold, fresh[:len(sold) + most - len(last)]


def few_changes(market: cl.Market, score: np.ndarray, evenings: np.ndarray, *, held: int = HELD, changes: int = CHANGES, late: int = 0, without: Collection[int] = (), beta: np.ndarray | None = None) -> Result:
    """(by month before cost against the average large stock, cost, {"changed": share replaced each time, "best": the stock that gave most}). `beta`: count against this share of the average stock and interest on the rest."""
    level, n, value = market.moves.level, len(market.index), {}
    made, cost, gave, fresh = np.zeros(n), np.zeros(n), np.zeros(level.shape[1]), []
    for k, evening in enumerate(evenings):
        begun = evening + 1 + late
        if begun >= n - 1:
            break
        end = min(evenings[k + 1] + 1 + late, n - 1) if k + 1 < len(evenings) else n - 1
        row = np.where(market.large[evening] & np.isfinite(score[k]), score[k], np.nan)
        row[list(without)] = np.nan
        if np.isfinite(row).sum() >= LEAST:
            sold, bought = replace(value, np.where(market.moves.open[begun], row, np.nan) if not value else np.where(market.moves.open[begun] | np.isin(np.arange(len(row)), list(value)), row, np.nan), held, changes)
            first = not value
            cash = 1.0 if first else sum(value.pop(s) for s in sold)
            whole = sum(value.values()) + cash
            for s in bought:
                value[s] = cash / len(bought)
            cost[begun] += cl.SIDE * cash * (1.0 if first else 2.0) / whole
            if not first:
                fresh.append(len(sold) / held)
        if not value:
            continue
        names = np.array(sorted(value))
        weight = np.array([value[s] for s in names])
        weight = weight / weight.sum()
        path = level[begun:end + 1, names] / level[begun, names]
        beside = np.flatnonzero(market.large[evening])
        average = (level[begun:end + 1, beside] / level[begun, beside]).mean(axis=1)
        share = 1.0 if beta is None else float(np.nansum(weight * np.nan_to_num(beta[k, names], nan=1.0)))
        made[begun:end] += np.diff(path @ weight) - share * np.diff(average) - (1.0 - share) * INTEREST / YEAR
        gave[names] += weight * (path[-1] - average[-1])
        value = dict(zip(names.tolist(), (weight * path[-1]).tolist(), strict=True))
    return market.by_month(made), market.by_month(cost), {"changed": round(float(np.mean(fresh)), 3) if fresh else 0.0, "best": int(np.argmax(gave))}


def odd_opens(market: cl.Market, industry: Sequence[str]) -> dict[str, Any]:
    """How often an opening price stands far from everything around it, no result: open-to-open steps no share can make, among all and among the large stocks, and the largest step of an industry's average."""
    gain = market.moves.gain / market.moves.level          # `gain` is in levels, not a share of them
    odd = np.isfinite(gain) & ((gain > rg.JUMP[1] - 1.0) | (gain < rg.JUMP[0] - 1.0))
    group = np.array(industry)
    lines = [np.nanmean(np.where(market.all[:, group == g], gain[:, group == g], np.nan), axis=1) for g in sorted(set(industry)) if (group == g).sum() >= LEAST_PEERS]
    average = np.array(lines) if lines else np.zeros((1, len(market.index)))
    month = market.index.to_period("M")
    judged = (month >= pd.Period(cl.JUDGED[0])) & (month <= pd.Period(cl.JUDGED[1]))
    return {"odd_steps_all": int((odd & market.all)[judged].sum()), "odd_steps_large": int((odd & market.large)[judged].sum()), "largest_step_pct": round(float(np.nanmax(np.abs(np.where(market.all, gain, np.nan))[judged])) * 100, 1),
            "largest_industry_step_pct": round(float(np.nanmax(np.abs(average[:, judged]))) * 100, 1), "industry_days_over_15_pct": int((np.abs(average[:, judged]) > 0.15).sum())}


def month_ends(index: pd.DatetimeIndex) -> np.ndarray:
    """The last session of each finished month."""
    return np.flatnonzero(np.r_[index.to_period("M")[1:] != index.to_period("M")[:-1], False])


def betas(market: cl.Market, evenings: np.ndarray, *, year: int = YEAR) -> np.ndarray:
    """Each stock's beta the way of "Betting Against Beta": spread of the last `year` sessions, togetherness of overlapping 3-session steps over five years, drawn towards 1."""
    step = np.log1p(market.moves_step).where(np.isfinite(market.moves_step))
    all_of_it = np.log1p(pd.Series(market.average, index=market.index))
    spread = step.rolling(year, min_periods=min(120, year)).std().iloc[evenings]
    whole = all_of_it.rolling(year, min_periods=min(120, year)).std().iloc[evenings]
    together = step.rolling(OVER, min_periods=OVER).sum().rolling(LONG, min_periods=LEAST_LONG).corr(all_of_it.rolling(OVER).sum()).iloc[evenings]
    return (SHRINK * together * spread.div(whole, axis=0) + 1.0 - SHRINK).to_numpy()


# ---------------------------------------------------------------- the 101 formulas
def formulas(f: Mapping[str, pd.DataFrame], large: np.ndarray, evenings: np.ndarray, borrowed: Any) -> tuple[np.ndarray, int]:
    """(the mean rank over all formulas that can be worked out, each -0.5 to 0.5 inside the large stocks, 0 where one is blank; how many formulas). `borrowed`: the module `alphas` of the authors' project."""
    inside = large[evenings]
    data = {name: f[short] for name, short in (("open", "O"), ("high", "H"), ("low", "L"), ("close", "C"), ("volume", "V"))}
    typical, total, used = (f["H"] + f["L"] + f["C"]) / 3.0, np.zeros(inside.shape), 0
    known = nse_industry.members()
    group = pd.Series({s: known[s]["industry"] if s in known else "other" for s in f["C"].columns})
    for number in sorted(borrowed.FORMULAS):
        try:
            found = borrowed.evaluate(number, data, group, typical).to_numpy(dtype=float)[evenings]
        except borrowed.Skip:
            continue
        ranked = pd.DataFrame(np.where(inside, found, np.nan)).rank(axis=1, pct=True).to_numpy() - 0.5
        total += np.nan_to_num(ranked)
        used += 1
        log.info("formula %s done", number)
    return np.where(inside, total / max(used, 1), np.nan), used


# ---------------------------------------------------------------- what is left of a stock's move beside its industry
def distances(own: np.ndarray, peers: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For windows (sessions x stocks) of a stock's and its industry's steps: (distance s from the usual place in its own spreads, beta, speed of coming back a year). Blank where a session is missing or it does not come back."""
    x, y = peers - peers.mean(axis=0), own - own.mean(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        beta = (x * y).sum(axis=0) / (x * x).sum(axis=0)
        level = np.cumsum(y - beta * x, axis=0)
        before, after = level[:-1], level[1:]
        u, v = before - before.mean(axis=0), after - after.mean(axis=0)
        b = (u * v).sum(axis=0) / (u * u).sum(axis=0)
        a = after.mean(axis=0) - b * before.mean(axis=0)
        rest = after - a - b * before
        place, spread, speed = a / (1.0 - b), np.sqrt(rest.var(axis=0) / (1.0 - b * b)), -np.log(b) * YEAR
        good = np.isfinite(own).all(axis=0) & np.isfinite(peers).all(axis=0) & (b > 0) & (b < 1) & (spread > 0)
        place = np.where(good, place, np.nan)
        s = (level[-1] - (place - np.nanmean(place) if good.any() else place)) / spread
    return np.where(good, s, np.nan), np.where(good, beta, np.nan), np.where(good, speed, np.nan)


def residual(market: cl.Market, industry: Sequence[str], *, window: int = WINDOW, scale: float = 1.0, late: int = 0, without: Collection[int] = ()) -> Result:
    """The rule of Avellaneda and Lee in both directions with futures, each of the large stocks one hundredth of the money, the industry's average stock against it: (by month before cost, cost, described)."""
    n, width = market.large.shape
    step, gain = market.moves_step.to_numpy(dtype=float), market.moves.gain / market.moves.level          # `gain` is in levels, not a share of them
    gain = np.where((gain >= rg.JUMP[0] - 1.0) & (gain <= rg.JUMP[1] - 1.0), gain, 0.0)          # one wrong opening price is a rise of 900% and a fall of 90%: a mean of days would keep 810%
    groups = [np.flatnonzero(np.array(industry) == name) for name in sorted(set(industry))]
    peers, peer_gain = np.full(step.shape, np.nan), np.full(step.shape, np.nan)
    for mine in groups:
        there = market.all[:, mine] & np.isfinite(step[:, mine])
        enough = there.sum(axis=1) >= LEAST_PEERS
        counted = np.maximum(there.sum(axis=1), 1)
        peers[:, mine] = np.where(enough, np.where(there, step[:, mine], 0.0).sum(axis=1) / counted, np.nan)[:, None]
        inside = np.vstack([np.zeros((1, len(mine)), dtype=bool), there[:-1]])          # known the evening before
        peer_gain[:, mine] = (np.where(inside, gain[:, mine], 0.0).sum(axis=1) / np.maximum(inside.sum(axis=1), 1))[:, None]
    side, hedge, made, cost, gave, opened = np.zeros(width), np.zeros(width), np.zeros(n), np.zeros(n), np.zeros(width), 0
    allowed = np.ones(width, dtype=bool)
    allowed[list(without)] = False
    first = int(np.searchsorted(market.index, pd.Timestamp(cl.JUDGED[0]).to_period("M").start_time)) - 1
    wanted = np.zeros((n, width))
    slope = np.zeros((n, width))
    for d in range(max(first - 60, window), n - 1 - late):
        s, beta, speed = distances(step[d - window + 1:d + 1], peers[d - window + 1:d + 1])
        may = market.large[d] & allowed & (speed > FAST) & np.isfinite(s)
        keep = ((side > 0) & (s <= -CLOSE_LONG * scale)) | ((side < 0) & (s >= CLOSE_SHORT * scale))
        side = np.where(keep & market.large[d], side, 0.0)
        new = (side == 0) & may & (np.abs(s) > OPEN * scale)
        hedge = np.where(new, beta, hedge)
        side = np.where(new, -np.sign(s), side)
        opened += int(new.sum())
        wanted[d + 1 + late], slope[d + 1 + late] = side, np.where(side != 0, hedge, 0.0)
    for d in range(1, n - 1):
        now, before = wanted[d], wanted[d - 1]
        won = now * (np.nan_to_num(gain[d]) - slope[d] * np.nan_to_num(peer_gain[d])) / SLOTS
        made[d] = won.sum()
        gave += won
        cost[d] = (np.abs(now - before).sum() * FUTURE_SIDE + np.abs(now).sum() * FUTURE_ROLL) / SLOTS
    return market.by_month(made), market.by_month(cost), {"trades": opened, "held_on_average": round(float(np.abs(wanted[first:]).sum(axis=1).mean()), 1), "best": int(np.argmax(gave))}


# ---------------------------------------------------------------- the look
def asked(run: Callable[..., Result], variants: Mapping[str, Mapping[str, Any]]) -> tuple[pd.Series, dict[str, pd.Series], dict[str, Any]]:
    """(the rule after cost, its variants after cost, described); the last variant leaves out the stock that gave most."""
    made, cost, told = run()
    best = told.pop("best")
    out = {name: (lambda r: r[0] - r[1])(run(**how)) for name, how in {**variants, "without its best stock": {"without": (best,)}}.items()}
    return made - cost, out, {"before_cost": round(float(made.mean()), 4), "cost": round(float(cost.mean()), 4), **told}


def study(market: cl.Market, borrowed: Any) -> dict[str, Any]:
    """The four rules with their variants, then the look."""
    evenings, ends = cl.weeks(market.index), month_ends(market.index)
    start = int(np.searchsorted(market.index, pd.Timestamp(cl.JUDGED[0]).to_period("M").start_time)) - 1
    ends = ends[ends >= start]
    lists = {"one time later": {"late": 1}, "10 held": {"held": HELD // 2}, "30 held": {"held": HELD * 3 // 2}, "1 change": {"changes": CHANGES // 2}, "3 changes": {"changes": CHANGES * 3 // 2}}
    x, _ = cl.measures(market.f, evenings)
    said = cl.picks(market, x, evenings)
    del x
    now = evenings >= start
    weekly = evenings[now]
    value, used = formulas(market.f, market.large, weekly, borrowed)
    calm = betas(market, ends)
    by_beta = lambda beta=calm, **how: few_changes(market, -beta, ends, **{"changes": HELD, **how}, beta=beta)
    rules = {"qlib, few changes": asked(lambda **how: few_changes(market, said[now], weekly, **how), lists),
             "101 formulas, few changes": asked(lambda **how: few_changes(market, value, weekly, **how), lists),
             "low beta": asked(by_beta, {"one day later": {"late": 1}, "10 held": {"held": HELD // 2}, "30 held": {"held": HELD * 3 // 2, "changes": HELD * 3 // 2}, "spread over half a year": {"beta": betas(market, ends, year=YEAR // 2)}, "spread over a year and a half": {"beta": betas(market, ends, year=YEAR * 3 // 2)}}),
             "beside its industry": by_industry(market)}
    months = {name: r[0] for name, r in rules.items()}
    judged = look(months, {name: r[1] for name, r in rules.items()}, {name: r[2] for name, r in rules.items()})
    return {"version": VERSION, "months": len(months["low beta"]), "formulas": used, "judged": judged}


def by_industry(market: cl.Market) -> tuple[pd.Series, dict[str, pd.Series], dict[str, Any]]:
    """The residual rule with its variants."""
    industry = [nse_industry.members().get(s, {"industry": "other"})["industry"] for s in market.f["C"].columns]
    return asked(lambda **how: residual(market, industry, **how), {"one day later": {"late": 1}, "30 sessions": {"window": WINDOW // 2}, "90 sessions": {"window": WINDOW * 3 // 2}, "lines halved": {"scale": 0.5}, "lines raised by half": {"scale": 1.5}})


def again(market: cl.Market) -> dict[str, Any]:
    """The residual rule alone, after the correction the rules file names."""
    months, variants, told = by_industry(market)
    name = "beside its industry"
    return {"version": VERSION + ", corrected", "months": len(months), "judged": look({name: months}, {name: variants}, {name: told})}


def look(months: Mapping[str, pd.Series], variants: Mapping[str, Mapping[str, pd.Series]], described: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The registered look at all rules together."""
    table = pd.DataFrame(months)
    luck, t, early, out = tl.chance_of_luck(table.to_numpy(), DRAWS), tl.t_of(table.to_numpy()), table.index <= pd.Period(cl.HALF), {}
    for n, name in enumerate(table.columns):
        halves, second = [float(table[name][early].mean()), float(table[name][~early].mean())], critic.review(table[name], variants[name])
        good = luck[n] <= LEVEL and min(halves) > 0 and second["holds"]
        out[name] = {"status": "CANDIDATE" if good else "NOT SHOWN", "a_month": round(float(table[name].mean()), 4), "t": round(float(t[n]), 2), "chance_of_luck": round(float(luck[n]), 6), "halves": [round(h, 4) for h in halves], "critic": critic.shown(second), "described": dict(described[name])}
    return out


def check(market: cl.Market, borrowed: Any) -> dict[str, Any]:
    """What the data is like; no result."""
    ends = month_ends(market.index)
    ends = ends[market.index[ends] >= pd.Timestamp("2015-12-01")]
    known = (np.isfinite(betas(market, ends)) & market.large[ends]).sum(axis=1)
    part = {k: v.iloc[-TRIED:] for k, v in market.f.items()}          # a formula that breaks must break here and not in the look
    value, used = formulas(part, market.large[-TRIED:], np.arange(TRIED - 10, TRIED), borrowed)
    blank = float(np.isnan(value[market.large[-TRIED:][-10:]]).mean())
    seen = cl.check(market)
    industry = [nse_industry.members().get(s, {"industry": "other"})["industry"] for s in market.f["C"].columns]
    seen |= odd_opens(market, industry)
    return {**seen, "fewest_with_beta": int(known.min()), "formulas_possible": used, "ready": bool(seen["ready"] and known.min() >= LEAST and used >= 80 and blank == 0.0)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--read", action="store_true", help="the bars to the file; the only step with keys")
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    which.add_argument("--again", action="store_true", help="the residual rule once more after the correction, once")
    parser.add_argument("--bars", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.read:
            read(args.bars)
            return 0
        if any(os.environ.get(k) for k in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN")):
            raise RuntimeError("the borrowed formulas must not run beside a key")
        import alphas          # the authors' module, put on the path by the workflow
        whole = pd.read_parquet(args.bars)
        market = Market({s: b.droplevel("stock") for s, b in whole.groupby(level="stock")})
        seen = check(market, alphas)
        if not args.check and not seen["ready"]:
            raise RuntimeError("the data does not meet the rules' demands before the look")
        print(json.dumps(study(market, alphas) if args.study else again(market) if args.again else seen, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


class Market(cl.Market):
    """As in `classics_lab`, with each stock's step from close to close at hand."""

    def __init__(self, bars: Mapping[str, pd.DataFrame]) -> None:
        """The steps are those `reason_guesses.moves` lets pass."""
        super().__init__(bars)
        self.moves_step = rg.moves(self.f)["step"].astype(float)


def read(target: Path) -> None:
    """The daily bars of today's NIFTY 500 to a file on this machine; needs the keys."""
    import fundamental_load as fl
    import ranked_lists as rl
    import share_codes
    from momentum_paper import upstox_loader
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        raise RuntimeError("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
    members = share_codes.current(nse_industry.members(), share_codes.read(fl.Db(url), dt.datetime.now(rl.ed.IST).date()))
    bars = tm.read({s: "NSE_EQ|" + row["isin"] for s, row in members.items()}, lambda last, days: upstox_loader(token, today=last, days=days))
    if max(b.index[-1] for b in bars.values()) > pd.Timestamp(tm.LAST):
        raise RuntimeError(f"the bars go past {tm.LAST}: sealed")
    pd.concat(bars, names=["stock", "day"]).to_parquet(target)
    log.info("%s stocks have bars", len(bars))


if __name__ == "__main__":
    sys.exit(main())

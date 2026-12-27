"""PREREG21: the ten stocks PREREG20's trees expect to be weakest, sold some minutes after the open instead of at the opening price. Can only fail. Rules fixed in PREREG21_WEAK_TEN_2026-12-27.md.

`--check`: are they the same ten, and do they have minute prices? No result. `--study`: the registered look, once. Needs the two stores `test_lab` reads and UPSTOX_ANALYTICS_TOKEN; bars are read (GET), never stored or printed.
Failure model (written before the code):
- Another ten than PREREG20's would be a new test: its own figures must come out again first.
- A stock without minutes is no stock that stood still: it is left out on both sides and counted; too many, no verdict.
- A share code that changed after a split finds no bars: each month is asked from today's code first, then from the old one.
- A price from another minute slips in: only the bar of exactly that minute counts.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import alert_rule_study as past
import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import nse_industry
import option_range as om
import results_hold as rh
import test_lab as lab

log = logging.getLogger("weak_ten")

VERSION = "prereg21-v1"
FIRST, LAST, HALF = pd.Period("2022-01"), pd.Period("2025-01"), pd.Period("2023-06")
SOLD, BACK, ALSO = "09:20", "15:15", ("09:16", "09:30", "10:00")
WANTED, MARGIN = {"choices": 14684, "went_the_way": 59.5, "beat_the_average": 60.0}, {"choices": 147, "went_the_way": 0.3, "beat_the_average": 0.3}
LEAST_WITH_BARS, KEPT, COST = 0.90, 0.5, lab.SAME_DAY_COST
UNKNOWN = (400, 404)                                      # how the provider answers for a share code it does not have
Frame = pd.DataFrame
Read = Callable[[str, Any, Any], pd.DataFrame | None]


def the_ten(step: Frame, t: Mapping[str, Frame], inside: Frame, iv: Frame) -> tuple[Frame, Frame, lab.Moves]:
    """(the ten by the session they are sold in, the large stocks by that session, the moves). RuntimeError when they are not PREREG20's."""
    member = lab.groups(t["value"], inside)
    everyone, large, states = member["all"], member["large"].to_numpy(), lab.scenarios(step, member["all"])
    ranks = np.stack([lab.ranked(x, everyone) for x in lab.signals(step, t, iv, everyone).values()]
                     + [np.repeat(states[s].to_numpy(dtype=np.float32)[:, None], step.shape[1], axis=1) for s in ("above its mean", "calm", "after a fall", "after a rise")], axis=2)
    moves, month = lab.Moves(step, t, everyone), step.index.to_period("M")
    made = moves.held(0)
    pick = lab.choose(lab.model_scores(ranks, everyone.to_numpy(), made, step.index, 0, lab.MODELS["decision trees"]), large, highest=False)
    judged = np.asarray((month >= pd.Period(lab.JUDGED[0])) & (month <= pd.Period(lab.JUDGED[1])))
    again = lab.hit(pick, made, large, -1, judged, moves.open)
    if any(abs(again[k] - v) > MARGIN[k] for k, v in WANTED.items()):
        raise RuntimeError(f"not the ten of PREREG20: {again}")
    log.info("the ten of PREREG20: %s", again)
    next_day = lambda x: pd.DataFrame(x, index=step.index, columns=step.columns).shift(1, fill_value=False)
    return next_day(pick) & moves.open, next_day(large), moves          # the 4.5% rule is for what is traded, not for the average it is held against


def keys(companies: mm.Companies, names: Sequence[str]) -> dict[str, list[str]]:
    """{company: the instrument keys to try}: today's share code, then the newest one in the old files."""
    today = {companies.find({"symbol": s, "isin": row["isin"], "day": str(mm.PRICES[1])}): row["isin"] for s, row in nse_industry.members().items()}
    return {name: list(dict.fromkeys(f"NSE_EQ|{code}" for code in (today.get(name), companies.code.get(name, name)) if code)) for name in names}


def reader(token: str, get: Callable[..., Any], sleep: Callable[[float], None] = time.sleep) -> Read:
    """`alert_rule_study.fetch`, but a code the provider does not have is asked for once and never again."""
    dead = set()

    def read(key: str, first: Any, last: Any) -> pd.DataFrame | None:
        """One month of one code; None when it could not be read."""
        def once(url: str, **kw: Any) -> Any:
            """The request, unless the code has just been found dead."""
            if key in dead:
                raise LookupError(key)
            if (answer := get(url, **kw)).status_code in UNKNOWN:
                dead.add(key)
            return answer
        return None if key in dead else past.fetch(token, key, first, last, get=once, sleep=lambda seconds: None if key in dead else sleep(seconds))
    return read


def prices(read: Read, tries: Mapping[str, Sequence[str]], days: pd.DatetimeIndex) -> dict[str, Frame]:
    """{minute: the opening price of its bar, one row a session, one column a stock}."""
    minutes, months = (SOLD, BACK, *ALSO), list(past.months(days[0].date(), days[-1].date()))
    out: dict[str, dict[str, pd.Series]] = {m: {} for m in minutes}
    for n, (name, codes) in enumerate(tries.items(), 1):
        parts = []
        for month in reversed(months):          # each month from today's code, or else from the older one
            if (p := next((p for code in codes if (p := read(code, *month)) is not None and not p.empty), None)) is not None:
                parts.append(p)
        if parts:
            bars = pd.concat(parts).sort_index()
            for m in minutes:
                at = bars.loc[(bars.index.strftime("%H:%M") == m) & ~bars.index.duplicated(), "Open"]
                out[m][name] = at.set_axis(at.index.normalize())
        if n % 20 == 0:
            log.info("%s of %s stocks", n, len(tries))
    return {m: pd.DataFrame(x).reindex(index=days, columns=list(tries)) for m, x in out.items()}


def by_session(ten: Frame, large: Frame, move: Frame) -> Frame:
    """The mean move of the ten and of all large stocks in each session, and how many of each had one; both turned round, in %."""
    mine, all_of = move.where(ten), move.where(large)
    return pd.DataFrame({"ten": -100.0 * mine.mean(axis=1), "large": -100.0 * all_of.mean(axis=1), "n": mine.notna().sum(axis=1)})


def gain(sessions: Frame) -> pd.Series:
    """Before cost, by month: how much further than the average large stock the ten fell, a session without any of the ten counting nothing."""
    return (sessions["ten"] - sessions["large"]).where(sessions["n"] > 0, 0.0).groupby(sessions.index.to_period("M")).sum()


def coverage(ten: Frame, large: Frame, move: Frame) -> dict[str, Any]:
    """Which share of the ten and of the large stocks has both bars, by year."""
    share = lambda who: {str(y): round(float(move.where(who).loc[str(y)].notna().sum().sum() / who.loc[str(y)].sum().sum()), 3) for y in sorted(set(who.index.year))}
    whole = float(move.where(ten).notna().sum().sum() / ten.sum().sum())
    return {"ten": share(ten), "large": share(large), "ten_whole": round(whole, 4), "ready": whole >= LEAST_WITH_BARS}


def study(ten: Frame, large: Frame, bars: Mapping[str, Frame], opening: Frame) -> dict[str, Any]:
    """The registered look. `opening`: what each stock made from the exchange's opening to its closing price."""
    move = {m: bars[BACK] / bars[m] - 1.0 for m in (SOLD, *ALSO)}
    there = move[SOLD].notna()
    ten, large = ten & there, large & there
    same_days = gain(by_session(ten, large, opening))
    traded = (by_session(ten, large, move[SOLD])["n"] > 0).groupby(ten.index.to_period("M")).sum() * 100.0 * COST
    before = gain(by_session(ten, large, move[SOLD]))
    net = before - traded
    kept = float(before.sum() / same_days.sum())
    fell = lambda who: round(float((move[SOLD].where(who).stack() < 0).mean() * 100.0), 1)
    return {"version": VERSION, "months": len(net), "choices": int(ten.sum().sum()), "a_month_after_cost": round(float(net.mean()), 3), "t": round(float(lab.t_of(net.to_numpy()[:, None])[0]), 2),
            "a_month_before_cost": round(float(before.mean()), 3), "from_the_opening_price": round(float(same_days.mean()), 3), "kept": round(kept, 3),
            "halves": [round(float(net[net.index <= HALF].mean()), 3), round(float(net[net.index > HALF].mean()), 3)], "fell": {"ten": fell(ten), "large": fell(large)},
            "also_before_cost": {m: round(float(gain(by_session(ten, large, move[m])).mean()), 3) for m in ALSO},
            "status": "LIVES" if net.mean() > 0 and same_days.sum() > 0 and kept >= KEPT else "CLOSED"}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs the kept price files and option figures and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="the same ten? enough minute prices? no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    parser.add_argument("--options", type=Path, default=Path("old_options"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not token:
        log.error("UPSTOX_ANALYTICS_TOKEN is required")
        return 2
    import requests
    try:
        companies, t, step, inside, _ = mm.ready(nse.make_get(ep.make_opener()), args.prices)
        iv = om.table(args.options, companies)[0]
        if step.index[-1] != pd.Timestamp(mm.PRICES[1]):
            raise RuntimeError(f"the price files end on {step.index[-1].date()}, not on {mm.PRICES[1]}")
        used = inside.columns[inside.any()]
        step, t, inside = step[used], {k: x[used] for k, x in t.items()}, inside[used]
        ten, large, moves = the_ten(step, t, inside, iv)
        month = step.index.to_period("M")
        now = np.asarray((month >= FIRST) & (month <= LAST))
        names = [str(n) for n in used[large[now].any()]]
        ten, large, opening = ten.loc[now, names], large.loc[now, names], pd.DataFrame(moves.day, index=step.index, columns=used).loc[now, names]
        bars = prices(reader(token, requests.get), keys(companies, names), ten.index)
        seen = coverage(ten, large, bars[BACK] / bars[SOLD] - 1.0)
        if args.study and not seen["ready"]:
            raise RuntimeError("no verdict: too few of the ten have minute prices")
        out = seen if args.check else study(ten, large, bars, opening)
    except (RuntimeError, rh.ed.FactError, PermissionError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

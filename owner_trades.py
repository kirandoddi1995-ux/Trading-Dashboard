"""PREREG22: do stocks do better after their own promoters bought them in the market, and worse after they sold? Rules fixed in PREREG22_OWNERS_TRADE_2026-12-27.md.

`--check`: what the disclosures are like, never a result. `--study`: the registered look, once.
Prices, the stocks of a month, its returns and the cost are those of month_model.py (PREREG12).
Research only: reads the exchange's public lists (GET), no database, prints counts, means and intervals, never a price.
Failure model (written before the code):
- A trade counted before it was told: only the exchange's own time of publication counts, up to 15:00 of the ranking day.
- A part of the list that is missing looks like "nobody traded": every week must answer, from December 2015 on with at least one line.
- A split between trade and publication: quantity and price must be of the same day, so the price is the close of the publication day, never an adjusted one.
- A company under a new name must not drop out: it is found by its symbol of that day.
- A month without enough names must not vanish from the count: it counts as 0.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import exchange_extras as ex
import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import ranked_lists as rl
import results_hold as rh

log = logging.getLogger("owner_trades")

VERSION = "prereg22-v1"
TOLD = (dt.date(2015, 11, 1), dt.date(2025, 1, 31))
FULL_FROM = dt.date(2015, 12, 1)                               # the list starts in the course of November 2015
TOLD_BY, WINDOW, LEAST_NET, LEAST = dt.time(15, 0), 126, 1e7, 10
SEED, POINTS = 20270103, (0.3125, 99.6875)                     # batch 3 of the test lab: 0.625%, two tests
KNOWN, MONTHS_WITH = 0.90, 0.90
LIST = "corporates-pit?index=equities"
WHO, WHAT = {"promoter", "promoters", "promoter group", "promoters & promoters group", "member of promoter group"}, {"equity", "equity share", "equity shares"}
HOW = {("market purchase", "buy"): 1, ("market sale", "sell"): -1}
WAITS = (3, 10, 30)
Frame = pd.DataFrame


def asked(get: rh.Get, first: dt.date, last: dt.date, sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """The exchange's disclosures of these days; RuntimeError when it gives no list, or an empty one where there must be some."""
    why = ""
    for wait in (*WAITS, None):
        code, body = get(f"{ex.API}{LIST}&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}")
        try:
            found = json.loads(body.decode("utf-8", "replace"), strict=False) if code == 200 else None
        except ValueError:
            found = None
        rows = found.get("data") if isinstance(found, dict) else found
        if isinstance(rows, list) and all(isinstance(r, dict) for r in rows) and (rows or last < FULL_FROM):
            return rows
        why = f"{code}, {len(body)} bytes"
        if wait is not None:
            sleep(wait)
    raise RuntimeError(f"disclosures of {first} to {last}: no list ({why})")


def text(value: Any) -> str:
    """Small letters, single spaces."""
    return " ".join(str(value or "").casefold().split())


def trades(rows: Sequence[Mapping[str, Any]]) -> tuple[Frame, dict[str, int]]:
    """(promoters' market trades in equity: symbol, when told, shares with + for bought and - for sold; what was left out)."""
    out, left, seen = [], Counter(), set()
    told = pd.to_datetime(pd.Series([r.get("date") for r in rows], dtype=object), format="%d-%b-%Y %H:%M", errors="coerce")
    for n in told.sort_values(kind="stable").index:          # the first time a trade was told is the one that counts
        r, at = rows[n], told[n]
        if (text(r.get("personCategory")) not in WHO) or (sign := HOW.get((text(r.get("acqMode")), text(r.get("tdpTransactionType"))))) is None or text(r.get("secType")) not in WHAT:
            continue
        shares = pd.to_numeric(str(r.get("secAcq")).replace(",", ""), errors="coerce")
        if pd.isna(at) or not np.isfinite(shares) or shares <= 0 or not r.get("symbol"):
            left["unreadable"] += 1
            continue
        same = (r["symbol"], text(r.get("acqName")), float(shares), r.get("acqfromDt"), r.get("acqtoDt"), sign)
        if same in seen:
            left["repeated"] += 1
            continue
        seen.add(same)
        out.append((str(r["symbol"]).strip(), at, sign * float(shares)))
    return pd.DataFrame(out, columns=["symbol", "at", "shares"]), dict(left)


def worth(found: Frame, companies: mm.Companies, close: Frame) -> tuple[Frame, dict[str, Any]]:
    """(rupees bought less sold: one row a session, one column a company, each trade on the first session whose 15:00 it was told by; the share of each year's trades whose company the price files know)."""
    sessions, last = close.index, close.ffill()
    company = [companies.find({"symbol": s, "day": str(at.date())}) for s, at in zip(found["symbol"], found["at"])]
    known = pd.Series([c in close.columns for c in company], index=found.index, dtype=bool)
    out = pd.DataFrame(0.0, index=sessions, columns=close.columns)
    for name, at, shares in ((c, a, s) for c, a, s, k in zip(company, found["at"], found["shares"], known) if k):
        priced = sessions.searchsorted(at.normalize(), side="right") - 1          # the last session up to the day it was told
        counts = sessions.searchsorted(at.normalize(), side="left")
        if counts < len(sessions) and sessions[counts] == at.normalize() and at.time() > TOLD_BY:
            counts += 1
        if priced >= 0 and counts < len(sessions) and np.isfinite(price := last.iat[priced, last.columns.get_loc(name)]):
            out.iat[counts, out.columns.get_loc(name)] += shares * price
    return out, {str(y): float(x.mean()) for y, x in known.groupby(found["at"].dt.year)}


def sides(net: Frame, inside: Frame) -> dict[str, Frame]:
    """{bought, sold: which of the month's stocks are held after each ranking day}; none at all in a month with fewer than LEAST."""
    over = net.rolling(WINDOW, min_periods=1).sum().loc[inside.index]
    out = {"bought": (over >= LEAST_NET) & inside, "sold": (over <= -LEAST_NET) & inside}
    return {name: x.where(x.sum(axis=1) >= LEAST, False).astype(bool) for name, x in out.items()}


def against(hold: Frame, after: Frame, inside: Frame) -> Frame:
    """By month: the held stocks less the average stock (0 where nothing is held), and the share of the money traded, the first purchase and the last sale included."""
    many = hold.sum(axis=1)
    weight = hold.div(many.where(many > 0), axis=0).fillna(0.0)
    mine, average = (weight * after.where(hold, 0.0).fillna(0.0)).sum(axis=1), after.where(inside).mean(axis=1)
    drifted = (weight * (1.0 + after.where(hold, 0.0).fillna(0.0))).div(1.0 + mine, axis=0).shift().fillna(0.0)
    traded = (weight - drifted).abs().sum(axis=1)
    traded.iloc[-1] += float(many.iloc[-1] > 0)
    return pd.DataFrame({"ahead": (mine - average).where(many > 0, 0.0) * 100.0, "traded": traded, "stocks": many})


def look(months: Frame, sign: int) -> dict[str, Any]:
    """The registered look at one side (`sign` -1: it must be worse than the average stock)."""
    before = sign * months["ahead"]
    net = before - 100.0 * mm.SIDE_COST * months["traded"]
    low, _ = rl.interval(net.to_numpy(), mm.BLOCKS, SEED, POINTS)
    halves = [float(net[net.index < mm.HALF].mean()), float(net[net.index >= mm.HALF].mean())]
    return {"months": len(net), "after_cost": float(net.mean()), "low": low, "halves": halves, "status": "CANDIDATE" if low > 0 and all(h > 0 for h in halves) else "NOT SHOWN",
            "described": {"before_cost": float(before.mean()), "traded": float(months["traded"].mean()), "stocks": float(months["stocks"].mean()), "months_ahead": float((net > 0).mean() * 100.0), "years": mm.by_held_year(net)}}


def study(net: Frame, step: Frame, t: Mapping[str, Frame], inside: Frame) -> dict[str, Any]:
    """Both tests, and how many of the stocks went the expected way against their month's average stock."""
    after = mm.month_returns(step, t["open"], t["close"], inside)
    days = mm.span(after)
    after, inside, out = after.loc[days], inside.loc[days], {"version": VERSION}
    ahead = after.sub(after.where(inside).mean(axis=1), axis=0)
    for name, hold in sides(net, inside).items():
        sign = 1 if name == "bought" else -1
        out[name] = look(against(hold, after, inside), sign)
        each = (sign * ahead.where(hold)).stack().dropna()
        out[name]["described"]["stocks_that_went_the_way"] = float((each > 0).mean() * 100.0) if len(each) else None
    return out


def check(found: Frame, left: Mapping[str, int], known: Mapping[str, float], net: Frame, inside: Frame) -> dict[str, Any]:
    """What the disclosures are like; no result."""
    days = inside.index[(inside.index >= mm.FIRST) & (inside.index <= mm.LAST)]
    many = {name: x.sum(axis=1) for name, x in sides(net, inside.loc[days]).items()}
    enough = {name: float((n >= LEAST).mean()) for name, n in many.items()}
    return {"version": VERSION, "trades": {str(y): int(n) for y, n in found.groupby(found["at"].dt.year).size().items()}, "left_out": dict(left), "known": {y: round(x, 3) for y, x in known.items()}, "months": len(days), "months_with_enough": {name: round(x, 3) for name, x in enough.items()},
            "stocks": {name: {str(y): float(x.median()) for y, x in n.groupby(n.index.year)} for name, n in many.items()}, "ready": len(days) == mm.MONTHS and min(known.values()) >= KNOWN and min(enough.values()) >= MONTHS_WITH}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs the exchange and month_model.py's price files."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="what the disclosures are like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        get = nse.make_get(ep.make_opener())
        companies, t, step, inside, _ = mm.ready(get, args.prices)
        found, left = trades([r for a, b in rh._pieces(*TOLD, 7) for r in asked(get, a, b)])
        if found.empty:
            raise RuntimeError("no trade of a promoter in all the disclosures: the exchange's words or columns have changed")
        net, known = worth(found, companies, t["close"])
        out = check(found, left, known, net, inside)
        if args.study:
            if not out["ready"]:
                raise RuntimeError(f"no look: {json.dumps(out, sort_keys=True)}")
            out = study(net, step, t, inside)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

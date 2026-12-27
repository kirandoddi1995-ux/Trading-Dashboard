"""PREREG18's one look: were the guesses of the AI that reads filings (`ai_news.py`) right? Rules in PREREG18_AI_READS_FILINGS_2026-12-26.md, reading rules v1.2. Written on 28 December 2026, before the first counted guess.

Before the look it prints how many days count, and nothing else.
Failure model (written before the code):
- Somebody runs it early and sees a figure: under LOOK days and before LAST only the count is worked out; prices are not even read.
- A second look with more days: the first LOOK days that count are fixed by their dates; later ones change nothing.
- The first open of a guess is the one after its list day; a list day that is no session of the price files would shift it: such a day is left out and counted.
- An unhandled split looks like a crash; a stock whose prices end is missing: `reason_guesses.outcome` leaves both out, and how many is said.
- A half-read universe has another average: under MIN_SHARE of the stocks, or without the index's own list, the run fails.
- A stock guessed on a later day would move the average of earlier days: the average is that of the NIFTY 500 alone, whoever was guessed.
- The public log gets shares, means and counts, never a stock."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Collection, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import ranked_lists as rl
import reason_guesses as rg

log = logging.getLogger("ai_news_look")
LANE, VERSION = "models", "prereg18-v1"
START, LAST = dt.date(2026, 12, 31), dt.date(2027, 6, 30)          # the close before the first session of 2027; the last day of the look
LOOK, LEAST, HELD, STRONG, COST_PCT = 100, 60, 5, 3, 0.50
BLOCKS, SEED = (5, 10, 20), 20270118
HISTORY_DAYS = 420
LEAST_MEMBERS = 450          # the NIFTY 500 list came whole
STORED_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date >= %s AND list_date < %s ORDER BY list_date"
Frame = pd.DataFrame
Day = tuple[dt.date, Sequence[Mapping[str, Any]]]


def counted(members: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The guesses that count: up or down, strong enough."""
    return [m for m in members if m["call"] in ("up", "down") and m["strength"] >= STRONG]


def finished(days: Sequence[Day], today: dt.date) -> list[Day]:
    """Days with a counted guess whose five sessions must be over: told by the calendar, without a price."""
    from swing_setups import closed_day
    out = []
    for day, members in days:
        end, left = day, HELD
        while left:
            end += dt.timedelta(days=1)
            left -= not closed_day(end)
        if end < today and counted(members):          # the provider's daily bars end the day before
            out.append((day, members))
    return out


def results(days: Sequence[Day], f: Mapping[str, Frame], index: Collection[str]) -> tuple[Frame, dict[str, int]]:
    """(one row a guess: day, stock, side, strength, results filing or not, what the stock did more than the average until the fifth close, its jump at the first open, its usual traded value; what was left out)."""
    of_index = [s for s in f["C"].columns if s in index]          # the average is theirs; a guessed stock that has left the index is only held against it
    against = lambda x: x.sub(x[of_index].mean(axis=1), axis=0)
    more = against(rg.outcome(f, HELD))
    jump = against((f["O"].shift(-1) / f["C"] - 1.0) * 100.0)
    value = (f["C"] * f["V"])[of_index].rolling(20, min_periods=10).mean()
    rows, left = [], {"days without a session": 0, "guesses without a price": 0}
    for day, members in days:
        when = pd.Timestamp(day)
        if when not in more.index:
            left["days without a session"] += 1
            continue
        large = set(value.loc[when].nlargest(100).index)
        for m in counted(members):
            got = more.loc[when].get(m["symbol"], np.nan)
            if not np.isfinite(got):
                left["guesses without a price"] += 1
                continue
            rows.append({"day": when, "side": 1 if m["call"] == "up" else -1, "strength": m["strength"], "by": m.get("by") or "", "results": any("result" in str(k).casefold() or "outcome" in str(k).casefold() for k in m.get("kinds") or ()),
                         "large": m["symbol"] in large, "more": float(got), "jump": float(jump.loc[when].get(m["symbol"], np.nan))})
    return pd.DataFrame(rows, columns=["day", "side", "strength", "by", "results", "large", "more", "jump"]), left


def _judged(x: pd.Series, cost: float) -> dict[str, Any]:
    """One registered question on the days' figures."""
    net = x.to_numpy() - cost
    if len(net) < LEAST:
        return {"days": len(net), "shown": None}
    low, high = rl.interval(net, BLOCKS, SEED)
    return {"days": len(net), "mean": float(net.mean()), "low": low, "high": high, "shown": low > 0}


def judge(rows: Frame) -> dict[str, Any]:
    """TELLS and PAYS on the first LOOK days, and what is only described."""
    first = sorted(rows["day"].unique())[:LOOK]
    rows = rows[rows["day"].isin(first)].assign(won=lambda r: r["side"] * r["more"])
    tells = _judged(rows.groupby("day")["won"].mean(), 0.0)
    up = rows[rows["side"] == 1]
    pays = _judged(up.groupby("day")["won"].mean(), COST_PCT)
    status = "TOO FEW DAYS" if tells["shown"] is None else "PAYS" if tells["shown"] and pays["shown"] else "TELLS" if tells["shown"] else "NOT SHOWN"
    part = lambda who: {"guesses": len(who), "right": float((who["won"] > 0).mean()) if len(who) else None, "mean": float(who["won"].mean()) if len(who) else None}
    described = {"up": part(up), "down": part(rows[rows["side"] == -1]), **{f"strength {s}": part(rows[rows["strength"] == s]) for s in (3, 4, 5)}, "results": part(rows[rows["results"]]), "other filings": part(rows[~rows["results"]]),
                 "100 most traded": part(rows[rows["large"]]), "the rest": part(rows[~rows["large"]]), **{f"read by {who}": part(some) for who, some in rows.groupby("by")},
                 "jump at the first open, its way": float((rows["side"] * rows["jump"]).mean()) if len(rows) else None}
    return {"status": status, "tells": tells, "pays": pays, "described": described}


def due(days: Sequence[Day], today: dt.date) -> bool:
    """Is it the day of the look?"""
    return len(days) >= LOOK or today >= LAST


def look(days: Sequence[Day], bars: Mapping[str, Frame], index: Collection[str], wanted: int) -> dict[str, Any]:
    """The look on the days given. `bars`: daily bars by stock. "COUNTING" when too few of them have prices and it is not LAST yet is for `main` to say."""
    if len(bars) < rg.MIN_SHARE * wanted:
        raise RuntimeError(f"only {len(bars)} of {wanted} stocks were read")
    rows, left = results(days, rg.frames(bars), index)
    usable = int(rows["day"].nunique())
    return {"version": VERSION, "days": min(usable, LOOK), "usable days": usable, "left out of all days": left, **judge(rows)}


def main() -> int:
    """Needs DATABASE_URL; UPSTOX_ANALYTICS_TOKEN once the look is due."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not url:
        log.error("DATABASE_URL is required")
        return 2
    import fundamental_load as fl
    import nse_industry
    import share_codes
    from momentum_paper import upstox_loader
    try:
        repo, today = fl.Db(url), dt.datetime.now(rl.ed.IST).date()
        with repo.connect() as conn:
            stored = [tuple(r) for r in conn.execute(STORED_SQL, (LANE, VERSION, START, LAST)).fetchall()]
        days = finished(stored, min(today, LAST))
        if not due(days, today):
            print(json.dumps({"version": VERSION, "status": "COUNTING", "days": len(days), "needed": LOOK}))
            return 0
        if not token:
            raise RuntimeError("UPSTOX_ANALYTICS_TOKEN is required for the look")
        codes = share_codes.read(repo, today)
        members = share_codes.current(nse_industry.members(), codes)
        if len(members) < LEAST_MEMBERS:
            raise RuntimeError(f"the NIFTY 500 list holds only {len(members)} stocks")
        keys = {m["symbol"]: f"NSE_EQ|{codes[m['symbol']]}" for _, said in days for m in counted(said) if m["symbol"] in codes} | {s: f"NSE_EQ|{m['isin']}" for s, m in members.items()}
        since = (today - days[0][0]).days if days else 0
        bars = rg.read_all(keys, upstox_loader(token, today=today, days=since + HISTORY_DAYS))
        found = look(days, bars, members, len(keys))
        if found["days"] < LOOK and today < LAST:          # some days have no price: go on counting, and say no figure
            found = {"version": VERSION, "status": "COUNTING", "days": found["days"], "needed": LOOK}
        print(json.dumps(found, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

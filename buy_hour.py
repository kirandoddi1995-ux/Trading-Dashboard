"""PREREG24: is a large stock cheaper at 15:15 than at 09:20 of the same day? Rules fixed in PREREG24_HOUR_TO_BUY_2026-12-28.md.

`--check`: do the stocks have both bars, in the last three months of the period? No result. `--study`: the registered look, once. Needs DATABASE_URL (which stocks are the most traded) and UPSTOX_ANALYTICS_TOKEN; bars are read (GET), never stored or printed.
Failure model (written before the code):
- A bar of a day that must stay closed: the period is fixed here and no later month is asked for.
- Few stocks on a day make a noisy mean: under LEAST_STOCKS the session does not count; under LEAST_SESSIONS there is no verdict.
- A special session, an evening one or a Saturday, has another 15:15 or none: weekdays only, and both bars must be there.
- A price from another minute slips in: `weak_ten.prices` takes the bar of exactly that minute.
- The log is public: counts and means only, no stock."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import ranked_lists as rl
import weak_ten as wt

log = logging.getLogger("buy_hour")
VERSION = "prereg24-v1"
FIRST, LAST, CHECK_FROM = dt.date(2022, 1, 3), dt.date(2025, 1, 31), dt.date(2024, 11, 1)
STOCKS, LEAST_STOCKS, LEAST_SESSIONS = 100, 60, 700
BLOCKS, SEED, POINTS = (5, 21, 63), 20261228, (0.15625, 99.84375)
Frame = pd.DataFrame


def most_traded(normal: Mapping[str, float]) -> list[str]:
    """The STOCKS names with the largest usual traded value."""
    return sorted(sorted(normal), key=lambda s: -normal[s])[:STOCKS]


def usual_value(repo: Any, today: dt.date) -> dict[str, float]:
    """{stock: mean traded value of its last 20 stored days}, without stocks of a short or old history."""
    import intraday_view as iv
    with repo.connect() as conn:
        rows = conn.execute(iv.NORMAL_SQL, (today - dt.timedelta(days=iv.LOOKBACK_DAYS), today, iv.NORMAL_DAYS)).fetchall()
    return {stock: float(value) for stock, value, days, last in rows if days >= iv.MIN_DAYS and (today - last).days <= iv.FRESH_DAYS}


def moves(bars: Mapping[str, Frame], start: str) -> Frame:
    """Each stock's move in % from the minute `start` to 15:15, on the sessions that count: those with enough stocks from 09:20 to 15:15."""
    both = bars[wt.BACK].notna() & bars[wt.SOLD].notna()
    return (100.0 * (bars[wt.BACK] / bars[start] - 1.0))[both.sum(axis=1) >= LEAST_STOCKS]


def look(bars: Mapping[str, Frame]) -> dict[str, Any]:
    """The registered look."""
    each = moves(bars, wt.SOLD)
    x = each.mean(axis=1)
    out: dict[str, Any] = {"version": VERSION, "sessions": len(x), "purchases": int(each.notna().sum().sum())}
    if len(x) < LEAST_SESSIONS:
        return out | {"status": "NO VERDICT"}
    low, high = rl.interval(x.to_numpy(), BLOCKS, SEED, POINTS)
    before = (bars["09:16"] / bars[wt.BACK].ffill(limit=3).shift(1) - 1.0).reindex(each.index)          # how it opened against 15:15 of the session before
    mean = lambda f: round(float(f.mean(axis=1).mean()), 4)
    return out | {"status": "LATER IS CHEAPER" if high < 0 else "EARLIER IS CHEAPER" if low > 0 else "NOT SHOWN", "mean_pct": round(float(x.mean()), 4), "low": round(low, 4), "high": round(high, 4),
                  "described": {"years": {str(y): round(float(v), 4) for y, v in x.groupby(x.index.year).mean().items()}, "from": {m: mean(moves(bars, m)) for m in wt.ALSO},
                                "sessions_cheaper_later_pct": round(float((x < 0).mean() * 100), 1), "purchases_cheaper_later_pct": round(float((each.stack() < 0).mean() * 100), 1),
                                "opened_higher": mean(each.where(before > 0)), "opened_lower": mean(each.where(before < 0))}}


def seen(bars: Mapping[str, Frame]) -> dict[str, Any]:
    """Counts only."""
    both = (bars[wt.BACK].notna() & bars[wt.SOLD].notna()).sum(axis=1)
    both = both[both > 0]
    return {"version": VERSION, "weekdays_with_bars": len(both), "of_them_enough_stocks": int((both >= LEAST_STOCKS).sum()), "stocks_a_day": round(float(both.mean()), 1) if len(both) else 0.0}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="enough bars? no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import alert_rule_study as past
    import fundamental_load as fl
    import requests
    try:
        repo, today = fl.Db(url), dt.datetime.now(rl.ed.IST).date()
        keys = past.stock_keys(repo, today)
        names = most_traded({s: v for s, v in usual_value(repo, today).items() if s in keys})
        if len(names) < STOCKS:
            raise RuntimeError(f"only {len(names)} stocks have a usual traded value")
        days = pd.bdate_range(CHECK_FROM if args.check else FIRST, LAST)
        bars = wt.prices(wt.reader(token, requests.get), {s: [keys[s]] for s in names}, days)
        print(json.dumps(seen(bars) if args.check else look(bars), sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

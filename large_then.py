"""The large companies of each past month as they were then, those included that have left since. For the next tests on old minutes: `lists`.

WHY: `alert_rule_study.stock_keys` gives today's F&O stocks. A test on old minutes with them holds only companies that are still large today, and never one that fell out, was taken over or left the exchange. The exchange's own old files (`month_model`, kept in the run cache) have them all.
`--check`: how many are missing from today's list, how many of those the price provider still has minutes for, and how much a day within the session differs between the two groups. It looks at no strategy. Needs DATABASE_URL (today's list, read only) and UPSTOX_ANALYTICS_TOKEN (GET); prints counts and means, no name.
Failure model (written before the code):
- A split gives a company a new share code: it would look like one that left. A company is known by the issuer's part of the code, which stays.
- The list of a month must not know the month: it is ranked at the last close before it.
- The provider refuses an old code after a split: for a company that is on today's lists today's code is asked for, for the others the last one the files know.
- A month that could not be read is not a company without minutes: the two are counted apart.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import month_model as mm
from share_codes import ISSUER, PREFIX

log = logging.getLogger("large_then")
STOCKS, FIRST, LAST = 200, "2022-01", "2025-01"
Frame = pd.DataFrame


def lists(close: Frame, value: Frame, first: str = FIRST, last: str = LAST, stocks: int = STOCKS) -> dict[pd.Period, list[str]]:
    """{month: its companies, the most traded first}, by the usual traded value of the half year before the month (`month_model.members`)."""
    days = mm.rankings(close.index)
    days = days[(days.to_period("M") + 1 >= pd.Period(first)) & (days.to_period("M") + 1 <= pd.Period(last))]
    usual = value.fillna(0.0).rolling(mm.HALF_YEAR, min_periods=mm.HALF_YEAR).median().loc[days]
    order = usual.where(mm.members(close, value, days)).rank(axis=1, ascending=False, method="first")
    return {day.to_period("M") + 1: row[row <= stocks].sort_values().index.tolist() for day, row in order.iterrows()}


def keys(companies: mm.Companies, names: Sequence[str], today: Mapping[str, str]) -> dict[str, str]:
    """{company: the provider's key}: today's (`today` is {anything: key}) when the issuer is on that list, else the last share code of the files."""
    now = {key.removeprefix(PREFIX)[:ISSUER]: key for key in today.values()}
    return {n: now.get(companies.code[n][:ISSUER], PREFIX + companies.code[n]) for n in names}


def missing(companies: mm.Companies, by_month: Mapping[pd.Period, Sequence[str]], today: Mapping[str, str]) -> dict[pd.Period, list[str]]:
    """{month: its large companies that today's list does not have}."""
    now = {key.removeprefix(PREFIX)[:ISSUER] for key in today.values()}
    return {month: [n for n in names if companies.code[n][:ISSUER] not in now] for month, names in by_month.items()}


def within_day(t: Mapping[str, Frame], by_month: Mapping[pd.Period, Sequence[str]], gone: Mapping[pd.Period, Sequence[str]]) -> dict[str, float]:
    """The mean move from the open to the close in %: of all large companies of the time, and of those still on today's list. The difference is what the missing ones hide from a rule that buys anything."""
    move, month = (t["close"] / t["open"] - 1.0) * 100.0, t["close"].index.to_period("M")
    every, left = [], []
    for m, names in by_month.items():
        part = move[month == m]
        every.append(part[list(names)].mean(axis=1))
        left.append(part[[n for n in names if n not in set(gone[m])]].mean(axis=1))
    a, b = pd.concat(every), pd.concat(left)
    more = b - a
    return {"all_of_the_time": round(float(a.mean()), 4), "still_listed_today": round(float(b.mean()), 4), "difference": round(float(more.mean()), 4), "its_error": round(float(more.std() / np.sqrt(len(more))), 4), "sessions": len(more)}


def readable(wanted: Mapping[str, tuple[str, pd.Period]], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None]) -> dict[str, int]:
    """How many of the companies {company: (key, a month it was large in)} the provider still has minutes for."""
    out = {"with_minutes": 0, "without": 0, "unread": 0}
    for key, month in wanted.values():
        found = read(key, month.start_time.date(), month.end_time.date())
        out["unread" if found is None else "without" if found.empty else "with_minutes"] += 1
    return out


def report(companies: mm.Companies, t: Mapping[str, Frame], today: Mapping[str, str], fresh: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None]) -> dict[str, Any]:
    """The counts. `today`: today's F&O stocks; `fresh`: today's code of every stock the project knows."""
    by_month = lists(t["close"], t["value"])
    gone = missing(companies, by_month, today)
    names = sorted({n for x in gone.values() for n in x})
    share = [100.0 * len(gone[m]) / len(by_month[m]) for m in by_month]
    asked = keys(companies, names, fresh)
    known = {key.removeprefix(PREFIX)[:ISSUER] for key in fresh.values()}
    return {"months": len(by_month), "fewest_companies": min(map(len, by_month.values())), "different_companies": len({n for x in by_month.values() for n in x}), "not_on_todays_list": len(names), "of_these_no_longer_known_to_us": sum(companies.code[n][:ISSUER] not in known for n in names),
            "missing_share_pct": {"first_month": round(share[0], 1), "mean": round(float(np.mean(share)), 1), "last_month": round(share[-1], 1)}, "open_to_close_pct": within_day(t, by_month, gone),
            "minutes": readable({n: (asked[n], next(m for m in gone if n in gone[m])) for n in names}, read)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True, help="counts only")
    parser.add_argument("--folder", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import requests

    import alert_rule_study as past
    import exchange_daily as ed
    import fundamental_load as fl
    import nse_industry
    import share_codes
    try:
        repo, day = fl.Db(url), dt.datetime.now(ed.IST).date()
        fresh = {s: PREFIX + row["isin"] for s, row in share_codes.current(nse_industry.members(), share_codes.read(repo, day)).items()}
        companies, t = mm.tables(args.folder)
        print(json.dumps(report(companies, t, past.stock_keys(repo, day), fresh, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get)), sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

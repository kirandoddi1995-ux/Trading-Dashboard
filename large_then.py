"""The F&O companies of a past day as they were then, those included that have left since. For the next tests on old minutes: `Then`.

WHY: `alert_rule_study.stock_keys` gives today's F&O stocks. A test on the minutes of 2022 with them left out about a quarter of the companies that had futures then, and held about 85 that came only later, most of them because they had grown.
SOURCE: the open history github.com/aditya-jha/nse-historical-membership (data under CC0: free for any use), read at one fixed state and checked by its checksum; it is not copied into this repository.
`--check`: how many were missing, for how many of them the price provider still has prices, how many no longer have a share code there and how many were asked for without an answer, and how much that moves a day within the session. It looks at no strategy. Needs DATABASE_URL (today's share codes, read only) and UPSTOX_ANALYTICS_TOKEN (GET); prints counts and means, no name.
Failure model (written before the code):
- The history could be wrong or changed: only the state looked at is accepted; the number of stocks it gives for each day must be reached again from what came and went.
- A company with a new symbol would look like one that left: every symbol is taken to its newest name (`symbol_renames`), on both sides.
- The list of a month must not know the month: it is the one of the last file on or before its first day.
- A company taken over is known to nobody any more: the provider refuses its code. It stays on the list without a key, and is counted, never dropped silently.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from share_codes import PREFIX
from stock_facts import JUMP

log = logging.getLogger("large_then")
STATE = "https://raw.githubusercontent.com/aditya-jha/nse-historical-membership/8f763c6efabb8e505d0b7464e516f15d4fe3b684/"
FILES = {"fno_history/data/nse_daily_files.csv": "adac6d997522f84be56f4fcf424e1fbfda481e755a8cdafec156a9e3cf52d09a", "index_history/data/manual_overrides/symbol_renames.json": "64d12ebab9814d2bdece3ffff071f5a4f9ceb6617277e97fc64ccee290576963"}
FIRST, LAST, START, END = "2022-01", "2025-01", dt.date(2021, 12, 20), dt.date(2025, 1, 31)
# Share codes of companies that left F&O and are not in the project's NIFTY 500 list either; each answered with prices of January 2022 on 31 December 2026.
LEFT = {"ABFRL": "INE647O01011", "APLLTD": "INE901L01018", "DELTACORP": "INE124G01033", "GNFC": "INE113A01013", "GUJENERGY": "INE844O01030", "METROPOLIS": "INE112L01020", "PFIZER": "INE182A01018", "RAIN": "INE855B01025", "STAR": "INE939A01011"}
Frame = pd.DataFrame


def fetch(get: Callable[..., Any]) -> dict[str, str]:
    """{file: its text} of the fixed state; RuntimeError when one is not what was looked at."""
    out = {}
    for name, checksum in FILES.items():
        answer = get(STATE + name, timeout=(5, 40))
        if answer.status_code != 200 or hashlib.sha256(answer.content).hexdigest() != checksum:
            raise RuntimeError("the history of F&O stocks is not the one that was checked")
        out[name] = answer.content.decode("utf-8")
    return out


class Then:
    """Who had futures on which day, by today's symbols."""

    def __init__(self, texts: Mapping[str, str]) -> None:
        """From the two files of `fetch`."""
        daily, renames = (texts[name] for name in FILES)
        self.newer = {r["old"]: r["new"] for r in json.loads(renames)["renames"]}
        self.days: dict[dt.date, frozenset[str]] = {}
        there: set[str] = set()
        for row in pd.read_csv(io.StringIO(daily)).fillna("").to_dict("records"):
            there = (there | set(row["added"].split())) - set(row["removed"].split())
            if len(there) != int(row["stocks"]):
                raise RuntimeError(f"the history does not add up on {row['date']}")
            self.days[dt.date.fromisoformat(row["date"])] = frozenset(map(self.name, there))

    def name(self, symbol: str) -> str:
        """Today's symbol of the company."""
        seen = set()
        while symbol in self.newer and symbol not in seen:
            seen.add(symbol)
            symbol = self.newer[symbol]
        return symbol

    def on(self, day: dt.date) -> frozenset[str]:
        """The F&O stocks of the last file on or before `day`."""
        return self.days[max(d for d in self.days if d <= day)]

    def months(self, first: str = FIRST, last: str = LAST) -> dict[pd.Period, frozenset[str]]:
        """{month: the F&O stocks known on its first day}."""
        return {m: self.on(m.start_time.date()) for m in pd.period_range(first, last, freq="M")}


def keys(names: Sequence[str], fresh: Mapping[str, str]) -> dict[str, str]:
    """{stock: the provider's key} of those whose share code is known (`fresh`: today's code of every stock of the project)."""
    known = {s: PREFIX + code for s, code in LEFT.items()} | dict(fresh)
    return {s: known[s] for s in names if s in known}


def moves(bars: Mapping[str, Frame], by_month: Mapping[pd.Period, frozenset[str]], today: frozenset[str]) -> dict[str, dict[str, float]]:
    """What the average stock did in %, from the open to the close and from close to close: the F&O stocks of the time against today's list, which the old tests used. The difference is what a rule that buys anything was given for nothing."""
    close, opened = (pd.DataFrame({s: b[c] for s, b in bars.items()}).sort_index() for c in ("Close", "Open"))
    then = pd.DataFrame({s: [s in by_month.get(m, ()) for m in close.index.to_period("M")] for s in close}, index=close.index)
    now = pd.DataFrame({s: s in today for s in close}, index=close.index)
    judged, step, out = close.index.to_period("M").isin(list(by_month)), close / close.shift(), {}
    for name, x in {"open_to_close": close / opened, "close_to_close": step}.items():
        x = ((x.where((x > JUMP[0]) & (x < JUMP[1])) - 1.0) * 100.0)[judged]
        a, b = x.where(then[judged]).mean(axis=1), x.where(now[judged]).mean(axis=1)
        more = (b - a).dropna()
        out[name] = {"of_the_time": round(float(a.mean()), 4), "todays_list": round(float(b.mean()), 4), "difference": round(float(more.mean()), 4), "its_error": round(float(more.std() / np.sqrt(len(more))), 4), "sessions": len(more)}
    return out


def report(then: Then, today: frozenset[str], fresh: Mapping[str, str], load: Callable[[Mapping[str, str]], Mapping[str, Frame]]) -> dict[str, Any]:
    """The counts and means; no name."""
    by_month, now = then.months(), frozenset(map(then.name, today))
    gone = {m: names - now for m, names in by_month.items()}
    every, left = frozenset().union(*by_month.values()), frozenset().union(*gone.values())
    asked = keys(sorted(every | now), fresh)
    bars = load(asked)
    first, share = by_month[min(by_month)], [100.0 * len(gone[m]) / len(by_month[m]) for m in by_month]
    return {"months": len(by_month), "companies_of_the_time": len(every), "missing_from_todays_list": len(left), "missing_share_pct": {"first_month": round(share[0], 1), "mean": round(float(np.mean(share)), 1), "last_month": round(share[-1], 1)},
            "on_todays_list_but_not_in_the_first_month": len(now - first), "missing_with_prices": len(left & set(bars)), "missing_known_to_nobody": len(left - set(asked)), "missing_not_answered": len((left & set(asked)) - set(bars)), "stocks_read": len(bars), "stocks_asked": len(asked), "average_day_pct": moves(bars, by_month, now)}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True, help="counts and means only")
    parser.parse_args(argv)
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
    import reason_guesses as rg
    import share_codes
    from momentum_paper import upstox_loader
    try:
        repo, day = fl.Db(url), dt.datetime.now(ed.IST).date()
        fresh = {s: PREFIX + row["isin"] for s, row in share_codes.current(nse_industry.members(), share_codes.read(repo, day)).items()}
        load = upstox_loader(token, today=END, days=(END - START).days)
        said = report(Then(fetch(requests.get)), frozenset(past.stock_keys(repo, day)), fresh, lambda asked: rg.read_all(asked, load, pause=0.3))
        print(json.dumps(said, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

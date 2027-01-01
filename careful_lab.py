"""PREREG39: the careful model on January 2022 to December 2023. Rules fixed in PREREG39_CAREFUL_MODEL_2026-12-30.md; the trades are those of `careful_model`.

`--check`: stocks, days and trades of the last three months, no result. `--study`: the registered look, once. Needs DATABASE_URL (which stocks) and UPSTOX_ANALYTICS_TOKEN; one-minute bars are read (GET), never stored or printed; no order.
Failure model (written before the code):
- The study must test the live rules: both ask `careful_model`; a test plays the same days through `Desk` and wants the same entries.
- Nothing after an entry may decide it: the account of a minute knows only trades that ended before that minute. A test changes the future and wants the same entries.
- Stop: at its price, or at the opening price of a minute that opens beyond it, never better.
- The sector needs all stocks of a moment: each stock's moves are kept, and the account is run after the last stock was read.
- Later months are closed: LAST is the last day asked for. An unread month is counted; the usual day begins anew after it.
- The log is public: counts, shares and means only, no stock.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

import alert_rule_study as past
import buy_hour as bh
import careful_model as cm
import paper_models as pm
import ranked_lists as rl

log = logging.getLogger("careful_lab")
FIRST, LAST, CHECK_FROM = dt.date(2022, 1, 1), dt.date(2023, 12, 31), dt.date(2023, 10, 1)
LEVEL, COST, CRITIC, CHEAP = 0.05 / 2**18 / 2, 0.20, 0.30, 0.10          # part 18 of the lab, half of it for the past; costs in %
LEAST_TRADES, LEAST_STOCKS = 200, 150
GUARDS = ("confirming candle", "sector", "chance", "size by risk", "limit of a day")
Case = dict[str, Any]          # one stock's one chance of a day


def leave(day: pd.DataFrame, begun: int, side: int, stop: float) -> tuple[int, float]:
    """(minute, result in % before cost) of a trade entered at the opening price of minute `begun`."""
    o, worst = day["Open"].to_numpy(dtype=float), day["Low" if side > 0 else "High"].to_numpy(dtype=float)
    entry = o[begun]
    level = entry * (1 - side * stop)
    hit = np.flatnonzero((worst[begun:pm.OUT] - level) * side <= 0)
    if not len(hit):
        return pm.OUT, float((o[pm.OUT] / entry - 1.0) * 100.0 * side)
    out = begun + int(hit[0])
    price = o[out] if (o[out] - level) * side <= 0 else level
    return out, float((price / entry - 1.0) * 100.0 * side)


def case(day: pd.DataFrame, k: Mapping[str, np.ndarray], usual: float | None, before: float | None, bar: bool = True) -> Case | None:
    """The day's first confirmation as a trade with both sides' results; None when there is none, or when something is unknown or near a limit."""
    found = cm.confirmed(k, bar)
    if found is None or usual is None or cm.near_limit(float(k["C"][found[0]]), before):
        return None
    at, side = found
    begun, stop = (at + 1) * pm.FIVE + 1, cm.stop_of(usual)
    out, pct = leave(day, begun, side, stop)
    other = leave(day, begun, -side, stop)
    return {"at": at, "side": side, "in": begun, "stop": stop, "usual": usual, "entry": float(day["Open"].iloc[begun]), "out": out, "pct": pct, "other": other}


def stock_days(parts: Sequence[pd.DataFrame | None]) -> tuple[dict[dt.date, tuple[np.ndarray, Case | None, Case | None]], int]:
    """({day: (moves since the open at each candle's end, its case, its case without the confirming candle)}, days left out) of one stock's months, oldest first."""
    found: dict[dt.date, tuple[np.ndarray, Case | None, Case | None]] = {}
    ranges: list[float] = []
    before, left = None, 0
    for bars in parts:
        if bars is None:
            ranges, before = [], None
            continue
        if not len(bars):
            continue
        bars = bars.sort_index()
        for when, raw in bars.groupby(pd.DatetimeIndex(bars.index).date):
            day = past.day_table(raw, pm.MINUTES)
            if day is None:
                left += 1
            else:
                k, usual = pm.candles(day), cm.usual_of(ranges)
                found[when] = (k["C"] / k["O"][0] - 1.0, case(day, k, usual, before), case(day, k, usual, before, bar=False))
            whole = raw.index[-1].time() >= pm.FULL          # a day with too many missing minutes to trade on still has its high, low and close: live the daily bars hold it too
            before = float(raw["Close"].iloc[-1]) if whole else None
            if whole:
                ranges.append(float((raw["High"].max() - raw["Low"].min()) / raw["Close"].iloc[-1]))
    return found, left


Days = Mapping[dt.date, Mapping[str, tuple[np.ndarray, Case | None, Case | None]]]


def account(days: Days, sectors: Mapping[str, str], cost: float = COST, without: str = "") -> dict[dt.date, list[Case]]:
    """{day: the account's trades}, a day without one included. `without`: a guard left out, described only."""
    out: dict[dt.date, list[Case]] = {}
    which = 2 if without == "confirming candle" else 1
    for when in sorted(days):
        stocks, taken = days[when], []
        due = sorted(((c, s) for s, x in stocks.items() if (c := x[which]) is not None), key=lambda x: (x[0]["in"], cm.turn(when, x[1])))
        for c, stock in due:
            if without != "sector" and not cm.with_sector(stock, c["side"], {s: float(x[0][c["at"]]) for s, x in stocks.items()}, sectors):
                continue
            chance = cm.earns_back(cost / 100.0, c["stop"], c["usual"], pm.OUT - c["in"])
            if without != "chance" and chance < cm.CHANCE:
                continue
            over = sum(t["made"] for t in taken if t["out"] < c["in"])
            if sum(t["out"] >= c["in"] for t in taken) >= cm.SLOTS or (without != "limit of a day" and over <= -cm.DAY_LOSS * 100.0):
                continue
            size = cm.shares_of(c["entry"], c["stop"], without != "size by risk") * c["entry"] / cm.CAPITAL
            if not size:
                continue
            lot = c["other"][1] if cm.turn(when, stock + " side") % 2 else c["pct"]
            taken.append(c | {"s": stock, "size": size, "chance": chance, "made": size * (c["pct"] - cost), "lot": size * (lot - cost)})
        out[when] = taken
    return out


def by_week(book: Mapping[dt.date, Sequence[Case]], what: str = "made") -> pd.Series:
    """The account's result in % by week."""
    daily = pd.Series({pd.Timestamp(d): float(sum(t[what] for t in ts)) for d, ts in book.items()})
    return daily.groupby(daily.index.to_period("W")).sum()


def luck(weeks: pd.Series) -> tuple[float, float]:
    """(t, one-sided chance of luck) of the mean of the weeks."""
    spread = float(weeks.std(ddof=1)) if len(weeks) > 1 else 0.0
    if not spread > 0:
        return 0.0, 1.0
    t = float(weeks.mean()) / spread * len(weeks) ** 0.5
    return t, float(stats.t.sf(t, len(weeks) - 1))


def described(book: Mapping[dt.date, Sequence[Case]]) -> dict[str, Any]:
    """The numbers that are told, not judged."""
    made = np.asarray([t["made"] for ts in book.values() for t in ts])
    if not len(made):
        return {"trades": 0}
    curve = np.cumsum([sum(t["made"] for t in ts) for ts in book.values()])
    won, lost = made[made > 0], made[made <= 0]
    return {"trades": len(made), "days with a trade": sum(bool(ts) for ts in book.values()), "won %": 100.0 * len(won) / len(made), "account %": float(made.sum()), "a trade before cost %": float(np.mean([t["pct"] for ts in book.values() for t in ts])),
            "mean win % of account": float(won.mean()) if len(won) else None, "mean loss % of account": float(lost.mean()) if len(lost) else None, "largest loss % of account": float(made.min()), "deepest fall %": float((np.maximum.accumulate(np.r_[0.0, curve]) - np.r_[0.0, curve]).max())}


def look(days: Days, sectors: Mapping[str, str]) -> dict[str, Any]:
    """The registered look."""
    book = account(days, sectors)
    told = described(book)
    out: dict[str, Any] = {"model": told}
    if told["trades"] < LEAST_TRADES:
        return out | {"status": "TOO FEW"}
    weeks = by_week(book)
    t, p = luck(weeks)
    years = {str(y): float(sum(x["made"] for d, ts in book.items() if d.year == y for x in ts)) for y in range(FIRST.year, LAST.year + 1)}
    lot, dear = float(by_week(book, "lot").sum()), described(account(days, sectors, CRITIC)).get("account %", 0.0)
    passed = {"luck": p <= LEVEL, "both years": all(v > 0 for v in years.values()), "more than by lot": told["account %"] > lot, "cost of 0.30%": dear > 0}
    out |= {"weeks": len(weeks), "t": t, "chance of luck": p, "needed": LEVEL, "years": years, "side by lot %": lot, "at 0.30% cost": dear, "passed": passed, "status": "CANDIDATE" if all(passed.values()) else "NOT SHOWN"}
    out["at 0.10% cost"] = described(account(days, sectors, CHEAP))
    return out | {f"without {g}": described(account(days, sectors, without=g)) for g in GUARDS}


def gather(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], first: dt.date) -> tuple[dict[dt.date, dict[str, Any]], dict[str, int]]:
    """({day: {stock: its day}}, counts) of all stocks."""
    days: dict[dt.date, dict[str, Any]] = defaultdict(dict)
    count = {"stocks": 0, "months": 0, "unread": 0, "days": 0, "left out": 0}
    for n, (stock, key) in enumerate(keys.items(), 1):
        parts = [read(key, a, b) for a, b in past.months(first, LAST)]
        found, left = stock_days(parts)
        for when, x in found.items():
            days[when][stock] = x
        count["stocks"] += bool(found)
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        count["days"] += len(found)
        count["left out"] += left
        if n % 20 == 0:
            log.info("%s of %s stocks", n, len(keys))
    return dict(days), count


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="how many stocks and trades, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import nse_industry
    import requests
    try:
        repo, today = fl.Db(url), dt.datetime.now(rl.ed.IST).date()
        keys, usual = past.stock_keys(repo, today), bh.usual_value(repo, today)
        names = {s: keys[s] for s in sorted(keys) if s in usual}
        if len(names) < LEAST_STOCKS:
            raise RuntimeError(f"only {len(names)} stocks have a usual traded value")
        sectors = {s: m["industry"] for s, m in nse_industry.members().items()}
        days, count = gather(names, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), CHECK_FROM if args.check else FIRST)
        print(json.dumps({"version": cm.VERSION, "sessions": len(days), **count}, sort_keys=True))
        if args.check:
            book = account(days, sectors)
            print(json.dumps({"trades": sum(map(len, book.values())), "days with a trade": sum(map(bool, book.values())), "confirmed": sum(x[1] is not None for d in days.values() for x in d.values()),
                              **{f"trades without {g}": sum(map(len, account(days, sectors, without=g).values())) for g in GUARDS}}))
        elif count["unread"] > past.MAX_UNREAD * count["months"]:
            print(json.dumps({"status": "NO VERDICT"}))
        else:
            for name, said in look(days, sectors).items():          # a line each: one long line would be cut in the log
                print(json.dumps({name: said}, sort_keys=True))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

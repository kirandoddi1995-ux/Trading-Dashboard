"""PREREG10: does a gap without news and with few traders go back? The last intraday test. Rules fixed in PREREG10_QUIET_GAP_2026-12-25.md.

Research only: reads NSE's announcement and ex-date lists and one-minute bars from Upstox (GET), stores nothing, prints counts, means and intervals, never a price.
Failure model (written before the code):
- News that is missed makes a loud gap look quiet: a week without an answer ends the run, a record without a readable time is refused above MAX_BAD, a stock without one announcement in a month is not used that month, and a renamed company is found by its share code too.
- The trade must be PREREG8's own: `paper_models.stock_days` makes it, nothing is copied.
- Nothing after 9:45 may decide: volume to 9:30, news stamped to 9:45. A test cuts the day there.
- A split makes volumes and yesterday's price wrong: ex-dates are left out and counted.
- The years kept aside stay closed unless the committed first look says CANDIDATE.
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import logging
import os
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import alert_rule_study as past
import exchange_daily as ed
import exchange_extras as ex
import ex_date_adjuster as adj
import paper_models as pm
import ranked_lists as rl

log = logging.getLogger("quiet_gap")

FIRST, LAST = dt.date(2022, 1, 1), dt.date(2023, 12, 31)
CONFIRM = (dt.date(2026, 1, 1), dt.date(2026, 12, 23))
CLOSE, KNOWN = dt.time(15, 30), dt.time(9, 45)
OPENING, FEW, NORM_DAYS, NORM_MIN = 15, 1.2, 20, 15
MAX_GAP, MIN_DAYS, SEED = 0.20, 120, 20261225
WEEK, MAX_BAD = 7, 0.01
STAMPS = ("an_dt", "exchdisstime")
GROUPS = ("quiet", "no news, many traders", "news, few traders", "news, many traders")
LOOK_FILE = Path(__file__).with_name("quiet_gap_look.json")
Get = Callable[[str], "tuple[int | None, bytes]"]
News = dict[str, list[dt.datetime]]                         # stock -> times of its announcements (IST), sorted
Actions = dict[str, dict[dt.date, bool]]                    # stock -> ex-date -> does it change the number of shares


def _ask(get: Get, path: str, first: dt.date, last: dt.date) -> list[dict[str, Any]]:
    """NSE's records of `path` for these days; RuntimeError without a readable, non-empty answer."""
    code, body = get(f"{ex.API}{path}?index=equities&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}")
    rows = ex._records(body, path) if code == 200 else []
    if not rows:
        raise RuntimeError(f"{path} {first} to {last}: no answer ({code})")
    return rows


def _finder(keys: Mapping[str, str]) -> Callable[[Mapping[str, Any]], str | None]:
    """Whose record it is: by share code, else by symbol."""
    codes = {key.split("|")[1]: name for name, key in keys.items()}

    def find(record: Mapping[str, Any]) -> str | None:
        """Today's name of the stock, None when it is not one of ours."""
        code = str(record.get("sm_isin") or record.get("isin") or "").strip()
        return codes.get(code) or (name if (name := str(record.get("symbol") or "").strip()) in keys else None)
    return find


def _stamp(text: Any) -> dt.datetime | None:
    """NSE's '28-Feb-2022 21:15:07'; None when it is not one."""
    try:
        return dt.datetime.strptime(str(text).strip(), "%d-%b-%Y %H:%M:%S")
    except ValueError:
        return None


def read_news(get: Get, keys: Mapping[str, str], first: dt.date, last: dt.date) -> News:
    """Every announcement of the stocks, a week a request, from the ten days before `first` on."""
    find, news, bad, total = _finder(keys), defaultdict(set), 0, 0
    day = first - dt.timedelta(days=10)
    while day <= last:
        until = min(day + dt.timedelta(days=WEEK - 1), last)
        for record in _ask(get, "corporate-announcements", day, until):
            stamps = [at for name in STAMPS if (at := _stamp(record.get(name))) is not None]
            total, bad = total + 1, bad + (not stamps)
            if name := find(record):
                news[name].update(stamps)
        day = until + dt.timedelta(days=1)
    log.info("%s announcements, %s without a readable time, of %s stocks", total, bad, len(news))
    if bad > MAX_BAD * total:
        raise RuntimeError("too many announcements without a readable time")
    return {name: sorted(times) for name, times in news.items()}


def read_actions(get: Get, keys: Mapping[str, str], first: dt.date, last: dt.date) -> Actions:
    """The stocks' ex-dates, half a year a request, from sixty days before `first` on."""
    find, out = _finder(keys), defaultdict(dict)
    day = first - dt.timedelta(days=60)
    while day <= last:
        until = min(day + dt.timedelta(days=181), last)
        for record in _ask(get, "corporates-corporateActions", day, until):
            when = str(record.get("exDate") or "-").strip()
            if (name := find(record)) and when != "-":
                words = str(record.get("subject") or "")
                shares = any(w in words.lower() for w in ("bonus", "split", "right", "consolidat", "demerg", "arrangement")) and not adj.NOT_SHARES.search(words)
                on = ed._day(when, "corporate actions")
                out[name][on] = out[name].get(on, False) or shares
        day = until + dt.timedelta(days=1)
    return dict(out)


def had_news(times: Sequence[dt.datetime], last_session: dt.date, today: dt.date) -> bool:
    """An announcement from 15:30 of the last session to 9:45 of today."""
    i = bisect.bisect_left(times, dt.datetime.combine(last_session, CLOSE))
    return i < len(times) and times[i] <= dt.datetime.combine(today, KNOWN)


def _sessions(parts: Iterable[pd.DataFrame | None]) -> Iterable[tuple[dt.date, pd.DataFrame] | None]:
    """The days in the order `paper_models.stock_days` takes them; None for an unread month."""
    for part in parts:
        if part is None:
            yield None
        elif len(part):
            bars = part.sort_index()
            yield from bars.groupby(pd.DatetimeIndex(bars.index).date)


def stock_gaps(parts: Sequence[pd.DataFrame | None], name: str, times: Sequence[dt.datetime], actions: Mapping[dt.date, bool], count: dict[str, int]) -> Iterable[tuple[dt.date, str, pm.Trade, pm.Trade]]:
    """(day, group, the fade, the coin of the same day) for every gap of one stock that counts; the others go to `count`. `parts`: its months, oldest first, None for one not read."""
    made = iter(pm.stock_days(parts, name))
    volumes: list[tuple[dt.date, float]] = []               # opening volume of every usable session so far
    months = {(at.year, at.month) for at in times}
    before: tuple[dt.date, float] | None = None             # the last session and its last price
    for session in _sessions(parts):
        if session is None:
            before = None
            continue
        (when, raw), (_, trades) = session, next(made)
        last, before = before, (when, float(raw["Close"].iloc[-1]))
        if trades is None:
            count["left_out"] += 1
            continue
        count["days"] += 1
        norm, volume = volumes[-NORM_DAYS:], float(raw.between_time("09:15", "09:29")["Volume"].sum())
        volumes.append((when, volume))
        if last is None or "gap_fade" not in trades:
            continue
        count["gaps"] += 1
        usual = float(np.mean([v for _, v in norm])) if len(norm) >= NORM_MIN else 0.0
        if any(last[0] < on <= when for on in actions):
            count["ex_date"] += 1
        elif abs(float(raw["Open"].iloc[0]) / last[1] - 1.0) > MAX_GAP:
            count["over_20"] += 1
        elif usual <= 0 or any(shares and norm[0][0] < on < when for on, shares in actions.items()):
            count["no_norm"] += 1
        elif (when.year, when.month) not in months:
            count["news_unknown"] += 1
        else:
            yield when, GROUPS[2 * had_news(times, last[0], when) + (volume >= FEW * usual)], trades["gap_fade"], trades["coin"]


def look(quiet: Mapping[dt.date, Sequence[tuple[pm.Trade, pm.Trade]]]) -> dict[str, Any]:
    """The registered look on {day: its quiet (fade, coin) pairs}."""
    days = sorted(d for d, pairs in quiet.items() if pairs)
    if len(days) < MIN_DAYS:
        return {"status": "TOO FEW DAYS", "days": len(days)}
    net = np.asarray([np.mean([fade["pct"] for fade, _ in quiet[d]]) - pm.COST_PCT for d in days])
    more = np.asarray([np.mean([fade["pct"] - coin["pct"] for fade, coin in quiet[d]]) for d in days])
    (low, high), (a, b) = rl.interval(net, pm.BLOCKS, SEED), rl.interval(more, pm.BLOCKS, SEED)
    return {"status": "CANDIDATE" if low > 0 and a > 0 else "NOT SHOWN", "days": len(days), "mean": float(net.mean()), "low": low, "high": high, "pays": low > 0,
            "over_coin": float(more.mean()), "over_low": a, "over_high": b, "beats_coin": a > 0}


def study(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], news: News, actions: Actions, first: dt.date, last: dt.date) -> dict[str, Any]:
    """All stocks one after the other, then the look; NO VERDICT when too many months are missing."""
    groups: dict[str, dict[dt.date, list[tuple[pm.Trade, pm.Trade]]]] = {g: defaultdict(list) for g in GROUPS}
    count: dict[str, int] = defaultdict(int)
    for n, (name, key) in enumerate(keys.items(), 1):
        parts = [read(key, a, b) for a, b in past.months(first, last)]
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        count["stocks"] += any(p is not None and not p.empty for p in parts)
        for when, group, fade, coin in stock_gaps(parts, name, news.get(name, ()), actions.get(name, {}), count):
            groups[group][when].append((fade, coin))
        if n % 20 == 0:
            log.info("%s of %s stocks", n, len(keys))
    out: dict[str, Any] = {"version": "prereg10-v1", "period": f"{first} to {last}", **count}
    if count["unread"] > past.MAX_UNREAD * count["months"]:
        return out | {"status": "NO VERDICT"}
    return out | {"look": look(groups["quiet"]), "described": {g: pm.summary([fade for pairs in days.values() for fade, _ in pairs]) for g, days in groups.items()}}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs DATABASE_URL (names of the stocks) and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", action="store_true", help="2026, only for a CANDIDATE")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    if args.confirm and not (LOOK_FILE.exists() and json.loads(LOOK_FILE.read_text())["look"]["status"] == "CANDIDATE"):
        log.error("2026 stays closed: the first look is no CANDIDATE")
        return 2
    import exchange_probe as ep
    import fundamental_load as fl
    import nse_fundamental_load as nse
    import requests
    first, last = CONFIRM if args.confirm else (FIRST, LAST)
    try:
        keys = past.stock_keys(fl.Db(url), dt.datetime.now(pm.iv.IST).date())
        get = nse.make_get(ep.make_opener())
        news, actions = read_news(get, keys, first, last), read_actions(get, keys, first, last)
        out = study(keys, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), news, actions, first, last)
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) in (RuntimeError, ed.FactError) else type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0 if "look" in out else 1


if __name__ == "__main__":
    sys.exit(main())

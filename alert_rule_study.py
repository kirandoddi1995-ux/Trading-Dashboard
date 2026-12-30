"""PREREG7: what followed a cross of VWAP or the first 15 minutes in 2024 and 2025, with and without heavy volume. One look, rules fixed in PREREG7_ALERT_VOLUME_2026-12-23.md.

Research only: reads one-minute bars from Upstox (GET), stores nothing, prints counts, means and intervals, never a price.
Failure model (written before the code):
- The study must test the live rule: `first_event` is checked against `shortlist_alerts.step` on random days in the tests.
- Nothing after an event may decide it: the entry bar starts two minutes later, the clock norm uses earlier days only.
- The provider allows about 2,000 requests in 30 minutes and the collector shares them: one request a second at most. A 429 or a server error is asked again after a pause; a month that stays unread is counted, and over MAX_UNREAD of them means no verdict.
- An empty month (a stock listed later) is normal. A rejected token ends the run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
import urllib.parse
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import intraday_list as ten
import intraday_view as iv
import ranked_lists as rl
from daily_candles import UPSTOX_API, _history_to_dataframe

log = logging.getLogger("alert_rule_study")

FIRST, LAST = dt.date(2024, 1, 1), dt.date(2025, 12, 31)
CONFIRM = (dt.date(2026, 1, 1), dt.date(2026, 12, 23))
MINUTES = 346                            # 9:15 to the 15:00 bar
EXIT = 345
RANGE = iv.OPENING_MINUTES
FROM, UNTIL = 15, 314                    # closes known at 9:31 and at 14:30
FIVE, HOLD, ENTRY = 5, 5, 3              # an event at the close of bar i is entered at the open of bar i + 3, two minutes later
MISSING, NORM_DAYS, NORM_MIN, SIDE_MIN, MIN_DAYS = 5, 20, 15, 5, 250
CONDITIONS = {"ANY": None, "X1.5": 1.5, "X2": 2.0, "X3": 3.0, "CLOCK1.5": 1.5}
COST_PCT = 0.20
PAUSE, TRIES, WAIT, MAX_UNREAD = 1.0, 5, 30.0, 0.02
Events = dict[tuple[str, str], dict[tuple[dt.date, int], list[float]]]          # (condition, line) -> (day, direction) -> returns in %


def day_table(bars: pd.DataFrame, minutes: int = MINUTES) -> pd.DataFrame | None:
    """The first `minutes` minutes of one day from 9:15; None when the day is not usable."""
    start = bars.index[0].normalize() + pd.Timedelta(hours=9, minutes=15)
    grid = pd.date_range(start, periods=minutes, freq="min")
    day = bars.reindex(grid)
    if day["Close"].isna().sum() > MISSING or pd.isna(day["Close"].iloc[0]) or day["Volume"].iloc[0] <= 0:
        return None
    close = day["Close"].ffill()
    return pd.DataFrame({"Open": day["Open"].fillna(close), "High": day["High"].fillna(close), "Low": day["Low"].fillna(close), "Close": close, "Volume": day["Volume"].fillna(0.0)})


def ratios(volume: np.ndarray, norm: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """(last five minutes over the day's rate before them, last five minutes over the same minutes of earlier days) at every close; NaN where not known."""
    total = np.cumsum(volume)
    pace, clock = np.full(len(volume), np.nan), np.full(len(volume), np.nan)
    last = total[FIVE:] - total[:-FIVE]
    pace[FIVE:] = (last / FIVE) / (total[:-FIVE] / np.arange(1, len(volume) - FIVE + 1))
    if norm is not None:
        clock[FIVE:] = np.divide(last, norm[FIVE:], out=np.full(len(last), np.nan), where=norm[FIVE:] > 0)
    return pace, clock


def first_event(past: np.ndarray, heavy: np.ndarray) -> int | None:
    """The first bar from FROM to UNTIL at which the live rule speaks. `past`: the close is past the line; `heavy`: the volume condition holds."""
    outside = np.flatnonzero(past[1:] & ~past[:-1]) + 1          # each first close past the line after one on the other side
    for begun in outside:
        for i in range(begun + 1, min(begun + HOLD, UNTIL) + 1):
            if not past[i]:
                break
            if i >= FROM and heavy[i]:
                return i
    return None


def day_events(day: pd.DataFrame, norm: np.ndarray | None) -> list[tuple[str, str, int, float]]:
    """(condition, line, direction, return in %) of one stock's day."""
    close, opens, volume = (day[c].to_numpy(dtype=float) for c in ("Close", "Open", "Volume"))
    vwap = np.cumsum((day["High"].to_numpy() + day["Low"].to_numpy() + close) / 3.0 * volume) / np.cumsum(volume)
    pace, clock = ratios(volume, norm)
    heavy = {name: np.ones(len(close), dtype=bool) if limit is None else np.nan_to_num(clock if name.startswith("CLOCK") else pace, nan=-1.0) >= limit for name, limit in CONDITIONS.items()}
    out = []
    for side in (1, -1):
        edge = float(day["High"].iloc[:RANGE].max() if side > 0 else day["Low"].iloc[:RANGE].min())
        for line, level in (("vwap", vwap), ("range", edge)):
            past = (close - level) * side > 0
            for name, mask in heavy.items():
                if (i := first_event(past, mask)) is not None:
                    out.append((name, line, side, (opens[EXIT] / opens[i + ENTRY] - 1.0) * 100.0 * side))
    return out


def stock_events(bars: pd.DataFrame, into: Events) -> dict[str, int]:
    """Add one stock's days, oldest first; counts of usable and left-out days."""
    count = {"days": 0, "left_out": 0}
    earlier: list[np.ndarray] = []
    for when, raw in bars.groupby(pd.DatetimeIndex(bars.index).date):
        day = day_table(raw)
        if day is None:
            count["left_out"] += 1
            continue
        count["days"] += 1
        total = np.cumsum(day["Volume"].to_numpy(dtype=float))
        last = np.concatenate([np.zeros(FIVE), total[FIVE:] - total[:-FIVE]])
        norm = np.mean(earlier[-NORM_DAYS:], axis=0) if len(earlier) >= NORM_MIN else None
        for name, line, side, result in day_events(day, norm):
            into[name, line][when, side].append(result)
        earlier.append(last)
    return count


def daily(events: Events, name: str, lines: Sequence[str] = ("vwap", "range")) -> dict[dt.date, float]:
    """{day: mean of the upward mean and the downward mean} where both sides have SIDE_MIN events."""
    sides: dict[tuple[dt.date, int], list[float]] = defaultdict(list)
    for line in lines:
        for key, values in events[name, line].items():
            sides[key] += values
    days = {d for d, _ in sides}
    return {d: (float(np.mean(sides[d, 1])) + float(np.mean(sides[d, -1]))) / 2.0 for d in sorted(days) if min(len(sides.get((d, 1), ())), len(sides.get((d, -1), ()))) >= SIDE_MIN}


def verdict(events: Events) -> dict[str, Any]:
    """The registered look. Below MIN_DAYS days a condition gets its count and nothing else."""
    base, out = daily(events, "ANY"), {}
    for name in CONDITIONS:
        mine = daily(events, name)
        both = [d for d in mine if d in base]
        if len(both) < MIN_DAYS:
            out[name] = {"status": "TOO FEW DAYS", "days": len(both)}
            continue
        gross = np.asarray([mine[d] for d in both])
        found = {"days": len(both), "events": sum(len(v) for line in ("vwap", "range") for v in events[name, line].values()), "mean": float(gross.mean()),
                 "vwap alone": _mean(daily(events, name, ("vwap",))), "range alone": _mean(daily(events, name, ("range",)))}
        if name != "ANY":
            more = gross - np.asarray([base[d] for d in both])
            low, high = rl.interval(more, ten.BLOCKS, ten.SEED)
            paid_low, paid_high = rl.interval(gross - COST_PCT, ten.BLOCKS, ten.SEED)
            found |= {"more than ANY": float(more.mean()), "interval": (low, high), "volume": "HELPS" if low > 0 else "HURTS" if high < 0 else "NOT SHOWN",
                      "after cost": float(gross.mean()) - COST_PCT, "after cost interval": (paid_low, paid_high), "money": "PAYS" if paid_low > 0 else "NOT SHOWN"}
        out[name] = found
    return out


def _mean(days: Mapping[dt.date, float]) -> float | None:
    """Their mean, None without any."""
    return float(np.mean(list(days.values()))) if days else None


def months(first: dt.date, last: dt.date) -> Iterable[tuple[dt.date, dt.date]]:
    """Calendar months of the period (the provider gives a month of minutes a request)."""
    while first <= last:
        after = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield first, min(after - dt.timedelta(days=1), last)
        first = after


def fetch(token: str, key: str, first: dt.date, last: dt.date, *, get: Callable[..., Any], sleep: Callable[[float], None] = time.sleep) -> pd.DataFrame | None:
    """One month of one stock's minutes on naive IST times (empty before it was listed), or None when it could not be read. PermissionError for a rejected token."""
    url = f"{UPSTOX_API}/v3/historical-candle/{urllib.parse.quote(key, safe='')}/minutes/1/{last}/{first}"
    for _ in range(TRIES):
        sleep(PAUSE)
        try:
            answer = get(url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=(5, 40))
            if answer.status_code in (401, 403):
                raise PermissionError("Upstox rejected the token")
            if answer.status_code == 200:
                return _history_to_dataframe(answer.json()["data"]["candles"])
        except PermissionError:
            raise
        except Exception as exc:
            log.warning("a month was not read (%s)", type(exc).__name__)
        sleep(WAIT)
    return None


def stock_keys(repo: Any, today: dt.date) -> dict[str, str]:
    """{stock: instrument key} of the newest F&O file's stocks that are in the stored NIFTY 500 list, with today's share codes. Today's list: a new test on OLD minutes takes `large_then.lists`, which also has the companies that left."""
    import nse_industry
    import share_codes
    with repo.connect() as conn:
        stocks = [r[0] for r in conn.execute(iv.STOCKS_SQL).fetchall()]
    codes = share_codes.current(nse_industry.members(), share_codes.read(repo, today))
    return {s: "NSE_EQ|" + codes[s]["isin"] for s in stocks if s in codes}


def study(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], first: dt.date, last: dt.date) -> dict[str, Any]:
    """All stocks one after the other, then the look; {"status": "NO VERDICT"} when too many months are missing."""
    events: Events = defaultdict(lambda: defaultdict(list))
    count: dict[str, int] = defaultdict(int)
    for n, key in enumerate(keys.values(), 1):
        parts = [read(key, a, b) for a, b in months(first, last)]
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        good = [p for p in parts if p is not None and not p.empty]
        if good:
            for name, value in stock_events(pd.concat(good).sort_index(), events).items():
                count[name] += value
            count["stocks"] += 1
        if n % 20 == 0:
            log.info("%s of %s stocks", n, len(keys))
    out: dict[str, Any] = {"period": f"{first} to {last}", **count}
    return out | ({"status": "NO VERDICT"} if count["unread"] > MAX_UNREAD * count["months"] else {"look": verdict(events)})


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--confirm` runs the kept 2026 (only after a HELPS in the first look, see PREREG7). Needs DATABASE_URL (names) and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import requests
    try:
        repo, today = fl.Db(url), dt.datetime.now(iv.IST).date()
        out = study(stock_keys(repo, today), lambda key, a, b: fetch(token, key, a, b, get=requests.get), *(CONFIRM if args.confirm else (FIRST, LAST)))
    except Exception as exc:          # a driver's text could carry the address
        log.error("the study broke off: %s", type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0 if "look" in out else 1


if __name__ == "__main__":
    sys.exit(main())

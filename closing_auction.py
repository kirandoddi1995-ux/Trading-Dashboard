"""The closing auction of every F&O stock: the last normal price, the auction's price and its volume, one row a day in `exchange_daily_facts` (kind 'closing_auction'); and the registered look of PREREG40.

Two uses: the page works out "future vs spot %" from the last NORMAL price (the auction's price belongs to another moment), and PREREG40 counts whether a stock pushed down in the auction comes back at the next open.
Reads one-minute bars from Upstox (GET). No order, no advice, no result in the log before the look.
Failure model (written before the code):
- The provider fills the minutes of the auction with the last price and no volume; the auction is the last minute from 15:30 on that HAS a volume. Without one there is no auction price: the stock is left out, never given the normal price.
- In the evening the day may not be in the provider's history yet: then its address for the running day is asked. Under ENOUGH of the stocks nothing is stored and a later run tries again; only the morning run, the last chance, ends as a failure.
- A split or a wrong share code: the auction's price must be the exchange's own closing price (the F&O file's underlying price) within SAME, or the stock is left out.
- A day stored half can never be repaired (insert-only): it is stored whole, once.
- The look must not be taken early or twice in other ways: it refuses before READY nights or LAST_DAY, and has no choices.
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
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import exchange_daily as ed
import opening_range as orb
import ranked_lists as rl
from stock_facts import JUMP
from swing_setups import closed_day

log = logging.getLogger("closing_auction")
KIND, SOURCE, VERSION = "closing_auction", "upstox-v3/minutes", "prereg40-v1"
NORMAL_END, LAST_NORMAL = dt.time(15, 30), dt.time(15, 15)          # normal trading ends; its last price must be from here on
ENOUGH, SAME, PAUSE = 0.90, 0.005, 0.25
FIRST_NIGHT, READY, LEAST, LAST_DAY = dt.date(2026, 12, 31), 40, 20, dt.date(2027, 6, 30)
PUSH, COST, BLOCKS, SEED, POINTS = 0.015, 0.30, (3, 5, 10), 20261231, (1.0, 99.0)
STORED_SQL = "SELECT 1 FROM quant_app.exchange_daily_facts WHERE kind = 'closing_auction' AND trade_date = %s"
SPOT_SQL = "SELECT symbol, (detail->>'spot')::float FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date = %s AND detail ? 'spot'"
ROWS_SQL = "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'closing_auction' AND trade_date >= %s ORDER BY trade_date"
EX_SQL = "SELECT DISTINCT trade_date, symbol FROM quant_app.exchange_daily_facts WHERE kind = 'ex_date' AND symbol <> '*' AND trade_date >= %s"
Entry = Sequence[float | None]          # opening price of 9:15 (None when that minute is missing), last normal price, auction's price, its shares, the day's shares


def one(bars: pd.DataFrame, day: dt.date) -> list[float | None] | None:
    """The day's entry of one stock from its minutes; None without a late normal price or without an auction."""
    if bars.empty:
        return None
    stamps = pd.DatetimeIndex(bars.index)
    bars = bars[(stamps.date == day) & (bars["Volume"] > 0).to_numpy()]
    clock = pd.DatetimeIndex(bars.index).time
    normal, auction = bars[clock < NORMAL_END], bars[clock >= NORMAL_END]
    if normal.empty or auction.empty or normal.index[-1].time() < LAST_NORMAL:
        return None
    opened = round(float(normal["Open"].iloc[0]), 2) if normal.index[0].time() == orb.OPEN else None
    return [opened, round(float(normal["Close"].iloc[-1]), 2), round(float(auction["Close"].iloc[-1]), 2), float(auction["Volume"].iloc[-1]), float(bars["Volume"].sum())]


def read(token: str, keys: Mapping[str, str], day: dt.date, now: dt.datetime, *, ask: Callable[[str], pd.DataFrame] | None = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, list[float | None]]:
    """{stock: its entry} of the stocks that could be read. The provider's two addresses are asked in turn, first the one that worked for the stock before. A rejected token ends it."""
    ask = ask or (lambda path: orb.candles(None, token, path))
    ways = [orb.history_path("{}", day, now), "intraday/{}/minutes/1"]
    out: dict[str, list[float | None]] = {}
    for stock, key in keys.items():
        for way in list(ways):
            sleep(PAUSE)
            try:
                found = one(ask(way.format(urllib.parse.quote(key, safe=""))), day)
            except PermissionError:
                raise
            except Exception as exc:          # noqa: BLE001 - one stock must not cost the others
                log.warning("one was not read (%s)", type(exc).__name__)
                continue
            if found:
                out[stock] = found
                ways.sort(key=lambda w, best=way: w != best)
                break
    return out


def checked(found: Mapping[str, Entry], spot: Mapping[str, float]) -> dict[str, Entry]:
    """The stocks whose auction price is the exchange's own close."""
    return {s: e for s, e in found.items() if s in spot and spot[s] > 0 and abs(e[2] / spot[s] - 1.0) <= SAME}


def run(repo: Any, token: str, keys: Mapping[str, str], day: dt.date, now: dt.datetime, **how: Any) -> dict[str, Any]:
    """Store the day once; counts for the log."""
    with repo.connect() as conn:
        if conn.execute(STORED_SQL, (day,)).fetchone():
            return {"status": "DONE BEFORE", "day": str(day)}
        spot = dict(conn.execute(SPOT_SQL, (day,)).fetchall())
    if not spot:
        return {"status": "WAITS", "day": str(day), "why": "the exchange's F&O file is not stored yet"}
    found = checked(read(token, keys, day, now, **how), spot)
    out = {"day": str(day), "stocks": len(found), "of": len(keys)}
    if not keys or len(found) < ENOUGH * len(keys):
        return {"status": "WAITS", **out}
    ed.insert(repo, [ed.row(KIND, day, "*", key="all", value=float(len(found)), detail=found, source=SOURCE, observed_at=now)])
    return {"status": "STORED", **out}


# ---------------------------------------------------------------- PREREG40
def after(day: dt.date) -> dt.date:
    """The next session."""
    day += dt.timedelta(days=1)
    while day.weekday() > 4 or closed_day(day):
        day += dt.timedelta(days=1)
    return day


def nights(rows: Mapping[dt.date, Mapping[str, Entry]], ex: set[tuple[dt.date, str]]) -> list[tuple[dt.date, dict[str, float], dict[str, float]]]:
    """[(evening, {stock: the auction's push}, {stock: the move from the auction's price to the next 9:15 opening price})] of the counted nights whose next session is stored; only stocks known on both days."""
    out = []
    for day in sorted(d for d in rows if d >= FIRST_NIGHT):
        then = after(day)
        if then not in rows:
            continue
        push, move = {}, {}
        for stock, (_, last, close, *_) in rows[day].items():
            opened = (rows[then].get(stock) or [None])[0]
            if not (opened and last and close) or (then, stock) in ex or not JUMP[0] < opened / close < JUMP[1]:
                continue
            push[stock], move[stock] = close / last - 1.0, (opened / close - 1.0) * 100.0
        if move:
            out.append((day, push, move))
    return out


def pushed(p: float, limit: float = PUSH, side: int = -1) -> bool:
    """Is it a push of `limit` or more to that side? A price exactly on the limit counts, whatever the computer's last digit says."""
    return p * side >= limit - 1e-12


def figures(found: Sequence[tuple[dt.date, Mapping[str, float], Mapping[str, float]]], limit: float = PUSH, side: int = -1, *, cost: float = COST, against: bool = True) -> dict[dt.date, float]:
    """{evening: the night's figure in %} of the nights with a stock pushed by `limit` or more: down (`side` -1, bought) or up (1, sold)."""
    out = {}
    for day, push, move in found:
        chosen = [move[s] for s, p in push.items() if pushed(p, limit, side)]
        if chosen:
            out[day] = -side * (float(np.mean(chosen)) - (float(np.mean(list(move.values()))) if against else 0.0)) - cost
    return out


def look(found: Sequence[tuple[dt.date, Mapping[str, float], Mapping[str, float]]], today: dt.date) -> dict[str, Any]:
    """The registered look; before its time only the number of nights."""
    found = [f for f in found if after(f[0]) <= LAST_DAY]          # a look taken after the last day sees no more than one taken on it
    made = figures(found)
    n = len(made)
    if n < READY and not (today >= LAST_DAY and n >= LEAST):
        return {"version": VERSION, "status": "NO VERDICT" if today >= LAST_DAY else "TOO EARLY", "nights": n}
    judged = dict(list(made.items())[:READY])          # exactly the first ones: a look taken later sees no more
    x = np.array(list(judged.values()))
    low, high = rl.interval(x, BLOCKS, SEED, POINTS)
    halves = [float(x[:len(x) // 2].mean()), float(x[len(x) // 2:].mean())]
    then = [f for f in found if f[0] <= max(judged)]
    mean = lambda y: round(float(np.mean(list(y.values()))), 3) if y else None          # noqa: E731
    back = [move[s] / 100.0 * (1.0 + p) / -p for _, push, move in then for s, p in push.items() if pushed(p)]          # both as shares of the last normal price
    heaviest = max(judged, key=lambda d: next(sum(map(pushed, push.values())) for day, push, _ in then if day == d))
    return {"version": VERSION, "status": "SHOWN" if low > 0 and min(halves) > 0 else "NOT SHOWN", "nights": len(x), "cases": len(back), "on_the_limit": sum(pushed(p) and p >= -PUSH - 0.0001 for _, push, _ in then for p in push.values()), "a_night_after_cost": round(float(x.mean()), 3), "low": round(low, 3), "high": round(high, 3), "halves": [round(h, 3) for h in halves],
            "described": {"before_cost": mean(figures(then, cost=0.0)), "average_not_taken_off": mean(figures(then, against=False)), "pushed_up": mean(figures(then, side=1)), "limit_1.0": mean(figures(then, 0.010)), "limit_2.5": mean(figures(then, 0.025)),
                          "share_come_back": round(float(np.median(back)), 3), "without_heaviest_night": mean({d: v for d, v in judged.items() if d != heaviest})}}


def main(argv: Sequence[str] | None = None) -> int:
    """No option: store the last finished session. `--look`: the registered look, refused before its time. Needs DATABASE_URL, and for storing UPSTOX_ANALYTICS_TOKEN."""
    import alert_rule_study as past
    import fundamental_load as fl
    import weak_live
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--look", action="store_true", help="the registered look of PREREG40: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not url or not (token or args.look):
        log.error("DATABASE_URL is required, and UPSTOX_ANALYTICS_TOKEN to store a day")
        return 2
    now = dt.datetime.now(ed.IST)
    try:
        repo = fl.Db(url)
        if args.look:
            with repo.connect() as conn:
                rows, ex = dict(conn.execute(ROWS_SQL, (FIRST_NIGHT,)).fetchall()), set(conn.execute(EX_SQL, (FIRST_NIGHT,)).fetchall())
            print(json.dumps(look(nights(rows, ex), now.date()), sort_keys=True))
            return 0
        day = weak_live.last_session(now)
        out = run(repo, token, past.stock_keys(repo, day), day, now)
        log.info("%s", json.dumps(out, sort_keys=True))
        return int(out["status"] == "WAITS" and day != now.date())
    except Exception as exc:          # a driver's or library's text could carry an address or a key
        log.error("broke off: %s", type(exc).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())

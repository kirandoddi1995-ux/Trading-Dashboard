"""PREREG8: thirteen simple intraday models and a coin, paper-traded by the program. Rules fixed in PREREG8_PAPER_MODELS_2026-12-24.md.

`--study` / `--confirm`: the registered looks on past years (prints counts, means and intervals, never a price). Default: today's session after the close, one stored row.
Failure model (written before the code):
- A signal may use only candles that have closed; the entry is one full minute later. A test cuts the day after the entry and expects the same trades.
- Buys and sales must be mirror images: a test turns prices upside down and expects the sides swapped.
- A minute that touches stop and target is the stop; one that opens past a level leaves at that open, better or worse.
- A half-read day must not be stored: under MIN_SHARE of the stocks, or of their prices of yesterday, nothing is written and the run fails. A stored day is never changed; a second run says so.
- A day the exchange was closed has no minutes: nothing is stored and that is no failure.
- The provider's limits: one request a second, as in the PREREG7 study.
- The public log gets no price and no stock's trade.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import alert_rule_study as past
import intraday_view as iv
import opening_range as orb
import ranked_lists as rl
from daily_candles import daily_index, fetch_daily_candles

log = logging.getLogger("paper_models")

VERSION, LANE = "prereg8-v2", "models"
TRIAL, START = dt.date(2026, 12, 24), dt.date(2026, 12, 28)          # the trial day is stored and shown, never counted
MINUTES, OUT, FIVE = 356, 355, 5                                      # 9:15 to the 15:10 bar
CANDLES = OUT // FIVE                                                 # 71 finished candles before 15:10
FROM, UNTIL, MORNING, RANGE = 5, 62, 11, 3                            # candles closing at 9:45, 14:30 and 10:15; 9:15 to 9:30
STRETCH, GAP, TREND = 0.02, 0.01, 0.01
RISK, RISK_MIN, RISK_MAX, REWARD, BIG = 1.5, 0.004, 0.015, 2.0, 2.5
COST_PCT, MIN_TRADES, MIN_DAYS, LOOK = 0.20, 5, 120, 125
BLOCKS, SEED = (5, 21, 63), 20261224
CAPITAL, SLOTS = 1_000_000, 5
MIN_SHARE, TRIES = 0.95, 3
EARLY, FULL = dt.time(9, 20), dt.time(15, 0)                                                 # a session whose prices reach this has a last price worth a gap
RULES = ("range_break", "failed_break", "vwap_pullback", "stretch_back", "gap_go", "gap_fade", "day_trap", "morning_trend", "engulfing", "hammer", "inside_break", "three_in_a_row", "big_candle")
MODELS = (*RULES, "coin")
Trade = dict[str, Any]
Yesterday = tuple[float, float, float]                               # last price, high, low of the session before
UNKNOWN: Yesterday = (float("nan"),) * 3                             # every comparison with it is false
STORED_SQL = "SELECT 1 FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date = %s"
PAGE_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"


def _seed(*parts: object) -> int:
    """A number fixed by its parts, the same on every machine."""
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:8], "big")


def candles(day: pd.DataFrame) -> dict[str, np.ndarray]:
    """The day's 71 five-minute candles (O, H, L, C) and VWAP at each close (V)."""
    o, h, l, c, v = (day[n].to_numpy(dtype=float)[:OUT] for n in ("Open", "High", "Low", "Close", "Volume"))
    vwap = np.cumsum((h + l + c) / 3.0 * v) / np.cumsum(v)
    return {"O": o[::FIVE], "H": h.reshape(-1, FIVE).max(axis=1), "L": l.reshape(-1, FIVE).min(axis=1), "C": c[FIVE - 1::FIVE], "V": vwap[FIVE - 1::FIVE]}


def _back(x: np.ndarray, n: int) -> np.ndarray:
    """x n candles ago; NaN before the day began (every comparison with it is false)."""
    return np.concatenate([np.full(n, np.nan), x[:-n]])


def _buys(k: Mapping[str, np.ndarray], before: float, floor: float) -> dict[str, np.ndarray]:
    """{rule: at which candles it buys}, from closed candles only. `before` and `floor`: yesterday's last price and low."""
    o, h, l, c, v = (k[n] for n in "OHLCV")
    n = np.arange(len(c))
    top, bottom = h[:RANGE].max(), l[:RANGE].min()
    c1, c2, c3, o1 = _back(c, 1), _back(c, 2), _back(c, 3), _back(o, 1)
    size, body = h - l, np.abs(c - o)
    falling = (c3 > c2) & (c2 > c1)
    above = c > v
    six = np.all([_back(above.astype(float), i) == 1.0 for i in range(1, 7)], axis=0)
    green = c > o
    mean_before = _back(np.cumsum(size) / (n + 1), 1)
    gap = o[0] / before - 1.0
    return {
        "range_break": (c > top) & (c1 <= top),
        "failed_break": (np.any([_back(c, i) < bottom for i in (1, 2, 3)], axis=0)) & (c > bottom),
        "vwap_pullback": six & (l <= v) & above,
        "stretch_back": c <= v * (1.0 - STRETCH),
        "gap_go": (n == FROM) & (gap >= GAP) & (c > o[0]),
        "gap_fade": (n == FROM) & (gap <= -GAP) & (c > o[0]),
        "day_trap": (o[0] >= floor) & ((l < floor) | (_back(l, 1) < floor) | (_back(l, 2) < floor)) & (c > floor),
        "morning_trend": (n == MORNING) & (c / o[0] - 1.0 >= TREND),
        "engulfing": falling & (c1 < o1) & green & (o <= c1) & (c >= o1),
        "hammer": falling & (size > 0) & (np.minimum(o, c) - l >= np.maximum(0.5 * size, 2.0 * body)) & (h - np.maximum(o, c) <= 0.25 * size),
        "inside_break": (_back(h, 1) < _back(h, 2)) & (_back(l, 1) > _back(l, 2)) & (c > _back(h, 2)),
        "three_in_a_row": green & (_back(green.astype(float), 1) == 1.0) & (_back(green.astype(float), 2) == 1.0) & (c > c1) & (c1 > c2),
        "big_candle": (size > 0) & (size >= BIG * mean_before) & (c >= l + 0.8 * size),
    }


def _mirror(k: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """The candles upside down around the open: a sale is a buy there. Percent limits are put right in `signals`."""
    return {"O": -k["O"], "H": -k["L"], "L": -k["H"], "C": -k["C"], "V": -k["V"]}


def signals(k: Mapping[str, np.ndarray], yesterday: Yesterday, seed: int) -> dict[str, tuple[int, int]]:
    """{model: (candle, side)}: the first signal of each model that has one."""
    before, high, low = yesterday
    buy, sell = _buys(k, before, low), _buys(_mirror(k), -before, -high)
    o, c, v = k["O"], k["C"], k["V"]
    n, gap = np.arange(len(c)), o[0] / before - 1.0
    # ratios do not survive the turn: these four are written out for a sale
    sell["stretch_back"] = c >= v * (1.0 + STRETCH)
    sell["gap_go"] = (n == FROM) & (gap <= -GAP) & (c < o[0])
    sell["gap_fade"] = (n == FROM) & (gap >= GAP) & (c < o[0])
    sell["morning_trend"] = (n == MORNING) & (c / o[0] - 1.0 <= -TREND)
    allowed = (n >= FROM) & (n <= UNTIL)
    out = {}
    for name in RULES:
        one = np.flatnonzero(allowed & (buy[name] ^ sell[name]))
        if len(one):
            out[name] = (int(one[0]), 1 if buy[name][one[0]] else -1)
    rng = np.random.default_rng(seed)
    out["coin"] = (int(rng.integers(FROM, UNTIL + 1)), 1 if rng.integers(0, 2) else -1)
    return out


def trade(day: pd.DataFrame, k: Mapping[str, np.ndarray], at: int, side: int) -> Trade:
    """The registered trade of a signal at candle `at`. Results in % before cost."""
    o, h, l = (day[n].to_numpy(dtype=float) for n in ("Open", "High", "Low"))
    begun = (at + 1) * FIVE + 1
    entry = o[begun]
    risk = float(np.clip(RISK * np.mean(k["H"][:at + 1] - k["L"][:at + 1]) / k["C"][at], RISK_MIN, RISK_MAX)) * entry
    stop, target = entry - side * risk, entry + side * REWARD * risk
    opens, worst, best = o[begun:OUT], (l if side > 0 else h)[begun:OUT], (h if side > 0 else l)[begun:OUT]
    stopped, reached = (worst - stop) * side <= 0, (best - target) * side >= 0
    hit = np.flatnonzero(stopped | reached)
    if not len(hit):
        i, price, why = OUT, o[OUT], "15:10"
    else:
        j = int(hit[0])
        i, opened = begun + j, opens[j]
        if (opened - stop) * side <= 0:
            price, why = opened, "stop"
        elif (opened - target) * side >= 0:
            price, why = opened, "target"
        else:
            price, why = (stop, "stop") if stopped[j] else (target, "target")
    return {"side": side, "in": begun, "out": i, "entry": float(entry), "exit": float(price), "why": why, "pct": float((price / entry - 1.0) * 100.0 * side), "held": float((o[OUT] / entry - 1.0) * 100.0 * side)}


def day_trades(day: pd.DataFrame, yesterday: Yesterday, name: str, when: dt.date) -> dict[str, Trade]:
    """{model: its trade} of one stock's usable day."""
    k = candles(day)
    return {model: trade(day, k, at, side) for model, (at, side) in signals(k, yesterday, _seed(when, name)).items()}


def summary(trades: Sequence[Trade]) -> dict[str, Any]:
    """The described numbers of a model's trades: averages of trades, in %."""
    if not trades:
        return {"trades": 0}
    pct = np.asarray([t["pct"] for t in trades])
    side = np.asarray([t["side"] for t in trades])
    why = [t["why"] for t in trades]
    return {"trades": len(trades), "before_cost": float(pct.mean()), "after_cost": float(pct.mean()) - COST_PCT, "winners": float((pct > COST_PCT).mean()), **{w: why.count(w) / len(why) for w in ("target", "stop", "15:10")},
            "buys": int((side > 0).sum()), "buys_mean": _mean(pct[side > 0]), "sales_mean": _mean(pct[side < 0]), "held_mean": float(np.mean([t["held"] for t in trades]))}


def _mean(x: np.ndarray) -> float | None:
    """The mean, None of nothing."""
    return float(x.mean()) if len(x) else None


def look(days: Mapping[str, Mapping[dt.date, float]], enough: int = MIN_DAYS) -> dict[str, dict[str, Any]]:
    """The two registered questions for every rule, on {model: {day: mean result after cost}}."""
    out: dict[str, dict[str, Any]] = {}
    coin = days.get("coin", {})
    for name in MODELS:
        mine = days.get(name, {})
        both = sorted(d for d in mine if d in coin)
        if len(both) < enough:
            out[name] = {"status": "TOO FEW DAYS", "days": len(both)}
            continue
        net = np.asarray([mine[d] for d in both])
        low, high = rl.interval(net, BLOCKS, SEED)
        found: dict[str, Any] = {"days": len(both), "mean": float(net.mean()), "low": low, "high": high}
        if name == "coin":
            out[name] = found | {"status": "CONTROL"}
            continue
        more = net - np.asarray([coin[d] for d in both])
        a, b = rl.interval(more, BLOCKS, SEED)
        out[name] = found | {"over_coin": float(more.mean()), "over_low": a, "over_high": b, "pays": low > 0, "beats_coin": a > 0, "status": "CANDIDATE" if low > 0 and a > 0 else "NOT SHOWN"}
    return out


def daily_mean(trades: Sequence[Trade]) -> float | None:
    """A model's result of one day after cost, None under MIN_TRADES."""
    return float(np.mean([t["pct"] for t in trades])) - COST_PCT if len(trades) >= MIN_TRADES else None


def stock_days(parts: Iterable[pd.DataFrame | None], name: str) -> Iterable[tuple[dt.date, dict[str, Trade] | None]]:
    """(day, its trades or None when the day is not usable) of one stock from its months, oldest first. Yesterday's last price needs a session that reaches 15:00, its high and low also one that begins by 9:20; after an unread month (None) nothing is known."""
    yesterday = UNKNOWN
    for bars in parts:
        if bars is None:
            yesterday = UNKNOWN
            continue
        for when, raw in bars.sort_index().groupby(pd.DatetimeIndex(bars.sort_index().index).date) if len(bars) else ():
            day = past.day_table(raw, MINUTES)
            yield when, None if day is None else day_trades(day, yesterday, name, when)
            yesterday = UNKNOWN if raw.index[-1].time() < FULL else (float(raw["Close"].iloc[-1]), *((float(raw["High"].max()), float(raw["Low"].min())) if raw.index[0].time() <= EARLY else UNKNOWN[1:]))


def study(keys: Mapping[str, str], read: Callable[[str, dt.date, dt.date], pd.DataFrame | None], first: dt.date, last: dt.date) -> dict[str, Any]:
    """The registered look over all stocks; {"status": "NO VERDICT"} when too many months are missing."""
    every: dict[str, list[Trade]] = {m: [] for m in MODELS}
    by_day: dict[str, dict[dt.date, list[Trade]]] = {m: defaultdict(list) for m in MODELS}
    count: dict[str, int] = defaultdict(int)
    for n, (name, key) in enumerate(keys.items(), 1):
        parts = [read(key, a, b) for a, b in past.months(first, last)]
        count["months"] += len(parts)
        count["unread"] += sum(p is None for p in parts)
        for when, found in stock_days(parts, name):
            count["left_out" if found is None else "days"] += 1
            for model, t in (found or {}).items():
                slim = {x: t[x] for x in ("side", "why", "pct", "held")}
                every[model].append(slim)
                by_day[model][when].append(slim)
        count["stocks"] += any(p is not None and not p.empty for p in parts)
        if n % 20 == 0:
            log.info("%s of %s stocks", n, len(keys))
    out: dict[str, Any] = {"version": VERSION, "period": f"{first} to {last}", **count}
    if count["unread"] > past.MAX_UNREAD * count["months"]:
        return out | {"status": "NO VERDICT"}
    days = {m: {d: v for d, ts in by_day[m].items() if (v := daily_mean(ts)) is not None} for m in MODELS}
    return out | {"look": look(days), "described": {m: summary(every[m]) for m in MODELS}}


def account(trades: Mapping[str, Trade], when: dt.date) -> list[dict[str, Any]]:
    """The paper account's trades of one model: the first SLOTS signals of the day, whole shares for an equal part of the capital, rupees after cost."""
    order = sorted(trades, key=lambda s: (trades[s]["in"], _seed(when, "order", s)))
    out = []
    for name in order[:SLOTS]:
        t = trades[name]
        shares = int(CAPITAL / SLOTS // t["entry"])
        out.append({"stock": name, "side": "buy" if t["side"] > 0 else "sell", "in_at": _clock(t["in"]), "in": round(t["entry"], 2), "out_at": _clock(t["out"]), "out": round(t["exit"], 2), "why": t["why"], "shares": shares,
                    "rupees": round(shares * t["entry"] * (t["pct"] - COST_PCT) / 100.0)})
    return out


def _clock(minute: int) -> str:
    """Minutes since 9:15 as HH:MM."""
    return f"{(555 + minute) // 60:02d}:{(555 + minute) % 60:02d}"


def day_row(found: Mapping[str, Mapping[str, Trade]], when: dt.date) -> list[dict[str, Any]]:
    """What is stored of a session, one entry a model. `found`: {stock: {model: trade}}."""
    rows = []
    for model in MODELS:
        mine = {s: t[model] for s, t in found.items() if model in t}
        numbers = {a: round(b, 4) if isinstance(b, float) else b for a, b in summary(list(mine.values())).items()}
        rows.append({"model": model, **numbers, "day_result": daily_mean(list(mine.values())), "account": account(mine, when)})
    return rows


def run_day(repo: Any, keys: Mapping[str, str], minutes: Callable[[str], pd.DataFrame], yesterday: Callable[[str], Yesterday], today: dt.date, now: dt.datetime) -> str:
    """Trade today's session and store it. Returns what happened: STORED, ALREADY STORED or NO SESSION; RuntimeError when too few stocks could be read."""
    found, failed, empty, blank = {}, 0, 0, 0
    for name, key in keys.items():
        try:
            bars = minutes(key)
        except PermissionError:
            raise
        except Exception as exc:
            log.warning("one stock's minutes were not read (%s)", type(exc).__name__)
            failed += 1
            continue
        if bars.empty:
            empty += 1
            continue
        day = past.day_table(bars, MINUTES)
        if day is None:
            continue
        before = UNKNOWN
        try:
            before = yesterday(key)
        except PermissionError:
            raise
        except Exception as exc:
            log.warning("one stock's yesterday was not read (%s)", type(exc).__name__)
        blank += any(np.isnan(before))
        found[name] = day_trades(day, before, name, today)
    if empty == len(keys):
        return "NO SESSION"
    log.info("%s stocks traded, %s not read, %s without minutes, of %s", len(found), failed, empty, len(keys))
    if len(found) < MIN_SHARE * len(keys):
        raise RuntimeError("too few stocks had a usable day: nothing is stored")
    if blank > (1.0 - MIN_SHARE) * len(found):
        raise RuntimeError("too few of yesterday's prices: nothing is stored")
    with repo.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (LANE, VERSION, today, json.dumps(day_row(found, today)), json.dumps([len(found), len(keys)]), now))
            stored = cur.rowcount
        conn.commit()
    return "STORED" if stored else "ALREADY STORED"


def asked(read: Callable[[], pd.DataFrame], *, sleep: Callable[[float], None] = time.sleep) -> pd.DataFrame:
    """One provider request, one second after the last; a failed one is asked twice more, a rejected token never."""
    for attempt in range(TRIES):
        sleep(past.WAIT if attempt else past.PAUSE)
        try:
            return read()
        except PermissionError:
            raise
        except Exception:
            if attempt == TRIES - 1:
                raise
    raise AssertionError("unreachable")


def last_session(daily: pd.DataFrame, today: dt.date) -> Yesterday:
    """The newest daily bar before today: close, high, low; UNKNOWN when there is none in the ten days before."""
    bars = daily_index(daily) if len(daily) else daily
    bars = bars[bars.index < pd.Timestamp(today)] if len(bars) else bars
    if not len(bars) or bars.index[-1] < pd.Timestamp(today) - pd.Timedelta(days=10):
        return UNKNOWN
    return tuple(float(bars[n].iloc[-1]) for n in ("Close", "High", "Low"))          # type: ignore[return-value]


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--study", action="store_true", help="the first look, 2024 and 2025: once")
    which.add_argument("--confirm", action="store_true", help="2026, only for a CANDIDATE")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import requests
    try:
        repo, now = fl.Db(url), dt.datetime.now(iv.IST)
        keys = past.stock_keys(repo, now.date())
        if args.study or args.confirm:
            out = study(keys, lambda key, a, b: past.fetch(token, key, a, b, get=requests.get), *(past.CONFIRM if args.confirm else (past.FIRST, past.LAST)))
            print(json.dumps(out, sort_keys=True))
            return 0 if "look" in out else 1
        if now.time() < orb.CLOSE:
            log.info("no finished session today: nothing to do")
            return 0
        with repo.connect() as conn:
            if conn.execute(STORED_SQL, (LANE, VERSION, now.date())).fetchone():
                log.info("ALREADY STORED")
                return 0

        log.info("%s", run_day(repo, keys, lambda key: asked(lambda: orb.fetch_minutes(None, token, key, now.date(), now=dt.datetime.now(iv.IST))),
                               lambda key: last_session(asked(lambda: fetch_daily_candles(requests, token, key, 30, today=now.date())), now.date()), now.date(), now))
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

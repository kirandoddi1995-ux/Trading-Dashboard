"""PREREG27: the thirteen models of PREREG8 and the coin, paper-traded WHILE the market is open at the prices of the order book, and an account that moves its money by itself to what has worked. Rules fixed in PREREG27_LIVE_PAPER_2026-12-28.md.

Pretend money only: this file can read prices and write its own two tables; it knows no way to place an order.
Once a minute it asks Upstox twice: for the last finished one-minute candle and for the order book of all F&O stocks. The signals are those of `paper_models`, asked at every finished five-minute candle.
Failure model (written before the code):
- A signal seen late must not be traded as if it had been seen in time: only the signal of the candle that has just finished is taken; an older one is missed for good, also after a restart.
- A price nobody would give: a purchase takes the sellers' orders, a sale the buyers' (`fill`); without them there is no trade, and a trade that cannot be left waits for the next minute.
- A stop is seen up to a minute late: it is left at the book of that moment, worse or better than the stop, as a person would. A target counts only when the price went THROUGH it, then at the target.
- Minutes that were not read, or a stock without its opening minute (29 December: 49 stocks, the run began before 9:15 and nothing had failed): a stock with such holes (`Session.holes`) is read again, one request, at most once in AGAIN. That is done after the minute's work and for at most SPEND, so that it never costs the next minute (`repair`). A stock with more than `past.MISSING` missing minutes has no signals that day.
- The run ends in the middle of the day (GitHub allows six hours): it leaves by itself after LONGEST; the next one, already waiting, reads the open trades from the table and goes on.
- Two runs at once: the workflow lets one run at a time.
- A day that began late or was half read is stored with its counts and does not count (`COUNTS`).
- The self-changing account may use finished days only: its weights of a day are worked out from the days before it.
- PREREG39's model (`careful_model`) uses the same minutes with an account of its own: it raises nothing, is asked after this file's trades, and no rule or figure here reads it.
- The pages want the day in quarter hours (`day_minutes`): written at most once a quarter, after the trades, and whatever goes wrong there is only a line in the log. No rule reads it.
- The public log gets counts, never a price, a stock or a result.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import alert_rule_study as past
import day_minutes
import intraday_view as iv
import market_home as mh
import momentum_paper as fees
import opening_range as orb
import paper_models as pm
import ranked_lists as rl
from daily_candles import fetch_daily_candles
from nifty_session_calendar import cash_session

log = logging.getLogger("live_paper")

VERSION, LANE, START = "live-paper-v1", "models", dt.date(2026, 12, 29)          # 28 December is a trial and never counts
MINUTE_URL = "https://api.upstox.com/v3/market-quote/ohlc"
VALUE, SMALL = 200_000.0, 30_000.0                                       # rupees a trade; a stock whose one share costs more than SMALL is left out: rounding would decide
STT, STAMP = 0.00025, 0.00003                                             # sold and bought within the day
OUT, LAST_SIGNAL, END = pm.OUT, (pm.UNTIL + 1) * pm.FIVE, pm.OUT + 5          # minutes after 9:15: everything is left from OUT on, and nothing is tried after END
EVERY, OFFSET, GAPS, MAX_FAILED = 60.0, 5.0, 2, 10                       # a round begins OFFSET seconds after the full minute, so its candle is finished
LONGEST = dt.timedelta(minutes=335)                                       # begun by 9:05 it lasts past the last entry; the next run then only has to leave what is open
LAST_TRIES = dt.timedelta(minutes=5)                                      # longer, while trades are not written yet: the next run knows only what is in the table
AGAIN = dt.timedelta(minutes=15)                                          # between two readings of one stock: the provider allows about 2,000 requests in 30 minutes
SPEND = dt.timedelta(seconds=20)                                          # of each minute for reading stocks again: with one last request that times out after 30 seconds the next minute is still met
FAST = 0.25                                                               # seconds between the single requests of a catch-up: 240 a minute, half of what is allowed
EXITS, SIDES = ("stop", "hold"), ("all", "with")
COUNTS, WHOLE, LEFT = 0.8, 0.9, 0.01                                      # of the stocks with a usable day; of the day's five-minute candles that were looked at; at most this part of the trades found nobody at the end
DAY = "day"                                                               # the row of the day's counts beside the models' rows
MARKS = (60, 120, 180, 240, 300, OUT)                                     # 10:15, then every hour, and the end: where the market is described
ETA = 0.5                                                                 # how fast the account follows, per percent
Bar = tuple[float, float, float, float, float]
LIVE_SQL = "SELECT model, trades FROM quant_app.live_paper WHERE trade_date = %s"
KEEP_SQL = """INSERT INTO quant_app.live_paper (trade_date, model, trades) VALUES (%s, %s, %s::jsonb)
ON CONFLICT (trade_date, model) DO UPDATE SET trades = excluded.trades, updated_at = clock_timestamp()"""
DAYS_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date < %s ORDER BY list_date"


class NoTrading(RuntimeError):
    """The run cannot go on; the message is safe to print."""


def minute_of(at: dt.datetime) -> int:
    """Minutes since 9:15 of that day."""
    local = at.astimezone(iv.IST)
    return local.hour * 60 + local.minute - 555


def one_bar(raw: Any, day: dt.date) -> tuple[int, Bar] | None:
    """(minute, open, high, low, close, volume) of one candle of the provider, None when it is not of this session or not a candle."""
    try:
        at = dt.datetime.fromtimestamp(int(raw["ts"]) / 1000.0, iv.IST)
        bar = tuple(float(raw[n]) for n in ("open", "high", "low", "close", "volume"))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    minute = minute_of(at)
    if at.date() != day or not 0 <= minute < 375 or not all(map(math.isfinite, bar)) or min(bar[:4]) <= 0 or bar[4] < 0 or not bar[2] <= min(bar[0], bar[3]) <= max(bar[0], bar[3]) <= bar[1]:
        return None
    return minute, bar          # type: ignore[return-value]


def last_minutes(token: str, keys: Mapping[str, str], day: dt.date, before: int, *, session: Any = None) -> dict[str, dict[int, Bar]]:
    """{stock: its newest one-minute candles that began before minute `before`}, in one request: the finished one and, for a stock without a trade since, also the running one. OSError when it fails."""
    class Minutes:
        """Adds the interval to the shared quote request."""
        @staticmethod
        def get(url: str, *, params: Mapping[str, str], **kwargs: Any) -> Any:
            """The same request for one-minute candles."""
            import requests
            return (session or requests).get(url, params={**params, "interval": "I1"}, **kwargs)
    _, payload, error = mh.quote_request(MINUTE_URL, token, keys.values(), session=Minutes)
    if error == "AUTH_REQUIRED":
        raise PermissionError("Upstox rejected the token")
    data = payload.get("data") if isinstance(payload, dict) and not error else None
    if not isinstance(data, dict):
        raise OSError(error or "BAD_ANSWER")
    by_key = {q.get("instrument_token"): q for q in data.values() if isinstance(q, dict)}
    out: dict[str, dict[int, Bar]] = {}
    for stock, key in keys.items():
        read = [one_bar((by_key.get(key) or {}).get(which), day) for which in ("prev_ohlc", "live_ohlc")]
        if new := {bar[0]: bar[1] for bar in read if bar is not None and bar[0] < before}:
            out[stock] = new
    return out


def day_so_far(bars: Mapping[int, Bar], minutes: int) -> pd.DataFrame | None:
    """The first `minutes` minutes as `paper_models.candles` wants them; None when the stock's day is not usable (`past.day_table`)."""
    if not bars:
        return None
    start = pd.Timestamp("2000-01-03 09:15")
    seen = sorted(m for m in bars if m < minutes)
    if not seen:
        return None
    frame = pd.DataFrame([bars[m] for m in seen], columns=["Open", "High", "Low", "Close", "Volume"], index=[start + pd.Timedelta(minutes=m) for m in seen])
    return past.day_table(frame, minutes)


def fill(quote: Mapping[str, Any] | None, shares: int, buying: bool) -> float | None:
    """The average price of `shares` now, level by level, the last seen price for what is not visible; None without a side."""
    try:
        levels = [(float(x["price"]), float(x["quantity"])) for x in quote["depth"]["sell" if buying else "buy"]]          # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return None
    levels = sorted((x for x in levels if x[0] > 0 and x[1] > 0), reverse=not buying)
    if not levels or shares <= 0:
        return None
    paid, left = 0.0, float(shares)
    for price, quantity in levels:
        take = min(quantity, left)
        paid, left = paid + take * price, left - take
    return (paid + left * levels[-1][0]) / shares


def result(trade: Mapping[str, Any], leave: float) -> float:
    """What a trade earned in % of its value, after taxes, charges and broker of a day trade; the spread is in the prices already."""
    entry, shares, side = trade["entry"], trade["shares"], trade["side"]
    bought, sold = (entry, leave) if side > 0 else (leave, entry)
    turnover = (bought + sold) * shares
    exchange = turnover * (fees.EXCHANGE + fees.SEBI)
    costs = sold * shares * STT + bought * shares * STAMP + exchange + 2 * fees.DEFAULT_BROKERAGE + fees.GST * (exchange + 2 * fees.DEFAULT_BROKERAGE)
    return ((leave - entry) * side * shares - costs) / (entry * shares) * 100.0


def first_hit(trade: Mapping[str, Any], bars: Mapping[int, Bar]) -> str | None:
    """"stop" or "target", whichever the minutes since the entry reached first, None for neither. A minute with both is the stop; after a gap several minutes are looked at in their order."""
    side = trade["side"]
    for minute in sorted(m for m in bars if trade["in"] <= m < OUT):
        _, high, low, _, _ = bars[minute]
        worst, best = (low, high) if side > 0 else (high, low)
        if (worst - trade["stop"]) * side <= 0:
            return "stop"
        if (best - trade["target"]) * side > 0:
            return "target"
    return None


def direction(quotes: Mapping[str, Mapping[str, Any]], first: Mapping[str, float]) -> int:
    """Where the middle stock stands against its open: 1, -1, or 0 when it cannot be said."""
    moved = [float(q["last_price"]) / first[s] - 1.0 for s, q in quotes.items() if s in first and isinstance(q.get("last_price"), (int, float)) and q["last_price"] > 0]
    middle = float(np.median(moved)) if len(moved) >= 50 else 0.0
    return (middle > 0) - (middle < 0)


class Session:
    """One day of trading on paper. `trades`: {model: [trade]}; a trade is {"s" stock, "side", "in" minute, "entry", "shares", "stop", "target", "with" the market?, then "out", "exit", "why" and, from 15:10, "last"}."""

    def __init__(self, day: dt.date, keys: Mapping[str, str], yesterday: Mapping[str, pm.Yesterday], trades: Mapping[str, Sequence[dict[str, Any]]] | None = None) -> None:
        """A new day, or one that goes on with what is stored."""
        self.day, self.keys, self.yesterday = day, dict(keys), dict(yesterday)
        self.bars: dict[str, dict[int, Bar]] = {s: {} for s in keys}
        self.trades: dict[str, list[dict[str, Any]]] = {m: [dict(t) for t in (trades or {}).get(m, ())] for m in pm.MODELS}
        self.taken = {(m, t["s"]) for m, ts in self.trades.items() for t in ts}          # a model trades a stock once a day
        self.orders: list[dict[str, Any]] = []
        self.done_candle = -1
        self.count: Counter[str] = Counter({k: v for t in (trades or {}).get(DAY, ()) for k, v in t.items()})          # an earlier run of the day

    def learn(self, found: Mapping[str, Mapping[int, Bar]], now_minute: int) -> None:
        """Keep the newest candles; count the stocks whose last minute is among them."""
        for stock, bars in found.items():
            self.bars[stock] |= bars
        self.count["minutes"] += 1
        self.count["fresh"] += sum(now_minute - 1 in bars for bars in found.values())

    def holes(self, now_minute: int) -> list[str]:
        """The stocks to read again: without a traded opening minute, or with more than GAPS of the finished minutes missing."""
        return [s for s, b in self.bars.items() if 0 not in b or b[0][4] <= 0 or now_minute - sum(m < now_minute for m in b) > GAPS]

    def look(self, now_minute: int) -> None:
        """At the end of a five-minute candle: every signal of that very candle becomes an order for the next minute."""
        candle = now_minute // pm.FIVE - 1
        if candle <= self.done_candle or not pm.FROM <= candle <= pm.UNTIL or now_minute % pm.FIVE:
            return
        self.done_candle, minutes, usable = candle, now_minute, 0
        for stock, bars in self.bars.items():
            day = day_so_far(bars, minutes)
            if day is None:
                continue
            usable += 1
            k = pm.candles(day)
            for model, (at, side) in pm.signals(k, self.yesterday.get(stock, pm.UNKNOWN), pm._seed(self.day, stock)).items():
                if at == candle and (model, stock) not in self.taken:
                    risk = float(np.clip(pm.RISK * np.mean(k["H"] - k["L"]) / k["C"][at], pm.RISK_MIN, pm.RISK_MAX))
                    self.orders.append({"model": model, "s": stock, "side": side, "risk": risk, "for": now_minute + 1})
        self.count["candles"] += 1
        self.count["usable"] += usable

    def begin(self, now_minute: int, quotes: Mapping[str, Mapping[str, Any]]) -> set[str]:
        """Fill the orders of this minute at the book; one that is a minute or more too late is dropped. The models that changed."""
        first = {s: b[0][0] for s, b in self.bars.items() if 0 in b}
        market, changed, due = direction(quotes, first), set(), self.orders
        self.orders = [o for o in due if o["for"] > now_minute]
        for o in due:
            if o["for"] > now_minute:
                continue
            self.taken.add((o["model"], o["s"]))
            quote = quotes.get(o["s"])
            last = float(quote["last_price"]) if quote and isinstance(quote.get("last_price"), (int, float)) and quote["last_price"] > 0 else None
            shares = int(VALUE // last) if last and last <= SMALL else 0
            entry = fill(quote, shares, o["side"] > 0) if o["for"] == now_minute and shares else None
            if entry is None:
                self.count["no_fill"] += 1
                continue
            self.trades[o["model"]].append({"s": o["s"], "side": o["side"], "in": now_minute, "entry": round(entry, 4), "shares": shares, "stop": round(entry * (1 - o["side"] * o["risk"]), 4),
                                            "target": round(entry * (1 + o["side"] * pm.REWARD * o["risk"]), 4), "with": market == o["side"]})
            changed.add(o["model"])
        return changed

    def leave(self, now_minute: int, quotes: Mapping[str, Mapping[str, Any]]) -> set[str]:
        """Leave what has reached its stop or gone through its target since the entry, and everything from 15:10 on. The models that changed."""
        changed = set()
        for model, trades in self.trades.items():
            for t in trades:
                if "last" in t:
                    continue
                side, over = t["side"], now_minute >= OUT
                now = fill(quotes.get(t["s"]), t["shares"], side < 0)
                if "out" not in t:
                    hit = first_hit(t, self.bars[t["s"]])
                    price, why = (now, "stop") if hit == "stop" else (t["target"], "target") if hit else (now, "15:10") if over else (None, "")
                    if price is not None:
                        t |= {"out": now_minute, "exit": round(price, 4), "why": why}
                        changed.add(model)
                if over and now is not None and "out" in t:
                    t["last"] = round(now, 4)          # what holding on to 15:10 gave
                    changed.add(model)
        return changed

    def open_at_the_end(self) -> int:
        """Trades that found nobody at the end."""
        return sum("last" not in t for ts in self.trades.values() for t in ts)


def market(bars: Mapping[str, Mapping[int, Bar]]) -> dict[str, Any]:
    """How the market moved, for the day's observation in words; describes, decides nothing. "at": [minute, the middle stock's move since the open in %, how many stand above it, of how many] at every MARK; "range": the middle stock's way from its low to its high in %."""
    whole = {s: b for s, b in bars.items() if 0 in b}
    out: dict[str, Any] = {"at": [], "range": None}
    for mark in MARKS:
        seen = [(b[0][0], next((b[m][3] for m in range(mark - 1, mark - 1 - pm.FIVE, -1) if m in b), None)) for b in whole.values()]
        moved = [(last / first - 1.0) * 100.0 for first, last in seen if last is not None]
        if len(moved) >= 50:
            out["at"].append([mark, round(float(np.median(moved)), 3), sum(x > 0 for x in moved), len(moved)])
    if out["at"] and out["at"][-1][0] == OUT:
        out["range"] = round(float(np.median([(max(x[1] for m, x in b.items() if m < OUT) - min(x[2] for m, x in b.items() if m < OUT)) / b[0][0] * 100.0 for b in whole.values()])), 3)
    return out


def variants() -> list[str]:
    """What is compared every day: each model with two exits, on all its signals or only on those that go with the market."""
    return [f"{m}|{e}|{f}" for m in pm.RULES for e in EXITS for f in SIDES]


def day_rows(trades: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """One row a variant, the coin's four included: trades, winners, mean result in % after costs (None under `paper_models.MIN_TRADES`)."""
    rows = []
    for name in [*variants(), *(f"coin|{e}|{f}" for e in EXITS for f in SIDES)]:
        model, leaving, which = name.split("|")
        mine = [t for t in trades.get(model, ()) if "last" in t and (which == "all" or t["with"])]
        got = [result(t, t["exit"] if leaving == "stop" else t["last"]) for t in mine]
        rows.append({"v": name, "trades": len(got), "won": sum(g > 0 for g in got), "result": round(float(np.mean(got)), 4) if len(got) >= pm.MIN_TRADES else None})
    return rows


def weights(days: Sequence[Mapping[str, float | None]]) -> dict[str, float]:
    """The self-changing account: how its money is split today, from the finished days before. Every variant and "cash" begin equal; each day multiplies a part by exp(ETA x its result in %), cash earns nothing. A day without a result leaves a part as it is."""
    names = [*variants(), "cash"]
    total = {n: ETA * sum(d.get(n) or 0.0 for d in days) for n in names}
    top = max(total.values())
    raw = {n: math.exp(v - top) for n, v in total.items()}
    whole = sum(raw.values())
    return {n: v / whole for n, v in raw.items()}


def learner(share: Mapping[str, float], today: Mapping[str, float | None]) -> float:
    """What the self-changing account earned today, in % of its money."""
    return sum(part * (today.get(name) or 0.0) for name, part in share.items())


def finished(repo: Any, before: dt.date) -> list[dict[str, float | None]]:
    """{variant: result} of every counted day before `before`, oldest first."""
    with repo.connect() as conn:
        rows = conn.execute(DAYS_SQL, (LANE, VERSION, before)).fetchall()
    return [{m["v"]: m["result"] for m in members if "v" in m} for day, members, stats in rows if day >= START and stats and stats[0].get("counts")]


def _write(cur: Any, session: Session, models: Sequence[str]) -> None:
    """The rows of these models and of the day's counts."""
    for model in models:
        cur.execute(KEEP_SQL, (session.day, model, json.dumps(session.trades[model])))
    cur.execute(KEEP_SQL, (session.day, DAY, json.dumps([dict(session.count)])))


def keep(repo: Any, session: Session, models: Sequence[str]) -> None:
    """Write the changed models' trades, and how the day goes, for the page and for a run that takes over."""
    with repo.connect() as conn:
        with conn.cursor() as cur:
            _write(cur, session, sorted(models))
        conn.commit()


def followed(session: Session, stocks: int) -> bool:
    """Whether enough candles were looked at, on average with enough usable stocks."""
    return session.count["candles"] >= WHOLE * (pm.UNTIL - pm.FROM + 1) and session.count["usable"] / max(1, session.count["candles"]) >= COUNTS * stocks


def close_day(repo: Any, session: Session, now: dt.datetime, stocks: int) -> str:
    """Store the day's figures once, together with every trade as it ended, so that a trade that could not be written before is never missing beside a stored day: every variant, the account that changes itself, and whether the day counts."""
    rows = day_rows(session.trades)
    today = {r["v"]: r["result"] for r in rows}
    share = weights(finished(repo, session.day))
    usable = session.count["usable"] / max(1, session.count["candles"])
    made, left = sum(len(t) for t in session.trades.values()), session.open_at_the_end()
    stats = {"counts": bool(session.day >= START and followed(session, stocks) and left <= LEFT * made), "stocks": stocks, "usable": round(usable, 1), "candles": session.count["candles"], "no_fill": session.count["no_fill"], "trades": made, "left_open": left,
             "learner": round(learner(share, today), 4), "weights": {n: round(w, 5) for n, w in share.items()}, "market": market(session.bars)}
    with repo.connect() as conn:
        with conn.cursor() as cur:
            _write(cur, session, pm.MODELS)
            cur.execute(rl.INSERT_SQL, (LANE, VERSION, session.day, json.dumps(rows), json.dumps([stats]), now))
            stored = cur.rowcount
        conn.commit()
    return "STORED" if stored else "ALREADY STORED"


def repair(session: Session, here: int, asked: dict[str, dt.datetime], catch_up: Callable[[Sequence[str]], None], clock: Callable[[], dt.datetime]) -> None:
    """Read stocks with holes again until SPEND is used; the rest follows in the next minute. `asked`: when each was read again last, also when it failed, so that one bad stock does not hold up the others."""
    if not pm.FIVE <= here < LAST_SIGNAL:
        return
    until = clock() + SPEND
    for stock in session.holes(here):
        now = clock()
        if now >= until:
            return
        if stock not in asked or now - asked[stock] >= AGAIN:
            asked[stock] = now
            catch_up([stock])
            session.count["read again"] += 1


def run(session: Session, *, minutes: Callable[[int], Mapping[str, Mapping[int, Bar]]], books: Callable[[], Mapping[str, Any]], catch_up: Callable[[Sequence[str]], None], save: Callable[[set[str]], None], clock: Callable[[], dt.datetime], sleep: Callable[[float], None], desk: Any = None) -> bool:
    """`desk`: PREREG39's account, asked after the trades of this one. Trade until everything is left after 15:10 (True) or until the run has to make room for the next one (False). NoTrading when the provider stays away."""
    begun, failed = clock(), 0
    asked: dict[str, dt.datetime] = {}
    unsaved: set[str] = set()
    while True:
        now = clock()
        wait = EVERY - (now.second + now.microsecond / 1e6) + OFFSET
        sleep(wait if wait <= EVERY else wait - EVERY)          # to OFFSET seconds after the next full minute, or this one
        now = clock()
        here = minute_of(now)
        if here < 1:
            continue
        if here >= END:
            return True
        if now - begun >= LONGEST + (LAST_TRIES if unsaved else dt.timedelta()):
            return False
        try:
            session.learn(minutes(here), here)
            answer = books()
            if "error" in answer:
                raise PermissionError("Upstox rejected the token") if answer["error"] == "AUTH_REQUIRED" else OSError(answer["error"])
            failed, here = 0, minute_of(clock())          # a slow answer: an order whose minute is over is not filled
        except PermissionError as exc:
            raise NoTrading("Upstox rejected the token") from exc
        except Exception as exc:
            failed += 1
            session.count["unread"] += 1
            log.warning("a minute was not read (%s)", type(exc).__name__)
            if failed >= MAX_FAILED:
                raise NoTrading(f"{failed} minutes one after the other were not read") from exc
            continue
        unsaved |= session.begin(here, answer["quotes"]) | session.leave(here, answer["quotes"])
        session.look(here)
        if desk is not None:
            desk.minute(here, session.bars, answer["quotes"])
        if unsaved or here % pm.FIVE == 0 or (desk is not None and desk.unsaved()):          # the page sees that it runs, also when nothing happens
            try:
                save(unsaved)
                unsaved = set()
            except Exception as exc:          # kept and written with the next minute
                log.warning("the trades were not written (%s)", type(exc).__name__)
                session.count["unsaved"] += 1
        repair(session, here, asked, catch_up, clock)
        if here >= OUT and not session.open_at_the_end() and not unsaved and not (desk is not None and desk.is_open()):
            return True


def open_today(now: dt.datetime) -> bool:
    """Whether there is a regular session in which something can still be entered or left. NoTrading in a year whose holidays were not reviewed."""
    try:
        kind = cash_session(now.date())["kind"]
    except ValueError as exc:
        raise NoTrading(f"the holiday calendar does not cover {now.year}") from exc
    return kind == "REGULAR" and minute_of(now) < END - 3          # reading the day takes two minutes, and one round must follow


def main(argv: Sequence[str] | None = None) -> int:
    """CLI, no options. Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN. 0: traded, made room, or nothing to do; 1: broke off; 2: not set up."""
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import careful_model
    import fundamental_load as fl
    import nse_industry
    import requests

    def clock() -> dt.datetime:
        """Now, in IST."""
        return dt.datetime.now(iv.IST)

    def single(read: Callable[[str], Any], keys: Mapping[str, str], tries: int = 2) -> dict[str, Any]:
        """One request a stock, a quarter of a second apart; what fails `tries` times is left out."""
        out = {}
        for stock, key in keys.items():
            for _ in range(tries):
                time.sleep(FAST)
                try:
                    out[stock] = read(key)
                    break
                except PermissionError:
                    raise
                except Exception as exc:
                    log.warning("one stock was not read (%s)", type(exc).__name__)
        return out
    try:
        if not open_today(clock()):
            log.info("nothing to trade: no regular session, or it is past 15:12")
            return 0
        repo, day = fl.Db(url), clock().date()
        with repo.connect() as conn:
            if conn.execute(pm.STORED_SQL, (LANE, VERSION, day)).fetchone():
                log.info("the day is stored already")
                return 0
            stored = {m: t for m, t in conn.execute(LIVE_SQL, (day,)).fetchall()}
        keys = past.stock_keys(repo, day)
        late = minute_of(clock()) > LAST_SIGNAL          # nothing is entered any more: only what is open has to be left, and soon

        def before(key: str) -> tuple[pm.Yesterday, float | None]:
            """Yesterday's prices, and the stock's usual day for PREREG39, from one request."""
            daily = fetch_daily_candles(requests, token, key, 30, today=day)
            return pm.last_session(daily, day), careful_model.usual_day(daily, day)
        known = {} if late else single(before, keys)
        yesterday = {s: x[0] for s, x in known.items()}
        session = Session(day, keys, yesterday, stored)
        desk = careful_model.Desk(day, {s: x[1] for s, x in known.items()}, {s: x[0][0] for s, x in known.items()}, {s: m["industry"] for s, m in nse_industry.members().items()}, stored.get(careful_model.MODEL))

        def catch_up(stocks: Sequence[str], tries: int = 1) -> None:
            """Every finished minute of the day so far of these stocks."""
            for stock, bars in single(lambda key: orb.fetch_minutes(None, token, key, day, now=clock()), {s: keys[s] for s in stocks}, tries).items():
                session.bars[stock] |= {(at.hour * 60 + at.minute - 555): tuple(map(float, row)) for at, row in zip(bars.index, bars[["Open", "High", "Low", "Close", "Volume"]].to_numpy(), strict=True)}          # type: ignore[misc]
        if minute_of(clock()) > 0:
            catch_up(list(keys), tries=2)
        shared = [-1]          # the last quarter hour that was given to the pages

        def save(models: set[str]) -> None:
            """The trades first, then the quarter hours for the pages."""
            keep(repo, session, sorted(models))
            desk.store(repo)
            if (quarter := minute_of(clock()) // day_minutes.QUARTER) > shared[0]:
                shared[0] = quarter
                day_minutes.store(repo, day, session.bars, quarter * day_minutes.QUARTER)
        over = run(session, minutes=lambda before: last_minutes(token, keys, day, before), books=lambda: iv.fetch(token, keys), catch_up=catch_up, save=save, clock=clock, sleep=time.sleep, desk=desk)
        desk.store(repo)
        if not over:
            log.info("making room for the next run")
            return 0
        log.info("careful model: %s", desk.close(repo, clock(), followed(session, len(keys))))          # first: once the day below is stored no later run comes here again
        log.info("%s, %s", close_day(repo, session, clock(), len(keys)), json.dumps(dict(session.count), sort_keys=True))
    except NoTrading as exc:
        log.error("broke off: %s", exc)
        return 1
    except Exception as exc:          # a driver's text could carry the address
        log.error("broke off: %s", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

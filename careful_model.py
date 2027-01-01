"""PREREG39: the careful model. A break of the first 15 minutes that the next candle and the sector confirm, sized by risk, in a pretend account of its own. Rules fixed in PREREG39_CAREFUL_MODEL_2026-12-30.md. The same file on both branches.

The first part holds the rules, pure; `careful_lab.py` asks the same functions about past years. `Desk` trades them live inside `live_paper.py`'s run. Pretend money: no way to place an order.
Failure model (written before the code):
- PREREG27's count must never suffer: nothing of `Desk` that `live_paper` calls raises; it reads that run's candles and writes only rows of its own.
- A confirmation seen late is not traded: only the candle that has just finished may confirm, also after a restart.
- A run that takes over must know the open trades and the day's losses: both are stored with the trades, in the minute they are made.
- Unknown is no: without 15 sessions, yesterday's close, three other stocks of the sector or both sides of the order book there is no trade.
- A stop nobody takes: the trade stays open and is tried again each minute; a day with a trade left open does not count.
- The public log gets the kind of an error, never a price, a stock or a result.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import live_paper as lp
import paper_models as pm
import ranked_lists as rl
from daily_candles import daily_index

log = logging.getLogger("careful_model")
VERSION, MODEL, START = "prereg39-v1", "careful", dt.date(2027, 1, 5)
CAPITAL, RISK, PART, SLOTS, DAY_LOSS = 1_000_000.0, 0.0025, 0.25, 4, 0.0075          # rupees; the rest are parts of it
RESERVE, CHANCE = 0.0020, 0.75          # cost kept in the size of a trade; least chance of earning the cost back
SESSIONS, OF_DAY, STOP = 15, 0.35, (0.005, 0.02)
AWAY, OTHERS, UNTIL = 0.05, 3, 44          # candle 44 closes at 13:00
SWING, SESSION = 1.596, 375          # a driftless price's mean range is 1.596 standard deviations
Trade = dict[str, Any]


# ---------------------------------------------------------------- the rules
def confirmed(k: Mapping[str, np.ndarray], bar: bool = True) -> tuple[int, int] | None:
    """(candle, side) of the day's first confirmed break; with `bar` False of the first break itself (described only). Closed candles only."""
    best: tuple[int, int] | None = None
    for side, x in ((1, k), (-1, pm._mirror(k))):
        o, h, l, c = (x[n] for n in "OHLC")
        top = h[:pm.RANGE].max()
        broke = (c > top) & (pm._back(c, 1) <= top)
        good = (pm._back(broke.astype(float), 1) == 1.0) & (c > pm._back(h, 1)) & (c > o) & (c >= (h + l) / 2.0) if bar else broke
        n = np.arange(len(c))
        at = np.flatnonzero(good & (n >= pm.FROM) & (n <= UNTIL))
        if len(at) and (best is None or at[0] < best[0]):
            best = int(at[0]), side
    return best


def usual_of(ranges: Sequence[float]) -> float | None:
    """The usual day from (high - low) / close of the sessions before today, oldest first; None with fewer than SESSIONS."""
    last = np.asarray(ranges[-SESSIONS:], dtype=float)
    return float(last.mean()) if len(last) == SESSIONS and np.isfinite(last).all() and last.mean() > 0 else None


def usual_day(daily: pd.DataFrame, today: dt.date) -> float | None:
    """`usual_of` from daily bars; None when anything about them is not as expected."""
    try:
        bars = daily_index(daily)
        bars = bars[bars.index < pd.Timestamp(today)]
        return usual_of(((bars["High"] - bars["Low"]) / bars["Close"]).tolist())
    except Exception as exc:          # noqa: BLE001 - an extra: PREREG27 reads the same bars and must go on
        log.warning("a usual day was not worked out (%s)", type(exc).__name__)
        return None


def stop_of(usual: float) -> float:
    """The stop's distance, a part of the price."""
    return min(max(OF_DAY * usual, STOP[0]), STOP[1])


def earns_back(cost: float, stop: float, usual: float, minutes: int) -> float:
    """The chance that a price without drift goes `cost` one way before `stop` the other way and within `minutes`. All distances as parts of the price."""
    if cost <= 0:
        return 1.0
    if minutes <= 0 or usual <= 0 or stop <= 0:
        return 0.0
    swing, both = usual / SWING * math.sqrt(minutes / SESSION) * math.sqrt(2.0), cost + stop
    return sum(math.erfc((cost + 2 * n * both) / swing) - math.erfc((cost + 2 * stop + 2 * n * both) / swing) for n in range(200))


def with_sector(stock: str, side: int, moves: Mapping[str, float], sectors: Mapping[str, str]) -> bool:
    """Whether the middle one of the other stocks of its industry stands on the trade's side, and further that way than the middle stock."""
    mine = sectors.get(stock)
    others = [m for s, m in moves.items() if mine and s != stock and sectors.get(s) == mine]
    if len(others) < OTHERS:
        return False
    middle = float(np.median(others))
    return middle * side > 0 and (middle - float(np.median(list(moves.values())))) * side > 0


def shares_of(price: float, stop: float, by_risk: bool = True) -> int:
    """How many shares: a stop costs RISK of the account, and never more than PART of it stands in one stock."""
    most = CAPITAL * PART
    return int((min(CAPITAL * RISK / (stop + RESERVE), most) if by_risk else most) // price)


def near_limit(price: float, before: float | None) -> bool:
    """Too far from yesterday's close, or that close is unknown."""
    return before is None or not before > 0 or abs(price / before - 1.0) >= AWAY


def turn(day: dt.date, stock: str) -> int:
    """The order by lot of trades of the same minute."""
    return pm._seed(day, "careful", stock)


# ---------------------------------------------------------------- live
class Desk:
    """The model's day inside the live run. A trade: {"s", "side", "in", "entry", "shares", "stop", "cost" % at the entry, "chance", then "out", "exit", "why", "pct"}."""

    def __init__(self, day: dt.date, usual: Mapping[str, float | None], before: Mapping[str, float], sectors: Mapping[str, str], stored: Sequence[Mapping[str, Any]] | None = None) -> None:
        """A new day, or one that goes on with what is stored."""
        kept = dict(stored[0]) if stored else {}
        self.day, self.usual, self.before, self.sectors = day, dict(usual), dict(before), dict(sectors)
        self.trades: list[Trade] = [dict(t) for t in kept.get("trades", ())]
        self.count: Counter[str] = Counter(kept.get("count", {}))
        self.orders: list[tuple[int, str, int, float]] = []          # minute, stock, side, stop
        self.done = -1
        self.written = self._made()

    def minute(self, now: int, bars: Mapping[str, Mapping[int, lp.Bar]], quotes: Mapping[str, Mapping[str, Any]]) -> None:
        """One round: fill, leave, look. Raises nothing."""
        for step in (lambda: self._begin(now, quotes), lambda: self._leave(now, bars, quotes), lambda: self._look(now, bars)):          # a trade is left also when something else went wrong
            try:
                step()
            except Exception as exc:          # noqa: BLE001 - see the failure model
                self.count["errors"] += 1
                log.warning("the careful model missed a step (%s)", type(exc).__name__)

    def _made(self) -> tuple[int, int]:
        """(trades, those that were left)."""
        return len(self.trades), sum("out" in t for t in self.trades)

    def unsaved(self) -> bool:
        """Whether a trade was made or left since the day was last written."""
        return self._made() != self.written

    def is_open(self) -> bool:
        """Whether a trade still has to be left."""
        return any("out" not in t for t in self.trades)

    def lost(self) -> float:
        """What the finished trades made, a part of the account."""
        return sum(t["pct"] / 100.0 * t["entry"] * t["shares"] for t in self.trades if "out" in t) / CAPITAL

    def _look(self, now: int, bars: Mapping[str, Mapping[int, lp.Bar]]) -> None:
        """The candle that has just finished: each confirmation that passes the guards known now becomes an order for the next minute."""
        candle = now // pm.FIVE - 1
        if now % pm.FIVE or candle <= self.done or not pm.FROM <= candle <= UNTIL:
            return
        self.done = candle
        candles = {s: pm.candles(day) for s, b in bars.items() if (day := lp.day_so_far(b, now)) is not None}
        moves = {s: float(k["C"][candle] / k["O"][0] - 1.0) for s, k in candles.items()}
        for stock, k in candles.items():
            found = confirmed(k)
            if found is None or found[0] != candle:
                continue
            self.count["confirmed"] += 1
            side, usual = found[1], self.usual.get(stock)
            if usual is None or near_limit(float(k["C"][candle]), self.before.get(stock)):
                self.count["unknown or near a limit"] += 1
            elif not with_sector(stock, side, moves, self.sectors):
                self.count["sector against it"] += 1
            else:
                self.orders.append((now + 1, stock, side, stop_of(usual)))

    def _begin(self, now: int, quotes: Mapping[str, Mapping[str, Any]]) -> None:
        """Fill this minute's orders, in the order drawn by lot; one whose minute is over is dropped."""
        due = sorted((o for o in self.orders if o[0] <= now), key=lambda o: turn(self.day, o[1]))
        self.orders = [o for o in self.orders if o[0] > now]
        for at, stock, side, stop in due:
            quote = quotes.get(stock) or {}
            last = quote.get("last_price")
            shares = shares_of(float(last), stop) if at == now and isinstance(last, (int, float)) and last > 0 else 0
            entry, back = (lp.fill(quote, shares, buying) for buying in (side > 0, side < 0))
            if entry is None or back is None:
                self.count["no price"] += 1
                continue
            if sum("out" not in t for t in self.trades) >= SLOTS or self.lost() <= -DAY_LOSS:
                self.count["account full or stopped for the day"] += 1
                continue
            trade: Trade = {"s": stock, "side": side, "in": now, "entry": round(entry, 4), "shares": shares, "stop": round(entry * (1 - side * stop), 4)}
            cost = -lp.result(trade, back)
            chance = earns_back(cost / 100.0, stop, self.usual[stock] or 0.0, lp.OUT - now)
            if chance < CHANCE:
                self.count["cost too large"] += 1
                continue
            self.trades.append(trade | {"cost": round(cost, 4), "chance": round(chance, 3), "sector": self.sectors.get(stock)})

    def _leave(self, now: int, bars: Mapping[str, Mapping[int, lp.Bar]], quotes: Mapping[str, Mapping[str, Any]]) -> None:
        """Leave what has reached its stop, and everything from 15:10."""
        for t in self.trades:
            if "out" in t:
                continue
            hit = lp.first_hit(t | {"target": t["side"] * math.inf}, bars.get(t["s"], {}))          # no target: it is never reached
            if hit is None and now < lp.OUT:
                continue
            price = lp.fill(quotes.get(t["s"]), t["shares"], t["side"] < 0)
            if price is not None:
                t |= {"out": now, "exit": round(price, 4), "why": hit or "15:10", "pct": round(lp.result(t, price), 4)}

    def _row(self) -> str:
        """The day so far as stored."""
        return json.dumps([{"trades": self.trades, "count": dict(self.count)}])

    def store(self, repo: Any) -> bool:
        """Write the day so far, for the page and a run that takes over; False when it did not work. Raises nothing."""
        try:
            with repo.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(lp.KEEP_SQL, (self.day, MODEL, self._row()))
                conn.commit()
            self.written = self._made()
            return True
        except Exception as exc:          # noqa: BLE001 - see the failure model
            log.warning("the careful model was not written (%s)", type(exc).__name__)
            return False

    def close(self, repo: Any, now: dt.datetime, followed: bool) -> str:
        """Store the finished day once: its trades, and the account's result in %. `followed`: PREREG27's conditions of a followed day. Raises nothing."""
        self.store(repo)
        left = sum("out" not in t for t in self.trades)
        stats = {"counts": bool(self.day >= START and followed and not left and not self.count["errors"]), "result": round(self.lost() * 100.0, 4), "trades": len(self.trades), "left_open": left, "count": dict(self.count)}
        try:
            with repo.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(rl.INSERT_SQL, (lp.LANE, VERSION, self.day, json.dumps(self.trades), json.dumps([stats]), now))
                    stored = cur.rowcount
                conn.commit()
            return "STORED" if stored else "ALREADY STORED"
        except Exception as exc:          # noqa: BLE001 - see the failure model
            log.warning("the careful model's day was not stored (%s)", type(exc).__name__)
            return "NOT STORED"

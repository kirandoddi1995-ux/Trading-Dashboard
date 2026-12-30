"""The session in quarter hours, for the pages: each F&O stock's price at the end of every 15 minutes, its first quarter's high and low, and an estimate of the money that went in and out, minute by minute. No score, no forecast, no signal.
The same file on both branches; pure but for `store` and `read`. `live_paper.py` stores the running day (it has the candles anyway), `daily_diary.py` the whole day in the evening.

Failure model (written before the code):
- The paper trades must never suffer: `store` is asked after they are written, raises nothing, and is no part of any rule (PREREG27).
- A quarter without a trade keeps the price before it; before a stock's first trade there is none: None, not 0.
- A day that is missing between two others would join prices that do not follow each other: `figures` uses only days without a gap.
- A split overnight looks like a crash: the row before such a step is not used (`stock_facts.JUMP`).
- An RSI from a few values swings wildly: under LEAST values it is None.
- The money is an estimate: each minute's rupees count as bought or sold by where the minute closed between its low and high. Every share bought was also sold.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import stock_facts

log = logging.getLogger("day_minutes")
MODEL, QUARTER, LENGTH, CRORE = "quarter_hours", 15, 14, 1e7          # MODEL: the row's name in quant_app.live_paper
LEAST, DAYS = 3 * LENGTH, 12
MORNING, LATE = 4, 22          # quarters finished at 10:15 and at 14:45
KEEP_SQL = """INSERT INTO quant_app.live_paper (trade_date, model, trades) VALUES (%s, %s, %s::jsonb)
ON CONFLICT (trade_date, model) DO UPDATE SET trades = excluded.trades, updated_at = clock_timestamp()"""
READ_SQL = "SELECT trade_date, trades FROM quant_app.live_paper WHERE model = %s AND trade_date <= %s ORDER BY trade_date DESC LIMIT %s"
Bar = Sequence[float]          # open, high, low, close, volume


def flow(bars: Mapping[int, Bar], until: int) -> float:
    """Crore bought less sold, estimated, of the minutes before `until`."""
    total = 0.0
    for minute, (_, high, low, close, volume) in bars.items():
        if minute < until and high > low:
            total += (2.0 * close - high - low) / (high - low) * volume * (high + low + close) / 3.0
    return total / CRORE


def make(bars: Mapping[str, Mapping[int, Bar]], minutes: int) -> list[dict[str, Any]]:
    """One entry a stock with a trade: s, q (price at the end of each finished quarter), r (high and low of the first one, None when its opening minute is missing), f the estimated money. `minutes`: how many of the session are over."""
    quarters, out = min(minutes, 375) // QUARTER, []
    for stock, of in sorted(bars.items()):
        prices: list[float | None] = []
        for k in range(quarters):
            seen = [m for m in range(k * QUARTER, (k + 1) * QUARTER) if m in of]
            prices.append(round(float(of[seen[-1]][3]), 2) if seen else prices[-1] if prices else None)
        first = [of[m] for m in range(QUARTER) if m in of]
        if quarters and prices[-1] is not None:
            out.append({"s": stock, "q": prices, "r": [round(float(max(b[1] for b in first)), 2), round(float(min(b[2] for b in first)), 2)] if 0 in of else None, "f": round(flow(of, quarters * QUARTER), 2)})
    return out


def store(repo: Any, day: dt.date, bars: Mapping[str, Mapping[int, Bar]], minutes: int) -> bool:
    """Write the day so far; False, and a line in the log without a detail, when it did not work."""
    try:
        if not (rows := make(bars, minutes)):
            return False
        with repo.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(KEEP_SQL, (day, MODEL, json.dumps(rows)))
            conn.commit()
        return True
    except Exception as exc:          # noqa: BLE001 - an extra for the pages: nothing else may stop for it
        log.warning("the quarter hours were not written (%s)", type(exc).__name__)
        return False


def read(conn: Any, day: dt.date) -> dict[dt.date, dict[str, dict[str, Any]]]:
    """{session: {stock: its entry}} of the last DAYS stored sessions up to `day`, the newest first."""
    return {when: {m["s"]: m for m in rows} for when, rows in conn.execute(READ_SQL, (MODEL, day, DAYS)).fetchall()}


def rsi(values: Sequence[float]) -> float | None:
    """Wilder's RSI of the last value; None under LEAST values or without any move."""
    if len(values) < LEAST:
        return None
    gain = loss = 0.0
    for n, (a, b) in enumerate(zip(values, values[1:], strict=False), 1):
        part = 1.0 / min(n, LENGTH)          # a plain average until there are LENGTH moves
        gain, loss = gain + part * (max(b - a, 0.0) - gain), loss + part * (max(a - b, 0.0) - loss)
    return 100.0 * gain / (gain + loss) if gain + loss > 0 else None


def figures(stored: Mapping[dt.date, Mapping[str, Mapping[str, Any]]], day: dt.date, before: Callable[[dt.date], dt.date], price: Mapping[str, float]) -> dict[str, dict[str, Any]]:
    """{stock: {"rsi15", "rsi60", "from1015", "from1445" (% since then), "first" (high, low) of the first quarter once it is over, "money"}} for the stocks with a price, from today's quarters and the sessions just before."""
    out: dict[str, dict[str, Any]] = {}
    for stock, now in price.items():
        today = (stored.get(day) or {}).get(stock)
        begun = [] if today and len(today["q"]) >= 25 else [now]          # the running quarter; a finished day has none
        quarters, hours, when, later = begun, begun, day if today else before(day), now
        while entry := (stored.get(when) or {}).get(stock):
            prices = [p for p in entry["q"] if p is not None]
            if not stock_facts.JUMP[0] < later / prices[-1] < stock_facts.JUMP[1]:
                break
            full = [p for k, p in enumerate(entry["q"], 1) if p is not None and (k % 4 == 0 or k == 25)]          # hours end at 10:15, 11:15 ... and the last one at 15:30
            quarters, hours, later, when = prices + quarters, full + hours, prices[0], before(when)
        since = lambda k: (now / today["q"][k - 1] - 1.0) * 100.0 if today and len(today["q"]) >= k and today["q"][k - 1] else None          # noqa: B023, E731
        out[stock] = {"rsi15": rsi(quarters), "rsi60": rsi(hours), "from1015": since(MORNING), "from1445": since(LATE), "first": today["r"] if today else None, "money": today["f"] if today else None}
    return out


def reaches(stored: Mapping[dt.date, Mapping[str, Mapping[str, Any]]], day: dt.date) -> int:
    """How many minutes of `day` the stored quarters cover; 0 without any."""
    return max((len(m["q"]) for m in (stored.get(day) or {}).values()), default=0) * QUARTER

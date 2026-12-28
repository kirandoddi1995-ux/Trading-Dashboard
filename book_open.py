"""The order book of every F&O stock once a day, about five minutes after the open: who waits to buy and to sell, stored for a later test. No signal, no score, no order.

A test of it (does a side with more waiting orders win the rest of the day?) needs about 125 days and its own rules: PREREG26_ORDER_BOOK_AT_THE_OPEN_2026-12-28.md, written before any result of these days was looked at.
Runs as a step of intraday-ltp.yml, which Supabase starts every five minutes; it works once, between FROM and UNTIL, and does nothing in every other run.
Failure model (written before the code):
- Another time of the day is another book: outside the window nothing is read, and the time of the answer is stored. A day that was missed stays a gap.
- Two runs in the window: the first row stays.
- Yesterday's book on a slow morning: a stock whose last trade is not of today is left out.
- A stock locked at its limit has one empty side: stored with 0 there, that is what the book was.
- A half answer must not pass for a market: under LEAST of the stocks nothing is stored and the run fails.
- The orders of one moment can be put in and taken out at will: known, and for the test to show.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import sys
from collections.abc import Callable, Mapping
from typing import Any

FROM, UNTIL = dt.time(9, 19, 30), dt.time(9, 35)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LANE, VERSION, LEAST = "models", "book-open-v1", 0.8
STORED_SQL = "SELECT 1 FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date = %s"
log = logging.getLogger("book_open")


def in_window(now: dt.datetime) -> bool:
    """Is it the time of the day for this row?"""
    local = now.astimezone(IST)
    return local.weekday() < 5 and FROM <= local.time() <= UNTIL


def _figure(value: Any) -> float:
    """A finite number from 0 up; ValueError for anything else."""
    out = float(value)
    if not math.isfinite(out) or out < 0:
        raise ValueError("no figure")
    return out


def one(quote: Mapping[str, Any], day: dt.date) -> dict[str, float] | None:
    """{price, open, best bid and ask, quantity waiting on five levels and in all, each side} of one stock; None when it has not traded today or a figure is no number."""
    try:
        if dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, IST).date() != day:
            return None
        book = {side: [(p, int(q)) for x in quote["depth"][side] if (p := _figure(x["price"])) > 0 < (q := _figure(x["quantity"]))] for side in ("buy", "sell")}
        out = {"p": _figure(quote["last_price"]), "o": _figure(quote["ohlc"]["open"]), "b": max((p for p, _ in book["buy"]), default=0.0), "a": min((p for p, _ in book["sell"]), default=0.0),
               "b5": sum(q for _, q in book["buy"]), "a5": sum(q for _, q in book["sell"]), "tb": int(_figure(quote["total_buy_quantity"])), "ts": int(_figure(quote["total_sell_quantity"]))}
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return out if out["p"] > 0 and out["o"] > 0 else None


def run(repo: Any, keys: Callable[[dt.date], Mapping[str, str]], fetch: Callable[[Mapping[str, str]], Mapping[str, Any]], now: dt.datetime) -> str:
    """Read and store today's row; what was done, in words without a price. RuntimeError when the answer is no market."""
    import ranked_lists as rl
    today = now.astimezone(IST).date()
    with repo.connect() as conn:
        if conn.execute(STORED_SQL, (LANE, VERSION, today)).fetchall():
            return "stored already"
    asked = keys(today)
    answer = fetch(asked)
    if "error" in answer:
        raise RuntimeError(f"quotes not read: {answer['error']}")
    at = dt.datetime.fromtimestamp(answer["read_at"], dt.UTC)
    if not in_window(at):
        return "the answer came too late"
    rows = [{"s": s} | row for s, q in answer["quotes"].items() if (row := one(q, today))]
    if len(rows) < LEAST * len(asked) or not rows:
        raise RuntimeError(f"only {len(rows)} of {len(asked)} stocks have a book")
    with repo.connect() as conn:
        new = conn.execute(rl.INSERT_SQL, (LANE, VERSION, today, json.dumps(rows), "[]", at)).rowcount > 0
        conn.commit()
    return f"{len(rows)} of {len(asked)} books of {at.astimezone(IST):%H:%M:%S} {'stored' if new else 'were there already'}"


def main() -> int:
    """Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN. Outside the window it ends at once."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    now = dt.datetime.now(dt.UTC)
    if not in_window(now):
        return 0
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import alert_rule_study as past
    import fundamental_load as fl
    import intraday_ltp as ltp
    import intraday_view as iv
    go, why = ltp.in_window(now)
    if not go:
        log.info("no book: %s", why)
        return 0
    repo = fl.Db(url)
    try:
        log.info("%s", run(repo, lambda day: past.stock_keys(repo, day), lambda keys: iv.fetch(token, keys), now))
    except RuntimeError as exc:
        log.error("no book today: %s", exc)
        return 1
    except Exception as exc:          # a driver's text could carry the address
        log.error("no book today: %s", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The F&O stocks right now: gap, distance from the day's average price (VWAP), activity against a normal day, and the opening range on request.

A plain table by name, never a score or a ranking: ordering stocks by any of these needs a pre-registration first. No orders.
Failure model (written before the code):
- One request covers every stock. A failed request is a code to show, never an old or empty table presented as now; the token is never logged or returned.
- Before 9:15, on a holiday or for a halted stock the provider still sends an earlier day's figures: a stock whose last trade is not from today's session is left out and named.
- A quote with a missing, non-finite or impossible number is left out and named, never read as zero.
- At a new high or low the provider sends the new price a moment before it moves the day's high or low (seen 24 Dec 2026 on 6 of 218 stocks in one morning): a price up to NEW_EXTREME beyond the range becomes its new end, or a
  stock would vanish just when it breaks out. Further away stays a bad quote.
- `busy` compares rupees traded so far with the stock's own normal day, then with the same share for the middle F&O stock at the same moment: 1.0 is as busy as usual for this time of day IF the market as a whole is.
  Rupees, not shares, so a split does not look like a rush. No normal day on file, or too few or too old days: blank.
- The previous close is the last price less the provider's own net change (equal to its previous-close field for 219 of 219 stocks on 23 Dec 2026). Its average price was within 0.04% of the VWAP of the minute bars.
Pure except `fetch` (one Upstox request) and `read_stored` (one READ ONLY transaction).
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import market_home as mh
import opening_range as orb

QUOTES_URL = "https://api.upstox.com/v2/market-quote/quotes"          # 500 instruments a request
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CRORE, LACS = 1e7, 1e5
NORMAL_DAYS, MIN_DAYS, FRESH_DAYS, LOOKBACK_DAYS = 20, 15, 5, 45
NEW_EXTREME = 0.005             # how far, as a share of the price, the last price may run ahead of the day's range
MIN_COMPARED = 20               # stocks needed before "the middle F&O stock" means anything
MAX_OPENING = 20                # opening ranges read at once: one request a stock
OPENING_MINUTES = 15
CLOSE = dt.time(15, 30)
OPENING_READY = dt.time(9, 31)          # the last of those minutes is published by then
WORDS = {"WAITING": "inside the range", "NO_BREAKOUT": "no breakout by 14:30", "NO_ENTRY": "broke out, then opened back past the stop"}

STOCKS_SQL = "SELECT symbol FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain') ORDER BY symbol"
NORMAL_SQL = """SELECT symbol, avg(lacs)::float8, count(*), max(trade_date) FROM (SELECT symbol, trade_date, (detail->>'turnover_lacs')::float8 AS lacs, row_number() OVER (PARTITION BY symbol ORDER BY trade_date DESC) AS n
FROM quant_app.exchange_daily_facts WHERE kind = 'delivery' AND trade_date >= %s AND trade_date < %s) d WHERE n <= %s AND lacs > 0 GROUP BY symbol"""


def read_stored(repo: Any, today: dt.date) -> dict[str, Any]:
    """{"stocks": names with futures and options at the newest stored close, "normal": {stock: average rupees traded a day}} in one READ ONLY transaction. A stock with a short or old history has no normal day."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        stocks = [r[0] for r in conn.execute(STOCKS_SQL).fetchall()]
        rows = conn.execute(NORMAL_SQL, (today - dt.timedelta(days=LOOKBACK_DAYS), today, NORMAL_DAYS)).fetchall()
    return {"stocks": stocks, "normal": {symbol: lacs * LACS for symbol, lacs, days, last in rows if days >= MIN_DAYS and (today - last).days <= FRESH_DAYS}}


def fetch(token: str, keys: Mapping[str, str], *, session: Any = None, now: float | None = None) -> dict[str, Any]:
    """{"read_at", "quotes": {stock: raw quote}} or {"read_at", "error": code} for {stock: instrument key}, in one request."""
    read_at, payload, error = mh.quote_request(QUOTES_URL, token, keys.values(), session=session, now=now)
    if error:
        return {"read_at": read_at, "error": error}
    data = payload.get("data") if isinstance(payload, dict) else None
    by_key = {q["instrument_token"]: q for q in (data.values() if isinstance(data, dict) else ()) if isinstance(q, dict) and isinstance(q.get("instrument_token"), str)}
    return {"read_at": read_at, "quotes": {name: by_key[key] for name, key in keys.items() if key in by_key}}


def _figures(quote: Mapping[str, Any], day: dt.date) -> dict[str, float] | str:
    """The usable numbers of one quote, or why there are none: "not traded" (no trade in today's session) or "bad quote"."""
    try:
        traded = dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, IST)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return "bad quote"
    if traded.date() != day or traded.time() < orb.OPEN:
        return "not traded"
    ohlc = quote.get("ohlc") if isinstance(quote.get("ohlc"), dict) else {}
    raw = {"last": quote.get("last_price"), "vwap": quote.get("average_price"), "volume": quote.get("volume"), **{k: ohlc.get(k) for k in ("open", "high", "low")}}
    out = {k: mh._finite(v) for k, v in raw.items()}
    change = mh._finite(quote.get("net_change"))
    if None not in (out["last"], out["low"], out["high"]) and out["low"] <= out["high"] and out["low"] * (1.0 - NEW_EXTREME) <= out["last"] <= out["high"] * (1.0 + NEW_EXTREME):
        out |= {"low": min(out["low"], out["last"]), "high": max(out["high"], out["last"])}
    if change is None or any(v is None or v <= 0 for v in out.values()) or out["last"] - change <= 0 or not out["low"] <= min(out["last"], out["open"], out["vwap"]) <= max(out["last"], out["open"], out["vwap"]) <= out["high"]:
        return "bad quote"
    return out | {"before": out["last"] - change}


def trading_now(quote: Mapping[str, Any], at: dt.datetime) -> bool:
    """Is it session time and has this stock traded today? Otherwise its order book is an old one or none."""
    local = at.astimezone(IST)
    return orb.OPEN <= local.time() < CLOSE and _figures(quote, local.date()) not in ("not traded", "bad quote")


def table(quotes: Mapping[str, Mapping[str, Any]], stocks: Sequence[str], normal: Mapping[str, float], day: dt.date) -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """(one row per stock by name, {why: stocks left out}). `price in range` is 0 at the day's low and 100 at its high."""
    rows, left_out = [], {}
    for name in sorted(stocks):
        found = _figures(quotes[name], day) if name in quotes else "no quote"
        if isinstance(found, str):
            left_out.setdefault(found, []).append(name)
            continue
        f, rupees = found, found["vwap"] * found["volume"]
        width = f["high"] - f["low"]
        rows.append({"stock": name, "price": f["last"], "change %": (f["last"] / f["before"] - 1.0) * 100.0, "gap %": (f["open"] / f["before"] - 1.0) * 100.0, "from VWAP %": (f["last"] / f["vwap"] - 1.0) * 100.0,
                     "price in range": (f["last"] - f["low"]) / width * 100.0 if width > 0 else None, "traded crore": rupees / CRORE, "busy": rupees / normal[name] if normal.get(name) else None})
    out = pd.DataFrame(rows, columns=["stock", "price", "change %", "gap %", "from VWAP %", "price in range", "traded crore", "busy"])
    shares = pd.to_numeric(out["busy"], errors="coerce")
    out["busy"] = shares / statistics.median(shares.dropna()) if shares.notna().sum() >= MIN_COMPARED else float("nan")
    return out, left_out


def keep(rows: pd.DataFrame, *, gap: float = 0.0, side: str = "Either", busy: float = 0.0) -> pd.DataFrame:
    """The rows that gapped at least `gap` % either way, sit on the asked `side` of VWAP ("Either", "Above", "Below") and are at least this `busy`; order unchanged. A blank fails a filter that is on."""
    picked = rows[rows["gap %"].abs() >= gap] if gap > 0 else rows
    if side != "Either":
        picked = picked[picked["from VWAP %"] > 0] if side == "Above" else picked[picked["from VWAP %"] < 0]
    return picked[picked["busy"] >= busy] if busy > 0 else picked


def opening(name: str, bars: pd.DataFrame, normal: float | None, *, over: bool = False) -> dict[str, Any]:
    """One stock's first 15 minutes and what came after: the range, the breakout if any, and the share of a normal day's rupees traded in those minutes (blank unless all of them and their volumes are there).
    The entry, stop and out are `opening_range`'s rules. When the session is `over`, prices that stop early are "not known", never "still inside the range"."""
    row: dict[str, Any] = {"stock": name, "low": None, "high": None, "state": "", "since": None, "stop": None, "first 15 min, % of a normal day": None}
    try:
        out = orb.replay(bars, OPENING_MINUTES, over=over)
    except ValueError as exc:
        return row | {"state": f"not known: {exc}"}
    row |= {"low": out["low"], "high": out["high"]}
    if normal:
        first = bars[bars.index < bars.index[0].normalize() + pd.Timedelta(hours=orb.OPEN.hour, minutes=orb.OPEN.minute + OPENING_MINUTES)]
        if len(first) == OPENING_MINUTES and first["Volume"].notna().all():
            row["first 15 min, % of a normal day"] = float((first["Volume"] * first["Close"]).sum()) / normal * 100.0
    if out["status"] in WORDS:
        return row | {"state": WORDS[out["status"]]}
    way = "up" if out["side"] == "long" else "down"
    since = f"{out['trigger_at']:%H:%M}"
    if "exit" not in out:
        return row | {"state": f"broke {way} just now", "since": since}
    return row | {"state": f"broke {way}" + ("" if out["status"] == "OPEN" else f", over at {out['exit_at']:%H:%M} ({out['reason']})") + (f"; {out['missing']} minutes missing" if out["missing"] else ""), "since": since, "stop": out["stop"]}

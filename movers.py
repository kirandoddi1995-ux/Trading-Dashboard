"""What moves now: the biggest rises and falls of the NIFTY 500 since the last close, how many stocks and which sectors rise, and what is on file about each name. A description: nothing here says what comes next.

Failure model (written before the code):
- A quote without a trade today, or with impossible figures: left out by `intraday_view.table`, and counted.
- More stocks than one request may carry: asked in parts; a part that fails fails the whole read, since a list of the biggest moves of half the market would be wrong without looking wrong.
- Before 9:15 and on closed days there is no trade: words, no empty table.
- A company without a stored filing: blank. Filings are loaded a few times a day, so a blank never means "no news"; the page says so.
- Filings, ranges or usual turnover cannot be read: the prices still show.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

import intraday_view as iv
import stock_ranges

PART, SHOWN, MIN_SECTOR = 500, 10, 5          # instruments a request; names a side; stocks before a sector's middle means anything
CLOSED = "15:30"
FILED_SQL = "SELECT symbol, trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'notice' AND trade_date >= %s ORDER BY trade_date DESC, detail ->> 'at' DESC"
DATES_SQL = "SELECT DISTINCT ON (kind) kind, detail FROM quant_app.exchange_daily_facts WHERE kind IN ('ex_date', 'results_date') AND trade_date >= %s ORDER BY kind, trade_date DESC, observed_at DESC"
SIZES_SQL = """SELECT m ->> 's' AS symbol, (m -> 'e' ->> 0)::float8 AS size FROM (SELECT members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date >= %s ORDER BY list_date DESC LIMIT 1) newest,
LATERAL jsonb_array_elements(members) m"""


def quotes(fetch: Callable[[dict[str, str]], Mapping[str, Any]], keys: Mapping[str, str]) -> dict[str, Any]:
    """Every quote of {stock: instrument key}, asked in parts: {"read_at" of the first part, "quotes"} or the first {"error"}."""
    names, found, read_at = sorted(keys), {}, None
    for start in range(0, len(names), PART):
        part = fetch({s: keys[s] for s in names[start:start + PART]})
        if "error" in part:
            return dict(part)
        read_at, found = part["read_at"] if read_at is None else read_at, found | part["quotes"]
    return {"read_at": read_at, "quotes": found}


def on_file(filed: Sequence[Mapping[str, Any]], dates: Mapping[str, Mapping[str, Any]], since: dt.date, day: dt.date) -> dict[str, str]:
    """{stock: what companies filed after the close of `since`, and what falls on `day`}, in the plain words the loader gave."""
    said: dict[str, list[str]] = {}
    for stock, entries in (dates.get("ex_date") or {}).items():
        said.setdefault(stock, []).extend(f"ex-date today: {what}" for when, what in entries if when == day.isoformat())
    for stock, days in (dates.get("results_date") or {}).items():
        if day.isoformat() in days:
            said.setdefault(stock, []).append("results today")
    for row in filed:
        detail = row["detail"] or {}
        if detail.get("what") and (row["trade_date"] > since or str(detail.get("at") or "") >= CLOSED):
            said.setdefault(row["symbol"], []).append(str(detail["what"]))
    return {stock: "; ".join(dict.fromkeys(words)) for stock, words in said.items() if words}


def beyond(change_pct: float, size: float | None) -> str:
    """Whether the price is outside the stock's tested one-day range: 1 day in 5 closes there."""
    if size is None or not size > 0:
        return ""
    low, high = stock_ranges.LEARNT[1][1], stock_ranges.LEARNT[1][2]
    return "yes" if not low * size <= math.log1p(change_pct / 100.0) <= high * size else "no"


def table(found: Mapping[str, Mapping[str, Any]], stocks: Sequence[str], normal: Mapping[str, float], sizes: Mapping[str, float], known: Mapping[str, str], day: dt.date) -> tuple[pd.DataFrame, dict[str, int]]:
    """(one row a stock, the biggest rise first; {why: how many were left out})."""
    rows, left_out = iv.table(found, stocks, normal, day)
    rows = rows[["stock", "price", "change %", "busy"]].assign(**{"beyond its usual day": [beyond(c, sizes.get(s)) for s, c in zip(rows["stock"], rows["change %"], strict=True)], "on file since the last close": [known.get(s, "") for s in rows["stock"]]})
    return rows.sort_values(["change %", "stock"], ascending=[False, True], kind="stable").reset_index(drop=True), {why: len(names) for why, names in left_out.items()}


def sectors(rows: pd.DataFrame, industry: Mapping[str, str]) -> pd.Series:
    """{sector (number of stocks): the change of its middle stock}, sectors of a few stocks left out."""
    grouped = rows["change %"].groupby(rows["stock"].map(industry))
    return pd.Series({f"{name} ({len(g)})": float(g.median()) for name, g in grouped if len(g) >= MIN_SECTOR}, dtype=float)


def words(rows: pd.DataFrame) -> str:
    """How many rise and fall, and the middle stock, in a line."""
    up, down = int((rows["change %"] > 0).sum()), int((rows["change %"] < 0).sum())
    return f"**{up}** of {len(rows)} stocks are up, **{down}** are down. The middle stock has moved {rows['change %'].median():+.2f}% since the last close."

"""One line of plain daily figures for each stock, so that a page can draw all of them without 500 requests: the last session's open, high, low and close, the last closes for a small line, the 50- and 200-day averages, the year's high and low, RSI. Counted from finished days; no score, no forecast.
The same file on both branches; pure but for `read`.

Failure model (written before the code):
- A split not put right yet would bend every average: the figures of a window that holds a step outside JUMP are left out (None), never shown bent.
- A split today: the page's price has another basis than these figures. `fits` compares the provider's close before with ours; when they differ, nothing is compared.
- A stock that did not trade on the last session would bring an older day's high and low as yesterday's: it is left out.
- A young stock has no 200-day average or year: None, never an average of what there is.
- The figures end with the last finished session: `read` gives that day, and the page says it when it is old.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

import pandas as pd

VERSION, LANE = "stock-facts-v1", "models"
CLOSES, SHORT, LONG, YEAR, RSI = 14, 50, 200, 252, 14
JUMP, SAME_CLOSE = (0.74, 1.35), 0.02
READ_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 1"


def one(bars: pd.DataFrame) -> dict[str, Any]:
    """The figures of one stock from its finished daily bars: o, h, l, c of the last; x the last closes, oldest first; a50, a200; y (low, high) of the year, that session included; r RSI."""
    o, h, l, c = (bars[n].astype(float) for n in ("Open", "High", "Low", "Close"))
    before = c.shift()
    step = pd.concat([c / before, o / before], axis=1)
    odd = ((step < JUMP[0]) | (step > JUMP[1])).any(axis=1).to_numpy()
    since = len(c) - 1 - int(odd.nonzero()[0][-1]) if odd.any() else len(c)          # sessions after the last odd step; all of them when there is none
    whole = min(since + 1, len(c)) if odd.any() else len(c)          # the bars on today's basis
    figure = lambda x: round(float(x), 2)          # noqa: E731
    move = c.iloc[-whole:].diff()
    mean = lambda x: float(x.ewm(alpha=1.0 / RSI, adjust=False, min_periods=RSI).mean().iloc[-1])          # noqa: E731
    gain, loss = (mean(move.clip(lower=0.0).iloc[1:]), mean(-move.clip(upper=0.0).iloc[1:])) if whole > RSI else (0.0, 0.0)
    return {"o": figure(o.iloc[-1]), "h": figure(h.iloc[-1]), "l": figure(l.iloc[-1]), "c": figure(c.iloc[-1]), "x": [figure(v) for v in c.iloc[-min(whole, CLOSES):]],
            "a50": figure(c.iloc[-SHORT:].mean()) if whole >= SHORT else None, "a200": figure(c.iloc[-LONG:].mean()) if whole >= LONG else None,
            "y": [figure(l.iloc[-YEAR:].min()), figure(h.iloc[-YEAR:].max())] if whole >= YEAR else None, "r": round(100.0 * gain / (gain + loss), 1) if gain + loss > 0 else None}


def make(bars: Mapping[str, pd.DataFrame], day: dt.date) -> list[dict[str, Any]]:
    """The figures of every stock that traded on `day`, by name; bars after it are not looked at."""
    out = []
    for stock, history in sorted(bars.items()):
        good = history[(history[["Open", "High", "Low", "Close"]] > 0).all(axis=1) & (history["Volume"] > 0) & (pd.DatetimeIndex(history.index).date <= day)]
        if len(good) and pd.Timestamp(good.index[-1]).date() == day:
            out.append({"s": stock, **one(good)})
    return out


def fits(fact: Mapping[str, Any], before: float) -> bool:
    """Whether today's prices have the basis of these figures: the provider's close before is ours."""
    return abs(before / fact["c"] - 1.0) <= SAME_CLOSE


def read(conn: Any) -> tuple[dt.date | None, dict[str, dict[str, Any]]]:
    """(the session the figures end with, {stock: its figures}); (None, {}) when nothing is stored."""
    row = conn.execute(READ_SQL, (LANE, VERSION)).fetchone()
    return (row[0], {m["s"]: m for m in row[1]}) if row else (None, {})

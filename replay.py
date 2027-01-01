"""A past session again, as it looked then: the whole market in quarter hours from the stored prices, and one stock minute by minute. Only what was known at the chosen moment is given out. Practice for the eye; no signal.

Failure model (written before the code):
- The future shows through: every function takes the moment and cuts first. The scale of the chart is made from what is shown, never from the whole day.
- The move against the day before with a day missing between: then the move since the first quarter hour is shown, and the page says so.
- A split between two days looks like a crash: such a stock is left out of that map.
- Guessing right six times of ten feels like skill: under ENOUGH guesses the page says luck, and it names what a coin would do.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import day_minutes
import heatmap
import page_charts
import stock_facts

QUARTER, LENGTH, AHEAD, ENOUGH, QUIET = day_minutes.QUARTER, 375, 30, 50, 6          # AHEAD: minutes a guess looks forward; QUIET: a share may not trade for so many minutes
DAYS_SQL = "SELECT trade_date FROM quant_app.live_paper WHERE model = %s ORDER BY trade_date DESC LIMIT 250"
ONE_SQL = "SELECT trade_date, trades FROM quant_app.live_paper WHERE model = %s AND trade_date = ANY(%s)"
OPENED = dt.time(9, 15)


def days(conn: Any) -> list[dt.date]:
    """The stored sessions, the newest first."""
    return [r[0] for r in conn.execute(DAYS_SQL, (day_minutes.MODEL,)).fetchall()]


def read(conn: Any, day: dt.date, before: dt.date) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """({stock: its quarters} of `day`, the same of the session before or {})."""
    found = {when: {m["s"]: m for m in rows} for when, rows in conn.execute(ONE_SQL, (day_minutes.MODEL, [day, before])).fetchall()}
    return found.get(day, {}), found.get(before, {})


def quarters(stored: Mapping[str, Mapping[str, Any]]) -> int:
    """How many quarter hours of the day are stored."""
    return max((len(m["q"]) for m in stored.values()), default=0)


def clock(minutes: int) -> str:
    """09:15 plus so many minutes."""
    return f"{dt.datetime.combine(dt.date(2000, 1, 1), OPENED) + dt.timedelta(minutes=minutes):%H:%M}"


def market(stored: Mapping[str, Mapping[str, Any]], earlier: Mapping[str, Mapping[str, Any]], industry: Mapping[str, str], until: int) -> tuple[pd.DataFrame, bool]:
    """(the rows of `heatmap.draw` at the end of quarter `until`, the biggest rise first; whether the move is against the close before, else since the first quarter)."""
    close = {s: m["q"][-1] for s, m in earlier.items() if m["q"] and m["q"][-1]} if quarters(earlier) == LENGTH // QUARTER else {}
    rows = []
    for stock, m in stored.items():
        known = m["q"][:until]
        if not known or known[-1] is None:
            continue
        base = close.get(stock) if close else next((p for p in known if p is not None), None)
        if base and stock_facts.JUMP[0] < known[-1] / base < stock_facts.JUMP[1]:
            rows.append({"stock": stock, "price": known[-1], "move": (known[-1] / base - 1.0) * 100.0, "sector": industry.get(stock, heatmap.OTHER)})
    out = pd.DataFrame(rows, columns=["stock", "price", "move", "sector"])
    return out.sort_values(["move", "stock"], ascending=[False, True], kind="stable").reset_index(drop=True), bool(close)


def seen(minutes: pd.DataFrame, until: int) -> pd.DataFrame:
    """The minute bars that were over `until` minutes after 9:15."""
    return minutes if minutes.empty else minutes[minutes.index < pd.Timestamp.combine(minutes.index[0].date(), OPENED) + pd.Timedelta(minutes=until)]


def candles(known: pd.DataFrame, size: int) -> pd.DataFrame:
    """Bars of `size` minutes counted from 9:15, the last one unfinished when the moment lies inside it."""
    return known.resample(f"{size}min", origin=pd.Timestamp.combine(known.index[0].date(), OPENED)).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])


def average_price(known: pd.DataFrame) -> pd.Series:
    """The average price paid since the opening (VWAP) at each minute; blank without volume, as for an index."""
    traded = known["Volume"].cumsum()
    return ((known["High"] + known["Low"] + known["Close"]) / 3.0 * known["Volume"]).cumsum() / traded.where(traded > 0)


def after(minutes: pd.DataFrame, until: int, ahead: int = AHEAD) -> float | None:
    """The move in % of the next `ahead` minutes; None when the session, or what is stored of it, ends before."""
    now, then = seen(minutes, until), seen(minutes, until + ahead)
    if not len(now) or until + ahead > LENGTH or len(then) == len(now):
        return None
    reached = (then.index[-1] - pd.Timestamp.combine(then.index[0].date(), OPENED)) / pd.Timedelta(minutes=1)
    return (float(then["Close"].iloc[-1]) / float(now["Close"].iloc[-1]) - 1.0) * 100.0 if reached >= until + ahead - QUIET else None


def score(guesses: Sequence[bool]) -> str:
    """How many guesses were right, beside a coin."""
    if not guesses:
        return ""
    return f"**{sum(guesses)} of {len(guesses)}** guesses right ({sum(guesses) / len(guesses):.0%}). A coin gets about half." + (f" Under {ENOUGH} guesses this is mostly luck." if len(guesses) < ENOUGH else "")


def figure(known: pd.DataFrame, size: int, before: float | None) -> Any:
    """The chart up to the moment. The time axis is the whole session, the price axis only what has been seen."""
    import plotly.graph_objects as go
    shown, paid = candles(known, size), average_price(known)
    begun = pd.Timestamp.combine(known.index[0].date(), OPENED)
    fig = go.Figure(go.Candlestick(x=shown.index, open=shown["Open"], high=shown["High"], low=shown["Low"], close=shown["Close"], name="Price"))
    if paid.notna().any():
        fig.add_trace(go.Scatter(x=paid.index, y=paid, name="average price paid (VWAP)", mode="lines", line={"width": 1.5, "color": page_charts.ACCENT}))
    low, high = float(shown["Low"].min()), float(shown["High"].max())
    if before:
        fig.add_hline(y=before, line={"width": 1, "dash": "dot"}, annotation_text="close of the day before")
        low, high = min(low, before), max(high, before)
    room = max((high - low) * 0.08, high * 0.0005)
    fig.update_xaxes(range=[begun - pd.Timedelta(minutes=size), begun + pd.Timedelta(minutes=LENGTH)], rangeslider_visible=False)
    fig.update_yaxes(range=[low - room, high + room])
    fig.update_layout(height=460, margin={"l": 10, "r": 10, "t": 20, "b": 10}, legend={"orientation": "h"})
    return fig

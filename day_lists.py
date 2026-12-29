"""The day's lists of the NIFTY 500 for the page "Heatmap and lists": new one-year highs and lows, breaks of 20 days, much trading, gaps, RSI. Plain counting on finished days, no score and no forecast. The same file on both branches; pure but for `read`.

Failure model (written before the code):
- A high measured with today's own bar in the window can never be broken: every level is taken from the days before.
- A split or bonus the provider has not put right yet looks like a crash or a gap: a step outside JUMP leaves the stock out that day, and since its history is then unusable, until the step has left the window.
- A stock without enough days is left out of that list, never shown with half a window.
- A stock that did not trade on the day is on no list of that day.
- "Did it hold?" compares two prices: after a split between them the answer would be nonsense, so it stays blank then.
- An average of these results would be a look at a rule under test: the page shows each name, never a mean.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

VERSION, LANE = "day-lists-v1", "models"
YEAR, MONTH, RSI, GAP, BUSY, HOT, COLD = 252, 20, 14, 2.0, 3.0, 70.0, 30.0
JUMP, KEPT = (0.74, 1.35), 5          # a day's step outside it is no market move; how many days back a run fills in
# key -> (title, what it means, +1 when it holds above its level, -1 below, 0 without a level)
LISTS: dict[str, tuple[str, str, int]] = {
    "high": ("New one-year high", "The close is above every price of the year before.", 1), "low": ("New one-year low", "The close is below every price of the year before.", -1),
    "up": ("Broke above 20 days", "The close is above every price of the 20 days before; the day before it was not.", 1), "down": ("Broke below 20 days", "The close is below every price of the 20 days before; the day before it was not.", -1),
    "busy": ("Much more traded than usual", f"At least {BUSY:g} times the rupees of an average day of the last 20.", 0),
    "gap_up": ("Opened far above", f"Opened at least {GAP:g}% above the last close.", 1), "gap_down": ("Opened far below", f"Opened at least {GAP:g}% below the last close.", -1),
    "hot": ("RSI above 70", "It rose on most of the last 14 days.", 0), "cold": ("RSI below 30", "It fell on most of the last 14 days.", 0)}
READ_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT %s"


def one(bars: pd.DataFrame, last: int = KEPT) -> dict[dt.date, dict[str, Any]]:
    """{day: {"c": close, "m": change in %, "l": {list: its level or figure}}} of one stock's finished daily bars, for those of its last days on which it is on a list."""
    o, h, l, c, v = (bars[n].astype(float) for n in ("Open", "High", "Low", "Close", "Volume"))
    before = c.shift()
    ratio, opened = c / before, o / before
    steady = ratio.between(*JUMP) & opened.between(*JUMP)
    past = lambda x, n: x.shift().rolling(n, min_periods=n)          # noqa: E731  the days before, never the day itself
    top, bottom, month_top, month_bottom = past(h, YEAR).max(), past(l, YEAR).min(), past(h, MONTH).max(), past(l, MONTH).min()
    calm_year = steady.rolling(YEAR, min_periods=YEAR).min().eq(1)
    calm_month = steady.rolling(MONTH + 1, min_periods=MONTH + 1).min().eq(1)
    above, below = c > month_top, c < month_bottom
    rupees = c * v
    busy = rupees / past(rupees, MONTH).mean()
    step = c.diff().mask(ratio.notna() & ~steady, 0.0)          # the averages of the RSI never forget: a split may not enter them
    mean = lambda x: x.ewm(alpha=1.0 / RSI, adjust=False, min_periods=RSI).mean()          # noqa: E731
    gain, loss = mean(step.clip(lower=0.0)), mean(-step.clip(upper=0.0))
    strength = 100.0 * gain / (gain + loss).where(gain + loss > 0)
    figures = {"high": top.where((c > top) & calm_year), "low": bottom.where((c < bottom) & calm_year),
               "up": month_top.where(above & ~above.shift(fill_value=False) & calm_month), "down": month_bottom.where(below & ~below.shift(fill_value=False) & calm_month),
               "busy": busy.where((busy >= BUSY) & calm_month), "gap_up": before.where((opened >= 1 + GAP / 100) & calm_month), "gap_down": before.where((opened <= 1 - GAP / 100) & calm_month),
               "hot": strength.where((strength > HOT) & calm_month), "cold": strength.where((strength < COLD) & calm_month)}
    out: dict[dt.date, dict[str, Any]] = {}
    for when in bars.index[-last:]:
        named = {k: round(float(x[when]), 2) for k, x in figures.items() if pd.notna(x[when])}
        if named:
            out[pd.Timestamp(when).date()] = {"c": round(float(c[when]), 2), "m": round(float(ratio[when] - 1) * 100, 2), "l": named}
    return out


def make(bars: Mapping[str, pd.DataFrame], sessions: Sequence[dt.date]) -> dict[dt.date, list[dict[str, Any]]]:
    """{each of the sessions: its named stocks by name}. A stock's day that is no session of the market is left out."""
    out: dict[dt.date, list[dict[str, Any]]] = {day: [] for day in sessions}
    for stock, history in sorted(bars.items()):
        whole = history[(history[["Open", "High", "Low", "Close"]] > 0).all(axis=1) & (history["Volume"] > 0)]
        for day, row in one(whole).items():
            if day in out:
                out[day].append({"s": stock, **row})
    return out


def table(members: Sequence[Mapping[str, Any]], which: str, now: Mapping[str, float], industry: Mapping[str, str], newest: bool) -> pd.DataFrame:
    """One list of one day as shown, by name. `now`: {stock: its price now}. `newest`: the day is the last finished one and no session has begun since, so there is nothing to compare."""
    side, rows = LISTS[which][2], []
    for m in members:
        if which not in m["l"]:
            continue
        price, figure = now.get(m["s"]), m["l"][which]
        known = price is not None and JUMP[0] < price / m["c"] < JUMP[1] and not newest
        row = {"stock": m["s"], "sector": industry.get(m["s"], ""), "close that day": m["c"], "change that day %": m["m"]}
        if side:
            row["level"] = figure
        else:
            row["times a usual day" if which == "busy" else "RSI"] = figure
        if not newest:
            row["since then %"] = (price / m["c"] - 1.0) * 100.0 if known else None
            if side:
                row["did it hold?"] = ("yes" if (price - figure) * side > 0 else "no") if known else ""
        rows.append(row)
    return pd.DataFrame(rows)


def read(conn: Any, days: int = 10) -> list[tuple[dt.date, list[dict[str, Any]], int]]:
    """[(day, its stocks, how many stocks were looked at)], the newest first."""
    return [(day, members if members != [{}] else [], int(universe[0])) for day, members, universe in conn.execute(READ_SQL, (LANE, VERSION, days)).fetchall()]

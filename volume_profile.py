"""Volume by price: at which prices a stock's shares changed hands over the last sessions, from one-minute bars read when asked (nothing is stored). A description, not a signal.

A minute only gives its low, high and shares, so its shares are spread evenly over its range.
- Busiest price: the middle of the price step with the most shares.
- Value area: the steps around it, always adding the busier neighbour, until they hold 70% of all shares.
Failure model (written before the code):
- Minutes without a volume count for nothing; a stock without any volume is refused, not drawn flat.
- The provider's history gets a session some hours late: the sessions really read are given back, so the page can name them.
- A minute whose low is its high sits in one step and is never lost.
- NIFTY is refused by the page: its minutes are sealed for a later study, and an index has no volume.
"""
from __future__ import annotations

import datetime as dt
import urllib.parse
from typing import Any

import numpy as np
import pandas as pd

import opening_range as orb

SESSIONS, STEPS, AREA = (1, 5, 20), 40, 0.70


def read(client: Any, token: str, key: str, sessions: int, *, now: dt.datetime) -> pd.DataFrame:
    """The one-minute bars of the newest `sessions` sessions, today's finished minutes included: one request for the past, one for today. Raises like `opening_range.fetch_minutes`."""
    if sessions not in SESSIONS:
        raise ValueError(f"the number of sessions must be one of {SESSIONS}")
    today = now.date()
    last = today - dt.timedelta(days=1)
    earlier = orb.candles(client, token, f"{urllib.parse.quote(key, safe='')}/minutes/1/{last}/{today - dt.timedelta(days=30)}")          # a month a request is the provider's limit
    parts = [b for b in (earlier, orb.fetch_minutes(client, token, key, today, now=now)) if len(b)]
    if not parts:
        return pd.DataFrame()
    bars = pd.concat(parts).sort_index()
    days = pd.DatetimeIndex(bars.index).normalize()
    return bars[days.isin(days.unique()[-sessions:])]


def profile(bars: pd.DataFrame, steps: int = STEPS) -> dict[str, Any]:
    """{"table": price step and its share of the volume in %, "busiest", "low", "high" (the value area), "sessions"}. ValueError without volume or without any movement."""
    traded = bars[bars["Volume"] > 0] if len(bars) else bars
    if not len(traded):
        raise ValueError("no traded volume in these minutes")
    low, high, shares = (traded[n].to_numpy(dtype=float) for n in ("Low", "High", "Volume"))
    if low.min() >= high.max():
        raise ValueError("the price did not move")
    edges = np.linspace(low.min(), high.max(), steps + 1)
    width = np.where(high > low, high - low, 1.0)
    below = np.clip((edges[:, None] - low) / width, 0.0, 1.0)          # the part of every minute traded under each edge
    below = np.where(high > low, below, edges[:, None] > low)
    below[-1] = 1.0
    held = np.diff(below @ shares) / shares.sum()
    top = first = last = int(np.argmax(held))
    while held[first:last + 1].sum() < AREA - 1e-12:
        under, over = (held[first - 1] if first else -1.0), (held[last + 1] if last + 1 < steps else -1.0)
        first, last = (first - 1, last) if under > over else (first, last + 1)
    middle = (edges[:-1] + edges[1:]) / 2.0
    return {"table": pd.DataFrame({"price": middle, "% of shares": held * 100.0}), "busiest": float(middle[top]), "low": float(edges[first]), "high": float(edges[last + 1]), "last": float(bars["Close"].iloc[-1]),
            "sessions": sorted({d.date() for d in pd.DatetimeIndex(bars.index)})}


def words(found: dict[str, Any]) -> str:
    """Where the last price stands against the value area."""
    price = found["last"]
    where = "above" if price > found["high"] else "below" if price < found["low"] else "inside"
    return f"The last price, {price:,.2f}, is {where} the area where 70% of the shares changed hands ({found['low']:,.2f} to {found['high']:,.2f})."

"""Did breakouts work lately? Of the stocks that closed above every price of their last 63 sessions, how many were up after costs five sessions later, beside the average stock on the same days. A description of finished days, no signal; rules in DESCRIPTIONS_BREAKOUTS_AND_STARTS_2027-01-02.md. The same file on both branches; pure but for `read`.

Failure model (written before the code):
- A breakout measured with its own day's high can never happen: the level is taken from the days before.
- In a rising week nearly everything works: the average stock bought at the same opening stands beside it, weighed by the breakouts of each day.
- The last five days' breakouts are not judged yet: a day is filed under the session on which its judgement is known, never before.
- A split or bonus looks like a crash or a breakout: a step outside JUMP takes the stock out while the step is in its window.
- Few cases are luck: under ENOUGH breakouts no share is given.
- A half-read market would be stored for ever: a session with too few stocks is not stored, and is filled in by a later run.
- March 2025 to November 2026 is closed: nothing bought before BEGIN is counted on new days.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

VERSION, LANE = "breakouts-v1", "models"
BACK, QUIET, HOLD, COST, POOL, ENOUGH = 63, 20, 5, 0.005, 20, 30
JUMP, BEGIN, WHOLE = (0.74, 1.35), dt.date(2026, 12, 1), 0.8          # WHOLE: the share of the stocks a stored session must hold
COUNTS = ("n", "won", "all", "all_won")          # breakouts judged that day, those that worked, all stocks judged, those that were up as much
READ_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT %s"


def counts(opens: pd.DataFrame, high: pd.DataFrame, close: pd.DataFrame, inside: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row a session, by the day of the judgement: COUNTS, and "signal", the day of the breakouts. Frames: sessions x stocks, blank without a trade. `inside`: who counts on the day of the breakout."""
    before = close.shift()
    calm = lambda ratio: (ratio > JUMP[0]) & (ratio < JUMP[1])          # noqa: E731
    steady = (calm(close / before) & calm(opens / before)).astype(float)
    top = high.shift().rolling(BACK, min_periods=BACK).max()
    above = close > top
    first = above & ~above.astype(float).shift().rolling(QUIET, min_periods=1).max().eq(1.0)
    made = close.shift(-HOLD) / opens.shift(-1) - 1.0
    known = made.notna() & top.notna() & steady.rolling(BACK + 1, min_periods=BACK + 1).min().eq(1.0) & steady.rolling(HOLD, min_periods=HOLD).min().shift(-HOLD).eq(1.0)
    if inside is not None:
        known &= inside
    worked = known & (made > COST)
    out = pd.DataFrame({"n": (known & first).sum(axis=1), "won": (worked & first).sum(axis=1), "all": known.sum(axis=1), "all_won": worked.sum(axis=1)}).shift(HOLD)
    out["signal"] = pd.Series(close.index, index=close.index).shift(HOLD)
    return out.iloc[HOLD:].astype(dict.fromkeys(COUNTS, int))


def days(bars: Mapping[str, pd.DataFrame], sessions: Sequence[dt.date]) -> dict[dt.date, dict[str, int]]:
    """{session: its COUNTS} from finished daily bars, for breakouts since BEGIN; a session with too few stocks is left out."""
    at = pd.DatetimeIndex(sessions)
    wide = [pd.DataFrame({s: (b := bars[s].set_axis(pd.DatetimeIndex([d.date() for d in bars[s].index])))[name].where(b["Volume"] > 0) for s in sorted(bars)}).reindex(at) for name in ("Open", "High", "Close")]
    found = counts(*(w.where(w > 0) for w in wide))
    found = found[(found["signal"] >= pd.Timestamp(BEGIN)) & (found["all"] >= WHOLE * len(bars))]
    return {day.date(): {k: int(row[k]) for k in COUNTS} for day, row in found.iterrows()}


def pooled(rows: Sequence[Mapping[str, int]]) -> dict[str, Any]:
    """{"n", "sessions", "worked", "average"}: the two shares in %, None under ENOUGH breakouts."""
    n = sum(r["n"] for r in rows)
    if n < ENOUGH:
        return {"n": n, "sessions": len(rows), "worked": None, "average": None}
    return {"n": n, "sessions": len(rows), "worked": 100.0 * sum(r["won"] for r in rows) / n, "average": 100.0 * sum(r["n"] * r["all_won"] / r["all"] for r in rows if r["n"]) / n}


def usual(found: pd.DataFrame) -> dict[str, Any]:
    """What was usual: over all windows of POOL sessions the tenth, middle and ninetieth share that worked and its lead over the average stock, and both shares over everything."""
    rows = found[list(COUNTS)].to_dict("records")
    each = [p for k in range(POOL, len(rows) + 1) if (p := pooled(rows[k - POOL:k]))["worked"] is not None]
    if not each:
        raise RuntimeError("too few breakouts in every window")
    cut = lambda x: [round(float(v), 1) for v in np.percentile(x, (10, 50, 90))]          # noqa: E731
    whole = pooled(rows)
    return {"windows": len(each), "without enough": max(len(rows) - POOL + 1, 0) - len(each), "worked": cut([p["worked"] for p in each]), "lead": cut([p["worked"] - p["average"] for p in each]), "behind": round(100.0 * float(np.mean([p["worked"] < p["average"] for p in each])), 1),
            "breakouts": whole["n"], "all worked": round(whole["worked"], 1), "all average": round(whole["average"], 1)}


def read(conn: Any, most: int = 2 * POOL) -> list[tuple[dt.date, dict[str, int]]]:
    """[(session, its COUNTS)], the newest first."""
    return [(day, members[0]) for day, members in conn.execute(READ_SQL, (LANE, VERSION, most)).fetchall()]

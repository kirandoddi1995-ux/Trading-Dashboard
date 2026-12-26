"""PREREG17's ranges as the app makes and shows them: how far a stock usually moves in 1, 5 and 20 sessions, right 8 times in 10. How far, never which way. The same file on both branches; pure functions and two reads.

The weights and points are those the registered look learnt from September 2012 to December 2024 (run 51950584291, "learnt" 2025). They stay as they are: other figures are another version.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

VERSION, LANE = "prereg17-live-v1", "models"
OWN, MARKET, LEAST = (5, 20, 60, 250), (5, 20), 0.25
NEEDED = OWN[-1] + 1                                    # closes
# sessions -> (weights of the stock's usual daily move over OWN and of all stocks' over MARKET, low point, high point)
LEARNT = {1: ((0.2563, 0.1825, 0.1881, 0.2693, 0.2878, -0.1893), -1.4873, 1.6127),
          5: ((0.357, 0.3768, 0.408, 0.9693, 0.7713, -0.5125), -1.4836, 1.6412),
          20: ((0.3096, 0.4355, 0.2934, 3.0994, 0.7291, 0.0317), -1.4142, 1.6612)}
WHEN = {1: "the next session", 5: "one week (5 sessions)", 20: "one month (20 sessions)"}
ONE_SQL = """SELECT list_date, m FROM (SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 1) newest,
LATERAL jsonb_array_elements(members) m WHERE m ->> 's' = %s"""
RIGHT_SQL = "SELECT universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 90"          # room for 60 judged days


def sizes(move: pd.DataFrame) -> pd.DataFrame:
    """{stock: expected size of the log move over each horizon} from the daily log moves up to tonight, one column a stock; a stock without 250 known moves is left out."""
    last = move.abs().iloc[-OWN[-1]:]
    whole = last.notna().all() & (last.iloc[-60:].mean() > 0)
    if len(last) < OWN[-1]:
        whole[:] = False
    own = pd.DataFrame({n: move.abs().iloc[-n:].mean() for n in OWN})[whole.to_numpy()]
    market = [float(move.abs().iloc[-n:].mean().where(move.iloc[-n:].notna().all()).mean()) for n in MARKET]
    return pd.DataFrame({h: np.maximum(own.to_numpy() @ np.array(w[:len(OWN)]) + float(np.dot(market, w[len(OWN):])), LEAST * own[60].to_numpy()) for h, (w, _, _) in LEARNT.items()}, index=own.index)


def ends(price: float, expected: Mapping[Any, float]) -> dict[int, tuple[float, float]]:
    """{sessions: (low, high)} in rupees."""
    return {h: (price * math.exp(low * float(expected[h])), price * math.exp(high * float(expected[h]))) for h, (_, low, high) in LEARNT.items()}


def inside(move: pd.Series, expected: pd.Series, sessions: int) -> tuple[int, int]:
    """(how many moves ended in their range, how many were known)."""
    ratio = (move / expected).dropna()
    _, low, high = LEARNT[sessions]
    return int(ratio.between(low, high).sum()), len(ratio)


def one(conn: Any, symbol: str) -> dict[str, Any] | None:
    """The newest stored ranges of one stock: day, price, ends. None when it has none."""
    for day, m in conn.execute(ONE_SQL, (LANE, VERSION, symbol)).fetchall():
        return {"day": day, "price": float(m["p"]), "ends": ends(float(m["p"]), dict(zip(LEARNT, m["e"])))}
    return None


def right(rows: Iterable[Sequence[Any]]) -> dict[int, tuple[int, int, int]]:
    """{sessions: (right, judged, days with any judged)} over the stored days' own counts."""
    total = {h: [0, 0, 0] for h in LEARNT}
    for _, *counts in rows:
        for h, (good, known) in zip(LEARNT, counts):
            total[h][0] += good
            total[h][1] += known
            total[h][2] += known > 0
    return {h: (a, b, c) for h, (a, b, c) in total.items()}


def so_far(conn: Any) -> dict[int, tuple[int, int, int]]:
    """`right` of the newest stored days."""
    return right(r[0] for r in conn.execute(RIGHT_SQL, (LANE, VERSION)).fetchall())

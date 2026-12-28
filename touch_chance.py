"""PREREG25 as the app shows it: how many of 100 such cases touched a price within one week (5 sessions). How far, never which way; whether the target comes before the stop is another question.

TABLE holds the 101 points (0%, 1%, ..., 100%) of (way to the highest or lowest price / expected size of the move), worked out by the registered look (run 52206793627, 28 December 2026) over all windows that ended
before 2025, against exactly the expected size that `stock_ranges` stores every morning. The next session and the month did not pass: they have no entry and are not shown. Other figures would be another version.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np
import pandas as pd

import stock_ranges as sr

VERSION = "prereg25-v1"
WEEK = 5
TABLE: dict[int, dict[str, tuple[float, ...]]] = {WEEK: {
    "up": (0, 0, 0, 0, 0.0548, 0.0902, 0.1179, 0.1413, 0.1622, 0.1809, 0.1989, 0.2161, 0.2325, 0.2489, 0.2649, 0.2807, 0.2961, 0.3113, 0.3265, 0.3418, 0.357, 0.3724, 0.3874, 0.4026, 0.4181, 0.4337, 0.4496, 0.4652, 0.481, 0.497, 0.513, 0.5293, 0.5459, 0.5623, 0.5791, 0.5959, 0.6133, 0.6309, 0.6483, 0.6662, 0.6843, 0.7026, 0.7209, 0.7399, 0.759, 0.7782, 0.7975, 0.8172, 0.8371, 0.8573, 0.8779, 0.8989, 0.9202, 0.942, 0.9641, 0.9866, 1.0092, 1.033, 1.0562, 1.0804, 1.1051, 1.1305, 1.1565, 1.1832, 1.2106, 1.2384, 1.2665, 1.2957, 1.3257, 1.3565, 1.3879, 1.4214, 1.4556, 1.4902, 1.5269, 1.5647, 1.6046, 1.6457, 1.6882, 1.7325, 1.7791, 1.8282, 1.8802, 1.9353, 1.9941, 2.0564, 2.1222, 2.1946, 2.2724, 2.3573, 2.4505, 2.5562, 2.6748, 2.8098, 2.9675, 3.1552, 3.3922, 3.6998, 4.1505, 4.9572, 42.4772),
    "down": (0, 0, 0, 0, 0, 0, 0, 0, 0.0306, 0.0552, 0.0769, 0.0976, 0.1169, 0.1352, 0.1529, 0.1702, 0.1871, 0.2034, 0.2195, 0.2354, 0.2511, 0.2668, 0.2823, 0.2976, 0.3131, 0.3285, 0.344, 0.3594, 0.3749, 0.3904, 0.406, 0.4218, 0.4376, 0.4535, 0.4696, 0.4859, 0.5023, 0.5186, 0.5349, 0.5514, 0.5682, 0.5852, 0.6023, 0.6193, 0.6369, 0.6545, 0.6726, 0.6907, 0.7094, 0.7279, 0.7467, 0.7658, 0.7853, 0.8051, 0.8252, 0.8456, 0.8665, 0.8878, 0.9097, 0.9318, 0.9545, 0.9773, 1.001, 1.0253, 1.0497, 1.0748, 1.1006, 1.1272, 1.1541, 1.1823, 1.2114, 1.2408, 1.2716, 1.3029, 1.3353, 1.3691, 1.4048, 1.4413, 1.479, 1.5187, 1.5614, 1.6052, 1.6516, 1.7004, 1.7516, 1.8056, 1.8651, 1.9275, 1.9952, 2.0686, 2.1497, 2.2392, 2.3391, 2.4531, 2.5888, 2.7495, 2.9555, 3.2225, 3.6206, 4.3887, 46.6874)}}
ABOUT = ("A price can touch a stop or a target and turn round before the period ends, so this is more often than 'ends beyond it'. Counted on the stocks of today's NIFTY 500, 2012 to 2024, tested on 2016 to February 2025: what it said and what happened were at most 3.3 points apart in every group, up to 6 points in single years. "
         "It says how often in such cases, not which way, and not whether the target comes before the stop. In a falling market falls come more often: 78 instead of 55 in 100 in March 2020.")
STEPS = (0.02, 0.03, 0.05, 0.08, 0.12)          # shown on a company's page


def expected(found: Mapping[str, Any], sessions: int) -> float:
    """The expected size of the move behind a stored range (`stock_ranges.one`), in logs."""
    return math.log(found["ends"][sessions][1] / found["price"]) / sr.LEARNT[sessions][2]


def chance(found: Mapping[str, Any], sessions: int, begin: float, price: float) -> float | None:
    """The share of such cases, 0 to 1, in which `price` was touched within `sessions` when it stood at `begin`; None for a horizon that is not shown or prices that are none."""
    if sessions not in TABLE or not (begin > 0 and price > 0):
        return None
    size = expected(found, sessions)
    if not size > 0:
        return None
    way = math.log(price / begin)
    points = TABLE[sessions]["up" if way >= 0 else "down"]
    return float(1.0 - np.interp(abs(way) / size, points, np.linspace(0.0, 1.0, len(points)), left=0.0, right=1.0))


def in_words(share: float) -> str:
    """The chance as people say it; the two ends without false precision."""
    return "under 1 in 100" if share < 0.01 else "over 99 in 100" if share > 0.99 else f"{share * 100:.0f} in 100"


def said(found: Mapping[str, Any], entry: float, stop: float, target: float) -> str:
    """One sentence on a trade: how often such a stop and such a target were touched within a week. Empty when a price is none."""
    down, up = (chance(found, WEEK, entry, price) for price in (stop, target))
    if down is None or up is None:
        return ""
    return f"Within one week a price as far away as your stop was touched in **{in_words(down)}** such cases, one as far as your target in **{in_words(up)}**. Which of the two comes first is not known."


def ladder(found: Mapping[str, Any]) -> pd.DataFrame:
    """For a company's page: distances down and up, and how often each was touched within a week."""
    steps = (*(-s for s in reversed(STEPS)), *STEPS)
    prices = [found["price"] * (1.0 + step) for step in steps]
    return pd.DataFrame({"the price moves by": [f"{step * 100:+.0f}%" for step in steps], "that is ₹": [round(p, 2) for p in prices], "touched within one week": [in_words(chance(found, WEEK, found["price"], p) or 0.0) for p in prices]})

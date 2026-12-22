"""Corporate actions beside a stock's price history: which are stored, whether the provider's history already accounts for a bonus or split, and the 2% dividend rule.

Pure (no Streamlit, network or database). WHY: Upstox history arrives back-adjusted; if it ever misses a bonus or split, every average, RSI and stop on the page is wrong.
A bonus or split counts as MISSED only when the ex-date close sits within TOLERANCE of the price an unadjusted history would show, and the action is large enough to tell from a normal day.
Built on `ex_date_adjuster` (purpose text, 2% rule, back-adjustment); a purpose it cannot read is listed as not checked, never guessed.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

import ex_date_adjuster as ex
import price_guard

TOLERANCE = 0.10
SMALL = (0.8, 1.25)              # a combined factor strictly inside this range is too close to a normal day's move to judge
MISSED = "MISSED by the price history: corrected on this page"
COLUMNS = ["ex_date", "action", "price_factor", "close_before", "check"]


def purpose(row: Mapping[str, Any]) -> str:
    """The stored action as the exchange-style text `ex_date_adjuster.parse_purpose` reads; anything else keeps its own name and stays unparsed."""
    kind, details = str(row["action_type"]), {str(d.get("name")): d.get("value") for d in (row.get("details") or [])}
    if kind == "Bonus":
        return f"Bonus {row['ratio']}"
    if kind == "Split":
        old, new = details.get("Old face value"), details.get("New face value")
        try:
            word = "Split" if float(new) < float(old) else "Consolidation"
        except (TypeError, ValueError):
            return "Split (face values not stored)"
        return f"Face Value {word} From Rs {old} To Rs {new}"
    if kind == "Dividend":
        return f"Dividend Rs {row['amount']}"
    return f"{kind} {row.get('ratio') or ''}".strip()


def _factor(parsed: Mapping[str, Any] | None) -> float | None:
    """The price multiplier of a bonus, split or consolidation; None for a dividend or a purpose that could not be read."""
    if parsed is None or parsed["kind"] == "DIVIDEND":
        return None
    return price_guard.adjustment_factor(parsed["kind"], **{k: v for k, v in parsed.items() if k != "kind"})


def _verdict(combined: float, move: float | None) -> str:
    """What one ex-date's combined bonus / split factor says against the price move seen that day (`move` None: the day has not come)."""
    if move is None:
        return "still to come"
    if SMALL[0] < combined < SMALL[1]:
        return "too small to tell from a normal day"
    return MISSED if abs(move / combined - 1.0) <= TOLERANCE + 1e-9 else "already in the price history"


def _dividend(amount: float, previous: float) -> str:
    """The dividend as a share of the close before the ex-date, and what the 2% rule does with it."""
    rule = "F&O strikes are adjusted (2% rule)" if ex.extraordinary_dividend(amount, previous) else "below 2%, F&O strikes are not adjusted"
    return f"{amount / previous * 100.0:.2f}% of the close before: {rule}"


def review(rows: Iterable[Mapping[str, Any]], bars: pd.DataFrame, as_of) -> tuple[pd.DataFrame, list[dict]]:
    """(table of the actions inside the price history plus any still to come, newest first; the bonus / split actions the history missed, ready for `correct`)."""
    days = pd.DatetimeIndex(bars.index)
    days = (days.tz_localize(None) if days.tz is not None else days).normalize()
    close = pd.Series(bars["Close"].to_numpy(dtype=float), index=days)
    out, missed = [], []
    by_day: dict[pd.Timestamp, list[dict]] = {}
    for row in rows:
        by_day.setdefault(pd.Timestamp(row["ex_date"]).normalize(), []).append({"ex_date": row["ex_date"], "purpose": purpose(row)})
    for day, actions in by_day.items():
        before, after = close[close.index < day], close[close.index >= day]
        if before.empty:
            continue
        previous = float(before.iloc[-1])
        parsed = [ex.parse_purpose(a["purpose"]) for a in actions]
        factors = [_factor(p) for p in parsed]
        future = day > pd.Timestamp(as_of).normalize()
        verdict = _verdict(math.prod(f or 1.0 for f in factors), None if future or after.empty else float(after.iloc[0]) / previous)
        for action, p, f in zip(actions, parsed, factors):
            check = "not checked by this page" if p is None else verdict if f is not None else _dividend(p["amount"], previous)
            if check == MISSED:
                missed.append(action)
            out.append({"ex_date": day.date().isoformat(), "action": action["purpose"], "price_factor": f, "close_before": previous, "check": check})
    return pd.DataFrame(sorted(out, key=lambda r: r["ex_date"], reverse=True), columns=COLUMNS), missed


def correct(bars: pd.DataFrame, missed: list[dict], as_of) -> pd.DataFrame:
    """`bars` back-adjusted for the missed actions (unchanged when there are none)."""
    return ex.adjust_as_of(bars, missed, as_of)[0] if missed else bars

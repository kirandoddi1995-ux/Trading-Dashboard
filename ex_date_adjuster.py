"""Daily ex-date adjustment for raw price series (research only, price-only like price_guard; no network, no database).

Reads the exchange's corporate-action purpose text, turns bonus / split / consolidation into the factor `price_guard` already applies, and applies only actions
whose ex-date is on or before `as_of` (a later ex-date is not known to be happening yet: point in time). A purpose it cannot read is returned as `unparsed` and
counted, never guessed. Dividends are flagged, never adjusted into prices; `extraordinary_dividend` is the F&O rule: a cash dividend of 2% or more of the previous
close adjusts F&O strikes and futures, a smaller one does not.
Purposes handled: "Bonus 1:1" (a new shares for every b held), "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share",
"Face Value Consolidation ... From Rs 2 ... To Rs 10", "Dividend - Rs 5 Per Share" (also "Rs. 5.50", "Re 1").
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping

import pandas as pd

import price_guard

DIVIDEND_RULE = 0.02
BONUS = re.compile(r"\bbonus\b[^0-9]*(\d+)\s*:\s*(\d+)", re.I)
MONEY = r"(?:\b(?:rs|re|inr)\b\.?)?\s*([\d.]+)"
FACE_VALUE = re.compile(r"face\s*value\s*(split|consolidation)\b.*?\bfrom\s*" + MONEY + r"\D*?\bto\s*" + MONEY, re.I | re.S)
DIVIDEND = re.compile(r"\bdividend\b.*?\b(?:rs|re|inr)\b\.?\s*([\d.]+)", re.I | re.S)


def parse_purpose(text: str) -> dict | None:
    """{"kind": BONUS|SPLIT|CONSOLIDATION, ...} or {"kind": "DIVIDEND", "amount": x}, or None for a purpose this does not know."""
    text = str(text or "")
    if m := BONUS.search(text):
        a, b = int(m[1]), int(m[2])
        return {"kind": "BONUS", "a": a, "b": b} if a > 0 and b > 0 else None
    if m := FACE_VALUE.search(text):
        try:
            old, new = float(m[2]), float(m[3])
        except ValueError:
            return None
        return {"kind": m[1].upper(), "old_fv": old, "new_fv": new} if old > 0 and new > 0 and old != new else None
    if m := DIVIDEND.search(text):
        try:
            amount = float(m[1])
        except ValueError:
            return None
        return {"kind": "DIVIDEND", "amount": amount} if math.isfinite(amount) and amount > 0 else None
    return None


def extraordinary_dividend(amount: float, prev_close: float) -> bool:
    """True when a cash dividend is 2% or more of the previous close (F&O strikes are then adjusted)."""
    if not (math.isfinite(amount) and math.isfinite(prev_close) and amount > 0 and prev_close > 0):
        raise ValueError("amount and prev_close must be positive finite numbers")
    return amount / prev_close >= DIVIDEND_RULE


def plan(actions: Iterable[Mapping], as_of) -> dict[str, list]:
    """Split raw actions ({"ex_date", "purpose"}) into `apply` (price actions known by as_of), `future`, `dividends` and `unparsed`."""
    cutoff = pd.Timestamp(as_of).normalize()
    out: dict[str, list] = {"apply": [], "future": [], "dividends": [], "unparsed": []}
    for action in actions:
        if action.get("ex_date") is None:
            raise ValueError(f"corporate action without an ex-date: {action!r}")
        parsed = parse_purpose(action.get("purpose", ""))
        if parsed is None:
            out["unparsed"].append(dict(action))
        elif parsed["kind"] == "DIVIDEND":
            out["dividends"].append({"ex_date": action["ex_date"], "amount": parsed["amount"]})
        elif pd.Timestamp(action["ex_date"]).normalize() > cutoff:
            out["future"].append({**parsed, "ex_date": action["ex_date"]})
        else:
            out["apply"].append({**parsed, "ex_date": action["ex_date"]})
    return out


def adjust_as_of(bars: pd.DataFrame, actions: Iterable[Mapping], as_of) -> tuple[pd.DataFrame, dict[str, int]]:
    """(back-adjusted copy of bars, counts of applied / future / dividends / unparsed). Bars after `as_of` are not touched or dropped."""
    parts = plan(actions, as_of)
    return price_guard.back_adjust(bars, parts["apply"]), {k: len(v) for k, v in parts.items()}

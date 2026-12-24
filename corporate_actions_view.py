"""Corporate actions beside a stock's price history: which are stored, whether the provider's history already accounts for a bonus or split, and the 2% dividend rule.

Pure (no Streamlit, network or database). WHY: Upstox history arrives back-adjusted; if it ever misses a bonus or split, every average, RSI and stop on the page is wrong.
A bonus or split counts as MISSED only when the ex-date close sits within TOLERANCE of the price an unadjusted history would show, and the action is large enough to tell from a normal day.
Built on `ex_date_adjuster` (purpose text, 2% rule, back-adjustment); a purpose it cannot read is listed as not checked, never guessed.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

import ex_date_adjuster as ex
import price_guard

TOLERANCE = 0.10
SMALL = (0.8, 1.25)              # a combined factor strictly inside this range is too close to a normal day's move to judge
BUY_BACK = re.compile(r"buy\W*back", re.I)
AMOUNT = re.compile(r"\b(?:rs|re)\b|[^a-z]", re.I)          # what a rewritten dividend may change: figures, currency sign, spacing
SHARE_COUNT = re.compile(r"\bbonus\b|split|sub\W*division|consolidation", re.I)          # actions that change how many shares there are
SAME_DAYS = 7                    # two sources can put one action on neighbouring days
SMALL_MOVE = "too small to tell from a normal day"
MISSED = "MISSED by the price history: corrected on this page"
COLUMNS = ["ex_date", "action", "price_factor", "close_before", "check"]


def purpose(row: Mapping[str, Any]) -> str:
    """The stored action as the exchange-style text `ex_date_adjuster.parse_purpose` reads; anything else keeps its own name and stays unparsed. A row from NSE's own list already carries that text."""
    if "purpose" in row:
        return str(row["purpose"])
    kind, details = str(row["action_type"]), {str(d.get("name")): d.get("value") for d in (row.get("details") or []) if isinstance(d, Mapping)}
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


def combine(stored: Iterable[Mapping[str, Any]], listed: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The provider's per-stock actions and NSE's market-wide ones as one list, each action once: counting a split twice would correct the prices twice.
    NSE's row wins. A provider row is dropped when NSE has the same kind that day (its first word when the text cannot be read), or the very same split or bonus within SAME_DAYS. Of two NSE splits, two bonuses or two dividends of the same name on one day the one seen last is the corrected one.
    A buy-back is left out: it moves no price basis."""
    kept: dict[tuple, Mapping[str, Any]] = {}
    for r in sorted(listed, key=lambda r: r["observed_at"]):
        if BUY_BACK.search(r["purpose"]):
            continue
        parsed = ex.parse_purpose(r["purpose"])
        name = r["purpose"] if parsed is None else AMOUNT.sub("", r["purpose"]).casefold() if parsed["kind"] == "DIVIDEND" else parsed["kind"]
        kept[(r["ex_date"], name)] = r

    def what(text: str) -> tuple[dict | None, str]:
        """(the action read from the text, its kind or else its first word)."""
        parsed = ex.parse_purpose(text)
        return parsed, parsed["kind"] if parsed else text.split(" ")[0]
    known = [(pd.Timestamp(r["ex_date"]), *what(r["purpose"])) for r in kept.values()]

    def told(row: Mapping[str, Any]) -> bool:
        """Whether NSE's list already holds this provider row."""
        day, (parsed, kind) = pd.Timestamp(row["ex_date"]), what(purpose(row))
        return any((when == day and k == kind) or (parsed is not None and kind != "DIVIDEND" and p == parsed and abs((when - day).days) <= SAME_DAYS) for when, p, k in known)
    return [*kept.values(), *(r for r in stored if not BUY_BACK.search(purpose(r)) and not told(r))]


def shares_after(listed: Iterable[Mapping[str, Any]], since, until) -> float | None:
    """How many shares one share became by the bonuses, splits and consolidations with an ex-date after `since` and up to `until` (1.0: none).
    None when one of them cannot be read. A bonus paid in debentures or preference shares changes nothing."""
    first, last, out = pd.Timestamp(since), pd.Timestamp(until), 1.0
    for row in combine([], listed):
        if not first < pd.Timestamp(row["ex_date"]) <= last or not SHARE_COUNT.search(row["purpose"]) or ex.NOT_SHARES.search(row["purpose"]):
            continue
        factor = _factor(ex.parse_purpose(row["purpose"]))
        if factor is None:
            return None
        out /= factor
    return out


def _factor(parsed: Mapping[str, Any] | None) -> float | None:
    """The price multiplier of a bonus, split or consolidation; None for a dividend or a purpose that could not be read."""
    if parsed is None or parsed["kind"] == "DIVIDEND":
        return None
    return price_guard.adjustment_factor(parsed["kind"], **{k: v for k, v in parsed.items() if k != "kind"})


def _verdict(factors: list[float | None], parsed: list[dict | None], move: float | None) -> str:
    """What one ex-date's bonus / split factors say together against the price move seen that day. One unreadable action that day leaves the whole day unjudged: its effect is not known to be nil."""
    if any(p is None for p in parsed):
        return "not judged: another action that day could not be read"
    combined = math.prod(f for f in factors if f is not None)
    if SMALL[0] < combined < SMALL[1]:
        return SMALL_MOVE
    return MISSED if abs(move / combined - 1.0) <= TOLERANCE + 1e-9 else "already in the price history"


def _dividend(amount: float, traded: float | None) -> str:
    """The day's dividends together as a share of the close before the ex-date AS TRADED that day (None: an action the same day or later that could not be checked makes that price unknown), and what the 2% rule does with it."""
    if traded is None:
        return "not judged: another action that day or later could not be checked"
    rule = "F&O strikes are adjusted (2% rule)" if ex.extraordinary_dividend(amount, traded) else "below 2%, F&O strikes are not adjusted"
    return f"{amount / traded * 100.0:.2f}% of the close before: {rule}"


def _by_day(rows: Iterable[Mapping[str, Any]]) -> list[tuple[pd.Timestamp, list[dict]]]:
    """The actions grouped by ex-date, newest day first."""
    days: dict[pd.Timestamp, list[dict]] = {}
    for row in rows:
        days.setdefault(pd.Timestamp(row["ex_date"]).normalize(), []).append({"ex_date": row["ex_date"], "purpose": purpose(row)})
    return sorted(days.items(), key=lambda item: item[0], reverse=True)


def review(rows: Iterable[Mapping[str, Any]], bars: pd.DataFrame, as_of) -> tuple[pd.DataFrame, list[dict]]:
    """(table of the actions inside the price history plus any still to come, newest first; the bonus / split actions the history missed, ready for `correct`).
    Days are read newest first because a bonus or split already in the history has scaled every older close, the one just before it included: `scale` undoes that before a dividend is compared with the price of its day."""
    days = pd.DatetimeIndex(bars.index)
    days = (days.tz_localize(None) if days.tz is not None else days).normalize()
    close = pd.Series(bars["Close"].to_numpy(dtype=float), index=days)
    out, missed, scale = [], [], 1.0
    for day, actions in _by_day(rows):
        before, after = close[close.index < day], close[close.index >= day]
        if before.empty:
            continue
        previous = float(before.iloc[-1])
        parsed = [ex.parse_purpose(a["purpose"]) for a in actions]
        factors = [_factor(p) for p in parsed]
        paid = math.fsum(p["amount"] for p in parsed if p is not None and p["kind"] == "DIVIDEND")          # the 2% rule looks at the whole payment, special dividend included
        coming = day > pd.Timestamp(as_of).normalize()
        waiting = "still to come" if coming else "no price since the ex-date, so it cannot be judged" if after.empty else None
        verdict = waiting or _verdict(factors, parsed, float(after.iloc[0]) / previous)
        if not coming and verdict != MISSED:          # a missed action never touched the older closes, so it needs no undoing; the day's own bonus or split did touch the close before it
            own = math.prod(f for f in factors if f is not None)
            unsure = any(p is None for p in parsed) or (own != 1.0 and (verdict == SMALL_MOVE or after.empty))        # whether the history includes it is not known
            scale = None if scale is None or unsure else scale * own
        for action, p, f in zip(actions, parsed, factors):
            if p is None:
                check = "not checked by this page"
            elif f is not None:
                check = verdict
            else:
                check = waiting or _dividend(paid, None if scale is None else previous / scale)
            if check == MISSED:
                missed.append(action)
            out.append({"ex_date": day.date().isoformat(), "action": action["purpose"], "price_factor": f, "close_before": previous, "check": check})
    return pd.DataFrame(out, columns=COLUMNS), missed


def correct(bars: pd.DataFrame, missed: list[dict], as_of) -> pd.DataFrame:
    """`bars` back-adjusted for the missed actions (unchanged when there are none)."""
    return ex.adjust_as_of(bars, missed, as_of)[0] if missed else bars

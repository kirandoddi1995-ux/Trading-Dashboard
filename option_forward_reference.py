"""Model-free forward and basis reference from one option-capture snapshot (offline research).

Why: the spot index can sit tens of points away from the forward that option and future quotes agree on
(14 Dec 2026, 10:15 -> 11:45: spot -12 pts, near-month future +7 pts, option-implied forwards about flat).
F&O studies must reference the forward, not spot, and store the gap.

No carry, rate or dividend is assumed. The forward for an expiry is the median of K + C_mid - P_mid over the
strikes quoted two-sided on both the call and the put. The result reports numbers and structural flags only;
any accept/reject threshold on `range_pts` belongs in a pre-registration, not here.

Rows are the `_row_json` objects of an `option-capture-v1` file (keys `role`, `bid`, `ask`, `reference`,
`contract.instrument_type|strike_price|expiry_date`, the date as ISO YYYY-MM-DD so string order is chronological).
Input rows are never modified. A reference or strike of 0 or less counts as missing; rows whose `reasons` hold
a BLOCKING_REASONS entry give no price.
"""
from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping

MIN_PAIRS = 3  # fewer pairs than this and a median says nothing about dispersion
# Capture reasons that make a row's price untrustworthy (stale, out of step, broken book); IV/OI/Greek gaps do not.
BLOCKING_REASONS = frozenset({
    "STALE_OR_FUTURE_PACKET", "CROSS_INSTRUMENT_SKEW", "CROSSED_BOOK", "BOOK_INCOMPLETE", "MISSING_PACKET",
    "SESSION_UNVERIFIED", "REFERENCE_MISSING", "STALE_INDEX_VALUE", "INDEX_TIME_MISSING"})


class ForwardReferenceError(ValueError):
    """Malformed or ambiguous snapshot rows (never includes row contents)."""


def _num(value):
    """A finite float, or None. Booleans and non-numbers are rejected, not coerced."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _positive(value):
    """A finite float above zero, or None: references and strikes of 0 or less mean "missing", not a price."""
    number = _num(value)
    return number if number is not None and number > 0 else None


def _strike(value):
    """Strike as a positive finite float; numeric strings are accepted because the producer casts with float()."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return _positive(value)


def _blocked(row):
    """True when the capture flagged the row's price as stale, out of step or from a broken book."""
    reasons = row.get("reasons")
    return isinstance(reasons, (list, tuple, set, frozenset)) and not BLOCKING_REASONS.isdisjoint(reasons)


def _mid(row):
    """Bid/ask mid when the book is two-sided, not crossed, not flagged and the sum is finite, else None."""
    bid, ask = _num(row.get("bid")), _num(row.get("ask"))
    mid = (bid + ask) / 2 if bid and ask and 0 < bid <= ask and not _blocked(row) else None
    return mid if mid is not None and math.isfinite(mid) else None


def _select_underlying(rows, underlying):
    """Rows of one underlying. With none named, a snapshot of several underlyings is refused, not mixed."""
    rows = list(rows)
    if any(not isinstance(row, Mapping) for row in rows):
        raise ForwardReferenceError("Row is not a capture row")
    names = {row.get("underlying") for row in rows}
    if underlying is None and len(names) > 1:
        raise ForwardReferenceError("Several underlyings in one snapshot: pass underlying")
    return rows if underlying is None else [row for row in rows if row.get("underlying") == underlying]


def _read_rows(rows):
    """Split rows into (spot, futures, option legs by expiry then strike, count of legs without a mid)."""
    spot, seen_spot, futures, legs, skipped = None, False, [], {}, 0
    for row in rows:
        if not isinstance(row.get("contract"), Mapping):
            raise ForwardReferenceError("Row is not a capture row")
        role, contract = row.get("role"), row["contract"]
        if role == "SPOT":
            if seen_spot:
                raise ForwardReferenceError("More than one SPOT row")
            seen_spot, spot = True, None if _blocked(row) else _positive(row.get("reference"))
        elif role == "FUTURE":
            mid = _mid(row)
            price = mid if mid is not None else None if _blocked(row) else _positive(row.get("reference"))
            futures.append({"expiry": contract.get("expiry_date"), "price": price,
                            "price_source": "mid" if mid is not None else "reference"})
        elif role == "OPTION":
            kind, strike, expiry = contract.get("instrument_type"), _strike(contract.get("strike_price")), contract.get("expiry_date")
            if kind not in {"CE", "PE"} or strike is None or not expiry:
                raise ForwardReferenceError("Option row lacks type, strike or expiry")
            slot = legs.setdefault(expiry, {}).setdefault(strike, {})
            if kind in slot:
                raise ForwardReferenceError("Duplicate option leg")
            slot[kind] = _mid(row)
            skipped += slot[kind] is None
    return spot, futures, legs, skipped


def _expiry_summary(strikes, spot):
    """Median parity forward over the strikes with a usable call and put, plus dispersion and a status flag."""
    forwards = [k + s["CE"] - s["PE"] for k, s in strikes.items() if s.get("CE") is not None and s.get("PE") is not None]
    forward = statistics.median(forwards) if forwards else None
    return {"pairs": len(forwards), "forward": forward,
            "range_pts": max(forwards) - min(forwards) if forwards else None,
            "forward_minus_spot": None if forward is None or spot is None else forward - spot,
            "status": "NO_PAIRS" if not forwards else "THIN" if len(forwards) < MIN_PAIRS else "OK"}


def forward_reference(rows: Iterable[Mapping], underlying: str | None = None) -> dict:
    """Spot, futures and per-expiry option-implied forwards of one underlying in a snapshot.

    `underlying` picks one underlying's rows (the `underlying` key of each row); leave it None for a
    single-underlying snapshot. Rows the capture flagged stale, out of step or crossed give no price.

    Returns {"spot", "futures": [{"expiry", "price", "price_source", "basis"}],
    "expiries": {expiry: {"pairs", "forward", "range_pts", "forward_minus_spot", "status"}},
    "skipped_legs"}. status is OK, THIN (< MIN_PAIRS pairs) or NO_PAIRS. skipped_legs counts option
    legs without a usable two-sided quote, so thin or empty books are visible, not silent.
    """
    spot, futures, legs, skipped = _read_rows(_select_underlying(rows, underlying))
    for future in futures:
        future["basis"] = None if spot is None or future["price"] is None else future["price"] - spot
    expiries = {expiry: _expiry_summary(strikes, spot) for expiry, strikes in sorted(legs.items())}
    return {"spot": spot, "futures": futures, "expiries": expiries, "skipped_legs": skipped}

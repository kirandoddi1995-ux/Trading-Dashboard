"""What one trade costs, in and out, by kind of trade: government taxes, exchange and SEBI fees, GST, broker, demat charge and slippage. For the risk calculator; the counted tests keep the flat costs their rules fixed.

Rates since 1 April 2026, looked up on 27 December 2026: NSE circulars NSE/FATAX/73524 (STT) and NSE/FA/73061 (exchange charge), zerodha.com/charges (all in one table). Delivery rates and broker figures are those of `momentum_paper`.
Failure model (written before the code):
- A flat fee per order weighs more on a small order: the cost per share depends on the number of shares, and that on the cost. `sized` goes down from the size without cost until both agree.
- Costs guessed too low make a position too large: the broker's fee is taken in full (20 rupees an order), slippage is at least one price step a side.
- New rates from a later budget: the date stands beside the figure on the page.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import momentum_paper as paper

SINCE = "1 April 2026"
BROKER = paper.DEFAULT_BROKERAGE          # rupees an order; many brokers take less
# kind: (tax when bought, tax when sold, stamp duty when bought, exchange charge a side, whether shares leave the demat account)
KINDS: dict[str, tuple[float, float, float, float, bool]] = {
    "Delivery (kept overnight or longer)": (paper.STT, paper.STT, paper.STAMP_BUY, paper.EXCHANGE, True),
    "Same day (intraday)": (0.0, 0.00025, 0.00003, paper.EXCHANGE, False),
    "Futures": (0.0, 0.0005, 0.00002, 0.0000183, False),
    "Option you buy (price = premium)": (0.0, 0.0015, 0.00003, 0.0003553, False),
}
STEPS = ((250.0, 0.01), (1_000.0, 0.05), (5_000.0, 0.10), (10_000.0, 0.50), (20_000.0, 1.0))          # NSE/CMTR/67133: up to this price, this step
OWN = "My own figure"


def kinds(direction: str) -> list[str]:
    """What can be chosen: shares are not sold short overnight, and a sold option is another kind of risk."""
    return [k for k in KINDS if direction == "long" or k in ("Same day (intraday)", "Futures")] + [OWN]


def step(price: float, option: bool = False) -> float:
    """The smallest price step."""
    return 0.05 if option else next((s for top, s in STEPS if (price < top if top == 250.0 else price <= top)), 5.0)


def round_trip(kind: str, bought: float, sold: float, units: int, slippage_pct: float) -> dict[str, float]:
    """Rupees for buying `units` at `bought` and selling them at `sold`, in parts. Slippage: the percentage given, at least one price step a side."""
    if kind not in KINDS or units <= 0 or min(bought, sold) <= 0 or not 0 <= slippage_pct <= 10:
        raise ValueError(f"no cost for {units} x {kind} at {bought} and {sold}")
    tax_in, tax_out, stamp, exchange, demat = KINDS[kind]
    first, last = bought * units, sold * units
    fees = (first + last) * (exchange + paper.SEBI)
    slip = units * sum(max(p * slippage_pct / 100.0, step(p, kind.startswith("Option"))) for p in (bought, sold))
    out = {"tax (STT)": first * tax_in + last * tax_out, "stamp duty": first * stamp, "exchange and SEBI": fees, "broker": 2 * BROKER, "GST": (fees + 2 * BROKER) * paper.GST,
           "demat charge": paper.DEFAULT_DP if demat else 0.0, "slippage": slip}
    return out | {"all": sum(out.values())}


def per_unit(kind: str, direction: str, entry: float, leave: float, units: int, slippage_pct: float) -> float:
    """The cost of one share or unit when the trade ends at `leave`."""
    bought, sold = (entry, leave) if direction == "long" else (leave, entry)
    return round_trip(kind, bought, sold, units, slippage_pct)["all"] / units


def break_even(kind: str, direction: str, entry: float, units: int, slippage_pct: float) -> float | None:
    """How far the price must move the right way before the trade has paid its own costs, which grow or shrink with that price; None when a short would need a price of zero."""
    last = move = 0.0
    for _ in range(60):          # each round changes the answer by a tenth of the round before, or less
        leave = entry + move if direction == "long" else entry - move
        if leave <= 0:
            return None
        last, move = move, per_unit(kind, direction, entry, leave, units, slippage_pct)
    return max(last, move)          # they differ only where the price step changes: then the dearer one


def sized(size: Callable[[float], Mapping[str, Any]], kind: str, direction: str, entry: float, stop: float, lot: int, slippage_pct: float) -> tuple[Mapping[str, Any], float]:
    """(the trade as `size(cost per unit)` gives it, the cost per unit it was sized with). Each round has fewer shares or as many, so it ends; no share at all is an answer too."""
    cost, found = 0.0, size(0.0)
    while found["qty"] > 0:
        more = per_unit(kind, direction, entry, stop, found["qty"] * lot, slippage_pct)
        if more <= cost:
            break
        cost, found = more, size(more)
    return found, cost

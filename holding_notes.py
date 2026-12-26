"""Before a stock is bought and while it is held: a checklist filled from the filings, the owner's own questions, and what a price could earn under his own assumptions.

Pure (tables in, tables out). A help to think, not a signal: nothing here is scored, ranked or a forecast.
Failure model (written before the code):
- A missing figure must not read as good or bad: it says "not known".
- A rise from a loss is no growth: `fundamental_ratios.growth` leaves it blank, and so does this.
- A loss-making company has no P/E: the calculator refuses instead of showing a number.
- A price read backwards (`needed_growth`) must not read as a forecast: it says what has to happen for a wanted return, and `managed` how many companies did as much, those that fell into a loss counted as not.
- The limits are rules of thumb. They are shown beside the figure, so nobody has to believe them.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import fundamental_ratios as fr
from fund_costs import CESS, LONG_RATE

GOOD, LOOK, UNKNOWN = "good", "look closer", "not known"
# (figure, name, unit, limit, True when higher is better)
RATIO_CHECKS = (("roe", "Return on equity", "%", 15.0, True), ("roce", "Return on capital employed", "%", 15.0, True), ("cash_conversion_cfo_to_profit", "Cash from operations / profit", "x", 0.8, True),
                ("debt_to_equity", "Debt / equity", "x", 1.0, False), ("interest_coverage", "Profit covers interest", "x", 3.0, True))
YEARS_BACK = 3
OWNER_CHECKS = ("Promoters' share of the company", "Promoter shares pledged")
QUESTIONS = {"sells": "What does it sell, and who pays for it?", "needed": "Will people still need it in 10 years? What could replace it?", "edge": "What does it do better than its competitors, and can they copy it?",
             "market": "How big is its market, and is it gaining or losing share?", "prices": "Can it raise prices without losing customers?", "people": "Who runs it, and did they keep earlier promises?",
             "risk": "What is the biggest risk, and is the company strictly regulated?", "wrong": "What would prove me wrong?"}


def _number(value: Any) -> float | None:
    """A finite number or None."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if np.isfinite(value) else None


def _row(name: str, says: str, rule: str, good: bool | None) -> dict[str, str]:
    """One line of the checklist."""
    return {"check": name, "the filings say": says, "rule of thumb": rule, "reading": UNKNOWN if good is None else GOOD if good else LOOK}


def checklist(latest: Mapping[str, Any], history: pd.DataFrame, promoters: Sequence[Any] = (), pledged: Sequence[Any] = ()) -> pd.DataFrame:
    """The part of the checklist the filings can answer. `history`: `fundamentals_view.history`, one row a fiscal year. `promoters` and `pledged`: % by quarter, newest first."""
    out = []
    for key, name, unit, limit, higher in RATIO_CHECKS:
        v = _number(latest.get(key))
        out.append(_row(name, "" if v is None else f"{v:.1f}{unit}", f"{'at least' if higher else 'at most'} {limit:g}{unit}", None if v is None else v >= limit if higher else v <= limit))
    by_year = history.sort_index()
    for key, name in (("revenue", "Sales"), ("net_profit", "Profit")):
        line = by_year[key] if key in by_year else pd.Series(dtype=float)
        change = fr.growth(_number(line.iloc[-1]), _number(line.iloc[-1 - YEARS_BACK])) if len(line) > YEARS_BACK else None
        out.append(_row(f"{name} against {YEARS_BACK} years before", "" if change is None else f"{change:+.0f}%", "higher", None if change is None else change > 0))
    margin = by_year["net_margin"] if "net_margin" in by_year else pd.Series(dtype=float)
    now, then = (_number(margin.iloc[-1]), _number(margin.iloc[-2])) if len(margin) > 1 else (None, None)
    out.append(_row("Profit kept from each 100 of sales", "" if now is None or then is None else f"{now:.1f}, the year before {then:.1f}", "not falling", None if now is None or then is None else now >= then))
    held = [_number(v) for v in promoters]
    now, then = (held[0], held[-1]) if len(held) > 1 else (None, None)
    out.append(_row(OWNER_CHECKS[0], "" if now is None or then is None else f"{now:.1f}%, in the oldest stored quarter {then:.1f}%", "not falling", None if now is None or then is None else now >= then - 0.05))
    v = _number(pledged[0]) if len(pledged) else None
    out.append(_row(OWNER_CHECKS[1], "" if v is None else f"{v:.1f}%", "none", None if v is None else v == 0))
    return pd.DataFrame(out)


def yearly_return(price: float, eps: float, growth_pct: float, exit_pe: float, years: int) -> float | None:
    """% a year from `price` to the price after `years` years when the profit per share grows by `growth_pct` a year and is then paid at `exit_pe`. Without dividends, costs and tax. None when it cannot be worked out (a loss, no price)."""
    if min(price, eps, exit_pe, years) <= 0 or growth_pct <= -100:
        return None
    return ((eps * (1 + growth_pct / 100) ** years * exit_pe / price) ** (1 / years) - 1) * 100


def needed_growth(pe: Any, later_pe: Any, wanted_pct: float, years: int) -> float | None:
    """% a year the profit per share must grow so that today's price earns `wanted_pct` a year over `years` years, when it is then paid at `later_pe`: `yearly_return` read backwards. None without both P/E (a loss, no price)."""
    pe, later_pe = _number(pe), _number(later_pe)
    if pe is None or later_pe is None or min(pe, later_pe, years) <= 0 or wanted_pct <= -100:
        return None
    return ((1 + wanted_pct / 100) * (pe / later_pe) ** (1 / years) - 1) * 100


def managed(grown: pd.Series, needed_pct: float) -> tuple[int, int]:
    """(companies whose profit grew at least that fast, companies counted). `grown`: `fundamentals_view.profit_growth`."""
    return int((grown >= needed_pct).sum()), len(grown)


def after_tax(yearly_pct: float, years: int) -> float:
    """The same % a year once the tax on a long-term gain is paid at the end (12.5% plus 4% cess; the tax-free part of each year is ignored, so this is the cautious side). A loss is taxed nothing."""
    grown = (1 + yearly_pct / 100) ** years
    return ((grown - max(grown - 1, 0) * LONG_RATE * (1 + CESS)) ** (1 / years) - 1) * 100


def return_table(price: float, eps: float, growth_pct: float, exit_pe: float, years: int) -> pd.DataFrame:
    """The same for a worse and a better guess: growth 5 points lower and higher across, the later P/E a quarter lower and higher down."""
    return pd.DataFrame({f"profit {g:+g}% a year": {f"P/E {p:.1f}": yearly_return(price, eps, g, p, years) for p in (exit_pe * 0.75, exit_pe, exit_pe * 1.25)} for g in (growth_pct - 5, growth_pct, growth_pct + 5)})

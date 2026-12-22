"""What a fund investor keeps: XIRR of dated cash flows, a monthly SIP replayed on a NAV history with exit load and Indian equity-fund tax, the drag of the expense ratio, and how much two funds hold in common.

Calculator only (no network, no database, no advice). TAX: equity-oriented funds, resident individual, rates for units sold in FY 2026-27 (checked 22 Dec 2026): 20% on gains on units held 12 months or less;
12.5% on longer ones above Rs 1.25 lakh a year; 4% cess on the tax. NOT covered: surcharge, debt / gold / international funds, units bought before February 2018, other gains in the same year.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
from collections.abc import Mapping, Sequence

import pandas as pd
from scipy.optimize import brentq

OLD_UNITS_BEFORE = pd.Timestamp("2018-02-01")          # units bought earlier may use the 31 Jan 2018 NAV as their cost, which `sip` does not do
SHORT_RATE, LONG_RATE, CESS, LONG_FREE = 0.20, 0.125, 0.04, 125_000.0


def xirr(flows: Sequence[tuple[dt.date, float]]) -> float | None:
    """Yearly return (a fraction) that makes dated cash flows worth nothing in total: money paid in is negative, money received positive. None when all flows have one sign, share one day, or no rate between -99.99% and 10,000% fits."""
    if not flows or not (min(a for _, a in flows) < 0 < max(a for _, a in flows)):
        return None
    start = min(d for d, _ in flows)
    if all(d == start for d, _ in flows):
        return None

    def worth(rate: float) -> float:
        """Value on the first day at this yearly rate."""
        return sum(a / (1.0 + rate) ** ((d - start).days / 365.0) for d, a in flows)
    low, high = -0.9999, 100.0
    if worth(low) * worth(high) > 0:
        return None
    return float(brentq(worth, low, high, xtol=1e-10))


def tax_due(short_gain: float, long_gain: float, *, free: float = LONG_FREE) -> float:
    """Tax with cess on one year's net gains. A short-term loss first reduces the long-term gain; a long-term loss reduces nothing else."""
    if short_gain < 0:
        short_gain, long_gain = 0.0, long_gain + short_gain
    return (SHORT_RATE * short_gain + LONG_RATE * max(long_gain - free, 0.0)) * (1.0 + CESS)


def sip(nav: pd.Series, monthly: float, *, load_pct: float = 0.0, load_days: int = 365) -> dict[str, float | int | None | str]:
    """`monthly` rupees put in at the first NAV of every calendar month and everything sold at the last NAV. Exit load is charged on units held under `load_days`.
    {"instalments", "invested", "value", "load", "tax", "kept", "xirr_before", "xirr_after"} (rates in % a year, before = no load or tax)."""
    if not (monthly > 0 and 0 <= load_pct < 100 and load_days >= 0):
        raise ValueError("the instalment must be positive and the exit load between 0 and 100%")
    if len(nav) < 2 or not (nav > 0).all():
        raise ValueError("a NAV history of at least two points is needed")
    buys = nav.groupby([nav.index.year, nav.index.month]).head(1)
    end, last = nav.index[-1], float(nav.iloc[-1])
    buys = buys[buys.index < end]
    if buys.empty:
        raise ValueError("the history holds no month to invest in")
    value = load = short = long = 0.0
    for day, price in buys.items():
        worth = monthly / float(price) * last
        charge = worth * load_pct / 100.0 if (end - day).days < load_days else 0.0
        gain = worth - charge - monthly
        value, load = value + worth, load + charge
        if end > day + pd.DateOffset(years=1):
            long += gain
        else:
            short += gain
    tax = tax_due(short, long)
    paid = [(d.date(), -monthly) for d in buys.index]
    before, after = xirr([*paid, (end.date(), value)]), xirr([*paid, (end.date(), value - load - tax)])
    return {"instalments": len(buys), "invested": monthly * len(buys), "value": value, "load": load, "tax": tax, "kept": value - load - tax,
            "xirr_before": None if before is None else before * 100.0, "xirr_after": None if after is None else after * 100.0}


def expense_drag(amount: float, years: float, gross_pct: float, expense_pct: float) -> dict[str, float]:
    """{"without", "with", "lost"}: what `amount` grows to at `gross_pct` a year before and after an expense ratio taken off every year."""
    if not (amount > 0 and years > 0 and gross_pct > -100 and 0 <= expense_pct < 100):
        raise ValueError("amount and years must be positive and the expense ratio between 0 and 100%")
    without = amount * (1 + gross_pct / 100.0) ** years
    kept = without * (1 - expense_pct / 100.0) ** years
    return {"without": without, "with": kept, "lost": without - kept}


def parse_holdings(text: str) -> dict[str, float]:
    """{holding: weight %} from a CSV with a name or ISIN column (ISIN preferred) and a weight / % column. A repeated holding is added up; an unreadable weight is a ValueError naming its line."""
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise ValueError(f"not a readable CSV ({exc})") from None
    if not rows:
        raise ValueError("the file is empty")
    header = [h.strip().casefold() for h in rows[0]]
    name = next((i for word in ("isin", "name", "stock", "company", "security", "instrument") for i, h in enumerate(header) if word in h), None)
    weight = next((i for i, h in enumerate(header) if any(w in h for w in ("weight", "%", "percent", "allocation"))), None)
    if name is None or weight is None or name == weight:
        raise ValueError("a holding (ISIN or name) column and a weight column are needed")
    out: dict[str, float] = {}
    for n, cells in enumerate(rows[1:], start=2):
        if len(cells) <= name or not cells[name].strip():
            continue
        if len(cells) <= weight:
            raise ValueError(f"line {n}: no weight for {cells[name].strip()!r}")
        try:
            value = float(cells[weight].replace("%", "").replace(",", ""))
        except ValueError:
            raise ValueError(f"line {n}: unreadable weight {cells[weight]!r}") from None
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"line {n}: impossible weight {cells[weight]!r}")
        key = " ".join(cells[name].split()).upper()
        out[key] = out.get(key, 0.0) + value
    if not out or not 1.0 < sum(out.values()) <= 101.0:
        raise ValueError(f"the weights add up to {sum(out.values()):.2f}: they should be percentages adding up to about 100")
    return out


def overlap(a: Mapping[str, float], b: Mapping[str, float]) -> tuple[float, pd.DataFrame]:
    """(the % of the two funds that is the same money in the same holdings, the shared holdings with both weights, largest shared part first)."""
    shared = sorted(((k, a[k], b[k]) for k in a.keys() & b.keys()), key=lambda r: (-min(r[1], r[2]), r[0]))
    return sum(min(x, y) for _, x, y in shared), pd.DataFrame(shared, columns=["holding", "first fund %", "second fund %"])

"""One stock on one page: what speaks for it and against it in plain lines, its figures beside the middle of its industry, its price against NIFTY, and the companies most like it.

Pure (tables in, tables out); the page reads the data. A description from filings and NSE's lists: nothing is scored or added up, and no line was tested against later prices.
Failure model (written before the code):
- A missing figure must not read as good or bad: it is named under "not known".
- A bank has no operating margin or debt ratio that means anything: it is held against banks, a lender against lenders, never against a factory.
- A middle of fewer than MIN_PEERS known figures is blank, never the figure of two or three companies: counted for every figure on its own.
- A price history shorter than the span (a new share, a new share code after a split) leaves that return blank and says since when it runs.
- NIFTY may be read on another day than the stock: both are taken at the stock's own days, so the two columns cover the same span.
- The options' own range (`options_beside`) and ours must cover the same days from the same close, and both 8 cases in 10: otherwise a gap between them would only be the difference of two yardsticks. Our range knows no results day, the options do.
- Prices on two scales (a jump of 2x, a split the provider missed) would make every return across the jump wrong: the history begins on the newest such day, and that is said. A single broken bar (a price of zero, a low far off) is left out.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import holding_notes as hn
import price_guard
from swing_setups import closed_day

MIN_PEERS = 5                    # companies with a figure before a middle is shown, the stock itself included
LIKE = 6                         # similar companies shown
EIGHT_IN_TEN = 1.2816            # usual sizes of a move each way that hold 8 cases in 10
ALIKE = (0.85, 1.15)             # widths this near each other count as the same
SPANS = {"1 week": pd.DateOffset(weeks=1), "1 month": pd.DateOffset(months=1), "3 months": pd.DateOffset(months=3), "6 months": pd.DateOffset(months=6), "1 year": pd.DateOffset(years=1), "3 years": pd.DateOffset(years=3)}
START_SLACK = 10                 # calendar days the first price of a span may be older than the span (holidays)
FIGURES = {"roce": "ROCE %", "roe": "ROE %", "net_margin": "net margin %", "debt_to_equity": "debt / equity", "pe": "P/E", "pb": "price / book"}
BANK_FIGURES = {c: c for c in ("return on assets %", "return on equity %", "bad loans % (net)", "core capital %", "P/E", "P/B")}
# (figure of `fundamentals_view.bank_table`, unit, limit, True when higher is better); rules of thumb, except core capital: 8% is the RBI's own minimum with its buffer, for banks
BANK_CHECKS = (("return on assets %", 1.0, True), ("return on equity %", 12.0, True), ("bad loans % (net)", 1.0, False), ("bad loans covered %", 70.0, True), ("core capital %", 8.0, True), ("profit growth %", 0.0, True))


def _number(value: Any) -> float | None:
    """A finite number or None."""
    return hn._number(value)


def group_of(symbol: str, table: pd.DataFrame, banks: pd.DataFrame, members: Mapping[str, Mapping[str, str]]) -> tuple[pd.DataFrame, dict[str, str], str]:
    """(the figures of every company it can be compared with, itself included; {column: name}; what they are). Empty when it has no yearly figures."""
    if symbol in banks.index:
        kind = banks.at[symbol, "kind"]
        return banks[banks["kind"] == kind], BANK_FIGURES, {"bank": "banks", "lender": "lenders"}.get(kind, "other finance companies")
    industry = members.get(symbol, {}).get("industry")
    if symbol not in table.index:
        return table.iloc[:0], FIGURES, industry or ""
    if not industry:
        return table.loc[[symbol]], FIGURES, "industry not known"
    return table[[members.get(s, {}).get("industry") == industry for s in table.index]], FIGURES, industry


def middles(group: pd.DataFrame, figures: Iterable[str]) -> dict[str, float | None]:
    """{column: the middle figure of the group}, None where fewer than MIN_PEERS companies have one."""
    out: dict[str, float | None] = {}
    for column in figures:
        known = pd.to_numeric(group[column], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna() if column in group else pd.Series(dtype=float)
        out[column] = float(known.median()) if len(known) >= MIN_PEERS else None
    return out


def similar(symbol: str, group: pd.DataFrame, figures: Mapping[str, str], quarters: pd.DataFrame) -> pd.DataFrame:
    """The stock and the LIKE companies of its group nearest in sales, largest first, then the middle of the whole group, blank for a figure too few of them have. Sales: the newest quarter on file, so a company without one is left out."""
    columns = {"revenue": "sales, last quarter", "revenue vs year ago %": "sales on a year ago %", "profit vs year ago %": "profit on a year ago %"}
    if quarters.empty or symbol not in quarters.index or symbol not in group.index:
        return pd.DataFrame()
    everyone = group[[c for c in figures if c in group]].rename(columns=dict(figures)).join(quarters[list(columns)].rename(columns=columns), how="inner").astype(float)
    sales = everyone["sales, last quarter"]
    if not (_number(sales.get(symbol)) or 0) > 0:
        return pd.DataFrame()
    distance = np.log(sales[sales > 0] / sales[symbol]).abs().sort_values(kind="stable")
    near = everyone.loc[[symbol, *[s for s in distance.index if s != symbol][:LIKE]]].sort_values("sales, last quarter", ascending=False)
    near = near[[*columns.values(), *(c for c in near.columns if c not in columns.values())]]
    middle = middles(group, figures)          # a company without a quarter on file still has its yearly figures
    middle = {figures[c]: v for c, v in middle.items() if figures[c] in near} | {columns[c]: v for c, v in middles(quarters.loc[quarters.index.isin(group.index)], columns).items()}
    if any(v is not None for v in middle.values()):
        near.loc["middle"] = pd.Series(middle, dtype=float)
    return near


def bank_lines(row: Mapping[str, Any]) -> pd.DataFrame:
    """The checklist of `holding_notes` for a bank or lender, on the figures that mean something there. Bad loans and core capital are asked of banks only when the filing names them."""
    out = []
    for name, limit, higher in BANK_CHECKS:
        v = _number(row.get(name))
        if row.get("kind") != "bank" and name in ("core capital %", "bad loans covered %"):
            continue
        if row.get("kind") == "other finance" and name.startswith("bad loans"):
            continue
        out.append(hn._row(name.removesuffix(" %").replace(" %", "").capitalize(), "" if v is None else f"{v:.1f}%", f"{'at least' if higher else 'at most'} {limit:g}%", None if v is None else v >= limit if higher else v <= limit))
    return pd.DataFrame(out)


def quarter_lines(quarters: pd.DataFrame) -> pd.DataFrame:
    """Sales and profit of the newest quarter against the same quarter a year before, as checklist rows."""
    out = []
    for name, label in (("revenue", "Sales"), ("profit", "Profit")):
        if quarters.empty:
            out.append(hn._row(f"{label} of the last quarter", "", "above a year ago", None))
            continue
        top = quarters.iloc[0]
        change, turned = _number(top[f"{name} vs year ago %"]), top["turned"] if name == "profit" else ""
        month = f"{dt.date.fromisoformat(str(quarters.index[0])):%b %Y}"
        good = change > 0 if change is not None else {"loss to profit": True, "profit to loss": False, "loss in both": False}.get(turned)
        out.append(hn._row(f"{label} of the quarter to {month}", f"{change:+.0f}% on a year ago" if change is not None else f"{turned} against a year ago" if turned else "", "above a year ago", good))
    return pd.DataFrame(out)


def for_and_against(checks: Sequence[pd.DataFrame], reasons: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """(what speaks for it, what to look at twice, what no filing here answers). `reasons`: `safety_filter.reasons`, the exchange's lists and the company's news, first because they can stop a trade."""
    good, careful, unknown = [], [r[:1].upper() + r[1:] for r in reasons], []
    for table in checks:
        for row in table.to_dict("records"):
            limit = f" (rule of thumb: {row['rule of thumb']})" if any(c.isdigit() for c in row["rule of thumb"]) else ""          # "higher" or "not falling" needs no telling
            line = f"{row['check']}: {row['the filings say']}{limit}"
            if row["reading"] == hn.UNKNOWN:
                unknown.append(row["check"])
            else:
                (good if row["reading"] == hn.GOOD else careful).append(line)
    return good, careful, unknown


def usable_bars(bars: pd.DataFrame) -> tuple[pd.DataFrame, dt.date | None]:
    """(the bars that can be compared with each other, without broken ones; the day they begin when earlier ones are on another scale, else None)."""
    if bars.empty:
        return bars, None
    bars = bars[~price_guard.bar_flags(bars)[["INVALID", "RANGE"]].any(axis=1)]
    if bars.empty:
        return bars, None
    jumps = price_guard.bar_flags(bars)[["JUMP", "RATIO"]].any(axis=1)
    if not jumps.any():
        return bars, None
    last = bars.index[jumps][-1]
    return bars[bars.index >= last], pd.Timestamp(last).date()


def year_range(bars: pd.DataFrame) -> dict[str, Any] | None:
    """{"low", "high", "last", "place" (0 at the low, 1 at the high), "since", "day", "change"} over the last year of bars; None without two of them."""
    if len(bars) < 2:
        return None
    year = bars[bars.index > bars.index[-1] - pd.DateOffset(years=1)]
    low, high, last = float(year["Low"].min()), float(year["High"].max()), float(bars["Close"].iloc[-1])
    return {"low": low, "high": high, "last": last, "place": min(max((last - low) / (high - low), 0.0), 1.0) if high > low else 0.5, "since": pd.Timestamp(year.index[0]).date(),
            "whole": (year.index[0] - (bars.index[-1] - pd.DateOffset(years=1))).days <= START_SLACK, "day": pd.Timestamp(bars.index[-1]).date(), "change": (last / float(bars["Close"].iloc[-2]) - 1) * 100}


def returns(close: pd.Series, bench: pd.Series | None) -> pd.DataFrame:
    """One row a span: the change of the stock and of NIFTY in % between the same two days, and the difference in points. Blank where the history does not reach back. Without dividends."""
    out = {}
    for name, span in SPANS.items():
        row = {"this stock %": np.nan, "NIFTY 50 %": np.nan, "difference": np.nan}
        if len(close):
            end = close.index[-1]
            before = close[close.index <= end - span]
            if len(before) and ((end - span) - before.index[-1]).days <= START_SLACK:
                start = before.index[-1]
                row["this stock %"] = (close.iloc[-1] / before.iloc[-1] - 1) * 100
                if bench is not None and start in bench.index and end in bench.index:
                    row["NIFTY 50 %"] = (bench[end] / bench[start] - 1) * 100
                    row["difference"] = row["this stock %"] - row["NIFTY 50 %"]
        out[name] = row
    return pd.DataFrame.from_dict(out, orient="index")


def against_nifty(close: pd.Series, bench: pd.Series | None, symbol: str) -> pd.DataFrame:
    """The last year of both on one scale: 100 on its first day. The stock alone when NIFTY shares fewer than two of its days."""
    year = close[close.index > close.index[-1] - pd.DateOffset(years=1)].rename(symbol).to_frame()
    if bench is not None and len(both := year.join(bench.rename("NIFTY 50"), how="inner")) > 1:
        year = both
    return year / year.iloc[0] * 100


def exchange_facts(symbol: str, lists: Sequence[Mapping[str, Any]], today: dt.date) -> list[str]:
    """What NSE's lists say that is neither good nor bad: the next results day and the daily price limit. A list that was not read says nothing here (`safety_filter.listed` names it)."""
    found = {r["key"] if r["kind"] == "surveillance" else r["kind"]: r.get("detail") or {} for r in lists}
    out = []
    ahead = sorted(d for text in found.get("results_date", {}).get(symbol, ()) if (d := dt.date.fromisoformat(text)) >= today)
    if ahead:
        out.append(f"next results {ahead[0]:%d %b %Y}")
    band = _number(found.get("price_band", {}).get(symbol))
    if band:
        out.append(f"NSE lets it move at most {band:g}% a day")
    return out


def options_beside(now: Mapping[str, Any], figures: Mapping[str, Any], today: dt.date) -> dict[str, Any] | None:
    """How far the option prices say the stock goes until their expiry, beside our own range for the same sessions: {"until", "sessions", "options", "ours" (low, high), "says"}. `now`: `stock_ranges.one`; `figures`: the stored option figures of the same day.
    Ours: the nearest shorter forecast, wider with the root of the time. None without a volatility, and when the expiry is today or past, or further off than our longest forecast."""
    iv, until = _number(figures.get("atm_iv")), figures.get("option_expiry")
    if not iv or iv <= 0 or not until or (until := dt.date.fromisoformat(until)) <= today:
        return None
    days = (until - now["day"]).days
    sessions = sum(not closed_day(now["day"] + dt.timedelta(days=n)) for n in range(1, days + 1))
    if not 1 <= sessions <= max(now["ends"]):
        return None
    near = max(h for h in now["ends"] if h <= sessions)
    ours = [float(np.log(end / now["price"])) * (sessions / near) ** 0.5 for end in now["ends"][near]]
    theirs = EIGHT_IN_TEN * iv / 100 * (days / 365) ** 0.5
    wide = 2 * theirs / (ours[1] - ours[0])
    says = "less movement than our range" if wide < ALIKE[0] else "more movement than our range" if wide > ALIKE[1] else "about as much movement as our range"
    return {"until": until, "sessions": sessions, "options": tuple(now["price"] * float(np.exp(x)) for x in (-theirs, theirs)), "ours": tuple(now["price"] * float(np.exp(x)) for x in ours), "says": says}


def compared(closes: dict[str, pd.Series], span: pd.DateOffset) -> tuple[pd.DataFrame, list[str]]:
    """(every close on the days all have, 100 on the first one shown; the names whose prices begin too late for the whole span)."""
    both = pd.concat(closes, axis=1, join="inner").dropna()
    if both.empty:
        return both, []
    start = both.index[-1] - span
    shown = both[both.index >= start]
    return shown / shown.iloc[0] * 100.0, [n for n, c in closes.items() if (c.dropna().index[0] - start).days > START_SLACK]


def compared_table(side: pd.DataFrame) -> pd.DataFrame:
    """One line a name: change, deepest fall from a top and yearly volatility over the days shown; in the order chosen."""
    return pd.DataFrame({"name": side.columns, "change %": (side.iloc[-1] - 100.0).to_numpy(), "deepest fall %": ((side / side.cummax() - 1.0).min() * 100.0).to_numpy(), "ups and downs in a year %": (side.pct_change().std(ddof=1) * np.sqrt(252) * 100.0).to_numpy()})

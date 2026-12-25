"""Tables for the page "ETF, IPO and currency" from what the evening load stores (`other_segments`). A description: nothing is scored, ranked or a signal; rows are listed by group and name.

Failure model (written before the code):
- Nothing stored for a part: an empty table, which the page names; it never hides another part. Each part keeps its own day.
- A missing figure stays blank and gives no warning; blank is never zero.
- An issue price against a price of now is only shown for a listed company with both, and never for one whose issue is still to come.
`read` is the only impure function (one READ ONLY transaction).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

import fo_positioning as fop

FUND_COLUMNS = ("price", "worth of what it holds", "price above worth %", "day %", "30 days %", "a year %", "traded (cr)", "follows")
TOO_DEAR, THIN_CRORE = 2.0, 0.1
CURRENCY_DAYS = 400
PAIR_NAMES = {"USDINR": "US dollar in rupees", "EURINR": "Euro in rupees", "GBPINR": "Pound in rupees", "JPYINR": "100 yen in rupees", "EURUSD": "Euro in dollars", "GBPUSD": "Pound in dollars", "USDJPY": "Dollar in yen"}
BACK = {"5 days %": 7, "a month %": 30, "3 months %": 91}
FUNDS_SQL = "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'etf' ORDER BY trade_date DESC LIMIT 1"
ISSUES_SQL = "SELECT DISTINCT ON (key) key, trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'ipo' AND symbol = '*' ORDER BY key, trade_date DESC"
BIDS_SQL = "SELECT DISTINCT ON (symbol) symbol, trade_date, value, detail FROM quant_app.exchange_daily_facts WHERE kind = 'ipo' AND key = 'bids' AND trade_date >= %s ORDER BY symbol, trade_date DESC"
CURRENCY_SQL = "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'currency' AND trade_date >= %s ORDER BY trade_date"
Rows = Iterable[Mapping[str, Any]]


def read(repo: Any, today: dt.date) -> dict[str, list[dict[str, Any]]]:
    """{"funds", "issues", "bids", "currency"}: the stored rows behind the tables."""
    return fop._read(repo, {"funds": (FUNDS_SQL, ()), "issues": (ISSUES_SQL, ()), "bids": (BIDS_SQL, (today - dt.timedelta(days=200),)), "currency": (CURRENCY_SQL, (today - dt.timedelta(days=CURRENCY_DAYS),))})


def _note(row: Mapping[str, Any]) -> str:
    """Why to look twice at a fund, in words; empty when the figures give no reason."""
    out = []
    if row["price above worth %"] > TOO_DEAR:
        out.append(f"costs {row['price above worth %']:.0f}% more than it holds")
    if row["traded (cr)"] < THIN_CRORE:
        out.append("hardly traded: hard to sell at a fair price")
    return "; ".join(out)


def funds(rows: Rows) -> tuple[pd.DataFrame, dt.date | None]:
    """(one row a fund, by what it follows and by name, with a reason to look twice; the day)."""
    stored = next(iter(rows), None)
    if stored is None or not stored["detail"]:
        return pd.DataFrame(), None
    table = pd.DataFrame.from_dict(stored["detail"], orient="index", columns=list(FUND_COLUMNS))
    table[list(FUND_COLUMNS[:-1])] = table[list(FUND_COLUMNS[:-1])].astype(float)
    table.insert(0, "look twice", table.apply(_note, axis=1))
    return table.rename_axis("fund").reset_index().sort_values(["follows", "fund"], key=lambda s: s.str.casefold(), ignore_index=True), stored["trade_date"]


def _issue_rows(rows: Rows, key: str) -> tuple[dict[str, list[Any]], dt.date | None]:
    """The newest stored list of this kind and its day."""
    row = next((r for r in rows if r["key"] == key), None)
    return (dict(row["detail"] or {}), row["trade_date"]) if row else ({}, None)


def _times(bid: Mapping[str, Any] | None) -> dict[str, float | None]:
    """How often the shares were asked for, in all and by group; blank without a bid page."""
    asked = (bid["detail"] or {}) if bid else {}
    return {"asked for, times": float(bid["value"]) if bid and bid["value"] is not None else None, **{f"{who}, times": asked.get(who) for who in ("institutions", "wealthy investors", "small investors")}}


def coming(rows: Rows, bids: Rows, today: dt.date) -> tuple[pd.DataFrame, dt.date | None]:
    """(issues still to open or open now, by first day, with the bids so far; the day the list was read)."""
    asked = {r["symbol"]: r for r in bids}
    listed, day = _issue_rows(rows, "coming")
    return pd.DataFrame([{"company": v[0], "symbol": s, "size": v[1], "opens": v[2], "closes": v[3], "price range": v[4], "kind": v[5], **_times(asked.get(s))} for s, v in sorted(listed.items(), key=lambda i: (i[1][2], i[0])) if v[3] >= today.isoformat()]), day


def past(rows: Rows, bids: Rows) -> tuple[pd.DataFrame, dt.date | None]:
    """(finished issues, newest first: how often each group asked for its shares, issue price, price now and the change; the day)."""
    listed, day = _issue_rows(rows, "past")
    asked = {r["symbol"]: r for r in bids}
    out = []
    for symbol, v in sorted(listed.items(), key=lambda i: (i[1][3], i[0]), reverse=True):
        issue, now = v[5], v[7]
        out.append({"company": v[0], "symbol": symbol, "size": v[1], "closed": v[3], "listed": v[6], "issue price": issue, "price now": now, "since the issue %": (now / issue - 1.0) * 100.0 if issue and now else None,
                    **_times(asked.get(symbol))})
    return pd.DataFrame(out), day


def past_facts(table: pd.DataFrame) -> dict[str, dict[str, float]]:
    """{size: number listed with both prices, share now above the issue price, the middle result} for the listed companies: what happened, no forecast."""
    done = table.dropna(subset=["since the issue %"]) if len(table) else table
    return {str(size): {"listed": len(g), "above %": float((g["since the issue %"] > 0).mean() * 100.0), "middle %": float(g["since the issue %"].median())} for size, g in done.groupby("size")} if len(done) else {}


def currency(rows: Rows) -> tuple[pd.DataFrame, pd.DataFrame, dt.date | None]:
    """(one row a pair on the newest day, the reference rate by day and pair, the day). A change over a time is against the last stored day at least that long ago; blank until one is stored."""
    days = {r["trade_date"]: r["detail"] or {} for r in rows}
    if not days:
        return pd.DataFrame(), pd.DataFrame(), None
    rate = pd.DataFrame.from_dict({day: {pair: v[0] for pair, v in detail.items()} for day, detail in days.items()}, orient="index").sort_index().astype(float)
    day = max(days)
    out = []
    for pair, name in PAIR_NAMES.items():
        if (v := days[day].get(pair)) is None:
            continue
        now = v[0]
        changes = {}
        for label, back in BACK.items():
            before = rate.loc[[d for d in rate.index if d <= day - dt.timedelta(days=back)], pair].dropna() if pair in rate else pd.Series(dtype=float)
            changes[label] = (now / before.iloc[-1] - 1.0) * 100.0 if now and len(before) else None
        out.append({"pair": name, "rate": now, **changes, "nearest future": v[1], "future's day %": v[2], "expires": v[3], "future above rate %": (v[1] / now - 1.0) * 100.0 if now else None, "open contracts": v[4], "traded contracts": v[5]})
    return pd.DataFrame(out), rate, day

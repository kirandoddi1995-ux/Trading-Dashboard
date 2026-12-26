"""Point-in-time storage of company statements and shareholding (descriptive research data only; nothing here is wired into scoring).

Pure functions turn a Moneycontrol statement payload (INR crore, newest year first) into rows for `quant_app.fundamental_filings`, and a holding dict into a row for
`quant_app.shareholding_snapshots`. Rows are insert-only (content-hash key, ON CONFLICT DO NOTHING): a restated figure is a new row and the old one stays.
`available_at` is the filing date when the caller knows it, otherwise the fetch time (conservative: history loaded today is usable only from today).
`ratio_inputs` rebuilds the `cur`/`prev`/`prev2` dicts that `fundamental_ratios` needs, using only rows public by `as_of`.
The provider's real figures are licensed: they live in the database, never in the repo (tests use invented numbers).
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

log = logging.getLogger(__name__)
SCHEMA = "quant_app"
SOURCE = "moneycontrol-com/equities/get_stock_financials"
STATEMENTS = ("profit-loss", "balance-sheet", "cash-flow")
HOLDING_KEYS = ("promoter", "fii", "dii", "public", "pledged", "mutual_funds", "retail")

# Provider line key -> ratio-input name, per statement. INR crore as published.
DIRECT = {
    "profit-loss": {"TotalOperatingRevenues": "revenue", "OtherIncome": "other_income", "FinanceCosts": "interest_expense", "DepreciationAndAmortisationExpenses": "depreciation",
                    "ProfitLossBeforeTax": "pbt", "BasicEPS": "eps"},
    "balance-sheet": {"TotalAssets": "total_assets", "TotalCurrentAssets": "current_assets", "TotalCurrentLiabilities": "current_liabilities", "Inventories": "inventory",
                      "TradeReceivables": "receivables", "TradePayables": "payables", "CashAndCashEquivalents": "cash", "TotalShareHoldersFunds": "equity",
                      "TotalReservesAndSurplus": "retained_earnings", "LongTermBorrowings": "long_term_debt"},
    "cash-flow": {"NetCashFlowFromOperatingActivities": "cfo"},
}
COST_KEYS = ("CostOfMaterialsConsumed", "PurchaseOfStockInTrade", "OperatingAndDirectExpenses", "ChangesIninventoriesOfFGWIPAndStockInTrade")


def period_end(label: str) -> date:
    """Last day of the fiscal period a label such as `Mar 26` names (two-digit years are 20yy)."""
    m = re.fullmatch(r"\s*([A-Za-z]{3})\s+(\d{2}|\d{4})\s*", str(label))
    if not m or m.group(1).title() not in calendar.month_abbr:
        raise ValueError(f"unrecognised period label: {label!r}")
    year = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
    month = list(calendar.month_abbr).index(m.group(1).title())
    return date(year, month, calendar.monthrange(year, month)[1])


def _value(items: Mapping[str, Sequence], key: str, i: int) -> float | None:
    """The i-th period's value of a provider line, None when the line or the value is absent."""
    values = items.get(key)
    if values is None or i >= len(values) or values[i] is None:
        return None
    return float(values[i])


def canonical_lines(statement: str, items: Mapping[str, Sequence], i: int) -> dict[str, float]:
    """Ratio inputs for period index `i` of one statement. Derived lines: ebit = pbt + finance costs - other income; ebitda = ebit + depreciation; total_debt = long + short term borrowings
    (the current portion of long-term debt sits in other current liabilities and is not separable); total_liabilities = total assets - shareholders' funds (minority interest counts
    as a liability); gross_profit = revenue - materials, purchases, direct expenses and inventory change, only when materials or purchases are non-zero (services companies have none, so no gross profit rather than a meaningless one); dividends are stored negative.
    Capex is not in this provider's cash flow, so it is never stored (FCF stays undefined rather than guessed)."""
    out = {name: v for key, name in DIRECT[statement].items() if (v := _value(items, key, i)) is not None}
    if statement == "profit-loss":
        profit = _value(items, "ProfitLossAfterMIAndAssociates", i)
        if profit is None:
            profit = _value(items, "ProfitLossForThePeriod", i)
        if profit is not None:
            out["net_profit"] = profit
        if "pbt" in out and "interest_expense" in out:
            out["ebit"] = out["pbt"] + out["interest_expense"] - out.get("other_income", 0.0)   # operating: other income never lifts EBIT/EBITDA (same rule as the NSE parser)
            if "depreciation" in out:
                out["ebitda"] = out["ebit"] + out["depreciation"]
        dividend = _value(items, "EquityShareDividend", i)
        if dividend is not None:
            out["dividends_paid"] = -abs(dividend)
        costs = [_value(items, k, i) for k in COST_KEYS]
        if "revenue" in out and any(_value(items, k, i) for k in COST_KEYS[:2]):   # a services company reports zero materials and purchases: no gross profit
            out["gross_profit"] = out["revenue"] - sum(c for c in costs if c is not None)
    elif statement == "balance-sheet":
        long_term, short_term = _value(items, "LongTermBorrowings", i), _value(items, "ShortTermBorrowings", i)
        if long_term is not None or short_term is not None:
            out["total_debt"] = (long_term or 0.0) + (short_term or 0.0)
        if "total_assets" in out and "equity" in out:
            out["total_liabilities"] = out["total_assets"] - out["equity"]
    return out


def parse_statement(payload: Mapping[str, Any], statement: str) -> list[tuple[date, dict[str, float]]]:
    """(period_end, canonical lines) for each period of a provider payload, newest first. A period with no usable line is dropped."""
    if statement not in DIRECT:
        raise ValueError(f"statement not ingested: {statement}")
    items = {li["key"]: li.get("values") or [] for li in payload.get("line_items") or [] if li.get("key")}
    rows = []
    for i, label in enumerate(payload.get("periods") or []):
        lines = canonical_lines(statement, items, i)
        if lines:
            rows.append((period_end(label), lines))
    return rows


def filing_row(symbol: str, end: date, basis: str, statement: str, lines: Mapping[str, float], *, observed_at: datetime, available_at: datetime | None = None,
               period_type: str = "annual", source: str = SOURCE) -> dict[str, Any]:
    """One `fundamental_filings` row. The key is a hash of the content, so identical figures are one row and a restatement is a new one."""
    if basis not in ("consolidated", "standalone") or period_type not in ("annual", "quarterly"):
        raise ValueError(f"bad basis or period type: {basis}, {period_type}")
    body = json.dumps({k: lines[k] for k in sorted(lines)}, separators=(",", ":"))
    origin = "" if source.startswith(SOURCE) else f"{source}|"   # another provider's identical figures stay a separate row (own publication time); Moneycontrol keys are unchanged
    key = hashlib.sha256(f"{origin}{symbol}|{end.isoformat()}|{period_type}|{basis}|{statement}|{body}".encode()).hexdigest()
    return {"filing_id": key, "symbol": symbol, "period_end": end, "period_type": period_type, "basis": basis, "statement": statement, "source": source,
            "available_at": available_at or observed_at, "observed_at": observed_at, "lines": body}


def rows_from_payload(symbol: str, payload: Mapping[str, Any], statement: str, *, observed_at: datetime, available_at: datetime | None = None) -> list[dict[str, Any]]:
    """Filing rows for every period in one provider payload, on the basis the provider actually returned (it falls back to standalone when there is no consolidated)."""
    basis = payload.get("basis") or "consolidated"
    return [filing_row(symbol, end, basis, statement, lines, observed_at=observed_at, available_at=available_at) for end, lines in parse_statement(payload, statement)]


def shareholding_row(symbol: str, quarter_end: date, holding_pct: Mapping[str, float | None], *, observed_at: datetime, available_at: datetime | None = None, origin: str = "") -> dict[str, Any]:
    """One `shareholding_snapshots` row from percentages of promoter, fii, dii, public and pledged holding. Each must be 0-100; unknown ones are left out, and at least one is needed.
    `origin` makes the key belong to one publication, so a filing that restores earlier figures is a new row; without it identical figures are one row."""
    clean = {}
    for key in HOLDING_KEYS:
        value = holding_pct.get(key)
        if value is None:
            continue
        if not 0.0 <= float(value) <= 100.0:
            raise ValueError(f"{key} holding {value} outside 0-100")
        clean[key] = float(value)
    if not clean:
        raise ValueError("no holding percentages given")
    body = json.dumps({k: clean[k] for k in sorted(clean)}, separators=(",", ":"))
    key = hashlib.sha256(f"{origin}{symbol}|{quarter_end.isoformat()}|{body}".encode()).hexdigest()
    return {"snapshot_id": key, "symbol": symbol, "quarter_end": quarter_end, "available_at": available_at or observed_at, "observed_at": observed_at, "holding_pct": body}


FILINGS_SQL = (f"INSERT INTO {SCHEMA}.fundamental_filings(filing_id,symbol,period_end,period_type,basis,statement,source,available_at,observed_at,lines) "
               "VALUES (%(filing_id)s,%(symbol)s,%(period_end)s,%(period_type)s,%(basis)s,%(statement)s,%(source)s,%(available_at)s,%(observed_at)s,%(lines)s::jsonb) "
               "ON CONFLICT(filing_id) DO NOTHING")
HOLDINGS_SQL = (f"INSERT INTO {SCHEMA}.shareholding_snapshots(snapshot_id,symbol,quarter_end,available_at,observed_at,holding_pct) "
                "VALUES (%(snapshot_id)s,%(symbol)s,%(quarter_end)s,%(available_at)s,%(observed_at)s,%(holding_pct)s::jsonb) ON CONFLICT(snapshot_id) DO NOTHING")


def insert_rows(repo: Any, sql: str, rows: Iterable[Mapping[str, Any]]) -> int:
    """Insert rows with `sql` in one transaction through `repo.connect()`; returns how many were new. A failure rolls everything back and is raised (no partial load)."""
    rows = list(rows)
    new = 0
    with repo.connect() as conn:
        with conn.cursor() as cur:
            for row in rows:
                cur.execute(sql, row)
                new += max(cur.rowcount, 0)
        conn.commit()
    log.info("fundamental_ingest: %d rows offered, %d new", len(rows), new)
    return new


def _operating(lines: dict[str, float]) -> dict[str, float]:
    """Copy of `lines` with ebit and ebitda recomputed without other income (older stored Moneycontrol rows included it); unchanged when pbt or finance costs are missing, idempotent for rows already derived this way."""
    if "pbt" not in lines or "interest_expense" not in lines:
        return lines
    out = dict(lines, ebit=lines["pbt"] + lines["interest_expense"] - lines.get("other_income", 0.0))
    if "depreciation" in lines:
        out["ebitda"] = out["ebit"] + lines["depreciation"]
    return out


PROFIT_DIFFERS = 0.05         # a profit this far from the one the company's own EPS confirms is a wrong line of the filing


OWN_EQUITY, SAME_EQUITY = "nse-xbrl/", 0.01


def _owners_equity(rows: Sequence[Mapping[str, Any]], best: dict[tuple[date, str], Mapping[str, Any]]) -> None:
    """One meaning of equity: the part of the parent's own shareholders, because the profit is theirs too. NSE's own balance sheet has it. DataStandard's file of the same year counts the outside owners of
    subsidiaries in (26 Dec 2026: 203 of 593 years more than 1% too high, Reliance 20%, everything else equal) and is dated later, so it won. NSE's file now speaks where there is one; a year without it
    keeps its equity only when the two files agree in the years that have both."""
    sheets = [r for r in rows if r["statement"] == "balance-sheet"]
    equity = lambda r: _lines(r).get("equity")
    own: dict[date, Mapping[str, Any]] = {}
    for r in sheets:          # a file without the equity line (LT, year to March 2025) says nothing here and must not replace one that has it
        if str(r.get("source") or "").startswith(OWN_EQUITY) and equity(r) is not None and (r["period_end"] not in own or r["available_at"] > own[r["period_end"]]["available_at"]):
            own[r["period_end"]] = r
    other = [(equity(r), equity(own[r["period_end"]])) for r in sheets if r["period_end"] in own and not str(r.get("source") or "").startswith(OWN_EQUITY)]
    apart = any(a is not None and b is not None and abs(a - b) > SAME_EQUITY * abs(b) for a, b in other)
    for end, statement in list(best):
        if statement != "balance-sheet":
            continue
        if end in own:
            best[end, statement] = {**own[end], "lines": {**_lines(best[end, statement]), **_lines(own[end])}}          # a line that only the other file has stays
        elif apart:
            best[end, statement] = {**best[end, statement], "lines": {k: v for k, v in _lines(best[end, statement]).items() if k not in ("equity", "total_liabilities")}}


def _lines(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """The figures of a stored row."""
    return json.loads(row["lines"]) if isinstance(row["lines"], str) else row["lines"]


def ratio_years(rows: Iterable[Mapping[str, Any]], basis: str = "consolidated", as_of: datetime | None = None, *, bank: bool = False) -> list[tuple[date, dict[str, float]]]:
    """`[(fiscal year end, lines), ...]` newest first, merged across statements, from one symbol's annual rows of one basis.
    Rows not yet public at `as_of` are ignored; where the same period and statement appear twice the row with the latest `available_at` wins, except for the balance sheet (`_owners_equity`).
    A stored profit that differs from the one confirmed by the EPS (`net_profit_checked`, any source) is replaced by it. `bank=True` reads the rows of banks and lenders instead, which are left out otherwise.
    The list stops at the first gap in the fiscal years (period ends not about a year apart), so the next entry is always the year before."""
    checked: dict[date, tuple[datetime, float]] = {}
    best: dict[tuple[date, str], Mapping[str, Any]] = {}
    used = []
    for r in rows:
        if r["basis"] != basis or r["period_type"] != "annual" or (r["statement"] == "bank") is not bank or (as_of is not None and r["available_at"] > as_of):
            continue
        used.append(r)
        sure = _lines(r).get("net_profit_checked")
        if sure is not None and (r["period_end"] not in checked or r["available_at"] > checked[r["period_end"]][0]):
            checked[r["period_end"]] = (r["available_at"], sure)
        k = (r["period_end"], r["statement"])
        if k not in best or r["available_at"] > best[k]["available_at"]:
            best[k] = r
    _owners_equity(used, best)
    merged: dict[date, dict[str, float]] = {}
    for (end, _), r in best.items():
        merged.setdefault(end, {}).update(_lines(r))
    for end, (_, sure) in checked.items():
        if "net_profit" in merged[end] and abs(merged[end]["net_profit"] - sure) > PROFIT_DIFFERS * abs(sure):
            merged[end]["net_profit"] = sure
    ends = sorted(merged, reverse=True)
    keep = ends[:1]
    for e in ends[1:]:
        if not 350 <= (keep[-1] - e).days <= 380:
            break
        keep.append(e)
    return [(e, _operating(merged[e])) for e in keep]


def ratio_inputs(rows: Iterable[Mapping[str, Any]], basis: str = "consolidated", as_of: datetime | None = None) -> list[dict[str, float]]:
    """`[cur, prev, prev2, ...]` line dicts (newest fiscal year first) that `fundamental_ratios` needs: `ratio_years` without the dates."""
    return [lines for _, lines in ratio_years(rows, basis, as_of)]

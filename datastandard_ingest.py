"""Annual company statements from the DataStandard `screen_companies` (compact) result, shaped into `quant_app.fundamental_filings` rows (descriptive research data only).

DataStandard gives the figures exactly as filed with the exchange (XBRL), in rupees; the table stores INR crore, so every money line is divided by 10^7.
Rules that keep this source from corrupting the Moneycontrol rows already stored:
  * fill-only: `fill_only` drops every symbol the table already holds from any source, so no company's history mixes two sources' definitions (growth across the join would be distorted);
  * operating EBIT: `ebit = pbt + finance costs - other income` (the project rule). When the filing gives no other income, `pbt` is not stored at all, because the read-time EBIT
    (`fundamental_ingest._operating`) would otherwise silently include other income; those ratios stay undefined rather than wrong;
  * only full years: a period needs an empty quarter and either no start date (annual-report rows) or a start about a year before the period end; a quarter, half-year or any other
    length is dropped whole, balance sheet included, so an interim balance sheet is never stored as an annual one. A company that moved its year end files figures for 15 or 18 months under a
    twelve-month label (seen: IGIL and SIEMENS, FY2026): the provider says so in `covers_period`, and such a period is dropped too;
  * `available_at` = period end + 90 days. The compact result carries no filing date, and 90 days is a conservative bound on the 60-day results deadline: never earlier than the real
    filing, so a back-test cannot look ahead (the exact filing date can be added later);
  * EPS (basic, rupees per share, as filed, unrounded) goes into the `ratios` statement undivided, only beside profit-and-loss lines: the page implies shares = net profit / EPS, so without it P/E, P/B, EV and the yields stay blank;
  * "Other equity" (all reserves, securities premium included) goes into the `ratios` statement as `retained_earnings`, the only filed stand-in for Altman's retained earnings and the same
    definition the Moneycontrol rows use (TotalReservesAndSurplus). It sits beside EPS, not in the balance sheet, so the backfill never has to rewrite a stored balance-sheet row;
  * `source` carries the filing's document id, so every stored figure traces back to its filing;
  * missing or non-finite numbers are dropped, never zero-filled (a filed zero, such as no borrowings, is kept; only a zero owners' profit beside a non-zero profit for the period is treated as unfilled).
The provider's figures are licensed: they live in the database, never in the repo (tests use invented numbers).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Mapping

import fundamental_ingest as fi

SOURCE = "datastandard-xbrl/screen_companies"
CRORE = 1e7
LAG_DAYS = 90
SYMBOL = re.compile(r"[A-Z0-9&_-]{1,20}")
# DataStandard line name -> ratio-input name, per statement. Rupees as filed.
DIRECT = {
    "profit-loss": {"Revenue from operations": "revenue", "Other income": "other_income", "Finance costs": "interest_expense",
                    "Depreciation depletion and amortisation expense": "depreciation", "Profit before tax": "pbt"},
    "balance-sheet": {"Assets": "total_assets", "Equity": "equity", "Current assets": "current_assets", "Current liabilities": "current_liabilities",
                      "Inventories": "inventory", "Trade receivables current": "receivables", "Trade payables current": "payables",
                      "Cash and cash equivalents": "cash", "Borrowings noncurrent": "long_term_debt"},
    "cash-flow": {"Cash flows from used in operating activities": "cfo"},
}
NET_PROFIT = ("Profit or loss attributable to owners of parent", "Profit loss for period")   # first one present wins
BORROWINGS = ("Borrowings current", "Borrowings noncurrent")
CAPEX = "Purchase of property plant and equipment classified as investing activities"
DIVIDENDS = "Dividends paid classified as financing activities"
EPS = "Basic earnings loss per share from continuing and discontinued operations"   # rupees per share, as filed (not crore)
OTHER_EQUITY = "Other equity"   # rupees as filed; reserves incl. securities premium, so it overstates true retained earnings
LINE_NAMES = tuple(dict.fromkeys([n for m in DIRECT.values() for n in m] + list(NET_PROFIT) + list(BORROWINGS) + [CAPEX, DIVIDENDS, EPS, OTHER_EQUITY]))
STATEMENTS = ("profit-loss", "balance-sheet", "cash-flow", "ratios")
META = ("company", "fiscal_year", "period_start", "period_end", "basis", "document_id")


def crore(value: Any) -> float | None:
    """Rupees as INR crore rounded to 0.01; None for a missing, boolean, non-numeric or non-finite value."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(value / CRORE, 2)


def is_year(start: Any, end: date, quarter: Any = None) -> bool:
    """True for a full-year period: no quarter, and either no start date (annual-report rows often have none; a full year is the provider's meaning of an empty quarter) or a
    start about twelve months before `end`. A quarter, half-year, unreadable start or any other length is not a full year."""
    if quarter is not None:
        return False
    if start is None:
        return True
    try:
        days = (end - date.fromisoformat(str(start))).days + 1
    except ValueError:
        return False
    return 350 <= days <= 380


def lines_by_statement(get: Mapping[str, Any]) -> dict[str, dict[str, float]]:
    """Ratio inputs per statement from one period's figures (`get` maps a DataStandard line name to rupees). Only full-year periods reach it (`rows_from_screen` drops the rest).
    eps is stored as filed, in rupees, in the `ratios` statement. Derived: ebit and ebitda from operating profit; total_debt = current + non-current borrowings; total_liabilities = assets - equity; dividends negative, capex positive."""
    out: dict[str, dict[str, float]] = {k: {} for k in STATEMENTS}
    for statement, mapping in DIRECT.items():
        out[statement] = {name: v for key, name in mapping.items() if (v := crore(get.get(key))) is not None}
    pl, bs, cf = out["profit-loss"], out["balance-sheet"], out["cash-flow"]
    profits = [v for key in NET_PROFIT if crore(v := get.get(key)) is not None]   # rupees: the unfilled-zero test runs before rounding to crore
    if profits:
        # Owners' share is preferred, but a filed 0 or a tiny figure (seen: 0 beside 588, 29 beside 1,425) beside the profit for the period is an unfilled or mis-scaled tag, not a real share:
        # accept it only when it has the sign of, and at least a tenth of, the profit for the period.
        owners, period = profits if len(profits) == 2 else (None, profits[0])
        ok = owners is not None and owners * period > 0 and abs(owners) >= 0.1 * abs(period)
        pl["net_profit"] = crore(owners if ok else period)
    if "pbt" in pl and "other_income" not in pl:
        del pl["pbt"]
    if "pbt" in pl and "interest_expense" in pl:
        pl["ebit"] = round(pl["pbt"] + pl["interest_expense"] - pl["other_income"], 2)
        if "depreciation" in pl:
            pl["ebitda"] = round(pl["ebit"] + pl["depreciation"], 2)
    debts = [crore(get.get(k)) for k in BORROWINGS]
    if all(d is not None for d in debts):   # one missing component means total debt is unknown, not that it is zero (D/E would be understated)
        bs["total_debt"] = round(sum(debts), 2)
    if "total_assets" in bs and "equity" in bs:
        bs["total_liabilities"] = round(bs["total_assets"] - bs["equity"], 2)
    if (v := crore(get.get(CAPEX))) is not None:
        cf["capex"] = abs(v)
    if (v := crore(get.get(DIVIDENDS))) is not None:
        cf["dividends_paid"] = -abs(v) if v else 0.0   # no negative zero in the stored JSON
    eps = get.get(EPS)
    if isinstance(eps, (int, float)) and not isinstance(eps, bool) and math.isfinite(eps):
        out["ratios"]["eps"] = float(eps) + 0.0   # the page implies shares = net profit / eps (same sign), so the price ratios need it; unrounded as filed; + 0.0 drops a negative zero
    if (v := crore(get.get(OTHER_EQUITY))) is not None:
        out["ratios"]["retained_earnings"] = v
    return out


def rows_from_screen(results: Mapping[str, Any], *, observed_at: datetime, eps_only: bool = False) -> list[dict[str, Any]]:
    """Filing rows from the `results` table of a compact `screen_companies` answer ({"columns": [{"name": ...}], "rows": [[...]]}), one per symbol, period and statement.
    A missing column, bad symbol, unknown basis or bad date raises ValueError, as does one period filed twice with different figures; periods with no usable line are dropped.
    A period without profit-and-loss lines is dropped whole (EPS alone must never create a newest "year" with no income figures). `eps_only=True` is the backfill for companies stored before EPS and
    other equity were read: it keeps only the `ratios` rows, to be inserted for periods already stored (`compact_sql(..., only_existing=True)`)."""
    names = [c["name"] for c in results.get("columns") or []]
    missing = [m for m in META if m not in names]
    if missing:
        raise ValueError(f"screen result lacks columns: {missing}")
    at = {n: names.index(n) for n in names}
    rows: list[dict[str, Any]] = []
    seen: dict[tuple, str] = {}
    for raw in results.get("rows") or []:
        if all(raw[at[n]] is None for n in LINE_NAMES if n in at):
            continue   # a company the screen could not resolve, or a filing with none of these figures (prospectus, early annual report): nothing to store
        symbol, basis = raw[at["company"]], raw[at["basis"]]
        if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
            raise ValueError(f"bad symbol: {symbol!r}")
        if basis not in ("consolidated", "standalone"):
            raise ValueError(f"{symbol}: unknown basis {basis!r}")
        end = date.fromisoformat(str(raw[at["period_end"]]))
        if not is_year(raw[at["period_start"]], end, raw[at["quarter"]] if "quarter" in at else None):
            continue   # an interim balance sheet would be stored as annual and could outrank the annual one at read time (ratio_years takes the newest period)
        if "covers_period" in at and raw[at["covers_period"]]:
            continue   # figures for another length than the dates say
        get = {n: raw[at[n]] for n in LINE_NAMES if n in at}
        available = datetime.combine(end + timedelta(days=LAG_DAYS), time(0), tzinfo=timezone.utc)
        source = f"{SOURCE}#doc={raw[at['document_id']]}"
        by_statement = lines_by_statement(get)
        if not eps_only and not by_statement["profit-loss"]:
            continue   # a balance sheet with no income figures is an interim or odd period (seen: a half-year filing at a new year end): as the newest "year" it would blank every income ratio
        for statement, lines in by_statement.items():
            if not lines or (eps_only and statement != "ratios"):
                continue
            row = fi.filing_row(symbol, end, basis, statement, lines, observed_at=observed_at, available_at=available, source=source)
            key = (symbol, end, basis, statement)
            if seen.setdefault(key, row["filing_id"]) != row["filing_id"]:
                raise ValueError(f"{symbol} {end} {statement}: filed twice with different figures")
            rows.append(row)
    return rows


def fill_only(rows: Iterable[Mapping[str, Any]], existing: Iterable[str]) -> list[Mapping[str, Any]]:
    """Rows of symbols the table holds nothing for. Whole symbols are skipped, so one company's history never mixes two sources' definitions."""
    have = set(existing)
    return [r for r in rows if r["symbol"] not in have]


def _lit(text: Any) -> str:
    """A SQL string literal with quotes doubled."""
    return "'" + str(text).replace("'", "''") + "'"


def insert_sql(rows: Iterable[Mapping[str, Any]]) -> str:
    """One INSERT for the given filing rows (literals, for a SQL console), insert-only like `fundamental_ingest.FILINGS_SQL`; empty string when there is nothing to insert."""
    values = [f"({_lit(r['filing_id'])},{_lit(r['symbol'])},{_lit(r['period_end'].isoformat())},{_lit(r['period_type'])},{_lit(r['basis'])},{_lit(r['statement'])},{_lit(r['source'])},"
              f"{_lit(r['available_at'].isoformat())},{_lit(r['observed_at'].isoformat())},{_lit(r['lines'])}::jsonb)" for r in rows]
    if not values:
        return ""
    return (f"INSERT INTO {fi.SCHEMA}.fundamental_filings(filing_id,symbol,period_end,period_type,basis,statement,source,available_at,observed_at,lines) VALUES "
            + ",".join(values) + " ON CONFLICT(filing_id) DO NOTHING")


def compact_sql(rows: Iterable[Mapping[str, Any]], *, only_existing: bool = False) -> str:
    """The same insert as `insert_sql` in a short form for a SQL console: one tuple per symbol and period (the statements' stored lines side by side, empty text for a missing statement),
    with the key, source, availability and observation time rebuilt in SQL exactly as `fundamental_ingest.filing_row` and `rows_from_screen` build them (key = sha256 of
    source|symbol|period end|annual|basis|statement|lines; available_at = period end + 90 days; observed_at = now). Insert-only; empty string when there is nothing to insert.
    `only_existing` (the EPS backfill) inserts a row only for a period whose profit-loss row is already stored, so EPS can never add a period of its own."""
    periods: dict[tuple, dict[str, str]] = {}
    for r in rows:
        periods.setdefault((r["symbol"], r["period_end"].isoformat(), r["basis"], r["source"].removeprefix(f"{SOURCE}#doc=")), {})[r["statement"]] = r["lines"]
    if not periods:
        return ""
    tuples = ",".join(f"({_lit(sym)},{_lit(end)},{_lit(basis[0])},{_lit(doc)},{_lit(s.get('profit-loss', ''))},{_lit(s.get('balance-sheet', ''))},{_lit(s.get('cash-flow', ''))},{_lit(s.get('ratios', ''))})"
                      for (sym, end, basis, doc), s in periods.items())
    return (f"INSERT INTO {fi.SCHEMA}.fundamental_filings(filing_id,symbol,period_end,period_type,basis,statement,source,available_at,observed_at,lines) "
            f"SELECT encode(sha256(convert_to(src||'|'||sym||'|'||e||'|annual|'||bs||'|'||st||'|'||body,'UTF8')),'hex'),sym,e::date,'annual',bs,st,src,"
            f"((e::date+{LAG_DAYS})::timestamp AT TIME ZONE 'UTC'),now(),body::jsonb "
            f"FROM (SELECT sym,e,CASE b WHEN 'c' THEN 'consolidated' ELSE 'standalone' END bs,'{SOURCE}#doc='||doc src,pl,bsh,cf,rt FROM (VALUES {tuples}) v(sym,e,b,doc,pl,bsh,cf,rt)) p "
            f"CROSS JOIN LATERAL (VALUES ('profit-loss',pl),('balance-sheet',bsh),('cash-flow',cf),('ratios',rt)) s(st,body) WHERE body<>''"
            + (" AND EXISTS (SELECT 1 FROM " + fi.SCHEMA + ".fundamental_filings f WHERE f.symbol=p.sym AND f.period_end=p.e::date AND f.basis=p.bs AND f.statement='profit-loss')" if only_existing else "")
            + " ON CONFLICT(filing_id) DO NOTHING")

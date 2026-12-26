"""Fundamentals view: stored annual filings -> ratio table, yearly trend, peer percentiles and descriptive flags (no Streamlit, no network).

The page reads `quant_app.fundamental_filings` (insert-only, point-in-time) through a read-only transaction and hands the rows here. Everything is descriptive:
nothing is scored, ranked across unlike companies or fed to a model until a pre-registered hypothesis says so. A ratio that cannot be defined is None / NaN, never a guess.
Share count is not stored: it is implied as net profit / EPS (same sign), so price-based ratios (P/E, P/B, EV/EBITDA, yields) need a price and are blank without one.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, time as clock, timedelta, timezone
from typing import AbstractSet as Set, Any, Mapping, Sequence

import pandas as pd

import corporate_actions_view as cav
import fundamental_ingest as fi
import fundamental_ratios as fr
from swing_setups import closed_day

FILINGS_SQL = ("SELECT symbol, period_end, period_type, basis, statement, source, available_at, lines FROM quant_app.fundamental_filings "
               "WHERE period_type = 'annual' AND source NOT LIKE 'nse-xbrl/integrated-annual-v1#%' ORDER BY symbol, period_end")          # v1: 2,443 rows of 23 Dec 2026 with the wrong profit line for companies that issued shares and one file in the wrong unit
QUARTERLY_SQL = ("SELECT symbol, period_end, basis, available_at, observed_at, lines FROM quant_app.fundamental_filings WHERE period_type = 'quarterly' ORDER BY symbol, period_end, available_at")
ANNOUNCED_SQL = ("SELECT symbol, period_end, min(available_at) AS announced FROM quant_app.fundamental_filings WHERE period_type = 'quarterly' AND source LIKE 'nse-xbrl/%' GROUP BY symbol, period_end ORDER BY symbol, period_end")
IST = timezone(timedelta(hours=5, minutes=30))
SAME_EPS = 0.01             # two sources round one EPS differently; a bonus or split changes it by far more
ANNOUNCED_DAYS = 65        # results are due within 45 days of a quarter (60 for the year): a later filing is a corrected one, not the announcement
PLEDGE_SQL = ("SELECT symbol, quarter_end, available_at, observed_at, holding_pct FROM quant_app.shareholding_snapshots ORDER BY symbol, quarter_end, observed_at")
ACTIONS_SQL = ("SELECT isin, action_type, ex_date, amount, ratio, raw->'event_details' AS details FROM quant_app.corporate_actions ORDER BY ex_date")
EX_DATES_SQL = "SELECT symbol, trade_date AS ex_date, key AS purpose, observed_at FROM quant_app.exchange_daily_facts WHERE kind = 'ex_date' AND symbol <> '*' ORDER BY trade_date, observed_at"
# NSE industries that make or process goods. The original Altman Z was fitted on listed manufacturers, so it stays blank everywhere else (services, utilities, realty, construction, telecom, and
# oil and gas, which mixes refiners with pipelines and city-gas sellers).
ALTMAN_INDUSTRIES = frozenset({"Capital Goods", "Healthcare", "Automobile and Auto Components", "Fast Moving Consumer Goods", "Chemicals", "Metals & Mining",
                               "Consumer Durables", "Construction Materials", "Textiles"})
# shortcut: NSE files hospitals, labs and contract research under Healthcare with the drug makers; the NIFTY 500 ones are named here. Check this list when the index membership file is refreshed.
HEALTHCARE_SERVICES = frozenset({"APOLLOHOSP", "ASTERDM", "FORTIS", "KIMS", "LALPATHLAB", "MAXHEALTH", "MEDANTA", "NH", "RAINBOW", "SYNGENE", "VIJAYA"})
GROUPS: dict[str, tuple[str, ...]] = {
    "Profitability": ("roe", "roa", "roce", "roic", "gross_margin", "ebitda_margin", "ebit_margin", "net_margin"),
    "Growth": ("revenue_growth", "profit_growth", "peg"),
    "Balance sheet": ("debt_to_equity", "net_debt_to_ebitda", "interest_coverage", "current_ratio", "quick_ratio"),
    "Efficiency": ("asset_turnover", "dso_days", "dio_days", "dpo_days", "ccc_days"),
    "Cash flow and quality": ("cash_conversion_cfo_to_profit", "accruals_ratio", "dividend_payout", "altman_z"),
    "Valuation (needs a price)": ("eps", "pe", "pb", "ps", "ev_ebitda", "earnings_yield", "dividend_yield"),
}
QUALITY = ("roce", "roe", "net_margin", "interest_coverage", "cash_conversion_cfo_to_profit", "debt_to_equity")          # no Piotroski score: the filings hold neither a share count nor, for most companies, a gross profit
TREND_LINES = ("revenue", "ebitda", "net_profit", "cfo", "total_debt", "equity")
PRICES_A_REQUEST, PRICE_DAYS = 400, 10       # one quote request takes up to 500 shares; a price older than ten days is a suspended share's
SESSION_OPEN, SESSION_CLOSE = clock(9, 15), clock(15, 30)   # IST; the collector also admits manual or delayed scans anywhere in its own 09:30-15:15 window
# Textbook rules of thumb, shown as context only; a flag is never a signal.
FLAG_RULES: tuple[tuple[str, str, float, str], ...] = (
    ("interest_coverage", "<", 1.5, "interest cover below 1.5x"),
    ("debt_to_equity", ">", 2.0, "debt above 2x equity"),
    ("net_debt_to_ebitda", ">", 4.0, "net debt above 4x EBITDA"),
    ("current_ratio", "<", 1.0, "current ratio below 1"),
    ("cash_conversion_cfo_to_profit", "<", 0.5, "operating cash flow below half of profit"),
    ("accruals_ratio", ">", 0.10, "accruals above 10% of assets"),
    ("altman_z", "<", 1.81, "Altman Z in the distress zone (below 1.81)"),
)


def _finite(value: Any) -> float | None:
    """`value` as a float when it is a real finite number (bool and NaN/inf are not), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def read_filings(repo: Any) -> list[dict[str, Any]]:
    """All annual filing rows through `repo.connect()` in a READ ONLY transaction (the page can never write); a failure is raised, never hidden.
    `repo.ensure_schema()` runs first, so the repository's role and schema checks (restricted runtime role, validated schema) hold before any filing is read."""
    return _read(repo, FILINGS_SQL)


def read_quarters(repo: Any) -> list[dict[str, Any]]:
    """All stored quarterly results, read exactly like `read_filings` (validated role, READ ONLY transaction)."""
    return _read(repo, QUARTERLY_SQL)


def read_pledges(repo: Any) -> list[dict[str, Any]]:
    """All stored shareholding snapshots, read exactly like `read_filings` (validated role, READ ONLY transaction)."""
    return _read(repo, PLEDGE_SQL)


def read_actions(repo: Any) -> list[dict[str, Any]]:
    """Every stored corporate action, read exactly like `read_filings` (validated role, READ ONLY transaction)."""
    return _read(repo, ACTIONS_SQL)


def read_ex_dates(repo: Any) -> list[dict[str, Any]]:
    """Every ex-date reached so far from NSE's market-wide list, in NSE's words, read exactly like `read_filings`."""
    return _read(repo, EX_DATES_SQL)


def _read(repo: Any, sql: str) -> list[dict[str, Any]]:
    """Rows of one SELECT keyed by column name, after the repository's role and schema checks, in a READ ONLY transaction."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(sql)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def read_announced(repo: Any) -> dict[str, list[datetime]]:
    """{stock: when NSE published each quarter's results, oldest first}; a filing later than ANNOUNCED_DAYS after the quarter is left out."""
    out: dict[str, list[datetime]] = {}
    for r in _read(repo, ANNOUNCED_SQL):
        if (r["announced"].astimezone(IST).date() - r["period_end"]).days <= ANNOUNCED_DAYS:
            out.setdefault(r["symbol"], []).append(r["announced"])
    return out


def pledge_history(rows: Sequence[Mapping[str, Any]], as_of: datetime) -> pd.DataFrame:
    """Promoter shares pledged, as % of the promoters' own holding: one row per symbol, one column per quarter end (ISO text, oldest first). Only snapshots public at `as_of`; for a quarter
    stored twice the one observed last wins, even when it carries no pledge figure. A quarter with no filing or no figure is blank, never zero, and keeps its column, so neighbouring columns
    are always neighbouring calendar quarters. A snapshot dated off a quarter end (a listing-day filing) is not a quarter and is left out."""
    seen: dict[tuple[str, str], tuple[datetime, float]] = {}
    for r in rows:
        key = (str(r["symbol"]), str(r["quarter_end"]))
        if "promoter" in (r["holding_pct"] or {}) and "pledged" not in r["holding_pct"]:          # an ownership row says nothing about pledges
            continue
        if r["available_at"] <= as_of and pd.Timestamp(key[1]).is_quarter_end and (key not in seen or r["observed_at"] >= seen[key][0]):
            value = _finite((r["holding_pct"] or {}).get("pledged"))
            seen[key] = (r["observed_at"], float("nan") if value is None else value)
    if not seen:
        return pd.DataFrame()
    table = pd.Series({k: v for k, (_, v) in seen.items()}).unstack()
    quarters = pd.date_range(min(table.columns), max(table.columns), freq="QE").strftime("%Y-%m-%d")
    return table.reindex(columns=list(quarters)).dropna(how="all")


def _quarter(end: Any, back: int = 0) -> str:
    """The quarter end `back` quarters before `end`, as ISO text."""
    return str((pd.Timestamp(end) - pd.offsets.QuarterEnd(back)).date())


def _latest_lines(rows: Sequence[Mapping[str, Any]], end: str, values: str, as_of: datetime) -> dict[str, dict[str, Mapping[str, Any]]]:
    """{symbol: {quarter end: its values}} from rows public at `as_of`; of two filings for a quarter the later published one speaks, of two readings of one filing the later reading."""
    out: dict[str, dict[str, Mapping[str, Any]]] = {}
    for r in sorted((r for r in rows if r["available_at"] <= as_of), key=lambda r: (r["available_at"], r.get("observed_at") or r["available_at"])):
        out.setdefault(str(r["symbol"]), {})[str(r[end])] = r[values] or {}
    return out


def _growth(now: float | None, then: float | None) -> float:
    """Change in %; blank when either is missing or the base is zero or a loss (a % of a loss means nothing)."""
    return (now / then - 1.0) * 100.0 if now is not None and then is not None and then > 0 else float("nan")


def quarter_history(rows: Sequence[Mapping[str, Any]], symbol: str, as_of: datetime, financial: bool = False) -> pd.DataFrame:
    """One company's stored quarters (index: quarter end, newest first) in INR crore, with changes on the same quarter a year ago and on the quarter before. Only one basis is used: that of the newest quarter.
    The operating margin (before other income, tax, interest and depreciation) is left blank for a `financial` company: interest is its business."""
    mine = [r for r in rows if r["symbol"] == symbol and r["available_at"] <= as_of]
    if not mine:
        return pd.DataFrame()
    basis = max(mine, key=lambda r: (r["period_end"], r["available_at"]))["basis"]
    found = _latest_lines([r for r in mine if r["basis"] == basis], "period_end", "lines", as_of)[symbol]
    table = {}
    for end, lines in sorted(found.items(), reverse=True):
        now, year, before = ({k: _finite(v) for k, v in source.items()} for source in (lines, found.get(_quarter(end, 4), {}), found.get(_quarter(end, 1), {})))
        ebitda, revenue = (None if financial else now.get("ebitda")), now.get("revenue")
        table[end] = {"revenue": revenue, "revenue vs year ago %": _growth(revenue, year.get("revenue")), "revenue vs last quarter %": _growth(revenue, before.get("revenue")),
                      "net profit": now.get("net_profit"), "profit vs year ago %": _growth(now.get("net_profit"), year.get("net_profit")), "profit vs last quarter %": _growth(now.get("net_profit"), before.get("net_profit")),
                      "turned": _turned(now.get("net_profit"), year.get("net_profit")), "operating margin %": ebitda / revenue * 100.0 if ebitda is not None and revenue and revenue > 0 else float("nan"), "eps": now.get("eps")}
    for name in ("revenue", "profit"):          # growth now less growth a quarter ago; blank unless the row a quarter before is on file with its own year ago
        pace = {end: row[f"{name} vs year ago %"] for end, row in table.items()}
        for end, row in table.items():
            row[f"{name} growth faster by (points)"] = pace[end] - pace.get(_quarter(end, 1), float("nan"))
    return pd.DataFrame.from_dict(table, orient="index").assign(basis=basis)


def _turned(now: float | None, then: float | None) -> str:
    """What a % cannot say: a loss that became a profit, the other way round, or a loss both times."""
    if now is None or then is None:
        return ""
    return "loss in both" if now < 0 and then < 0 else "loss to profit" if then < 0 < now else "profit to loss" if now < 0 < then else ""


def quarter_screen(rows: Sequence[Mapping[str, Any]], as_of: datetime, financial: Set[str] = frozenset()) -> pd.DataFrame:
    """Every company's newest stored quarter, by name (index: symbol)."""
    by: dict[str, list[Mapping[str, Any]]] = {}
    for r in rows:
        by.setdefault(str(r["symbol"]), []).append(r)
    newest = {s: h.iloc[0].to_dict() | {"quarter": h.index[0]} for s in sorted(by) if not (h := quarter_history(by[s], s, as_of, s in financial)).empty}
    table = pd.DataFrame.from_dict(newest, orient="index")
    return table[["quarter", *(c for c in table.columns if c != "quarter")]] if len(table) else table


OWNER_NAMES = {"promoter": "promoters", "fii": "foreign institutions", "dii": "domestic institutions", "mutual_funds": "of which mutual funds", "retail": "small shareholders"}


def owner_history(rows: Sequence[Mapping[str, Any]], as_of: datetime) -> dict[str, pd.DataFrame]:
    """{symbol: % of all shares by group (columns) and quarter end (index, newest first)} from the ownership rows; pledge-only rows are not ownership, and a listing-day filing is not a quarter."""
    found = _latest_lines([r for r in rows if "promoter" in (r["holding_pct"] or {}) and pd.Timestamp(r["quarter_end"]).is_quarter_end], "quarter_end", "holding_pct", as_of)
    return {s: pd.DataFrame.from_dict({q: {label: _finite(held.get(key)) for key, label in OWNER_NAMES.items()} for q, held in sorted(quarters.items(), reverse=True)}, orient="index").astype(float) for s, quarters in found.items()}


def owner_screen(history: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    """Every company's newest quarter with each group's share and its change in percentage points on the quarter before and on a year ago, by name. A quarter that is not on file leaves its change blank."""
    out = {}
    for s, table in sorted(history.items()):
        newest = table.index[0]
        row: dict[str, Any] = {"quarter": newest}
        for label in table.columns:
            row[label] = table.at[newest, label]
            for back, words in ((1, "vs last quarter"), (4, "vs year ago")):
                then = _quarter(newest, back)
                row[f"{label} {words}"] = table.at[newest, label] - table.at[then, label] if then in table.index else float("nan")
        out[s] = row
    return pd.DataFrame.from_dict(out, orient="index")


MOVED = 0.1          # percentage points of a company's shares: less is rounding or new shares


def sector_owners(table: pd.DataFrame, industries: Mapping[str, str], who: str = "foreign institutions", least: int = 5) -> tuple[pd.DataFrame, int]:
    """(`owner_screen` by industry for one group of owners, companies left out). The middle company's share and change, and how many companies saw the share rise or fall by MOVED points or more on the quarter before.
    Only companies whose newest quarter is the one most companies have, with a known industry and share; an industry with fewer than `least` of them is left out. By name: a description, not a ranking."""
    if table.empty:
        return pd.DataFrame(), 0
    known = table[(table["quarter"] == table["quarter"].mode().max()) & table[who].notna()]
    known = known.assign(industry=[industries.get(s) for s in known.index]).dropna(subset="industry")
    out = {}
    for industry, group in known.groupby("industry"):
        if len(group) < least:
            continue
        step = group[f"{who} vs last quarter"].round(6)
        out[industry] = {"companies": len(group), f"{who} hold % (middle company)": group[who].median(), "change on last quarter (points)": step.median(), "companies up": int((step >= MOVED).sum()),
                         "companies down": int((step <= -MOVED).sum()), "change on a year ago (points)": group[f"{who} vs year ago"].median()}
    return pd.DataFrame.from_dict(out, orient="index").rename_axis("industry"), len(table) - sum(r["companies"] for r in out.values())


def pledge_changes(history: pd.DataFrame) -> pd.DataFrame:
    """Companies with a pledge in any stored quarter: the quarter columns and the latest value's change (percentage points) on the previous quarter and since the company's own first
    quarter with a known pledge. A company with no figure for the newest quarter keeps both changes blank (its latest state is unknown), as does one with a single known quarter. Largest latest pledge first."""
    if history.empty:
        return history
    held = history[(history > 0).any(axis=1)]
    last = held.iloc[:, -1]
    out = held.copy()
    out["change_qoq"] = last - held.iloc[:, -2] if held.shape[1] > 1 else float("nan")
    out["change_since_first"] = (last - held.bfill(axis=1).iloc[:, 0]).where(held.notna().sum(axis=1) > 1)   # each company's own first known quarter
    return out.sort_values(held.columns[-1], ascending=False, kind="stable", na_position="last")


def altman_manufacturers_only(table: pd.DataFrame, members: Mapping[str, Mapping[str, str]]) -> pd.DataFrame:
    """`table` with `altman_z` blanked for every company outside ALTMAN_INDUSTRIES (unknown industry included) and for HEALTHCARE_SERVICES: the formula is not valid there, and a wrong distress flag is worse than none."""
    if "altman_z" not in table.columns:
        return table
    makes = [members.get(s, {}).get("industry") in ALTMAN_INDUSTRIES and s not in HEALTHCARE_SERVICES for s in table.index]
    return table.assign(altman_z=pd.to_numeric(table["altman_z"], errors="coerce").where(makes))


def implied_shares(lines: Mapping[str, Any]) -> float | None:
    """Shares outstanding implied by net profit (INR crore) / EPS (rupees) when both are real and have the same sign; None otherwise (EPS of zero, a sign mismatch, missing or non-finite)."""
    profit, eps = _finite(lines.get("net_profit")), _finite(lines.get("eps"))
    if not profit or not eps or (profit > 0) != (eps > 0):
        return None
    return profit * 1e7 / eps


def _shares_now(lines: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], end: date, basis: str, listed: Sequence[Mapping[str, Any]], until: date) -> float | None:
    """`implied_shares` of the year `lines` after every bonus and split (`listed`, NSE's ex-dates of this company) up to `until` that this very EPS does not count yet; None when one of them cannot be read.
    Today's price knows them all, so without this a P/E after a 1:1 bonus is half of the real one. An EPS counts the shares of the day it was first published: a later copy of it changes nothing, a restated EPS starts anew.
    shortcut: a company with no NSE yearly file has an assumed publication date (90 days after the year's end), so a bonus inside those days is not seen."""
    shares = implied_shares(lines)
    if shares is None or not listed:
        return shares
    told = [(_finite((r["lines"] or {}).get("eps")), r["available_at"]) for r in rows if r["period_end"] == end and r["basis"] == basis]
    first = min(at for eps, at in told if eps is not None and abs(eps - lines["eps"]) <= SAME_EPS * abs(lines["eps"]))
    grown = cav.shares_after(listed, first.astimezone(IST).date(), until)
    return None if grown is None else shares * grown


def in_nse_session(now: datetime) -> bool:
    """True from SESSION_OPEN to SESSION_CLOSE IST on days NSE is open. A naive time is refused."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("session clock must be timezone-aware")
    local = now.astimezone(timezone(timedelta(hours=5, minutes=30)))
    return not closed_day(local.date()) and SESSION_OPEN <= local.time() < SESSION_CLOSE


def last_prices(quotes: Mapping[str, Mapping[str, Any]], today: date) -> dict[str, dict[str, Any]]:
    """{stock: {"price", "date"}} from Upstox's quotes; left out: no price above zero, no readable time, or no trade in the last PRICE_DAYS days (suspended)."""
    out = {}
    for name, quote in quotes.items():
        price = _finite(quote.get("last_price"))
        try:
            day = datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, IST).date()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if price and price > 0 and 0 <= (today - day).days <= PRICE_DAYS:
            out[name] = {"price": price, "date": day.isoformat()}
    return out


def _by_symbol(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """Rows grouped by symbol."""
    out: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        out[str(r["symbol"])].append(r)
    return out


def _public(rows: Sequence[Mapping[str, Any]], as_of: datetime | None) -> list[Mapping[str, Any]]:
    """The rows public at `as_of` (None: all)."""
    return [r for r in rows if as_of is None or r["available_at"] <= as_of]


def ratio_table(rows: Sequence[Mapping[str, Any]], basis: str = "consolidated", prices: Mapping[str, float] | None = None,
                as_of: datetime | None = None, ex_dates: Sequence[Mapping[str, Any]] = (), until: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """(one row per symbol with its latest fiscal year's ratios, symbols skipped because no annual year of `basis` was public at `as_of`).
    With `ex_dates` (`read_ex_dates`) every per-share figure is on the shares of the day `until`.
    Columns: fy_end, years (annual years in an unbroken run), price, then every ratio of `fundamental_ratios.compute_ratios`."""
    prices, listed = prices or {}, _by_symbol(ex_dates)
    records: dict[str, dict[str, Any]] = {}
    skipped: list[str] = []
    for symbol, rs in sorted(_by_symbol(rows).items()):
        years = fi.ratio_years(rs, basis, as_of)
        if not years:
            skipped.append(symbol)
            continue
        lines = [y[1] for y in years]
        price = _finite(prices.get(symbol))
        price = price if price and price > 0 else None
        ratios = fr.compute_ratios(lines[0], lines[1] if len(lines) > 1 else None, lines[2] if len(lines) > 2 else None,
                                   price=price, shares=_shares_now(lines[0], _public(rs, as_of), years[0][0], basis, listed.get(symbol, ()), until or date.max))
        records[symbol] = {"fy_end": years[0][0].isoformat(), "years": len(years), "price": price, **ratios}
    return pd.DataFrame.from_dict(records, orient="index"), skipped


BANK_KINDS = {0.0: "bank", 1.0: "lender", 2.0: "other finance"}
BANK_COLUMNS = {"bank_roe": "return on equity %", "bank_roa": "return on assets %", "net_interest_margin": "interest margin %", "cost_to_income": "costs of income %", "credit_cost": "bad-loan cost %", "gross_npa_pct": "bad loans % (gross)",
                "net_npa_pct": "bad loans % (net)", "provision_coverage": "bad loans covered %", "credit_deposit_ratio": "loans of deposits %", "cet1": "core capital %", "profit_growth": "profit growth %", "revenue_growth": "income growth %", "pb": "P/B", "pe": "P/E"}

OWN_FILE = ("gross_npa_pct", "net_npa_pct", "provision_coverage", "cet1")


def bank_table(rows: Sequence[Mapping[str, Any]], prices: Mapping[str, float] | None = None, as_of: datetime | None = None, ex_dates: Sequence[Mapping[str, Any]] = (), until: date | None = None) -> pd.DataFrame:
    """One row per bank, lender or other finance company, by kind and name: its latest year, size in INR crore, assets over equity and `fundamental_ratios.bank_ratios`. Interest figures of a company that is neither bank nor lender are blank.
    Bad loans and core capital that the group's figures leave out come from the bank's own file of the same year ('from the bank alone' names them)."""
    out, listed = {}, _by_symbol(ex_dates)
    for symbol, rs in sorted(_by_symbol([r for r in rows if r["statement"] == "bank"]).items()):
        bases = {r["basis"] for r in rs if as_of is None or r["available_at"] <= as_of}
        if not bases:
            continue
        basis = "consolidated" if "consolidated" in bases else "standalone"
        years = fi.ratio_years(rs, basis, as_of, bank=True)
        cur = years[0][1]
        kind = BANK_KINDS[cur["kind"]]
        found = fr.bank_ratios(cur, years[1][1] if len(years) > 1 else None, price=_finite((prices or {}).get(symbol)), shares=_shares_now(cur, _public(rs, as_of), years[0][0], basis, listed.get(symbol, ()), until or date.max))
        filled: dict[str, float] = {}
        if kind == "bank" and "consolidated" in bases and (own := dict(fi.ratio_years(rs, "standalone", as_of, bank=True)).get(years[0][0])):
            alone = fr.bank_ratios(own, None)
            filled = {k: alone[k] for k in OWN_FILE if _finite(found[k]) is None and _finite(alone[k]) is not None}
            found |= filled
        if kind == "other finance":
            found |= dict.fromkeys(("net_interest_margin", "credit_cost", "credit_deposit_ratio", "cost_to_income"))
        elif kind == "lender":
            found["credit_deposit_ratio"] = None          # it lends what it borrows
        out[symbol] = {"kind": kind, "year": years[0][0].isoformat(), "assets": cur["total_assets"], "net profit": _finite(cur.get("net_profit")), "assets / equity": cur["total_assets"] / cur["equity"] if cur["equity"] > 0 else None,
                       **{words: _finite(found[key]) for key, words in BANK_COLUMNS.items()}, "from the bank alone": ", ".join(words for keys, words in ((OWN_FILE[:3], "bad loans"), (OWN_FILE[3:], "core capital")) if set(keys) & set(filled))}
    table = pd.DataFrame.from_dict(out, orient="index")
    return table.sort_values("kind", key=lambda k: k.map({v: n for n, v in BANK_KINDS.items()}), kind="stable") if len(table) else table


def history(rows: Sequence[Mapping[str, Any]], symbol: str, basis: str = "consolidated", as_of: datetime | None = None) -> pd.DataFrame:
    """One symbol's yearly ratios and key lines, oldest year first (index = fiscal year end). Ratios use only that year and the two before it; there is no price, so valuation columns are blank."""
    years = fi.ratio_years([r for r in rows if str(r["symbol"]) == symbol], basis, as_of)
    out = []
    for i, (end, lines) in enumerate(years):
        prev = years[i + 1][1] if i + 1 < len(years) else None
        prev2 = years[i + 2][1] if i + 2 < len(years) else None
        out.append({"fy_end": end.isoformat(), **{k: _finite(lines.get(k)) for k in TREND_LINES},
                    **fr.compute_ratios(lines, prev, prev2, shares=implied_shares(lines))})
    return pd.DataFrame(out).set_index("fy_end").sort_index() if out else pd.DataFrame()


def profit_growth(rows: Sequence[Mapping[str, Any]], basis: str = "consolidated", years: int = 3) -> pd.Series:
    """{company: growth of its net profit in % a year over its last `years` stored years}. One that made no profit at the start is left out (a % of a loss means nothing); one that ended in a loss lost everything: -100."""
    out = {}
    for symbol, rs in _by_symbol(rows).items():
        lines = [y[1] for y in fi.ratio_years(rs, basis) or fi.ratio_years(rs, basis, bank=True)]          # banks and lenders are filed apart
        now, then = (_finite(lines[i].get("net_profit")) for i in (0, years)) if len(lines) > years else (None, None)
        if now is not None and then is not None and then > 0:
            out[symbol] = ((max(now, 0.0) / then) ** (1 / years) - 1) * 100
    return pd.Series(out, dtype=float)


def peers(table: pd.DataFrame, members: Mapping[str, Mapping[str, str]], min_peers: int = fr.MIN_PEERS) -> pd.DataFrame:
    """Per symbol: industry, peer-group size, the fiscal year ranked in, peer percentile of the quality ratios and their equal-weight composite (0-100, 100 = best of its group).
    Ranked only inside one NSE industry AND one fiscal year: each industry uses the latest fiscal year that at least `min_peers` of its companies share, and a company whose latest year differs
    is left unranked (it neither counts toward the minimum nor receives a percentile). Financial Services stays unranked (banks, NBFCs and insurers are not comparable and the type is not stored)."""
    if table.empty:
        return pd.DataFrame()
    industry = {s: members.get(s, {}).get("industry") for s in table.index}
    raw = {s: fr.peer_group(i) for s, i in industry.items()}
    chosen: dict[str, Any] = {}
    for group in {g for g in raw.values() if g}:
        counts = table.loc[[s for s, g in raw.items() if g == group], "fy_end"].value_counts()
        enough = [year for year, n in counts.items() if n >= min_peers]
        chosen[group] = max(enough) if enough else None
    groups = {s: (g if g and chosen[g] is not None and table.loc[s, "fy_end"] == chosen[g] else None) for s, g in raw.items()}
    pct = fr.peer_percentiles(table, groups, QUALITY, min_peers=min_peers)
    size = pd.Series({s: sum(1 for g in groups.values() if g is not None and g == groups[s]) if groups[s] else 0 for s in table.index})
    ranked_year = pd.Series({s: chosen[groups[s]] if groups[s] else None for s in table.index}, name="peer_fy", dtype="object")
    out = pd.concat([pd.Series(industry, name="industry"), size.rename("group_size"), ranked_year, pct], axis=1)
    out["quality_composite"] = fr.quality_composite(pct, list(pct.columns))
    return out


def flags(ratios: Mapping[str, Any]) -> list[str]:
    """Plain-words context flags for one company's latest ratios (rules in FLAG_RULES); a missing or non-finite ratio raises no flag."""
    out = []
    for name, op, limit, text in FLAG_RULES:
        v = _finite(ratios.get(name))
        if v is not None and (v < limit if op == "<" else v > limit):
            out.append(text)
    return out

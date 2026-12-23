"""Fundamentals view: stored annual filings -> ratio table, yearly trend, peer percentiles and descriptive flags (no Streamlit, no network).

The page reads `quant_app.fundamental_filings` (insert-only, point-in-time) through a read-only transaction and hands the rows here. Everything is descriptive:
nothing is scored, ranked across unlike companies or fed to a model until a pre-registered hypothesis says so. A ratio that cannot be defined is None / NaN, never a guess.
Share count is not stored: it is implied as net profit / EPS (same sign), so price-based ratios (P/E, P/B, EV/EBITDA, yields) need a price and are blank without one.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, time as clock, timedelta, timezone
from typing import Any, Mapping, Sequence

import pandas as pd

import fundamental_ingest as fi
import fundamental_ratios as fr

FILINGS_SQL = ("SELECT symbol, period_end, period_type, basis, statement, available_at, lines FROM quant_app.fundamental_filings "
               "WHERE period_type = 'annual' ORDER BY symbol, period_end")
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
    "Cash flow and quality": ("cash_conversion_cfo_to_profit", "accruals_ratio", "dividend_payout", "piotroski_f", "altman_z"),
    "Valuation (needs a price)": ("eps", "pe", "pb", "ps", "ev_ebitda", "earnings_yield", "dividend_yield"),
}
QUALITY = ("roce", "roe", "net_margin", "interest_coverage", "cash_conversion_cfo_to_profit", "debt_to_equity", "piotroski_f")
TREND_LINES = ("revenue", "ebitda", "net_profit", "cfo", "total_debt", "equity")
PRICE_READ_MAX = 60       # stocks priced per click: with one retry that is at most 120 requests, so a read cannot drain the collector's shared Upstox quota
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


def pledge_history(rows: Sequence[Mapping[str, Any]], as_of: datetime) -> pd.DataFrame:
    """Promoter shares pledged, as % of the promoters' own holding: one row per symbol, one column per quarter end (ISO text, oldest first). Only snapshots public at `as_of`; for a quarter
    stored twice the one observed last wins, even when it carries no pledge figure. A quarter with no filing or no figure is blank, never zero, and keeps its column, so neighbouring columns
    are always neighbouring calendar quarters. A snapshot dated off a quarter end (a listing-day filing) is not a quarter and is left out."""
    seen: dict[tuple[str, str], tuple[datetime, float]] = {}
    for r in rows:
        key = (str(r["symbol"]), str(r["quarter_end"]))
        if r["available_at"] <= as_of and pd.Timestamp(key[1]).is_quarter_end and (key not in seen or r["observed_at"] >= seen[key][0]):
            value = _finite((r["holding_pct"] or {}).get("pledged"))
            seen[key] = (r["observed_at"], float("nan") if value is None else value)
    if not seen:
        return pd.DataFrame()
    table = pd.Series({k: v for k, (_, v) in seen.items()}).unstack()
    quarters = pd.date_range(min(table.columns), max(table.columns), freq="QE").strftime("%Y-%m-%d")
    return table.reindex(columns=list(quarters)).dropna(how="all")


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


def in_nse_session(now: datetime) -> bool:
    """True on weekdays from SESSION_OPEN to SESSION_CLOSE IST (holidays are not looked up: a holiday only keeps the read closed longer). A naive time is refused."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("session clock must be timezone-aware")
    local = now.astimezone(timezone(timedelta(hours=5, minutes=30)))
    return local.weekday() < 5 and SESSION_OPEN <= local.time() < SESSION_CLOSE


def last_close(frame: pd.DataFrame, today: date, max_age_days: int = 10) -> tuple[float, date] | None:
    """(last close, its date) from a daily-bar frame indexed by date; None when there is no usable close or the newest one is older than `max_age_days` (suspended / stale)."""
    if frame is None or "Close" not in frame.columns:
        return None
    closes = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    closes = closes[closes.map(lambda v: math.isfinite(v) and v > 0)]
    if closes.empty:
        return None
    day = pd.Timestamp(closes.index[-1]).date()
    return (float(closes.iloc[-1]), day) if 0 <= (today - day).days <= max_age_days else None


def _by_symbol(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """Rows grouped by symbol."""
    out: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        out[str(r["symbol"])].append(r)
    return out


def ratio_table(rows: Sequence[Mapping[str, Any]], basis: str = "consolidated", prices: Mapping[str, float] | None = None,
                as_of: datetime | None = None) -> tuple[pd.DataFrame, list[str]]:
    """(one row per symbol with its latest fiscal year's ratios, symbols skipped because no annual year of `basis` was public at `as_of`).
    Columns: fy_end, years (annual years in an unbroken run), price, then every ratio of `fundamental_ratios.compute_ratios`."""
    prices = prices or {}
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
                                   price=price, shares=implied_shares(lines[0]))
        records[symbol] = {"fy_end": years[0][0].isoformat(), "years": len(years), "price": price, **ratios}
    return pd.DataFrame.from_dict(records, orient="index"), skipped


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

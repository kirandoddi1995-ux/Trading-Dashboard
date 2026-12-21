"""Fundamental ratios for listed Indian companies, plus same-peer-group ranking.

Pure functions over plain numbers (INR crore for statement lines, rupees per share for price). A ratio that cannot be defined (missing input,
zero or negative denominator where the ratio would mislead, e.g. ROE on negative equity) is None, never a made-up number. Ranking is only ever
done inside a peer group (`peer_percentiles`): a bank's ratios are never ranked against a manufacturer's. Descriptive only: nothing here feeds
scoring until a pre-registered hypothesis says so.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence

import pandas as pd

MIN_PEERS = 5   # a percentile inside fewer than 5 companies says nothing

# True = higher is better, False = lower is better, None = no fixed direction (context decides)
RATIO_DIRECTION: dict[str, bool | None] = {
    "roe": True, "roa": True, "roce": True, "roic": True, "gross_margin": True, "ebitda_margin": True, "ebit_margin": True, "net_margin": True,
    "asset_turnover": True, "interest_coverage": True, "current_ratio": True, "quick_ratio": True, "cash_conversion_cfo_to_profit": True,
    "fcf_margin": True, "fcf_yield": True, "earnings_yield": True, "dividend_yield": True, "revenue_growth": True, "profit_growth": True,
    "piotroski_f": True, "altman_z": True, "pe": False, "pb": False, "ps": False, "ev_ebitda": False, "peg": False, "debt_to_equity": False,
    "net_debt_to_ebitda": False, "ccc_days": False, "accruals_ratio": False, "dividend_payout": None, "net_interest_margin": True,
    "cost_to_income": False, "gross_npa_pct": False, "net_npa_pct": False, "casa_ratio": True, "credit_deposit_ratio": None,
    "provision_coverage": True, "credit_cost": False, "bank_roa": True, "bank_roe": True, "capital_adequacy": True, "cet1": True, "fee_income_share": None,
    "equity_multiplier": None, "dupont_net_margin": True, "dupont_asset_turnover": True,
}


def _num(value) -> float | None:
    """A finite float or None."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _div(top, bottom, *, positive_bottom=False) -> float | None:
    """top / bottom, None when either is missing or the denominator is zero (or not positive when `positive_bottom`)."""
    a, b = _num(top), _num(bottom)
    if a is None or b is None or b == 0.0 or (positive_bottom and b < 0.0):
        return None
    return a / b


def _pct(top, bottom, *, positive_bottom=False) -> float | None:
    """100 * top / bottom with the same rules as `_div`."""
    out = _div(top, bottom, positive_bottom=positive_bottom)
    return None if out is None else 100.0 * out


def _get(row: Mapping | None, key: str) -> float | None:
    """A finite float from a statement row, None when absent."""
    return _num(row.get(key)) if row else None


def _avg(cur, prev) -> float | None:
    """Mean of two balances (the closing balance alone when the opening one is unknown)."""
    a, b = _num(cur), _num(prev)
    if a is None:
        return None
    return a if b is None else (a + b) / 2.0


def cagr(first, last, years) -> float | None:
    """Compound annual growth rate in percent; None unless both ends are positive and years > 0."""
    a, b, n = _num(first), _num(last), _num(years)
    if a is None or b is None or n is None or a <= 0.0 or b <= 0.0 or n <= 0.0:
        return None
    return 100.0 * ((b / a) ** (1.0 / n) - 1.0)


def growth(cur, prev) -> float | None:
    """Year-on-year change in percent; None when the base is not positive (growth off a loss is not meaningful)."""
    return _pct(None if _num(cur) is None or _num(prev) is None else _num(cur) - _num(prev), prev, positive_bottom=True)


def dupont(cur: Mapping, prev: Mapping | None = None) -> dict[str, float | None]:
    """ROE split: net margin x asset turnover x equity multiplier (average balances when the prior year is given)."""
    assets = _avg(_get(cur, "total_assets"), _get(prev, "total_assets"))
    equity = _avg(_get(cur, "equity"), _get(prev, "equity"))
    margin, turnover, multiplier = _pct(_get(cur, "net_profit"), _get(cur, "revenue")), _div(_get(cur, "revenue"), assets, positive_bottom=True), _div(assets, equity, positive_bottom=True)
    product = None if None in (margin, turnover, multiplier) else margin * turnover * multiplier
    return {"dupont_net_margin": margin, "dupont_asset_turnover": turnover, "equity_multiplier": multiplier, "roe": product}


def piotroski(cur: Mapping, prev: Mapping, prev2: Mapping) -> int | None:
    """Piotroski F-score (0-9) as published: ROA and asset turnover use BEGINNING-of-year assets (so the prior year's ratios need the year before it, `prev2`), leverage is long-term debt
    (`long_term_debt`, current portion included) over average assets. Needs cur: net_profit, cfo, long_term_debt, total_assets, current_assets, current_liabilities, revenue, gross_profit,
    shares_outstanding; prev: the same without cfo; prev2: total_assets. None when any is missing."""
    need = ("net_profit", "long_term_debt", "total_assets", "current_assets", "current_liabilities", "revenue", "gross_profit", "shares_outstanding")
    if any(_get(cur, k) is None for k in need + ("cfo",)) or any(_get(prev, k) is None for k in need) or _get(prev2, "total_assets") is None:
        return None
    roa = lambda r, opening: _div(_get(r, "net_profit"), _get(opening, "total_assets"), positive_bottom=True)   # noqa: E731
    lev = lambda r, opening: _div(_get(r, "long_term_debt"), _avg(_get(r, "total_assets"), _get(opening, "total_assets")), positive_bottom=True)   # noqa: E731
    cr = lambda r: _div(_get(r, "current_assets"), _get(r, "current_liabilities"), positive_bottom=True)   # noqa: E731
    gm = lambda r: _div(_get(r, "gross_profit"), _get(r, "revenue"), positive_bottom=True)   # noqa: E731
    at = lambda r, opening: _div(_get(r, "revenue"), _get(opening, "total_assets"), positive_bottom=True)   # noqa: E731
    parts = [roa(cur, prev), roa(prev, prev2), lev(cur, prev), lev(prev, prev2), cr(cur), cr(prev), gm(cur), gm(prev), at(cur, prev), at(prev, prev2)]
    if any(p is None for p in parts):
        return None
    score = int(parts[0] > 0) + int(_get(cur, "cfo") > 0) + int(parts[0] > parts[1]) + int(_get(cur, "cfo") > _get(cur, "net_profit"))
    score += int(parts[2] < parts[3]) + int(parts[4] > parts[5]) + int(_get(cur, "shares_outstanding") <= _get(prev, "shares_outstanding"))
    return score + int(parts[6] > parts[7]) + int(parts[8] > parts[9])


def altman_z(cur: Mapping, price: float | None = None, shares: float | None = None) -> float | None:
    """Altman Z-score (original manufacturing form, market value of equity). Not for banks/NBFCs: callers skip financials."""
    assets, liabilities = _get(cur, "total_assets"), _get(cur, "total_liabilities")
    cap = None if _num(price) is None or _num(shares) is None else _num(price) * _num(shares) / 1e7   # shares in units, price in rupees -> crore
    parts = [_div(None if _get(cur, "current_assets") is None or _get(cur, "current_liabilities") is None else _get(cur, "current_assets") - _get(cur, "current_liabilities"), assets, positive_bottom=True),
             _div(_get(cur, "retained_earnings"), assets, positive_bottom=True), _div(_get(cur, "ebit"), assets, positive_bottom=True),
             _div(cap, liabilities, positive_bottom=True), _div(_get(cur, "revenue"), assets, positive_bottom=True)]
    if any(p is None for p in parts):
        return None
    return 1.2 * parts[0] + 1.4 * parts[1] + 3.3 * parts[2] + 0.6 * parts[3] + 1.0 * parts[4]


def compute_ratios(cur: Mapping, prev: Mapping | None = None, prev2: Mapping | None = None, *, price: float | None = None, shares: float | None = None) -> dict[str, float | None]:
    """All non-bank ratios for one fiscal year. `cur`/`prev` hold INR-crore lines: revenue, gross_profit, ebitda, ebit, depreciation, interest_expense,
    pbt, net_profit, total_assets, total_liabilities, current_assets, current_liabilities, inventory, receivables, payables, cash, total_debt, equity,
    retained_earnings, cfo, capex, dividends_paid, long_term_debt, shares_outstanding (units). `prev2` (the year before `prev`) is only for the Piotroski score. `price` is rupees per share; `shares` units (defaults to cur.shares_outstanding)."""
    shares = _num(shares) if shares is not None else _get(cur, "shares_outstanding")
    cap = None if _num(price) is None or shares is None else _num(price) * shares / 1e7   # crore
    equity, debt, cash = _get(cur, "equity"), _get(cur, "total_debt"), _get(cur, "cash")
    net_debt = None if debt is None or cash is None else debt - cash
    ev = None if cap is None or net_debt is None else cap + net_debt
    avg_equity, avg_assets = _avg(equity, _get(prev, "equity")), _avg(_get(cur, "total_assets"), _get(prev, "total_assets"))
    capital_employed = None if _get(cur, "total_assets") is None or _get(cur, "current_liabilities") is None else _get(cur, "total_assets") - _get(cur, "current_liabilities")
    tax_rate = _div(None if _get(cur, "pbt") is None or _get(cur, "net_profit") is None else _get(cur, "pbt") - _get(cur, "net_profit"), _get(cur, "pbt"), positive_bottom=True)
    if tax_rate is not None and not 0.0 <= tax_rate <= 1.0:
        tax_rate = None   # a negative or >100% derived rate (credits, one-offs) is not a usable tax basis: ROIC is undefined rather than guessed
    nopat = None if tax_rate is None or _get(cur, "ebit") is None else _get(cur, "ebit") * (1.0 - tax_rate)
    invested = None if equity is None or debt is None or cash is None else equity + debt - cash
    cfo, capex = _get(cur, "cfo"), _get(cur, "capex")
    fcf = None if cfo is None or capex is None else cfo - abs(capex)
    profit, eps = _get(cur, "net_profit"), _div(_get(cur, "net_profit") * 1e7 if _get(cur, "net_profit") is not None else None, shares)
    profit_growth = growth(profit, _get(prev, "net_profit"))
    pe = _div(price, eps, positive_bottom=True)
    dso = _div(None if _get(cur, "receivables") is None else _get(cur, "receivables") * 365.0, _get(cur, "revenue"), positive_bottom=True)
    dio = _div(None if _get(cur, "inventory") is None else _get(cur, "inventory") * 365.0, None if _get(cur, "revenue") is None or _get(cur, "gross_profit") is None else _get(cur, "revenue") - _get(cur, "gross_profit"), positive_bottom=True)
    dpo = _div(None if _get(cur, "payables") is None else _get(cur, "payables") * 365.0, None if _get(cur, "revenue") is None or _get(cur, "gross_profit") is None else _get(cur, "revenue") - _get(cur, "gross_profit"), positive_bottom=True)
    out = {
        "roe": _pct(profit, avg_equity, positive_bottom=True), "roa": _pct(profit, avg_assets, positive_bottom=True), "roce": _pct(_get(cur, "ebit"), capital_employed, positive_bottom=True),
        "roic": _pct(nopat, invested, positive_bottom=True), "gross_margin": _pct(_get(cur, "gross_profit"), _get(cur, "revenue"), positive_bottom=True),
        "ebitda_margin": _pct(_get(cur, "ebitda"), _get(cur, "revenue"), positive_bottom=True), "ebit_margin": _pct(_get(cur, "ebit"), _get(cur, "revenue"), positive_bottom=True),
        "net_margin": _pct(profit, _get(cur, "revenue"), positive_bottom=True), "asset_turnover": _div(_get(cur, "revenue"), avg_assets, positive_bottom=True),
        "interest_coverage": _div(_get(cur, "ebit"), _get(cur, "interest_expense"), positive_bottom=True), "debt_to_equity": _div(debt, equity, positive_bottom=True),
        "net_debt_to_ebitda": _div(net_debt, _get(cur, "ebitda"), positive_bottom=True), "current_ratio": _div(_get(cur, "current_assets"), _get(cur, "current_liabilities"), positive_bottom=True),
        "quick_ratio": _div(None if _get(cur, "current_assets") is None or _get(cur, "inventory") is None else _get(cur, "current_assets") - _get(cur, "inventory"), _get(cur, "current_liabilities"), positive_bottom=True),
        "cash_conversion_cfo_to_profit": _div(cfo, profit, positive_bottom=True), "fcf": fcf, "fcf_margin": _pct(fcf, _get(cur, "revenue"), positive_bottom=True),
        "fcf_yield": _pct(fcf, cap, positive_bottom=True), "eps": eps, "pe": pe, "earnings_yield": _pct(eps, price, positive_bottom=True),
        "pb": _div(cap, equity, positive_bottom=True), "ps": _div(cap, _get(cur, "revenue"), positive_bottom=True), "ev": ev, "ev_ebitda": _div(ev, _get(cur, "ebitda"), positive_bottom=True),
        "dividend_yield": _pct(None if _get(cur, "dividends_paid") is None else abs(_get(cur, "dividends_paid")), cap, positive_bottom=True),
        "dividend_payout": _pct(None if _get(cur, "dividends_paid") is None else abs(_get(cur, "dividends_paid")), profit, positive_bottom=True),
        "revenue_growth": growth(_get(cur, "revenue"), _get(prev, "revenue")), "profit_growth": profit_growth,
        "peg": None if pe is None or profit_growth is None or profit_growth <= 0.0 else pe / profit_growth,
        "accruals_ratio": _div(None if profit is None or cfo is None else profit - cfo, avg_assets, positive_bottom=True),
        "dso_days": dso, "dio_days": dio, "dpo_days": dpo, "ccc_days": None if None in (dso, dio, dpo) else dso + dio - dpo,
        "altman_z": altman_z(cur, price, shares), "piotroski_f": piotroski(cur, prev, prev2) if prev and prev2 else None,
    }
    out.update({k: v for k, v in dupont(cur, prev).items() if k != "roe"})
    return {k: (None if v is None else float(v)) for k, v in out.items()}


def bank_ratios(cur: Mapping, prev: Mapping | None = None, *, price: float | None = None, shares: float | None = None) -> dict[str, float | None]:
    """Banks and lenders. Lines (INR crore): interest_earned, interest_expended, other_income, fee_income, opex, provisions, net_profit, gross_advances, net_advances (else gross less provisions_held_npa), gnpa, nnpa,
    deposits, casa_deposits, total_assets, equity, interest_earning_assets, provisions_held_npa; reported ratios `capital_adequacy`, `cet1` (percent) pass through."""
    shares = _num(shares) if shares is not None else _get(cur, "shares_outstanding")
    cap = None if _num(price) is None or shares is None else _num(price) * shares / 1e7
    nii = None if _get(cur, "interest_earned") is None or _get(cur, "interest_expended") is None else _get(cur, "interest_earned") - _get(cur, "interest_expended")
    income = None if nii is None or _get(cur, "other_income") is None else nii + _get(cur, "other_income")
    avg_assets, avg_equity = _avg(_get(cur, "total_assets"), _get(prev, "total_assets")), _avg(_get(cur, "equity"), _get(prev, "equity"))
    eps = _div(None if _get(cur, "net_profit") is None else _get(cur, "net_profit") * 1e7, shares)
    avg_earning = _avg(_get(cur, "interest_earning_assets"), _get(prev, "interest_earning_assets"))
    earning_base = _get(cur, "total_assets") if avg_earning is None else avg_earning   # a reported zero balance stays zero (undefined ratio), it is not "missing"
    net_adv = _get(cur, "net_advances")
    if net_adv is None and _get(cur, "gross_advances") is not None and _get(cur, "provisions_held_npa") is not None:
        net_adv = _get(cur, "gross_advances") - _get(cur, "provisions_held_npa")
    return {
        "net_interest_margin": _pct(nii, earning_base, positive_bottom=True),
        "cost_to_income": _pct(_get(cur, "opex"), income, positive_bottom=True), "gross_npa_pct": _pct(_get(cur, "gnpa"), _get(cur, "gross_advances"), positive_bottom=True),
        "net_npa_pct": _pct(_get(cur, "nnpa"), net_adv, positive_bottom=True), "casa_ratio": _pct(_get(cur, "casa_deposits"), _get(cur, "deposits"), positive_bottom=True),
        "credit_deposit_ratio": _pct(_get(cur, "gross_advances"), _get(cur, "deposits"), positive_bottom=True), "provision_coverage": _pct(_get(cur, "provisions_held_npa"), _get(cur, "gnpa"), positive_bottom=True),
        "credit_cost": _pct(_get(cur, "provisions"), _avg(_get(cur, "gross_advances"), _get(prev, "gross_advances")), positive_bottom=True),
        "bank_roa": _pct(_get(cur, "net_profit"), avg_assets, positive_bottom=True), "bank_roe": _pct(_get(cur, "net_profit"), avg_equity, positive_bottom=True),
        "capital_adequacy": _get(cur, "capital_adequacy"), "cet1": _get(cur, "cet1"), "fee_income_share": _pct(_get(cur, "fee_income"), income, positive_bottom=True),
        "pb": _div(cap, _get(cur, "equity"), positive_bottom=True), "pe": _div(price, eps, positive_bottom=True), "eps": eps,
        "profit_growth": growth(_get(cur, "net_profit"), _get(prev, "net_profit")), "revenue_growth": growth(income, None if prev is None else _bank_income(prev)),
    }


def _bank_income(row: Mapping) -> float | None:
    """Net interest income plus other income for a bank's statement row."""
    nii = None if _get(row, "interest_earned") is None or _get(row, "interest_expended") is None else _get(row, "interest_earned") - _get(row, "interest_expended")
    return None if nii is None or _get(row, "other_income") is None else nii + _get(row, "other_income")


def peer_group(industry: str | None, financial_type: str | None = None) -> str | None:
    """Peer-group key. Financial Services is split by `financial_type` (Bank / NBFC / Insurance / AMC / Other) because their ratios are not comparable; None when unknown."""
    if not industry:
        return None
    if industry == "Financial Services":
        return f"Financial Services: {financial_type}" if financial_type else None
    return industry


def peer_percentiles(table: pd.DataFrame, groups: Mapping[str, str | None], ratios: Iterable[str] | None = None, *, min_peers: int = MIN_PEERS) -> pd.DataFrame:
    """Percentile (0-100, 100 = best) of each ratio WITHIN the company's peer group only.
    `table` has one row per symbol and ratio columns; `groups` maps symbol -> peer group (None = unranked). Direction comes from RATIO_DIRECTION
    (lower-is-better ratios are flipped; no-direction ratios are skipped). A cell is NaN when the group has fewer than `min_peers` companies with a value."""
    names = [r for r in (ratios if ratios is not None else table.columns) if r in table.columns and RATIO_DIRECTION.get(r) is not None]
    key = pd.Series({s: groups.get(s) for s in table.index}, dtype=object)
    out = pd.DataFrame(index=table.index, columns=[f"{r}_peer_pct" for r in names], dtype=float)
    for name in names:
        values = pd.to_numeric(table[name], errors="coerce")
        for group, members in key.dropna().groupby(key.dropna()):
            ranked = values.loc[members.index].dropna()
            if len(ranked) < min_peers:
                continue
            pct = ranked.rank(pct=True, method="average") * 100.0
            out.loc[ranked.index, f"{name}_peer_pct"] = pct if RATIO_DIRECTION[name] else 100.0 - pct + 100.0 / len(ranked)
    return out


def quality_composite(percentiles: pd.DataFrame, columns: Sequence[str]) -> pd.Series:
    """Equal-weight mean of the chosen peer-percentile columns (NaN when fewer than half of the REQUESTED columns have a value). A descriptive summary, not a prediction."""
    block = percentiles[[c for c in columns if c in percentiles.columns]]
    return block.mean(axis=1).where(block.notna().sum(axis=1) * 2 >= max(len(list(columns)), 1))

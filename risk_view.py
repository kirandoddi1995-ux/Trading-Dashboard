"""Risk calculators for the Risk Management page: position size from a stop, open-risk heat, and portfolio volatility / VaR / drawdown from daily closes. (Kelly staking is deliberately absent: the project allows one calibration-gated definition, `quant_foundation.fractional_kelly_weight`.)

Pure (no Streamlit, network or database). Everything here is arithmetic on numbers the person types or on closes they chose: nothing is scored, nothing is advice, and nothing places an order.
Conventions: a loss is a POSITIVE percentage (VaR 2.1 means a one-day loss of 2.1%); returns are simple daily percentage changes; long-only holdings weighted by rupee value; 252 sessions a year.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from decimal import Decimal, ROUND_FLOOR

import numpy as np
import pandas as pd

import indicator_library as il
from risk_engine import RiskEngine
from stock_ranges import WHEN

TRADING_DAYS = 252
MIN_RETURNS = 60              # common sessions needed before a volatility / VaR / drawdown is shown
NO_VARIANCE = 1e-16           # daily variance below this (a volatility under 0.000001%) is treated as exactly zero
HEAT_RULE_OF_THUMB = 6.0      # percent of capital at risk across open trades that many guides call a ceiling: a convention, not a validated limit


def _need(name: str, value, *, positive: bool = False, low: float | None = None, high: float | None = None) -> float:
    """`value` as a finite float inside the stated bounds, else ValueError naming the input (bool, text, NaN, inf and out-of-range are all refused)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    x = float(value)
    if positive and x <= 0:
        raise ValueError(f"{name} must be greater than zero")
    if low is not None and x < low:
        raise ValueError(f"{name} must be at least {low}")
    if high is not None and x > high:
        raise ValueError(f"{name} must be at most {high}")
    return x


def _d(x) -> Decimal:
    """A typed number as the decimal it was typed as (9.7 is 9.7, not 9.699999999999999), so a budget boundary is not lost to binary rounding."""
    return Decimal(repr(float(x)))


class PositionCounts:
    """Whole units allowed by the risk budget and by the position limit, and the smaller of the two."""

    def __init__(self, qty: int, risk_based_qty: int, capital_based_qty: int) -> None:
        self.qty, self.risk_based_qty, self.capital_based_qty = max(qty, 0), max(risk_based_qty, 0), max(capital_based_qty, 0)


def atr_stop(bars: pd.DataFrame, entry: float, direction: str = "long", multiplier: float = 1.5, length: int = 14) -> dict:
    """ATR(length) of daily `bars` (High / Low / Close) and the stop that sits `multiplier` ATRs from `entry` on the losing side; ValueError for too few bars or a non-positive ATR."""
    entry, multiplier = _need("entry", entry, positive=True), _need("multiplier", multiplier, positive=True)
    if direction not in ("long", "short"):
        raise ValueError("direction must be long or short")
    if len(bars) < length + 1:
        raise ValueError(f"at least {length + 1} bars are needed for ATR {length}")
    value = il.atr(bars["High"], bars["Low"], bars["Close"], length).iloc[-1]
    if not math.isfinite(value) or value <= 0:
        raise ValueError("the ATR could not be computed from these bars")
    return {"atr": float(value), "stop": RiskEngine.calculate_stop(entry, value, direction, multiplier)}


def size_trade(capital: float, risk_pct: float, max_position_pct: float, entry: float, stop: float, reward_multiple: float = 2.0,
               direction: str = "long", cost_buffer: float = 0.0, gap_buffer_pct: float = 0.0, lot: int = 1) -> dict:
    """Quantity (in lots of `lot` units; 1 for cash equity) for one trade from the rupees the stop puts at risk, capped by the position-size limit.
    The stop must sit on the losing side of `entry`; the target is `reward_multiple` times the stop distance on the other side. Returns the numbers and `ok` / `message` from the engine's own validation."""
    capital = _need("capital", capital, positive=True)
    risk_pct = _need("risk_pct", risk_pct, positive=True, high=100)
    max_position_pct = _need("max_position_pct", max_position_pct, positive=True, high=100)
    entry, stop = _need("entry", entry, positive=True), _need("stop", stop, positive=True)
    reward_multiple = _need("reward_multiple", reward_multiple, positive=True)
    cost_buffer, gap_buffer_pct = _need("cost_buffer", cost_buffer, low=0.0), _need("gap_buffer_pct", gap_buffer_pct, low=0.0)
    if direction not in ("long", "short"):
        raise ValueError("direction must be long or short")
    if isinstance(lot, bool) or not isinstance(lot, (int, np.integer)) or lot < 1:
        raise ValueError("lot must be a whole number of at least 1")
    if (direction == "long" and stop >= entry) or (direction == "short" and stop <= entry):
        raise ValueError(f"a {direction} stop must be {'below' if direction == 'long' else 'above'} the entry")
    engine = RiskEngine(capital, risk_pct, max_position_pct)
    per_unit_exact = abs(_d(entry) - _d(stop)) * (1 + _d(gap_buffer_pct) / 100) + _d(cost_buffer)
    per_unit = float(per_unit_exact)
    qty_by_risk = int((_d(capital) * _d(risk_pct) / 100 / (per_unit_exact * lot)).to_integral_value(ROUND_FLOOR))
    qty_by_capital = int((_d(capital) * _d(max_position_pct) / 100 / (_d(entry) * lot)).to_integral_value(ROUND_FLOOR))
    sizing = PositionCounts(min(qty_by_risk, qty_by_capital), qty_by_risk, qty_by_capital)
    distance = abs(entry - stop)
    target = entry + reward_multiple * distance if direction == "long" else entry - reward_multiple * distance
    if target <= 0:
        raise ValueError("the target would be at or below zero: use a smaller reward multiple")
    required = engine.calculate_capital_required(entry, sizing.qty, lot)
    ok, message = engine.validate_trade(sizing.qty, required)
    at_risk = per_unit * lot * sizing.qty
    return {"stop": stop, "target": target, "risk_per_unit": per_unit, "qty": sizing.qty, "qty_by_risk": sizing.risk_based_qty, "qty_by_capital": sizing.capital_based_qty,
            "binding": "risk budget" if sizing.risk_based_qty <= sizing.capital_based_qty else "position limit", "rupees_at_risk": at_risk,
            "risk_pct_of_capital": at_risk / capital * 100.0, "position_value": required, "position_pct_of_capital": required / capital * 100.0,
            "risk_reward": engine.calculate_risk_reward(entry, stop, target), "breakeven_win_rate_pct": 100.0 / (1.0 + reward_multiple), "ok": ok, "message": message}


def beside_range(found: Mapping, entry: float, stop: float, target: float) -> pd.DataFrame:
    """The stop and the target against how far the stock usually moves from `entry`: one row a horizon of `found` (stock_ranges.one). A price the stock reaches with an ordinary move is "inside"."""
    rows = []
    for sessions, (low, high) in found["ends"].items():
        low, high = (end / found["price"] * entry for end in (low, high))
        rows.append({"after": WHEN[sessions], "usually ends from": low, "to": high, **{name: "inside" if low <= price <= high else "outside" for name, price in (("your stop is", stop), ("your target is", target))}})
    return pd.DataFrame(rows)


def heat(positions: pd.DataFrame, capital: float) -> dict:
    """Open risk of several trades against `capital`: rupees at risk per row (|entry - stop| x qty), the total, and the total as a percent of capital.
    Needs columns symbol, entry, stop, qty; a row with a missing or non-positive number is refused with its row number so a typo cannot hide an exposure."""
    capital = _need("capital", capital, positive=True)
    missing = {"symbol", "entry", "stop", "qty"} - set(positions.columns)
    if missing:
        raise ValueError(f"missing columns: {', '.join(sorted(missing))}")
    rows = []
    for n, row in enumerate(positions.itertuples(index=False), start=1):
        try:
            entry, stop, qty = (_need(name, getattr(row, name), positive=True) for name in ("entry", "stop", "qty"))
        except ValueError as exc:
            raise ValueError(f"row {n}: {exc}") from None
        rows.append({"symbol": str(row.symbol), "rupees_at_risk": abs(entry - stop) * qty, "value": entry * qty})
    table = pd.DataFrame(rows, columns=["symbol", "rupees_at_risk", "value"])
    engine = RiskEngine(capital, 1.0, 100.0)
    total = float(table["rupees_at_risk"].sum())
    pct = engine.calculate_portfolio_heat(table["rupees_at_risk"])
    return {"table": table, "total_at_risk": total, "heat_pct": pct, "value": float(table["value"].sum()),
            "value_pct_of_capital": float(table["value"].sum()) / capital * 100.0, "above_rule_of_thumb": pct > HEAT_RULE_OF_THUMB}


def returns_frame(closes: Mapping[str, pd.Series]) -> pd.DataFrame:
    """Simple one-session returns of the chosen stocks, kept only where every stock has the close of that session AND of the session before it (a gap never becomes a two-session return); ValueError when fewer than `MIN_RETURNS` common sessions or any close is not positive."""
    if len(closes) < 1:
        raise ValueError("no closes given")
    frame = pd.concat({str(k): pd.to_numeric(v, errors="coerce") for k, v in closes.items()}, axis=1).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    values = frame.to_numpy(dtype=float)
    if not (np.isnan(values) | (np.isfinite(values) & (values > 0))).all():
        raise ValueError("closes must be positive and finite")
    # one-session returns on the union calendar: a stock missing a day has no return for that day AND the next one (never a two-session move), and nothing is filled forward
    out = (frame / frame.shift(1) - 1.0).dropna()
    if len(out) < MIN_RETURNS:
        raise ValueError(f"only {len(out)} common sessions (a day counts only when every stock also has the day before): at least {MIN_RETURNS} are needed")
    return out


def worst_falls(returns: pd.DataFrame, values: Mapping[str, float], most: int = 5) -> dict:
    """The falls of a long-only portfolio from one top to the next, deepest first; the weights are held as in `portfolio_risk`.
    "falls": one row each: top (the day before the fall), lowest day, day it was back at the old top (None while it is not), depth %, sessions to the lowest day and to the old top, the stock that took most of it with its points of the fall (its daily parts added up, so before compounding).
    "mean_pct": mean depth of the falls shown. "cdar95_pct": mean distance from the last top on the worst 5% of the days ("conditional drawdown at risk", Riskfolio-Lib), a day only partly inside the 5% in proportion. "below_top_pct": share of the days below an earlier top."""
    names = list(returns.columns)
    if set(values) != set(names):
        raise ValueError("values must name exactly the stocks in the returns")
    amounts = np.array([_need(f"value of {n}", values[n], positive=True) for n in names])
    parts = returns.to_numpy() * (amounts / amounts.sum())
    curve = np.concatenate([[1.0], np.cumprod(1.0 + parts.sum(axis=1))])          # place k is the end of session k; place 0 the day before the first
    top = np.maximum.accumulate(curve)
    depth = curve / top - 1.0
    days = [None, *(pd.Timestamp(d).date() for d in returns.index)]
    falls, k = [], 1
    while k < len(curve):
        if depth[k] >= 0:
            k += 1
            continue
        end = k
        while end < len(curve) and depth[end] < 0:
            end += 1
        low = k + int(np.argmin(depth[k:end]))
        lost = parts[k - 1:low].sum(axis=0)
        falls.append({"top": days[k - 1], "lowest": days[low], "back": days[end] if end < len(curve) else None, "depth_pct": float(-depth[low]) * 100.0, "sessions_down": low - k + 1, "sessions_to_back": end - k + 1 if end < len(curve) else None,
                      "stock": names[int(np.argmin(lost))], "stock_points": float(-lost.min()) * 100.0})
        k = end
    shown = sorted(falls, key=lambda f: -f["depth_pct"])[:most]
    below = np.sort(-depth[1:])[::-1]
    want = len(below) * 0.05
    weight = np.clip(want - np.arange(len(below)), 0.0, 1.0)
    return {"falls": shown, "count": len(falls), "mean_pct": float(np.mean([f["depth_pct"] for f in shown])) if shown else 0.0, "cdar95_pct": float(weight @ below / weight.sum()) * 100.0, "below_top_pct": float((below > 0).mean()) * 100.0}


def portfolio_risk(returns: pd.DataFrame, values: Mapping[str, float]) -> dict:
    """Volatility, one-day historical VaR / expected shortfall, drawdown and each stock's share of the variance for a long-only portfolio held at the rupee `values` (weights are fixed, so daily-rebalanced).
    VaR 95 is the loss at the 5th percentile of the stored days; ES 95 is the average of the worst 5% of them (a day only partly inside the 5% counts in proportion). Both come from the history only: they say nothing about a day worse than any in it."""
    names = list(returns.columns)
    if set(values) != set(names):
        raise ValueError("values must name exactly the stocks in the returns")
    amounts = np.array([_need(f"value of {n}", values[n], positive=True) for n in names])
    w = amounts / amounts.sum()
    portfolio = pd.Series(returns.to_numpy() @ w, index=returns.index)
    cov = returns.cov().to_numpy()
    var = float(w @ cov @ w)
    if var < NO_VARIANCE:       # a hedged book can come out a hair negative from rounding: that is zero risk, not an error
        var = 0.0
    vol_daily = math.sqrt(var)
    stock_vol = np.sqrt(np.diag(cov))
    curve = np.concatenate([[1.0], np.cumprod(1.0 + portfolio.to_numpy())])      # starts at 1 so a loss on the first day counts
    drawdown = (curve / np.maximum.accumulate(curve) - 1.0) * 100.0

    ordered = np.sort(portfolio.to_numpy())

    def tail(level: float) -> tuple[float, float]:
        """Loss (percent, never negative) at the `level` tail, and the average of the worst (100 - level)% of the days (a partly covered day counts in proportion)."""
        cut = float(np.percentile(ordered, 100.0 - level))
        want = len(ordered) * (100.0 - level) / 100.0
        whole = int(want)
        weights = np.zeros(len(ordered))
        weights[:whole] = 1.0
        if whole < len(ordered):
            weights[whole] = want - whole
        mean_tail = float(weights @ ordered / weights.sum())
        return max(-cut * 100.0, 0.0), max(-mean_tail * 100.0, 0.0)
    var95, es95 = tail(95.0)
    var99, es99 = tail(99.0)
    share = (w * (cov @ w) / var * 100.0) if var > 0 else np.full(len(names), np.nan)
    return {"weights": pd.Series(w * 100.0, index=names), "vol_annual_pct": vol_daily * math.sqrt(TRADING_DAYS) * 100.0, "var95_pct": var95, "es95_pct": es95, "var99_pct": var99, "es99_pct": es99,
            "max_drawdown_pct": float(-drawdown.min()), "current_drawdown_pct": float(-drawdown[-1]), "sessions": len(portfolio),
            "variance_share_pct": pd.Series(share, index=names), "stock_vol_annual_pct": pd.Series(stock_vol * math.sqrt(TRADING_DAYS) * 100.0, index=names),
            "diversification_ratio": float(w @ stock_vol / vol_daily) if vol_daily > 0 else float("nan"), "correlation": returns.corr()}


def correlation_pairs(corr: pd.DataFrame, threshold: float = 0.8) -> list[tuple[str, str, float]]:
    """Pairs of stocks whose return correlation is at or above `threshold`, highest first (each pair once)."""
    threshold = _need("threshold", threshold, low=-1.0, high=1.0)
    names: Sequence[str] = list(corr.columns)
    pairs = [(a, b, float(corr.loc[a, b])) for i, a in enumerate(names) for b in names[i + 1:] if float(corr.loc[a, b]) >= threshold]
    return sorted(pairs, key=lambda t: -t[2])

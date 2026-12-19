"""Risk calculators for the Risk Management page: position size from a stop, open-risk heat, and portfolio volatility / VaR / drawdown from daily closes. (Kelly staking is deliberately absent: the project allows one calibration-gated definition, `quant_foundation.fractional_kelly_weight`.)

Pure (no Streamlit, network or database). Everything here is arithmetic on numbers the person types or on closes they chose: nothing is scored, nothing is advice, and nothing places an order.
Conventions: a loss is a POSITIVE percentage (VaR 2.1 means a one-day loss of 2.1%); returns are simple daily percentage changes; long-only holdings weighted by rupee value; 252 sessions a year.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

import indicator_library as il
from risk_engine import RiskEngine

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
    per_unit = engine.calculate_risk_per_unit(entry, stop, cost_buffer, gap_buffer_pct)
    sizing = engine.calculate_position_size(per_unit, entry, lot)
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
    """Simple daily returns of the chosen stocks on the dates ALL of them traded; ValueError when fewer than `MIN_RETURNS` common sessions or any close is not positive."""
    if len(closes) < 1:
        raise ValueError("no closes given")
    frame = pd.concat({str(k): pd.to_numeric(v, errors="coerce") for k, v in closes.items()}, axis=1).sort_index().dropna()
    if not (frame > 0).all().all() or not np.isfinite(frame.to_numpy()).all():
        raise ValueError("closes must be positive and finite")
    out = frame.pct_change().dropna()
    if len(out) < MIN_RETURNS:
        raise ValueError(f"only {len(out)} common sessions: at least {MIN_RETURNS} are needed")
    return out


def portfolio_risk(returns: pd.DataFrame, values: Mapping[str, float]) -> dict:
    """Volatility, one-day historical VaR / expected shortfall, drawdown and each stock's share of the variance for a long-only portfolio held at the rupee `values` (weights are fixed, so daily-rebalanced).
    VaR 95 is the loss that the worst 5% of the stored days equalled or exceeded; ES 95 is the average of those days. Both come from the history only: they say nothing about a day worse than any in it."""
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

    def tail(level: float) -> tuple[float, float]:
        """Loss (percent, never negative) at the `level` tail and the mean of the days at or beyond it."""
        cut = float(np.percentile(portfolio, 100.0 - level))
        return max(-cut * 100.0, 0.0), max(-float(portfolio[portfolio <= cut].mean()) * 100.0, 0.0)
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

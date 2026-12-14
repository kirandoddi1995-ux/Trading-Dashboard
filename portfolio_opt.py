"""Long-only portfolio weights from a table of daily returns: minimum variance, equal risk contribution, maximum Sharpe.

Research tool, never used for scoring or orders (`consumed_by_scoring` is False). Covariance is shrunk toward a scaled identity
(Ledoit-Wolf 2004) so it stays invertible with few days or near-duplicate stocks. Expected returns are the noisiest input in
finance: `max_sharpe` takes them from the caller, never estimates them from the same short history, and the result must be
read as "what the inputs imply", not as a recommendation. Every method has a per-name weight cap (default 25%).

`cap_binding` says a weight sits at the cap: then risk parity is only the closest capped mix, not equal risk.

Loud failure: an infeasible cap (names x cap < 1), too few days, NaN input or a solver that fails returns a status other than OK
with no weights; nothing falls back silently to equal weights.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

MIN_DAYS = 60
DEFAULT_CAP = 0.25


def shrunk_covariance(returns) -> tuple[np.ndarray, float]:
    """(covariance, shrinkage in [0, 1]) of a T x N return matrix, shrunk toward (trace/N) * identity (Ledoit-Wolf 2004)."""
    x = np.asarray(returns, dtype=float)
    t_len, n = x.shape
    x = x - x.mean(axis=0)
    s = x.T @ x / t_len
    mean_var = np.trace(s) / n
    d2 = np.sum((s - mean_var * np.eye(n)) ** 2) / n
    if d2 <= 0:
        return s, 0.0
    b2 = sum(np.sum((np.outer(row, row) - s) ** 2) for row in x) / (t_len ** 2 * n)
    shrink = float(min(b2, d2) / d2)
    return shrink * mean_var * np.eye(n) + (1.0 - shrink) * s, shrink


def _solve(objective, n: int, cap: float, start=None) -> np.ndarray | None:
    """Minimise `objective(w)` with sum(w) = 1 and 0 <= w <= cap; None when the solver does not succeed."""
    w0 = np.full(n, 1.0 / n) if start is None else start
    result = minimize(objective, w0, method="SLSQP", bounds=[(0.0, cap)] * n,
                      constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1.0}], options={"maxiter": 500, "ftol": 1e-12})
    if not result.success:
        return None
    w = np.clip(result.x, 0.0, cap)
    if abs(w.sum() - 1.0) >= 1e-6:
        return None
    w = w / w.sum()
    return w if np.all(w <= cap + 1e-9) else None


def optimise(returns, method: str = "min_variance", *, cap: float = DEFAULT_CAP, expected_returns=None, risk_free: float = 0.0) -> dict:
    """returns: T x N array or DataFrame of daily returns. method: min_variance | risk_parity | max_sharpe | equal_weight.
    Result {"status", "method", "weights": {name: w}, "volatility_daily", "shrinkage", "risk_contribution": {name: share},
    "cap", "consumed_by_scoring": False}. Status OK, BAD_INPUT, INSUFFICIENT_HISTORY, INFEASIBLE_CAP or SOLVER_FAILED.
    `expected_returns` (daily, one per column) is required for max_sharpe."""
    out = {"status": "BAD_INPUT", "method": method, "cap": cap, "consumed_by_scoring": False}
    names = list(getattr(returns, "columns", [])) or None
    if names is not None and len(set(names)) != len(names):
        return out                          # duplicate names would silently merge weights
    try:
        x = np.asarray(returns, dtype=float)
    except (TypeError, ValueError):
        return out
    if method not in ("min_variance", "risk_parity", "max_sharpe", "equal_weight") or x.ndim != 2 or x.shape[1] < 2 or not np.all(np.isfinite(x)):
        return out
    t_len, n = x.shape
    names = names or [f"asset_{i}" for i in range(n)]
    if isinstance(cap, bool) or not isinstance(cap, (int, float, np.floating, np.integer)) or not 0 < cap <= 1:
        return out
    if not isinstance(risk_free, (int, float, np.floating, np.integer)) or isinstance(risk_free, bool) or not np.isfinite(risk_free):
        return out
    if n * cap < 1.0 - 1e-9:
        return {**out, "status": "INFEASIBLE_CAP"}
    if t_len < MIN_DAYS:
        return {**out, "status": "INSUFFICIENT_HISTORY"}
    cov, shrink = shrunk_covariance(x)
    if method == "equal_weight":
        w = np.full(n, 1.0 / n)
    elif method == "min_variance":
        scaled = cov / (np.trace(cov) / n)         # unit-scale objective: the solver tolerance is absolute
        w = _solve(lambda v: v @ scaled @ v, n, cap)
    elif method == "risk_parity":
        def spread(v):
            contribution = v * (cov @ v)
            return np.sum((contribution - contribution.mean()) ** 2) / max(v @ cov @ v, 1e-18) ** 2
        w = _solve(spread, n, cap)
    else:
        try:
            mu = np.asarray(expected_returns, dtype=float).ravel()
        except (TypeError, ValueError):
            return out
        if mu.shape != (n,) or not np.all(np.isfinite(mu)):
            return out
        if not np.any(mu > risk_free):
            return {**out, "status": "NO_POSITIVE_EXCESS_RETURN"}
        w = _solve(lambda v: -(v @ mu - risk_free) / np.sqrt(max(v @ cov @ v, 1e-18)), n, cap)
        if w is not None and w @ mu <= risk_free:
            return {**out, "status": "NO_POSITIVE_EXCESS_RETURN"}   # no capped mix beats the risk-free rate
    if w is None:
        return {**out, "status": "SOLVER_FAILED"}
    variance = float(w @ cov @ w)
    share = w * (cov @ w) / variance if variance > 0 else np.full(n, 1.0 / n)
    return {**out, "status": "OK", "weights": dict(zip(names, map(float, w))), "volatility_daily": variance ** 0.5, "shrinkage": shrink,
            "risk_contribution": dict(zip(names, map(float, share))), "cap_binding": bool(np.any(w >= cap - 1e-6))}

"""Long-only portfolio weights from a table of daily returns: minimum variance, equal risk contribution, maximum Sharpe, hierarchical risk parity.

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
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.optimize import minimize
from scipy.spatial.distance import squareform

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


def hierarchical_weights(cov: np.ndarray) -> np.ndarray:
    """Hierarchical risk parity (Lopez de Prado 2016): stocks are ordered so that similar ones sit together, then the money is split in two again and again, each side getting less the riskier it is.
    No matrix is inverted, so near-duplicate stocks cannot blow the weights up."""
    vol = np.sqrt(np.diag(cov))
    corr = np.clip(cov / np.outer(vol, vol), -1.0, 1.0)
    np.fill_diagonal(corr, 1.0)
    order = leaves_list(linkage(squareform(np.sqrt((1.0 - corr) / 2.0), checks=False), "single"))
    w, stack = np.ones(len(cov)), [order]

    def risk(items: np.ndarray) -> float:
        """Variance of the group held in inverse-variance weights."""
        inverse = 1.0 / np.diag(cov)[items]
        inverse /= inverse.sum()
        return float(inverse @ cov[np.ix_(items, items)] @ inverse)

    while stack:
        group = stack.pop()
        if len(group) < 2:
            continue
        left, right = group[:len(group) // 2], group[len(group) // 2:]
        share = 1.0 - risk(left) / (risk(left) + risk(right))
        w[left] *= share
        w[right] *= 1.0 - share
        stack += [left, right]
    return w


def _cap(w: np.ndarray, cap: float) -> np.ndarray:
    """Weights with none above `cap`: the excess goes to the others in proportion, again and again until nothing is above it (needs n x cap >= 1)."""
    w = w / w.sum()
    full = np.zeros(len(w), dtype=bool)
    while (w > cap + 1e-12).any():
        full |= w > cap - 1e-12
        w = np.where(full, cap, w)
        room = 1.0 - cap * full.sum()
        if full.all() or room <= 0:
            break
        w = np.where(full, cap, w / w[~full].sum() * room)
    return w


def with_view(returns, held: dict, stock: str, yearly_return: float, *, confidence: float, risk_aversion: float = 2.5) -> np.ndarray:
    """Daily expected returns (one per column) by Black-Litterman: start from the returns that would make today's holdings the sensible choice, then lean towards one view, `stock` earning `yearly_return`
    (a fraction), as far as `confidence` (0 to 1, exclusive) says. Correlated stocks move with the view. For `optimise(method="max_sharpe", expected_returns=...)`."""
    names = list(returns.columns)
    if stock not in names or not 0 < confidence < 1 or not np.isfinite(yearly_return):
        raise ValueError("the view needs one of the held stocks, a finite return and a confidence between 0 and 1")
    cov, _ = shrunk_covariance(returns)
    w = np.array([float(held[n]) for n in names])
    implied = risk_aversion * cov @ (w / w.sum())
    pick = np.array([n == stock for n in names], dtype=float)
    # confidence 0.5 moves the stock's own expected return half way to the view (Idzorek's reading of the view's uncertainty)
    return implied + cov @ pick / float(pick @ cov @ pick) * confidence * (yearly_return / 252.0 - float(pick @ implied))


def optimise(returns, method: str = "min_variance", *, cap: float = DEFAULT_CAP, expected_returns=None, risk_free: float = 0.0) -> dict:
    """returns: T x N array or DataFrame of daily returns. method: min_variance | risk_parity | hrp | max_sharpe | equal_weight.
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
    if method not in ("min_variance", "risk_parity", "hrp", "max_sharpe", "equal_weight") or x.ndim != 2 or x.shape[1] < 2 or not np.all(np.isfinite(x)):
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
    elif method == "hrp":
        w = _cap(hierarchical_weights(cov), cap) if (np.diag(cov) > 0).all() else None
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
    if w is None or not np.isfinite(w).all():          # hrp divides by group variances: a group whose risk cancels to zero has no answer
        return {**out, "status": "SOLVER_FAILED"}
    variance = float(w @ cov @ w)
    share = w * (cov @ w) / variance if variance > 0 else np.full(n, 1.0 / n)
    return {**out, "status": "OK", "weights": dict(zip(names, map(float, w))), "volatility_daily": variance ** 0.5, "shrinkage": shrink,
            "risk_contribution": dict(zip(names, map(float, share))), "cap_binding": bool(np.any(w >= cap - 1e-6))}


def frontier(returns, *, cap: float, held=None, points: int = 15) -> dict:
    """The efficient frontier of the past: for `points` levels of yearly return, the mix with the smallest yearly volatility. {"status", "line": [(volatility %, return %)], "stocks": {name: (volatility %, return %)}, "held": the same of the amounts `held` (one per column), or None}. All points use the same shrunk covariance.
    The returns are simply those of this history, the noisiest guess there is about the next year: for a picture of what was, not for choosing weights."""
    x = np.asarray(returns, dtype=float)
    names = list(getattr(returns, "columns", range(x.shape[-1] if x.ndim else 0)))
    if x.ndim != 2 or x.shape[1] < 2 or not np.isfinite(x).all() or x.shape[1] * cap < 1.0 - 1e-9 or len(set(names)) != len(names) or (held is not None and not float(np.sum(held)) > 0):
        return {"status": "BAD_INPUT"}
    if len(x) < MIN_DAYS:
        return {"status": "INSUFFICIENT_HISTORY"}
    n = x.shape[1]
    cov, _ = shrunk_covariance(x)
    mean, scaled = x.mean(axis=0), cov / (np.trace(cov) / n)
    low = _solve(lambda v: v @ scaled @ v, n, cap)
    if low is None:
        return {"status": "SOLVER_FAILED"}
    best, room = np.zeros(n), 1.0          # the highest return the cap allows: fill the best stocks first
    for k in np.argsort(-mean):
        best[k] = min(cap, room)
        room -= best[k]
    unit = float(np.abs(mean).max()) or 1.0
    place = lambda w: (float(np.sqrt(w @ cov @ w * 252.0) * 100.0), float(w @ mean * 252.0 * 100.0))          # noqa: E731
    line = [place(low)]
    for target in np.linspace(float(low @ mean), float(best @ mean), points)[1:-1]:
        found = minimize(lambda v: v @ scaled @ v, low, method="SLSQP", bounds=[(0.0, cap)] * n, options={"maxiter": 500, "ftol": 1e-12},
                         constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1.0}, {"type": "eq", "fun": lambda w, t=target: float(w @ mean - t) / unit}])
        if found.success:
            line.append(place(found.x))
    return {"status": "OK", "line": [*line, place(best)], "stocks": {names[k]: place(np.eye(n)[k]) for k in range(n)}, "held": None if held is None else place(np.asarray(held, dtype=float) / float(np.sum(held)))}

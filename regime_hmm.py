"""Two- or three-state Gaussian hidden Markov model on daily returns (calm / stress regimes), fitted by Baum-Welch in numpy.

Descriptive research tool, never used for scoring or orders (`consumed_by_scoring` is False in every result). It is
deterministic (quantile-based start, no random numbers) and states are sorted by variance, so state 0 is always the calmest.

Point in time: `filter_probabilities` uses only returns up to each day (forward pass) and starts from the model's long-run state
distribution, so the probability for day t does not change when later days are appended. It DOES depend on where the series
starts (each call restarts from that prior), so compare results only for the same history start. The PARAMETERS come from the whole fitted sample: filtering the training days themselves is not out of sample.
Do not use smoothed probabilities for anything that claims to be known at the time.

Loud failure: fewer than MIN_OBSERVATIONS finite returns, constant data, or a fit that does not converge returns a status other
than OK; the parameters are still returned for a non-converged fit so a human can look, but nothing may rely on them.
"""
from __future__ import annotations

import math

import numpy as np

MIN_OBSERVATIONS = 250
MAX_ITERATIONS = 300
TOLERANCE = 1e-7          # stop when the log-likelihood gain per observation falls below this
VARIANCE_FLOOR_SHARE = 1e-4   # a state's variance may not fall below this share of the whole sample's variance
MIN_STATE_SHARE = 0.01        # a state that owns under 1% of the days is a collapse onto a few values, not a regime
NAMES = {2: ("CALM", "STRESS"), 3: ("CALM", "NORMAL", "STRESS")}


def _series(returns):
    """1-D float array of finite returns (a single column is flattened), else None. A many-column table is refused, not interleaved."""
    try:
        x = np.asarray(returns, dtype=float)
    except (TypeError, ValueError):
        return None
    if x.ndim == 2 and x.shape[1] == 1:
        x = x[:, 0]
    return x if x.ndim == 1 and np.all(np.isfinite(x)) else None


def _density(x: np.ndarray, mu: np.ndarray, var: np.ndarray) -> np.ndarray:
    """T x K Gaussian densities, floored away from zero so a far outlier cannot zero a whole row."""
    z = (x[:, None] - mu[None, :]) ** 2 / var[None, :]
    return np.maximum(np.exp(-0.5 * z) / np.sqrt(2.0 * math.pi * var[None, :]), 1e-300)


def _forward(b: np.ndarray, pi: np.ndarray, a: np.ndarray):
    """Scaled forward pass: (alpha T x K, scale T). Each alpha row sums to 1; log-likelihood is sum(log(scale))."""
    t_len, k = b.shape
    alpha, scale = np.empty((t_len, k)), np.empty(t_len)
    row = pi * b[0]
    scale[0] = row.sum()
    alpha[0] = row / scale[0]
    for t in range(1, t_len):
        row = (alpha[t - 1] @ a) * b[t]
        scale[t] = row.sum()
        alpha[t] = row / scale[t]
    return alpha, scale


def _backward(b: np.ndarray, a: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """Scaled backward pass matching `_forward`."""
    t_len, k = b.shape
    beta = np.ones((t_len, k))
    for t in range(t_len - 2, -1, -1):
        beta[t] = (a @ (b[t + 1] * beta[t + 1])) / scale[t + 1]
    return beta


def _stationary(a: np.ndarray) -> np.ndarray:
    """Long-run state distribution of a transition matrix (left eigenvector for eigenvalue 1); the neutral prior for any window."""
    values, vectors = np.linalg.eig(a.T)
    vec = np.abs(np.real(vectors[:, np.argmin(np.abs(values - 1.0))]))
    return vec / vec.sum()


def _start(x: np.ndarray, k: int, floor: float):
    """Deterministic start: split days into k groups by absolute-return quantile; group moments seed the states."""
    order = np.argsort(np.abs(x - np.median(x)), kind="stable")
    mu, var = np.empty(k), np.empty(k)
    for i, idx in enumerate(np.array_split(order, k)):
        mu[i], var[i] = x[idx].mean(), max(x[idx].var(), floor)
    a = np.full((k, k), 0.1 / (k - 1)) + np.eye(k) * (0.9 - 0.1 / (k - 1))
    return np.full(k, 1.0 / k), a, mu, var


def fit_hmm(returns, n_states: int = 2) -> dict:
    """Fit by Baum-Welch. Returns {"status", "n_states", "names", "pi", "transition", "mean", "variance", "log_likelihood",
    "iterations", "converged", "n_obs", "stay_probability", "consumed_by_scoring": False}; status OK, INSUFFICIENT_HISTORY,
    BAD_INPUT, DEGENERATE or NOT_CONVERGED. States sorted by variance (state 0 calmest)."""
    base = {"status": "BAD_INPUT", "n_states": n_states, "consumed_by_scoring": False}
    if not isinstance(n_states, (int, np.integer)) or n_states not in NAMES:
        return base
    x = _series(returns)
    if x is None:
        return base
    base["n_obs"] = len(x)
    if len(x) < MIN_OBSERVATIONS:
        return {**base, "status": "INSUFFICIENT_HISTORY"}
    if np.ptp(x) < 1e-12:
        return {**base, "status": "DEGENERATE"}
    floor = max(1e-14, VARIANCE_FLOOR_SHARE * float(x.var()))
    pi, a, mu, var = _start(x, n_states, floor)
    previous, converged, iterations = -np.inf, False, 0
    for iterations in range(1, MAX_ITERATIONS + 1):
        b = _density(x, mu, var)
        alpha, scale = _forward(b, pi, a)
        beta = _backward(b, a, scale)
        loglik = float(np.log(scale).sum())
        gamma = alpha * beta
        gamma /= gamma.sum(axis=1, keepdims=True)
        xi = (alpha[:-1, :, None] * a[None] * (b[1:] * beta[1:])[:, None, :]) / scale[1:, None, None]
        pi = gamma[0]
        a = xi.sum(axis=0)
        a /= a.sum(axis=1, keepdims=True)
        weight = gamma.sum(axis=0)
        mu = (gamma * x[:, None]).sum(axis=0) / weight
        var = np.maximum((gamma * (x[:, None] - mu[None, :]) ** 2).sum(axis=0) / weight, floor)
        gain = (loglik - previous) / len(x)
        if gain < -1e-9:       # EM should never lose likelihood: if it does (floors), stop and say it did not converge
            break
        if gain < TOLERANCE:
            converged = True
            break
        previous = loglik
    if not (np.all(np.isfinite(mu)) and np.all(np.isfinite(var)) and np.all(np.isfinite(a)) and np.isfinite(loglik)):
        return {**base, "status": "DEGENERATE"}
    if (var <= floor * 1.0001).any():   # a state sitting on the variance floor has collapsed onto a few identical values
        return {**base, "status": "DEGENERATE"}
    if (weight / len(x)).min() < MIN_STATE_SHARE:
        return {**base, "status": "DEGENERATE"}
    order = np.argsort(var, kind="stable")
    a, pi, mu, var = a[np.ix_(order, order)], pi[order], mu[order], var[order]
    final = float(np.log(_forward(_density(x, mu, var), pi, a)[1]).sum())
    return {**base, "status": "OK" if converged else "NOT_CONVERGED", "names": NAMES[n_states], "pi": pi.tolist(),
            "transition": a.tolist(), "mean": mu.tolist(), "variance": var.tolist(), "log_likelihood": final,
            "iterations": iterations, "converged": converged, "stay_probability": np.diag(a).tolist()}


def filter_probabilities(returns, model: dict) -> np.ndarray:
    """T x K probability of each state given returns up to and including that day (forward pass only: point in time)."""
    if model.get("status") != "OK":   # a non-converged fit is for a human to inspect, never for inference
        raise ValueError("model was not fitted")
    x = _series(returns)
    if x is None or len(x) == 0:
        raise ValueError("returns must be a non-empty 1-D array of finite numbers")
    a = np.array(model["transition"])
    alpha, _ = _forward(_density(x, np.array(model["mean"]), np.array(model["variance"])), _stationary(a), a)
    return alpha


def current_regime(returns, model: dict) -> dict:
    """Latest-day state name and probabilities from the forward pass; {"status": model status} when the model is unusable."""
    if model.get("status") != "OK":
        return {"status": model.get("status", "BAD_INPUT"), "regime": None, "consumed_by_scoring": False}
    last = filter_probabilities(returns, model)[-1]
    return {"status": "OK", "regime": model["names"][int(np.argmax(last))], "probabilities": last.tolist(),
            "consumed_by_scoring": False}

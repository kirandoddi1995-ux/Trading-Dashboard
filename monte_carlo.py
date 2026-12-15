"""Block-bootstrap Monte Carlo of forward paths from a history of daily returns (what range of outcomes does THIS history allow?).

Resamples blocks of consecutive days (keeps short-term autocorrelation and volatility clustering), compounds them over the
horizon and summarises terminal return, maximum drawdown and chance of loss. Seeded, so the same inputs give the same numbers.

It describes the past sample, it does not forecast: it assumes the future is drawn from the same days, knows nothing about
regimes or events not in the history, and says so in `caveat`. Descriptive only; never used for scoring or orders.
"""
from __future__ import annotations

import numpy as np

MIN_OBSERVATIONS = 120
MAX_CELLS = 20_000_000      # paths x (blocks x block): about 160 MB per working array, a handful of them at once
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
CAVEAT = "Resamples this history only: no regime change, no event not already in the sample, no estimate of the future."


def simulate(returns, horizon: int, *, n_paths: int = 10_000, block: int = 5, seed: int = 0) -> dict:
    """{"status", "terminal": {quantile: return}, "probability_of_loss", "expected_shortfall_5": mean of worst 5% terminal returns,
    "max_drawdown": {"median", "p95"} (drawdown as a positive fraction), "paths", "horizon", "block", "caveat",
    "consumed_by_scoring": False}. Returns are simple daily returns (0.01 = +1%). Status OK, INSUFFICIENT_HISTORY, NUMERICAL_FAILURE (compounding overflowed) or BAD_INPUT."""
    out = {"status": "BAD_INPUT", "horizon": horizon, "paths": n_paths, "block": block, "caveat": CAVEAT, "consumed_by_scoring": False}
    try:
        x = np.asarray(returns, dtype=float)
    except (TypeError, ValueError):
        return out
    if x.ndim == 2 and x.shape[1] == 1:
        x = x[:, 0]
    ints = all(isinstance(v, (int, np.integer)) and not isinstance(v, bool) for v in (horizon, n_paths, block, seed))
    if x.ndim != 1 or not ints or horizon < 1 or n_paths < 1 or block < 1 or seed < 0:
        return out
    horizon, n_paths, block, seed = int(horizon), int(n_paths), int(block), int(seed)   # numpy ints would wrap in the arithmetic below
    if n_paths * (-(-horizon // block)) * block > MAX_CELLS:      # the index array is paths x blocks x block, the real memory cost
        return out
    if not np.all(np.isfinite(x)) or np.any(x <= -1.0):
        return out
    if len(x) < MIN_OBSERVATIONS or block > len(x):
        return {**out, "status": "INSUFFICIENT_HISTORY", "n_obs": len(x)}
    rng = np.random.default_rng(seed)
    blocks = -(-horizon // block)                                   # ceil: blocks needed per path
    starts = rng.integers(0, len(x), size=(n_paths, blocks))
    index = (starts[:, :, None] + np.arange(block)[None, None, :]) % len(x)   # circular: every day can start a block
    sample = x[index.reshape(n_paths, -1)[:, :horizon]]
    wealth = np.cumprod(1.0 + sample, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.ones((n_paths, 1)), wealth], axis=1), axis=1)[:, 1:]
    if not np.all(np.isfinite(wealth)):   # compounding overflowed: NaN/inf summaries must not be labelled OK
        return {**out, "status": "NUMERICAL_FAILURE", "n_obs": len(x)}
    drawdown = 1.0 - wealth / peak
    terminal = wealth[:, -1] - 1.0
    worst = np.sort(terminal)[: max(1, int(np.ceil(0.05 * n_paths)))]
    max_dd = drawdown.max(axis=1)
    return {**out, "status": "OK", "n_obs": len(x),
            "terminal": {str(q): float(np.quantile(terminal, q)) for q in QUANTILES},
            "probability_of_loss": float((terminal < 0).mean()), "expected_shortfall_5": float(worst.mean()),
            "max_drawdown": {"median": float(np.median(max_dd)), "p95": float(np.quantile(max_dd, 0.95))}}

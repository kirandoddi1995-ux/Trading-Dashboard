"""Labels and signal checks for pre-registered studies: triple-barrier labels, meta-labels, fractional differencing, market-neutral returns, rank correlation and its decay, Hurst exponent.

Tools only. Nothing here is wired to a score, a page ranking or an order, and none of it may be run on sealed or outcome data outside a registered look.
No look-ahead by construction: a label starts on the bar AFTER its signal, a beta uses only sessions before the day it is applied to. Bad input raises ValueError.
Feature importance (the SHAP idea) is not rebuilt here: scikit-learn, already installed, ships `sklearn.inspection.permutation_importance`.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd


def triple_barrier(bars: pd.DataFrame, signals: Sequence, volatility: pd.Series, *, up: float, down: float, max_bars: int) -> pd.DataFrame:
    """For each signal day (bought at that close): which comes first, a gain of `up` x volatility, a loss of `down` x volatility, or `max_bars` sessions?
    `volatility` is a fraction of price known at the signal's close (0.02 = 2%). Columns entry_day, end_day, bars, label (1 gain, -1 loss, 0 time), result (return at the exit).
    A bar opening past a barrier exits at its open. A bar that opens between them and touches both counts as the loss. A signal whose window runs past the data without touching a barrier is left out: its label is not known yet."""
    if not (up > 0 and down > 0 and max_bars >= 1):
        raise ValueError("up and down must be positive and max_bars at least 1")
    if not bars.index.is_monotonic_increasing or bars.index.has_duplicates:
        raise ValueError("bars must be in date order without repeats")
    prices = bars[["Open", "High", "Low", "Close"]].to_numpy(dtype=float)
    if not (np.isfinite(prices) & (prices > 0)).all():
        raise ValueError("bars hold a missing or non-positive price")
    out = []
    for day in signals:
        at = bars.index.get_loc(day)
        width = float(volatility.loc[day])
        if not math.isfinite(width) or width <= 0:
            raise ValueError(f"no usable volatility on {day}")
        entry = prices[at, 3]
        top, floor = entry * (1 + up * width), entry * (1 - down * width)
        for i in range(at + 1, min(at + max_bars, len(prices) - 1) + 1):
            o, h, low, c = prices[i]
            hit = (-1, o) if o <= floor else (1, o) if o >= top else (-1, floor) if low <= floor else (1, top) if h >= top else (0, c) if i == at + max_bars else None
            if hit:
                out.append({"entry_day": day, "end_day": bars.index[i], "bars": i - at, "label": hit[0], "result": hit[1] / entry - 1.0})
                break
    return pd.DataFrame(out, columns=["entry_day", "end_day", "bars", "label", "result"])


def meta_labels(labels: pd.DataFrame, cost: float) -> pd.Series:
    """1 where the first model's trade was worth taking after a round-trip `cost` (a fraction), else 0, by entry day: the target of a second model that decides the size, not the side."""
    if not 0 <= cost < 0.1:
        raise ValueError("cost must be a fraction in [0, 0.1)")
    return (labels.set_index("entry_day")["result"] > cost).astype(int)


def frac_diff(series: pd.Series, d: float, *, threshold: float = 1e-3) -> pd.Series:
    """Fractionally differenced series (0 = unchanged, 1 = ordinary difference), fixed window: weights below `threshold` are dropped, so every value uses the same number of past points. The first values, without a full window, are left out."""
    if not 0 <= d <= 2 or not 0 < threshold < 1:
        raise ValueError("d must be in [0, 2] and threshold in (0, 1)")
    weights = [1.0]
    while len(weights) <= len(series):
        step = -weights[-1] * (d - len(weights) + 1) / len(weights)
        if abs(step) < threshold:
            break
        weights.append(step)
    if len(weights) > len(series):
        raise ValueError(f"the window needs {len(weights)} points, the series has {len(series)}: raise the threshold")
    values = series.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("the series holds a missing value")
    return pd.Series(np.convolve(values, weights, mode="valid"), index=series.index[len(weights) - 1:])


def residual_returns(stock: pd.Series, market: pd.Series, *, window: int = 120) -> pd.Series:
    """The stock's daily return with the market's part taken out: return minus beta x market return, beta from the `window` shared sessions BEFORE that day."""
    if window < 20:
        raise ValueError("window must be at least 20")
    if any(not s.index.is_monotonic_increasing or s.index.has_duplicates for s in (stock, market)):
        raise ValueError("returns must be in date order without repeats")
    both = pd.concat({"s": stock, "m": market}, axis=1).dropna()
    beta = (both["s"].rolling(window).cov(both["m"]) / both["m"].rolling(window).var()).shift(1)
    return (both["s"] - beta * both["m"]).dropna()


def daily_ic(scores: pd.DataFrame, forward: pd.DataFrame, *, min_names: int = 20) -> pd.Series:
    """Each day's rank correlation between scores and the returns that followed (rows = days, columns = stocks). Days with fewer than `min_names` stocks having both, or no spread in either, are left out."""
    out = {}
    for day in scores.index.intersection(forward.index):
        pair = pd.concat([scores.loc[day], forward.loc[day]], axis=1).dropna().rank()
        if len(pair) >= min_names and pair.iloc[:, 0].std() > 0 and pair.iloc[:, 1].std() > 0:
            out[day] = float(pair.iloc[:, 0].corr(pair.iloc[:, 1]))
    return pd.Series(out, dtype=float)


def ic_summary(ic: pd.Series, *, overlap: int = 1) -> dict[str, float]:
    """{"mean", "t", "days"}. With returns measured over `overlap` sessions neighbouring days share most of their return, so the t value counts only every `overlap`-th day as new evidence."""
    if len(ic) < 2 or overlap < 1:
        raise ValueError("at least 2 days are needed and overlap must be 1 or more")
    spread = float(ic.std(ddof=1))
    mean = float(ic.mean())
    return {"mean": mean, "t": mean / (spread / math.sqrt(len(ic) / overlap)) if spread > 0 else float("nan"), "days": len(ic)}


def half_life(mean_ic: Mapping[int, float]) -> float | None:
    """Sessions for a signal's strength to halve, from its mean rank correlation at several horizons ({1: 0.05, 5: 0.03, ...}), by a straight line through log strength. None unless there are 3 positive readings that fall with time."""
    points = [(h, math.log(v)) for h, v in sorted(mean_ic.items()) if v > 0]
    if len(points) < 3 or len(points) < len(mean_ic):
        return None
    slope = float(np.polyfit([p[0] for p in points], [p[1] for p in points], 1)[0])
    return math.log(2) / -slope if slope < 0 else None


def hurst(close: pd.Series, *, max_lag: int = 40) -> float:
    """Hurst exponent from how the spread of log-price changes grows with the gap: about 0.5 for a random walk, above for trending, below for mean-reverting. Noisy: needs at least 10 x `max_lag` closes, and 0.45 to 0.55 means nothing."""
    logs = np.log(close.to_numpy(dtype=float))
    if len(logs) < 10 * max_lag or not np.isfinite(logs).all():
        raise ValueError(f"at least {10 * max_lag} positive closes are needed")
    lags = np.arange(2, max_lag + 1)
    spread = np.array([np.std(logs[lag:] - logs[:-lag]) for lag in lags])
    if not (spread > 0).all():
        raise ValueError("the price never moves")
    return float(np.polyfit(np.log(lags), np.log(spread), 1)[0])

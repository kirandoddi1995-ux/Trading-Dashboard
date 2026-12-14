"""Rule-based market regime label for one session (offline research, describes, never trades).

Why: studies and live records need one point-in-time conditioning variable (trend x volatility) so results can be split by market
condition. No model is fitted. The constants below are plain conventions (50-day average, 20-day realised volatility, 252-session
percentile window, terciles); changing them for any study needs a pre-registration, and no rule may act on the label without one.

Input: oldest-first daily closes of the index ending on the session being labelled (the last value IS that session, nothing later),
and optionally oldest-first India VIX closes. VIX is used for the volatility state when given, else 20-day realised volatility (unscaled: only its rank matters).
Trend: BULL = close above its 50-day average and that average above its value 20 sessions earlier; BEAR = the mirror; else SIDEWAYS.
Volatility: mid-rank percentile of today's level among the previous 252 sessions' levels (ties count half): below 1/3 LOW, from 2/3 HIGH,
else MID. A history with no spread (all equal, e.g. a stale feed) gives no volatility state, not HIGH.
VIX must be one value per session with no gaps (the 252-value window is counted in observations, not dates).
`asof` / `vix_asof` (date, datetime, Timestamp or ISO string) are the dates of the last close and last VIX value; when VIX is used and they differ the status is MISALIGNED.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import numpy as np

TREND_WINDOW, SLOPE_LAG, RV_WINDOW, PCT_WINDOW = 50, 20, 20, 252


class RegimeError(ValueError):
    """Malformed series (never includes the values)."""


def _series(values, name):
    """Oldest-first float array of finite positive numbers (Decimal allowed); booleans and non-numbers are refused."""
    try:
        values = list(values)
        if any(isinstance(v, bool) or not isinstance(v, (int, float, Decimal, np.integer, np.floating)) for v in values):
            raise TypeError
        array = np.asarray(values, dtype=float)
    except (TypeError, ValueError, OverflowError):
        raise RegimeError(f"{name} must be a list of numbers") from None
    if array.ndim != 1 or not np.all(np.isfinite(array)) or np.any(array <= 0):
        raise RegimeError(f"{name} must be finite and positive")
    return array


def _day(value, name):
    """A session date as dt.date from a date, datetime / pandas Timestamp or ISO string (None stays None)."""
    if value is None:
        return None
    try:
        return value.date() if isinstance(value, dt.datetime) else value if isinstance(value, dt.date) else dt.date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        raise RegimeError(f"{name} must be a date") from None


def _trend(closes):
    """BULL, BEAR or SIDEWAYS from the close vs its 50-day average and that average vs 20 sessions earlier; None if too short."""
    if len(closes) < TREND_WINDOW + SLOPE_LAG:
        return None
    now = closes[-TREND_WINDOW:].mean()
    before = closes[-TREND_WINDOW - SLOPE_LAG:-SLOPE_LAG].mean()
    if closes[-1] > now and now > before:
        return "BULL"
    return "BEAR" if closes[-1] < now and now < before else "SIDEWAYS"


def _percentile(level, history):
    """Mid-rank share of the previous values below the current level (equal values count half); None if the history is flat."""
    if np.ptp(history) == 0:
        return None
    return float((np.sum(history < level) + 0.5 * np.sum(history == level)) / len(history))


def _vol_state(pct):
    """LOW below one third, HIGH from two thirds, else MID."""
    return "LOW" if pct < 1 / 3 else "HIGH" if pct >= 2 / 3 else "MID"


def regime_label(closes, vix=None, *, asof=None, vix_asof=None) -> dict:
    """{"trend", "vol", "vol_source", "vol_percentile", "label", "status"}; status is OK, INSUFFICIENT_HISTORY or MISALIGNED."""
    closes = _series(closes, "closes")
    if vix is not None:
        levels, source = _series(vix, "vix"), "VIX"
    else:
        if len(closes) < RV_WINDOW + 1:
            levels, source = np.array([]), "REALISED"
        else:
            returns = np.diff(np.log(closes))
            windows = np.lib.stride_tricks.sliding_window_view(returns, RV_WINDOW)
            levels, source = windows.std(axis=1), "REALISED"
    trend = _trend(closes)
    pct = _percentile(levels[-1], levels[-PCT_WINDOW - 1:-1]) if len(levels) > PCT_WINDOW else None
    vol = None if pct is None else _vol_state(pct)
    misaligned = vix is not None and _day(asof, "asof") != _day(vix_asof, "vix_asof")
    ok = trend is not None and vol is not None and not misaligned
    return {"trend": trend, "vol": vol, "vol_source": source, "vol_percentile": pct,
            "label": f"{trend}_{vol}" if ok else None,
            "status": "MISALIGNED" if misaligned else "OK" if ok else "INSUFFICIENT_HISTORY"}

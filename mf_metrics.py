"""Mutual-fund descriptive metrics from NAV history the user uploads: point and rolling returns, volatility, Sharpe, drawdown, and beta/alpha/capture against an uploaded benchmark.

Research display only: nothing here ranks funds, scores them or recommends anything, and a hypothesis must be pre-registered before any of it is read as a signal.
Pure functions: no network, no database, nothing stored. Use the growth option (IDCW payouts make NAV fall without a loss) and compare only inside one SEBI category.
SEBI benchmarks funds against total-return indices, so a price index overstates a fund's alpha by about the dividend yield."""
from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from index_analytics import _num

DATE_FORMATS = ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y")
VALUE_WORDS = ("nav", "net asset", "close", "value", "price")
MIN_VALUE, MAX_VALUE = 1e-6, 1e9   # outside this a NAV is a data error, and ratios between values could overflow
MIN_RETURNS = 30
MIN_ALIGNED = 60
TOLERANCE_DAYS = 7


def _parse_date(text: str, fmt: str | None) -> tuple[Any, str | None]:
    """(date, format) for one cell: tries `fmt` (the format of the previous row) first, then every other known format, and returns the format that worked; (None, fmt) when nothing fits."""
    cell = (text or "").strip()
    for f in ((fmt,) if fmt else ()) + tuple(f for f in DATE_FORMATS if f != fmt):
        try:
            return datetime.strptime(cell, f), f
        except ValueError:
            continue
    return None, fmt


def _json_rows(body: str) -> list[tuple[str, str]]:
    """(date, nav) pairs from the mfapi.in JSON shape; [] when it does not parse."""
    try:
        return [(str(d.get("date", "")), str(d.get("nav", ""))) for d in json.loads(body).get("data", [])]
    except (ValueError, AttributeError, TypeError, RecursionError):
        return []


def _columns(header: str, delimiter: str) -> list[str]:
    """The lower-cased header fields split on `delimiter`, quotes respected; [] when the csv module cannot read the line."""
    try:
        return [h.strip().casefold() for h in next(csv.reader([header], delimiter=delimiter), [])]
    except csv.Error:
        return []


def _delimiter(header: str) -> str:
    """',' or ';': the one under which the header has a Date column and a NAV/Close/Value/Price column, else the one giving more fields (a quoted 'NAV, Rs' keeps its comma)."""
    def score(d: str) -> tuple[bool, int]:
        """(has both needed columns, field count) for delimiter d."""
        cols = _columns(header, d)
        return (any("date" in c for c in cols) and any(any(w in c for w in VALUE_WORDS) and "date" not in c for c in cols), len(cols))
    return max((",", ";"), key=score)


def _csv_rows(body: str) -> list[tuple[str, str]]:
    """(date, value) pairs from a comma or semicolon CSV whose header has a Date column and a NAV/Close/Value/Price column; [] otherwise. Embedded newlines inside quoted cells are kept, so such a cell fails to parse and is counted as dropped."""
    try:
        table = list(csv.reader(io.StringIO(body, newline=""), delimiter=_delimiter(body.split("\n", 1)[0].rstrip("\r"))))
    except csv.Error:
        return []
    if not table:
        return []
    head = [h.strip().casefold() for h in table[0]]
    date_col = next((i for i, h in enumerate(head) if "date" in h), None)
    value_col = next((i for i, h in enumerate(head) if i != date_col and any(w in h for w in VALUE_WORDS)), None)
    if date_col is None or value_col is None:
        return []
    cell = lambda r, i: r[i] if len(r) > i else ""  # a short row becomes an unreadable one, so it is counted as dropped
    return [(cell(r, date_col), cell(r, value_col)) for r in table[1:] if r]


def _rows(text: str) -> list[tuple[str, str]]:
    """(date text, value text) pairs from a CSV or the mfapi.in JSON; [] when the layout is not recognised."""
    body = text.lstrip("\ufeff").strip()
    if body.startswith("{"):
        return _json_rows(body)
    return _csv_rows(body) if body else []


def parse_series(text: str) -> tuple[pd.Series, int]:
    """(series, dropped): a date-indexed float series with values between 1e-6 and 1e9, sorted, one value per date (the last one wins), from one uploaded file; dropped counts rows with a bad date or value. Empty series when the layout is not recognised."""
    pairs, fmt, got, dropped = _rows(text), None, {}, 0
    for date_text, value_text in pairs:
        day, fmt = _parse_date(date_text, fmt)
        value = _num(value_text)
        if day is None or value is None or not MIN_VALUE <= value <= MAX_VALUE:
            dropped += 1
            continue
        got[pd.Timestamp(day)] = value
    return pd.Series(got, dtype=float).sort_index(), dropped


def parse_bytes(raw: bytes, limit: int = 5_000_000) -> tuple[pd.Series, int]:
    """parse_series for an upload, decoded as UTF-8 with replacement. A file over `limit` bytes raises ValueError: reading a prefix would silently analyse part of the history."""
    if len(raw) > limit:
        raise ValueError(f"file is {len(raw)} bytes, limit {limit}")
    return parse_series(raw.decode("utf-8", errors="replace"))


def obs_per_year(s: pd.Series) -> float | None:
    """Observations per year from the actual dates (daily NAV ~250, weekly ~52); None under 3 points or a zero span."""
    span = (s.index[-1] - s.index[0]).days / 365.25 if len(s) > 1 else 0
    return (len(s) - 1) / span if len(s) >= 3 and span > 0 else None


def point_return(s: pd.Series, years: int) -> float | None:
    """Annualised percent return from the last date back `years` years, using the last point on or before that date (within a week). None when the history is too short."""
    if s.empty:
        return None
    cutoff = s.index[-1] - pd.DateOffset(years=years)
    before = s[:cutoff]
    if before.empty or (cutoff - before.index[-1]).days > TOLERANCE_DAYS:
        return None
    span = (s.index[-1] - before.index[-1]).days / 365.25
    result = 100 * ((s.iloc[-1] / before.iloc[-1]) ** (1 / span) - 1)
    return round(float(result), 2) if math.isfinite(result) else None


def rolling_summary(s: pd.Series, years: int) -> dict[str, Any] | None:
    """Annualised percent return over every `years`-year window ending on an observed date: count, min, median, max and the share of windows below zero. None when no window fits."""
    idx = s.index
    cutoffs = idx - pd.DateOffset(years=years)
    pos = idx.searchsorted(cutoffs, side="right") - 1
    ok = pos >= 0
    start = idx[pos[ok]]
    ok[ok] = (cutoffs[ok] - start).days <= TOLERANCE_DAYS
    if not ok.any():
        return None
    start = idx[pos[ok]]
    span = (idx[ok] - start).days / 365.25
    ret = 100 * ((s.values[ok] / s.values[pos[ok]]) ** (1 / span) - 1)
    ret = ret[np.isfinite(ret)]
    if not ret.size:
        return None
    return {"windows": int(ret.size), "min": round(float(ret.min()), 2), "median": round(float(np.median(ret)), 2),
            "max": round(float(ret.max()), 2), "share_negative": round(float((ret < 0).mean()), 4)}


def risk(s: pd.Series, rf_pct: float = 0.0) -> dict[str, Any]:
    """Annualised volatility %, Sharpe (arithmetic mean excess over `rf_pct`, per-observation returns scaled by the observed frequency) and maximum drawdown % with its peak and trough dates. Values are None under 30 returns; Sharpe is None at zero volatility. Sortino divides by the below-`rf_pct` part of the volatility only (None when no return fell short)."""
    ppy = obs_per_year(s)
    r = s.pct_change().dropna()
    out: dict[str, Any] = {"obs_per_year": None if ppy is None else round(ppy, 1), "volatility_pct": None, "sharpe": None, "sortino": None, "max_drawdown_pct": None, "drawdown_peak": None, "drawdown_trough": None}
    if ppy is None or len(r) < MIN_RETURNS:
        return out
    vol = float(r.std(ddof=1)) * math.sqrt(ppy)
    if not math.isfinite(vol):
        return out
    out["volatility_pct"] = round(100 * vol, 2)
    if vol > 1e-12:
        out["sharpe"] = round((float(r.mean()) * ppy - rf_pct / 100) / vol, 2)
    short = (r - rf_pct / 100 / ppy).clip(upper=0.0)
    down = math.sqrt(float((short ** 2).mean()) * ppy)
    if down > 1e-12:
        out["sortino"] = round((float(r.mean()) * ppy - rf_pct / 100) / down, 2)
    peak = s.cummax()
    dd = s / peak - 1
    out["max_drawdown_pct"] = round(100 * float(dd.min()), 2) + 0.0
    if dd.min() < 0:
        trough = dd.idxmin()
        before = s[:trough]
        out.update(drawdown_peak=before[before == before.max()].index[-1].date(), drawdown_trough=trough.date())
    return out


def vs_benchmark(fund: pd.Series, bench: pd.Series, rf_pct: float = 0.0) -> dict[str, Any] | None:
    """Beta, annualised Jensen alpha %, tracking error %, information ratio (mean yearly lead over the benchmark per unit of tracking error), and up/down capture (ratio of mean fund to mean benchmark return on benchmark-up/down observations) over the dates both series share. None under 60 shared dates; capture is None without up or down observations. Capture is the simple ratio of means, not the geometric form some vendors use."""
    both = pd.concat([fund, bench], axis=1, join="inner").dropna()
    if len(both) < MIN_ALIGNED:
        return None
    ppy = obs_per_year(both.iloc[:, 0])
    ret = both.pct_change().dropna()
    rf_obs = rf_pct / 100 / ppy if ppy else 0.0
    f, b = ret.iloc[:, 0], ret.iloc[:, 1]
    var = float(b.var(ddof=1))
    if not math.isfinite(var):
        return None
    beta = float(f.cov(b)) / var if var > 1e-18 else None
    up, down = b > 0, b < 0

    def capture(mask) -> float | None:
        """Ratio of mean returns on the masked observations."""
        return round(float(f[mask].mean() / b[mask].mean()), 3) if mask.any() and abs(b[mask].mean()) > 1e-12 else None
    return {"aligned_points": len(both), "beta": None if beta is None else round(beta, 3),
            "alpha_pct": None if beta is None or not ppy else round(float(100 * ppy * ((f.mean() - rf_obs) - beta * (b.mean() - rf_obs))), 2) + 0.0,
            "tracking_error_pct": round(100 * float((f - b).std(ddof=1)) * math.sqrt(ppy), 2) if ppy else None,
            "information_ratio": round(float((f - b).mean() / (f - b).std(ddof=1)) * math.sqrt(ppy), 2) if ppy and float((f - b).std(ddof=1)) > 1e-12 else None,
            "up_capture": capture(up), "down_capture": capture(down)}


def analyse(fund: pd.Series, bench: pd.Series | None = None, rf_pct: float = 0.0) -> dict[str, Any]:
    """Everything shown for one fund: first/last date, 1/3/5/10-year point returns, 1/3/5-year rolling summaries, risk, and the benchmark block (None without a benchmark)."""
    return {"from": fund.index[0].date(), "to": fund.index[-1].date(), "points": len(fund),
            "returns": {f"{y}y": point_return(fund, y) for y in (1, 3, 5, 10)},
            "rolling": {f"{y}y": rolling_summary(fund, y) for y in (1, 3, 5)},
            "risk": risk(fund, rf_pct), "benchmark": None if bench is None or bench.empty else vs_benchmark(fund, bench, rf_pct)}

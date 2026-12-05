"""Daily candles as the app reads them, for code that must not import the Stage-2 modules.

The live app runs from the `release` branch, which has none of equity_stage2_collector,
equity_stage2_engine or stage2_rule_replay (and their import trees). The Momentum List page needs
only their daily-candle fetch, so this module holds guarded copies of exactly that:

- normalize_market_timestamp_series, _history_to_dataframe: app.py (also copied in equity_stage2_engine)
- UPSTOX_API, NIFTY_KEY, HistoryUnavailable, fetch_daily_candles: equity_stage2_collector
- daily_index: stage2_rule_replay

tests/test_daily_candles.py compares each copy with its original (code, docstrings aside) wherever
the original exists, so a change to one fails until both match. Copies, not a move: moving these
out of the collector would change the Stage-2 code hash (STAGE2_CODE_FILES) that every shadow
evidence row records, during PREREG3's forward window.

HistoryUnavailable here is its own class: `except equity_stage2_collector.HistoryUnavailable` does not
catch it (no caller mixes the two). Only numpy, pandas and the standard library; no network at import.
"""
from __future__ import annotations

import datetime as dt
import logging
import urllib.parse
from collections.abc import Mapping

import numpy as np
import pandas as pd

LOGGER = logging.getLogger(__name__)
UPSTOX_API = "https://api.upstox.com"
NIFTY_KEY = "NSE_INDEX|Nifty 50"


class HistoryUnavailable(RuntimeError):
    """A history request failed: the ticker cannot be evaluated (not a reject)."""


def normalize_market_timestamp_series(series):
    """app.py's: timestamps become timezone-naive IST market time."""
    try:
        if hasattr(series, 'dt') and series.dt.tz is not None:
            return series.dt.tz_localize(None)
        return series
    except Exception as e:
        LOGGER.debug("Timestamp normalization skipped: %s", e)
        return series


def _history_to_dataframe(candles):
    """app.py's parser: Upstox candle rows -> OHLCV+OI frame on naive dates, invalid bars dropped."""
    rows = []
    for candle in candles or []:
        if not isinstance(candle, (list, tuple)) or len(candle) < 6:
            continue
        rows.append(list(candle[:7]) + [np.nan] * max(0, 7 - len(candle)))
    if not rows:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume", "OI"])
    df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume", "OI"])
    for c in ["Open", "High", "Low", "Close", "Volume", "OI"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df["Date"] = normalize_market_timestamp_series(df["Date"])  # ROOT-CAUSE FIX — see docstring above
    df = df.dropna(subset=["Date", "Open", "High", "Low", "Close"])
    prices = df[["Open", "High", "Low", "Close"]]
    valid = (np.isfinite(prices).all(axis=1) & prices.gt(0).all(axis=1)
             & df["High"].ge(prices.max(axis=1)) & df["Low"].le(prices.min(axis=1))
             & (df["Volume"].isna() | (np.isfinite(df["Volume"]) & df["Volume"].ge(0))))
    df = df.loc[valid].drop_duplicates(subset=["Date"], keep="last").set_index("Date").sort_index()
    for c in ["Open", "High", "Low", "Close", "Volume", "OI"]:
        if c not in df.columns:
            df[c] = np.nan
    return df[["Open", "High", "Low", "Close", "Volume", "OI"]]


def fetch_daily_candles(client, token: str, instrument_key: str, days: int, *,
                        today: dt.date) -> pd.DataFrame:
    """The collector's fetch: app.py's request and parser; any failure raises (PermissionError for a
    rejected token, HistoryUnavailable otherwise) instead of becoming an empty frame."""
    start = today - dt.timedelta(days=max(int(days), 30))
    encoded = urllib.parse.quote(str(instrument_key), safe="")
    url = f"{UPSTOX_API}/v3/historical-candle/{encoded}/days/1/{today.isoformat()}/{start.isoformat()}"
    response = client.get(
        url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
        timeout=(5, 25),
    )
    if response.status_code in {401, 403}:
        raise PermissionError("Upstox rejected the Analytics Token")
    if response.status_code != 200:
        raise HistoryUnavailable(f"Historical candle API returned HTTP {response.status_code}")
    # An HTTP 200 can still carry a provider error or a changed schema. app.py
    # reads those as "no candles" (a Data reject); here they are a fetch failure.
    try:
        payload = response.json()
    except ValueError as exc:
        raise HistoryUnavailable("Historical candle API returned a non-JSON body") from exc
    if not isinstance(payload, Mapping) or payload.get("status") not in (None, "success"):
        raise HistoryUnavailable("Historical candle API returned an error body")
    data = payload.get("data")
    candles = data.get("candles") if isinstance(data, Mapping) else None
    if not isinstance(candles, list):
        raise HistoryUnavailable("Historical candle API response has no candle list")
    return _history_to_dataframe(candles)


def daily_index(frame: pd.DataFrame) -> pd.DataFrame:
    """Naive IST session dates, oldest first, one row per day (aware stamps converted to IST first)."""
    index = pd.DatetimeIndex(frame.index)
    if index.tz is not None:
        index = index.tz_convert("Asia/Kolkata").tz_localize(None)
    frame = frame.set_axis(index.normalize()).sort_index(kind="stable")   # equal days keep their received order
    return frame[~frame.index.duplicated(keep="last")]

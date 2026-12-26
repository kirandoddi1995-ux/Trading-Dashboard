"""Technical view: a descriptive reading of one stock's daily bars (no Streamlit, no network).

Built on `indicator_library.compute_all` (143 indicator columns). The words are conventions (RSI 70 / 30, ADX 25, ...), never a recommendation: nothing here says buy or sell,
and nothing feeds scoring until a pre-registered hypothesis says so. An indicator that cannot be computed yet (too few bars) shows "n/a", never a guess.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

import indicator_library as il
import regime_hmm

MIN_BARS = 60
SETUP_MIN_BARS = 253   # swing_setups.setup_state returns None below this (one year of sessions plus one); a test keeps the two in step
TIMEFRAMES = (("Daily", None), ("Weekly", "W-FRI"), ("Monthly", "ME"))
FAST, SLOW = 10, 20          # bars of the timeframe being read
PATTERN_BARS = 5


def _num(value: Any) -> float | None:
    """`value` as a float when it is a real finite number (bool and NaN/inf are not), else None."""
    if isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
    return float(value) if math.isfinite(value) else None


def clean_bars(frame: pd.DataFrame) -> pd.DataFrame:
    """Daily bars with a numeric Open/High/Low/Close/Volume, rows without a positive close dropped, sorted, one row per date (the last kept). Raises ValueError when a column is missing."""
    missing = [c for c in ("Open", "High", "Low", "Close", "Volume") if c not in frame.columns]
    if missing:
        raise ValueError(f"bars lack columns: {missing}")
    out = frame[["Open", "High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce")
    out = out[~out.index.duplicated(keep="last")].sort_index()     # the later-listed row of a date wins, decided before sorting so no sort's tie order matters
    return out[out["Close"].map(lambda v: math.isfinite(v) and v > 0)]


def indicators(bars: pd.DataFrame, benchmark_close: pd.Series | None = None) -> pd.DataFrame:
    """The cleaned bars plus every indicator column (so a reading can compare the close with an average); raises ValueError for fewer than `MIN_BARS` bars."""
    if len(bars) < MIN_BARS:
        raise ValueError(f"need at least {MIN_BARS} daily bars, got {len(bars)}")
    return bars.join(il.compute_all(bars, benchmark_close=benchmark_close))


def _lean(value: float, hi: float, lo: float, hi_text: str, lo_text: str, mid_up: str, mid_down: str, mid: float = 50.0) -> str:
    """Words for an oscillator: extreme zones first, then which side of its midline."""
    if value >= hi:
        return hi_text
    if value <= lo:
        return lo_text
    if value == mid:
        return f"at {mid:g}: neither side"
    return mid_up if value > mid else mid_down


def readings(wide: pd.DataFrame) -> pd.DataFrame:
    """The last bar's indicators as plain words: columns group, indicator, value, reading. Missing inputs show value None and reading "n/a"."""
    last = wide.iloc[-1]
    rows: list[dict[str, Any]] = []

    def add(group: str, name: str, value: float | None, text: str | None) -> None:
        """One row; no value means no words."""
        rows.append({"group": group, "indicator": name, "value": value, "reading": text if value is not None and text else "n/a"})

    def v(col: str) -> float | None:
        """A finite last-bar value of an indicator column."""
        return _num(last.get(col)) if col in wide.columns else None

    for n in (20, 50, 200):
        sma, c = v(f"SMA_{n}"), v("Close")
        gap = None if sma is None or c is None or sma <= 0 else (c / sma - 1.0) * 100.0
        add("Trend", f"Close vs SMA {n} (%)", gap, None if gap is None else ("above" if gap > 0 else "below" if gap < 0 else "level with") + f" the {n}-day average")
    s50, s200 = v("SMA_50"), v("SMA_200")
    gap = None if s50 is None or s200 is None or s200 <= 0 else (s50 / s200 - 1.0) * 100.0
    add("Trend", "SMA 50 vs SMA 200 (%)", gap, None if gap is None else "50-day above 200-day" if gap > 0 else "50-day below 200-day" if gap < 0 else "50-day level with 200-day")
    adx, dmp, dmn = v("ADX_14"), v("DMP_14"), v("DMN_14")
    side = "" if dmp is None or dmn is None else ("; +DI above -DI" if dmp > dmn else "; -DI above +DI" if dmp < dmn else "; +DI level with -DI")
    add("Trend", "ADX 14", adx, None if adx is None else ("no clear trend (below 20)" if adx < 20 else "trend developing (20-25)" if adx < 25 else "trending (25 or more)") + side)
    st = v("SUPERTd_10_3.0")
    add("Trend", "Supertrend direction", st, None if st is None else "price above the Supertrend line" if st > 0 else "price below the Supertrend line")
    a, b, c = v("ICH_senkou_a"), v("ICH_senkou_b"), v("Close")
    cloud = None if a is None or b is None or c is None else (c - max(a, b)) / c * 100.0 if c > max(a, b) else (c - min(a, b)) / c * 100.0 if c < min(a, b) else 0.0
    add("Trend", "Close vs Ichimoku cloud (%)", cloud, None if cloud is None else "above the cloud" if cloud > 0 else "below the cloud" if cloud < 0 else "inside the cloud")
    rsi = v("RSI_14")
    add("Momentum", "RSI 14", rsi, None if rsi is None else _lean(rsi, 70, 30, "70 or more: overbought zone by convention", "30 or less: oversold zone by convention", "above 50: momentum leans up", "below 50: momentum leans down"))
    hist = v("MACDh_12_26_9")
    add("Momentum", "MACD histogram", hist, None if hist is None else "MACD above its signal line" if hist > 0 else "MACD below its signal line" if hist < 0 else "MACD on its signal line")
    k = v("STOCHk_14_3_3")
    add("Momentum", "Stochastic %K", k, None if k is None else _lean(k, 80, 20, "80 or more: high in its 14-day range", "20 or less: low in its 14-day range", "above 50", "below 50"))
    cci = v("CCI_20")
    add("Momentum", "CCI 20", cci, None if cci is None else _lean(cci, 100, -100, "above +100: stretched up", "below -100: stretched down", "positive", "negative", mid=0.0))
    mfi = v("MFI_14")
    add("Momentum", "MFI 14", mfi, None if mfi is None else _lean(mfi, 80, 20, "80 or more: overbought zone by convention", "20 or less: oversold zone by convention", "above 50", "below 50"))
    roc = v("ROC_12")
    add("Momentum", "ROC 12 (%)", roc, None if roc is None else "up over 12 bars" if roc > 0 else "down over 12 bars" if roc < 0 else "flat over 12 bars")
    natr = v("NATR_14")
    add("Volatility", "ATR 14 as % of price", natr, None if natr is None else f"the average daily range is about {natr:.1f}% of the price")
    hv = v("HV_20")
    add("Volatility", "Historical volatility 20 (annualised %)", hv, None if hv is None else "realised over the last 20 sessions")
    pb = v("BBP_20_2.0")
    add("Volatility", "Bollinger %B (0-1)", pb, None if pb is None else "above the upper band" if pb > 1 else "below the lower band" if pb < 0 else f"inside the bands, {pb * 100:.0f}% of the way up")
    width = v("BBB_20_2.0")
    pct = None
    if width is not None and "BBB_20_2.0" in wide.columns:
        history = pd.to_numeric(wide["BBB_20_2.0"], errors="coerce").dropna().tail(252)
        pct = float((history <= width).mean() * 100.0) if len(history) >= 60 else None
    add("Volatility", "Bollinger width (% of price)", width, None if width is None else ("narrow: lowest fifth of its past year" if pct is not None and pct <= 20 else
                                                                                         "wide: highest fifth of its past year" if pct is not None and pct >= 80 else "mid-range for its past year"
                                                                                         if pct is not None else "too little history to compare"))
    sq = v("SQUEEZE")
    add("Volatility", "Squeeze (Bollinger inside Keltner)", sq, None if sq is None else "on: bands inside the Keltner channel" if sq > 0 else "off")
    rvol = v("RVOL_20")
    add("Volume", "Relative volume 20", rvol, None if rvol is None else "1.5x its average or more" if rvol >= 1.5 else "light: below 0.7x its average" if rvol < 0.7 else "near its average")
    cmf = v("CMF_20")
    add("Volume", "Chaikin money flow 20", cmf, None if cmf is None else "positive: closes sit in the upper part of the range" if cmf > 0 else "negative: closes sit in the lower part of the range" if cmf < 0 else "neutral")
    obv_now = v("OBV")
    obv_avg = _num(pd.to_numeric(wide["OBV"], errors="coerce").tail(20).mean()) if "OBV" in wide.columns else None
    if "Volume" in wide.columns and not pd.to_numeric(wide["Volume"], errors="coerce").tail(20).sum() > 0:          # an index has no shares of its own
        obv_now = None
    add("Volume", "OBV vs its 20-bar average", None if obv_now is None or obv_avg is None else obv_now - obv_avg,
        None if obv_now is None or obv_avg is None else "rising" if obv_now > obv_avg else "falling" if obv_now < obv_avg else "flat")
    pos, off = v("RANGE_POS_252"), v("PCT_FROM_HIGH_252")
    add("Position", "52-week range position (0-1)", pos, None if pos is None else f"{pos * 100:.0f}% of the way from the 52-week low to the high")
    add("Position", "Distance from 52-week high (%)", off, None if off is None else f"{abs(off):.1f}% below the high" if off < 0 else "at the high")
    rs, mrs = v("RS_55"), v("MRS_200")
    add("Relative strength", "RS vs benchmark, 55 bars (%)", rs, None if rs is None else "outperforming" if rs > 0 else "underperforming" if rs < 0 else "level")
    add("Relative strength", "Mansfield RS 200 (%)", mrs, None if mrs is None else "above its own 200-bar average (leadership)" if mrs > 0 else "below its own 200-bar average" if mrs < 0 else "on its own 200-bar average")
    return pd.DataFrame(rows)


def levels(bars: pd.DataFrame, wide: pd.DataFrame) -> pd.DataFrame:
    """Reference prices around the last close, nearest first: moving averages, 20-day channel, 52-week range, average price paid since each end of it, pivots of the last bar, the 60-bar Fibonacci grid and the latest swing points.
    Columns: level, price, distance_pct (from the close, negative = below), side (above / below / at the close)."""
    last, close = wide.iloc[-1], _num(bars["Close"].iloc[-1])
    if close is None:
        return pd.DataFrame(columns=["level", "price", "distance_pct", "side"])
    picks = {"SMA 20": "SMA_20", "SMA 50": "SMA_50", "SMA 200": "SMA_200", "Bollinger upper": "BBU_20_2.0", "Bollinger lower": "BBL_20_2.0", "Donchian 20 high": "DCU_20",
             "Donchian 20 low": "DCL_20", "Pivot": "PIV_P", "Pivot R1": "PIV_R1", "Pivot S1": "PIV_S1", "Pivot R2": "PIV_R2", "Pivot S2": "PIV_S2", "Fib 23.6%": "FIB_236",
             "Fib 38.2%": "FIB_382", "Fib 50%": "FIB_500", "Fib 61.8%": "FIB_618", "Fib 78.6%": "FIB_786", "Last swing high": "SWING_HIGH_level", "Last swing low": "SWING_LOW_level"}
    rows = {name: _num(last.get(col)) if col in wide.columns else None for name, col in picks.items()}
    if "SWING_HIGH_level" in wide.columns:
        rows["Last swing high"] = _num(wide["SWING_HIGH_level"].dropna().iloc[-1]) if wide["SWING_HIGH_level"].notna().any() else None
    if "SWING_LOW_level" in wide.columns:
        rows["Last swing low"] = _num(wide["SWING_LOW_level"].dropna().iloc[-1]) if wide["SWING_LOW_level"].notna().any() else None
    year = bars.tail(252)
    if len(year) >= 252:
        rows["52-week high"], rows["52-week low"] = _num(year["High"].max()), _num(year["Low"].min())
        rows["VWAP since the 52-week high"], rows["VWAP since the 52-week low"] = anchored_vwap(year, year["High"].idxmax()), anchored_vwap(year, year["Low"].idxmin())
    out = [{"level": n, "price": p, "distance_pct": (p / close - 1.0) * 100.0, "side": "above" if p > close else "below" if p < close else "at"} for n, p in rows.items() if p is not None and p > 0]
    frame = pd.DataFrame(out, columns=["level", "price", "distance_pct", "side"])
    return frame.reindex(frame["distance_pct"].abs().sort_values().index).reset_index(drop=True)


def anchored_vwap(bars: pd.DataFrame, anchor) -> float | None:
    """Average price paid since the `anchor` day, weighted by volume, from daily bars (each day counted at its (high + low + close) / 3). None without volume. An approximation: the true figure needs every trade."""
    part = bars[bars.index >= anchor]
    volume = pd.to_numeric(part["Volume"], errors="coerce").fillna(0.0)
    return _num(((part["High"] + part["Low"] + part["Close"]) / 3 * volume).sum() / volume.sum()) if volume.sum() > 0 else None


def candle_patterns(wide: pd.DataFrame, bars_back: int = PATTERN_BARS) -> pd.DataFrame:
    """Candle patterns flagged on the last `bars_back` bars: columns date, pattern (CDL_ prefix dropped). Empty when none."""
    cols = [c for c in wide.columns if c.startswith("CDL_")]
    out = []
    for stamp, row in wide[cols].tail(max(int(bars_back), 1)).iterrows():
        out += [{"date": pd.Timestamp(stamp).date().isoformat(), "pattern": c[4:].replace("_", " ")} for c in cols if _num(row[c]) == 1.0]
    return pd.DataFrame(out, columns=["date", "pattern"])


def resample(bars: pd.DataFrame, rule: str | None) -> pd.DataFrame:
    """Daily bars as weekly / monthly bars (open first, high max, low min, close last, volume sum); `None` returns them unchanged. The newest bar may be an unfinished period."""
    if rule is None:
        return bars
    agg = bars.resample(rule).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
    return agg.dropna(subset=["Close"])


def multi_timeframe(bars: pd.DataFrame) -> pd.DataFrame:
    """Daily, weekly and monthly reading side by side: bars, close vs the 20-bar average (%), 10-bar above 20-bar average, RSI 14, MACD histogram, ADX 14.
    A column is None when the timeframe has too few bars for it. Descriptive: alignment is counted by the caller, never turned into a signal."""
    out = []
    for name, rule in TIMEFRAMES:
        b = resample(bars, rule)
        close = b["Close"]
        fast, slow = il.sma(close, FAST).iloc[-1], il.sma(close, SLOW).iloc[-1]
        rsi = il.rsi(close).iloc[-1]
        hist = il.macd(close)["MACDh_12_26_9"].iloc[-1] if len(close) >= 35 else None
        adx = il.adx(b["High"], b["Low"], close)["ADX_14"].iloc[-1] if len(close) >= 30 else None
        out.append({"timeframe": name, "bars": len(b), "close_vs_sma20_pct": None if _num(slow) is None else (close.iloc[-1] / slow - 1.0) * 100.0,
                    "sma10_above_sma20": None if _num(fast) is None or _num(slow) is None else bool(fast > slow), "rsi14": _num(rsi), "macd_hist": _num(hist), "adx14": _num(adx)})
    return pd.DataFrame(out).set_index("timeframe")


def alignment(mtf: pd.DataFrame) -> dict[str, int]:
    """Counts across the timeframes that have a value: {"above_sma20": n, "of": m, "macd_positive": n, "macd_of": m, "rsi_above_50": n, "rsi_of": m}."""
    above = mtf["close_vs_sma20_pct"].dropna()
    macd = mtf["macd_hist"].dropna()
    rsi = mtf["rsi14"].dropna()
    return {"above_sma20": int((above > 0).sum()), "of": int(len(above)), "macd_positive": int((macd > 0).sum()), "macd_of": int(len(macd)),
            "rsi_above_50": int((rsi > 50).sum()), "rsi_of": int(len(rsi))}


def regime(close: pd.Series) -> dict[str, Any]:
    """Two-state calm / stress reading of the daily returns (`regime_hmm`): {"status", "regime", "probability", "stress_days_60", "usual_run"}.
    The probability of a day uses only returns up to that day, but the model itself is fitted on the whole history shown, so past days are a description, not a test."""
    returns = close.pct_change().dropna()
    model = regime_hmm.fit_hmm(returns.to_numpy())
    now = regime_hmm.current_regime(returns.to_numpy(), model)
    if now["status"] != "OK":
        return {"status": now["status"], "regime": None, "probability": None, "stress_days_60": None, "usual_run": None}
    path = regime_hmm.filter_probabilities(returns.to_numpy(), model).argmax(axis=1)
    state = model["names"].index(now["regime"])
    stay = model["stay_probability"][state]
    return {"status": "OK", "regime": now["regime"], "probability": max(now["probabilities"]), "stress_days_60": int((path[-60:] == 1).sum()),
            "usual_run": 1.0 / (1.0 - stay) if stay < 1.0 else None}


def figure(wide: pd.DataFrame, last_n: int = 250):
    """Plotly figure for the last `last_n` bars: candles with the 20/50/200-day averages and Bollinger bands, volume, and RSI 14 with its 30 / 70 lines. Weekends are skipped on the axis."""
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    view = wide.tail(max(int(last_n), 10))
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[0.6, 0.2, 0.2])
    fig.add_trace(go.Candlestick(x=view.index, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"], name="Price"), row=1, col=1)
    for col, name, dash in (("SMA_20", "SMA 20", "solid"), ("SMA_50", "SMA 50", "solid"), ("SMA_200", "SMA 200", "solid"), ("BBU_20_2.0", "Bollinger upper", "dot"), ("BBL_20_2.0", "Bollinger lower", "dot")):
        if col in view.columns and view[col].notna().any():
            fig.add_trace(go.Scatter(x=view.index, y=view[col], name=name, mode="lines", line={"width": 1, "dash": dash}), row=1, col=1)
    fig.add_trace(go.Bar(x=view.index, y=view["Volume"], name="Volume", marker={"color": "#8a8f98"}), row=2, col=1)
    if "RSI_14" in view.columns:
        fig.add_trace(go.Scatter(x=view.index, y=view["RSI_14"], name="RSI 14", mode="lines"), row=3, col=1)
        for level in (30, 70):
            fig.add_hline(y=level, line={"width": 1, "dash": "dot"}, row=3, col=1)
    fig.update_xaxes(rangebreaks=[{"bounds": ["sat", "mon"]}], rangeslider_visible=False)
    fig.update_layout(height=720, margin={"l": 10, "r": 10, "t": 30, "b": 10}, legend={"orientation": "h"})
    return fig

"""Causal technical-indicator library: trend, momentum, volatility, volume, support/resistance, relative strength, candlestick patterns.

Every function takes pandas Series (aligned OHLCV columns) and returns a Series or DataFrame on the same index. Every value at time t uses
data up to and including t only (a test proves it for all columns of `compute_all`), so features are safe for point-in-time research.
Descriptive only: nothing here feeds scoring until a pre-registered hypothesis says so. Core smoothing helpers come from technical_indicators.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from technical_indicators import _series, adx, atr, bbands, ema, macd, rsi, supertrend, true_range

_ONE_BAR = {"CDL_doji", "CDL_hammer", "CDL_shooting_star", "CDL_marubozu_bull", "CDL_marubozu_bear"}

__all__ = ["sma", "wma", "hma", "dema", "tema", "kama", "vwma", "psar", "ichimoku", "aroon", "trix", "vortex", "dpo", "linreg_slope",
           "stoch", "stochrsi", "cci", "willr", "roc", "momentum", "tsi", "ultimate_oscillator", "awesome_oscillator", "cmo", "ppo",
           "coppock", "kst", "keltner", "donchian", "natr", "hist_vol", "ulcer_index", "squeeze", "obv", "ad_line", "cmf", "mfi", "vwap",
           "force_index", "ease_of_movement", "pvt", "relative_volume", "pivots", "cpr", "fib_levels", "swing_points", "range_position",
           "relative_strength", "mansfield_rs", "rs_percentile", "candle_patterns", "compute_all"]


def _w(length: int, floor: int = 1) -> int:
    """Clamp a window length to a positive integer."""
    return max(int(length), floor)


def sma(close, length=20) -> pd.Series:
    """Simple moving average."""
    length = _w(length)
    return _series(close).rolling(length, min_periods=length).mean().rename(f"SMA_{length}")


def wma(close, length=20) -> pd.Series:
    """Linearly weighted moving average (newest weight = length)."""
    length = _w(length)
    weights = np.arange(1, length + 1, dtype=float)
    out = _series(close).rolling(length, min_periods=length).apply(lambda x: float(np.dot(x, weights) / weights.sum()), raw=True)
    return out.rename(f"WMA_{length}")


def hma(close, length=20) -> pd.Series:
    """Hull moving average: WMA(2*WMA(n/2) - WMA(n), sqrt(n))."""
    length = _w(length, 2)
    raw = 2.0 * wma(close, length // 2) - wma(close, length)
    return wma(raw, int(round(np.sqrt(length)))).rename(f"HMA_{length}")


def dema(close, length=20) -> pd.Series:
    """Double exponential moving average."""
    first = ema(close, length)
    return (2.0 * first - ema(first, length)).rename(f"DEMA_{_w(length)}")


def tema(close, length=20) -> pd.Series:
    """Triple exponential moving average."""
    one = ema(close, length)
    two = ema(one, length)
    three = ema(two, length)
    return (3.0 * one - 3.0 * two + three).rename(f"TEMA_{_w(length)}")


def kama(close, length=10, fast=2, slow=30) -> pd.Series:
    """Kaufman adaptive moving average (efficiency-ratio driven smoothing)."""
    close = _series(close)
    length = _w(length)
    change = (close - close.shift(length)).abs()
    volatility = close.diff().abs().rolling(length, min_periods=length).sum()
    efficiency = (change / volatility.replace(0.0, np.nan)).fillna(0.0)
    smooth = (efficiency * (2.0 / (fast + 1) - 2.0 / (slow + 1)) + 2.0 / (slow + 1)) ** 2
    values, s = close.to_numpy(float), smooth.to_numpy(float)
    out = np.full(len(close), np.nan)
    start = length
    if len(close) > start:
        for i in range(start, len(close)):
            prior = out[i - 1] if i > start else np.nan
            if not np.isfinite(values[i]):
                out[i] = prior   # a missing close carries the line forward
            elif not np.isfinite(prior):
                out[i] = values[i]   # (re)seed on the first usable close at or after the warm-up
            else:
                out[i] = prior + s[i] * (values[i] - prior)   # s is never NaN: an undefined efficiency ratio is 0
    return pd.Series(out, index=close.index, name=f"KAMA_{length}")


def vwma(close, volume, length=20) -> pd.Series:
    """Volume-weighted moving average."""
    close, volume = _series(close), _series(volume)
    length = _w(length)
    return (close * volume).rolling(length, min_periods=length).sum().div(volume.rolling(length, min_periods=length).sum().replace(0.0, np.nan)).rename(f"VWMA_{length}")


def psar(high, low, step=0.02, max_step=0.2) -> pd.DataFrame:
    """Parabolic SAR with direction (+1 long, -1 short)."""
    high, low = _series(high), _series(low)
    h, l = high.to_numpy(float), low.to_numpy(float)
    n = len(h)
    sar, direction = np.full(n, np.nan), np.full(n, np.nan)
    long_trend, af, ep = True, step, (h[0] if n else np.nan)
    if n:
        sar[0], direction[0] = l[0], 1.0   # the first bar is initialised for every history length, so prefixes agree with the full run
    for i in range(1, n):
        prior = sar[i - 1] + af * (ep - sar[i - 1])
        if long_trend:
            prior = min(prior, l[i - 1], l[i - 2] if i > 1 else l[i - 1])
            if l[i] < prior:
                long_trend, prior, af, ep = False, ep, step, l[i]
            elif h[i] > ep:
                ep, af = h[i], min(af + step, max_step)
        else:
            prior = max(prior, h[i - 1], h[i - 2] if i > 1 else h[i - 1])
            if h[i] > prior:
                long_trend, prior, af, ep = True, ep, step, h[i]
            elif l[i] < ep:
                ep, af = l[i], min(af + step, max_step)
        sar[i], direction[i] = prior, (1.0 if long_trend else -1.0)
    return pd.DataFrame({"PSAR": sar, "PSARd": direction}, index=high.index)


def ichimoku(high, low, close, tenkan=9, kijun=26, senkou_b=52) -> pd.DataFrame:
    """Ichimoku lines. Senkou spans are shifted forward by `kijun` (value at t uses data up to t-kijun); the lagging span is omitted (it looks ahead)."""
    high, low, close = _series(high), _series(low), _series(close)

    def mid(n):
        return (high.rolling(n, min_periods=n).max() + low.rolling(n, min_periods=n).min()) / 2.0

    tenkan_line, kijun_line = mid(tenkan), mid(kijun)
    return pd.DataFrame({"ICH_tenkan": tenkan_line, "ICH_kijun": kijun_line,
                         "ICH_senkou_a": ((tenkan_line + kijun_line) / 2.0).shift(kijun), "ICH_senkou_b": mid(senkou_b).shift(kijun)}, index=close.index)


def aroon(high, low, length=25) -> pd.DataFrame:
    """Aroon up/down/oscillator."""
    length = _w(length)

    def since_extreme(values, pick):
        """Bars since the most recent extreme in the window (ties go to the latest bar)."""
        return float(len(values) - 1 - np.flatnonzero(values == pick(values))[-1])

    up = _series(high).rolling(length + 1, min_periods=length + 1).apply(lambda x: 100.0 * (length - since_extreme(x, np.max)) / length, raw=True)
    down = _series(low).rolling(length + 1, min_periods=length + 1).apply(lambda x: 100.0 * (length - since_extreme(x, np.min)) / length, raw=True)
    return pd.DataFrame({f"AROONU_{length}": up, f"AROOND_{length}": down, f"AROONOSC_{length}": up - down})


def trix(close, length=15) -> pd.Series:
    """TRIX: one-period percent change of a triple-smoothed EMA."""
    triple = ema(ema(ema(close, length), length), length)
    return (100.0 * triple.pct_change(fill_method=None)).rename(f"TRIX_{_w(length)}")


def vortex(high, low, close, length=14) -> pd.DataFrame:
    """Vortex indicator (VI+ / VI-)."""
    high, low = _series(high), _series(low)
    length = _w(length)
    tr_sum = true_range(high, low, close).rolling(length, min_periods=length).sum().replace(0.0, np.nan)
    plus = (high - low.shift(1)).abs().rolling(length, min_periods=length).sum() / tr_sum
    minus = (low - high.shift(1)).abs().rolling(length, min_periods=length).sum() / tr_sum
    return pd.DataFrame({f"VTXP_{length}": plus, f"VTXM_{length}": minus})


def dpo(close, length=20) -> pd.Series:
    """Detrended price oscillator, causal form: price minus the SMA centred `length/2+1` bars earlier."""
    length = _w(length)
    close = _series(close)
    return (close - sma(close, length).shift(length // 2 + 1)).rename(f"DPO_{length}")


def linreg_slope(close, length=14) -> pd.Series:
    """Least-squares slope per bar over a rolling window."""
    length = _w(length, 2)
    x = np.arange(length, dtype=float)
    x -= x.mean()
    return _series(close).rolling(length, min_periods=length).apply(lambda y: float(np.dot(x, y - y.mean()) / np.dot(x, x)), raw=True).rename(f"SLOPE_{length}")


def stoch(high, low, close, k=14, d=3, smooth_k=3) -> pd.DataFrame:
    """Stochastic oscillator (%K smoothed, %D)."""
    high, low, close = _series(high), _series(low), _series(close)
    lowest, highest = low.rolling(k, min_periods=k).min(), high.rolling(k, min_periods=k).max()
    raw = 100.0 * (close - lowest) / (highest - lowest).replace(0.0, np.nan)
    line_k = raw.rolling(smooth_k, min_periods=smooth_k).mean()
    return pd.DataFrame({f"STOCHk_{k}_{d}_{smooth_k}": line_k, f"STOCHd_{k}_{d}_{smooth_k}": line_k.rolling(d, min_periods=d).mean()})


def stochrsi(close, length=14, k=3, d=3) -> pd.DataFrame:
    """Stochastic of RSI."""
    value = rsi(close, length)
    lowest, highest = value.rolling(length, min_periods=length).min(), value.rolling(length, min_periods=length).max()
    raw = 100.0 * (value - lowest) / (highest - lowest).replace(0.0, np.nan)
    line_k = raw.rolling(k, min_periods=k).mean()
    return pd.DataFrame({f"STOCHRSIk_{length}": line_k, f"STOCHRSId_{length}": line_k.rolling(d, min_periods=d).mean()})


def cci(high, low, close, length=20) -> pd.Series:
    """Commodity channel index."""
    typical = (_series(high) + _series(low) + _series(close)) / 3.0
    mean = typical.rolling(length, min_periods=length).mean()
    deviation = typical.rolling(length, min_periods=length).apply(lambda x: float(np.abs(x - x.mean()).mean()), raw=True)
    return ((typical - mean) / (0.015 * deviation.replace(0.0, np.nan))).rename(f"CCI_{_w(length)}")


def willr(high, low, close, length=14) -> pd.Series:
    """Williams %R (-100..0)."""
    high, low, close = _series(high), _series(low), _series(close)
    highest, lowest = high.rolling(length, min_periods=length).max(), low.rolling(length, min_periods=length).min()
    return (-100.0 * (highest - close) / (highest - lowest).replace(0.0, np.nan)).rename(f"WILLR_{_w(length)}")


def roc(close, length=12) -> pd.Series:
    """Rate of change in percent."""
    close = _series(close)
    return (100.0 * (close / close.shift(_w(length)) - 1.0)).rename(f"ROC_{_w(length)}")


def momentum(close, length=10) -> pd.Series:
    """Price difference over `length` bars."""
    close = _series(close)
    return (close - close.shift(_w(length))).rename(f"MOM_{_w(length)}")


def tsi(close, long=25, short=13) -> pd.Series:
    """True strength index."""
    change = _series(close).diff()
    smooth = ema(ema(change, long), short)
    smooth_abs = ema(ema(change.abs(), long), short)
    return (100.0 * smooth / smooth_abs.replace(0.0, np.nan)).rename("TSI")


def ultimate_oscillator(high, low, close, fast=7, medium=14, slow=28) -> pd.Series:
    """Ultimate oscillator."""
    high, low, close = _series(high), _series(low), _series(close)
    prior = close.shift(1)
    buying = close - pd.concat([low, prior], axis=1).min(axis=1)
    rng = pd.concat([high, prior], axis=1).max(axis=1) - pd.concat([low, prior], axis=1).min(axis=1)

    def avg(n):
        return buying.rolling(n, min_periods=n).sum() / rng.rolling(n, min_periods=n).sum().replace(0.0, np.nan)

    return (100.0 * (4 * avg(fast) + 2 * avg(medium) + avg(slow)) / 7.0).rename("UO")


def awesome_oscillator(high, low, fast=5, slow=34) -> pd.Series:
    """Awesome oscillator: SMA(median, fast) - SMA(median, slow)."""
    median = (_series(high) + _series(low)) / 2.0
    return (sma(median, fast) - sma(median, slow)).rename("AO")


def cmo(close, length=14) -> pd.Series:
    """Chande momentum oscillator."""
    delta = _series(close).diff()
    up = delta.clip(lower=0.0).rolling(length, min_periods=length).sum()
    down = (-delta.clip(upper=0.0)).rolling(length, min_periods=length).sum()
    return (100.0 * (up - down) / (up + down).replace(0.0, np.nan)).rename(f"CMO_{_w(length)}")


def ppo(close, fast=12, slow=26, signal=9) -> pd.DataFrame:
    """Percentage price oscillator, signal and histogram."""
    close = _series(close)
    line = 100.0 * (ema(close, fast) - ema(close, slow)) / ema(close, slow).replace(0.0, np.nan)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"PPO": line, "PPOs": sig, "PPOh": line - sig})


def coppock(close, long=14, short=11, smooth=10) -> pd.Series:
    """Coppock curve: WMA(ROC(long)+ROC(short), smooth)."""
    return wma(roc(close, long) + roc(close, short), smooth).rename("COPPOCK")


def kst(close) -> pd.DataFrame:
    """Know-sure-thing oscillator (standard 10/15/20/30 windows) and 9-bar signal."""
    parts = [sma(roc(close, r), s) * w for r, s, w in ((10, 10, 1), (15, 10, 2), (20, 10, 3), (30, 15, 4))]
    line = sum(parts[1:], parts[0])
    return pd.DataFrame({"KST": line, "KSTs": sma(line, 9)})


def keltner(high, low, close, length=20, multiplier=2.0) -> pd.DataFrame:
    """Keltner channel around an EMA using ATR."""
    middle = ema(close, length)
    band = float(multiplier) * atr(high, low, close, length)
    return pd.DataFrame({f"KCL_{length}": middle - band, f"KCM_{length}": middle, f"KCU_{length}": middle + band})


def donchian(high, low, length=20) -> pd.DataFrame:
    """Donchian channel."""
    upper, lower = _series(high).rolling(length, min_periods=length).max(), _series(low).rolling(length, min_periods=length).min()
    return pd.DataFrame({f"DCL_{length}": lower, f"DCM_{length}": (upper + lower) / 2.0, f"DCU_{length}": upper})


def natr(high, low, close, length=14) -> pd.Series:
    """ATR as a percent of close."""
    return (100.0 * atr(high, low, close, length) / _series(close).replace(0.0, np.nan)).rename(f"NATR_{_w(length)}")


def hist_vol(close, length=20, periods=252) -> pd.Series:
    """Annualised historical volatility (percent) from log returns."""
    returns = np.log(_series(close)).diff()
    return (100.0 * returns.rolling(length, min_periods=length).std(ddof=1) * np.sqrt(periods)).rename(f"HV_{_w(length)}")


def ulcer_index(close, length=14) -> pd.Series:
    """Ulcer index: root-mean-square percent drawdown from the rolling high."""
    close = _series(close)
    drawdown = 100.0 * (close / close.rolling(length, min_periods=length).max() - 1.0)
    return np.sqrt((drawdown ** 2).rolling(length, min_periods=length).mean()).rename(f"UI_{_w(length)}")


def squeeze(high, low, close, length=20) -> pd.Series:
    """1 when Bollinger Bands sit inside the Keltner channel (volatility squeeze), else 0."""
    bands, channel = bbands(close, length, 2.0), keltner(high, low, close, length, 1.5)
    inside = (bands.iloc[:, 0] > channel.iloc[:, 0]) & (bands.iloc[:, 2] < channel.iloc[:, 2])
    return inside.astype(float).where(bands.iloc[:, 0].notna() & channel.iloc[:, 0].notna()).rename("SQUEEZE")


def obv(close, volume) -> pd.Series:
    """On-balance volume."""
    sign = np.sign(_series(close).diff()).fillna(0.0)
    return (sign * _series(volume)).cumsum().rename("OBV")


def ad_line(high, low, close, volume) -> pd.Series:
    """Accumulation/distribution line."""
    high, low, close = _series(high), _series(low), _series(close)
    multiplier = ((close - low) - (high - close)) / (high - low).replace(0.0, np.nan)
    return (multiplier.fillna(0.0) * _series(volume)).cumsum().rename("AD")


def cmf(high, low, close, volume, length=20) -> pd.Series:
    """Chaikin money flow."""
    high, low, close, volume = _series(high), _series(low), _series(close), _series(volume)
    multiplier = (((close - low) - (high - close)) / (high - low).replace(0.0, np.nan)).fillna(0.0)
    return ((multiplier * volume).rolling(length, min_periods=length).sum() / volume.rolling(length, min_periods=length).sum().replace(0.0, np.nan)).rename(f"CMF_{_w(length)}")


def mfi(high, low, close, volume, length=14) -> pd.Series:
    """Money flow index."""
    typical = (_series(high) + _series(low) + _series(close)) / 3.0
    flow = typical * _series(volume)
    up = flow.where(typical.diff() > 0, 0.0).rolling(length, min_periods=length).sum()
    down = flow.where(typical.diff() < 0, 0.0).rolling(length, min_periods=length).sum()
    out = 100.0 - 100.0 / (1.0 + up / down.replace(0.0, np.nan))
    return out.where(down != 0.0, 100.0).where(up.notna() & down.notna()).rename(f"MFI_{_w(length)}")


def vwap(high, low, close, volume, anchor=None) -> pd.Series:
    """Volume-weighted average price, restarted for each value of `anchor` (e.g. the session date). No anchor = cumulative."""
    typical = (_series(high) + _series(low) + _series(close)) / 3.0
    volume = _series(volume)
    keys = anchor if anchor is not None else np.zeros(len(typical))
    groups = pd.Series(np.asarray(keys), index=typical.index)
    return ((typical * volume).groupby(groups).cumsum() / volume.groupby(groups).cumsum().replace(0.0, np.nan)).rename("VWAP")


def force_index(close, volume, length=13) -> pd.Series:
    """Elder force index (EMA of price change times volume)."""
    return ema(_series(close).diff() * _series(volume), length).rename(f"FI_{_w(length)}")


def ease_of_movement(high, low, volume, length=14) -> pd.Series:
    """Ease of movement (SMA-smoothed)."""
    high, low = _series(high), _series(low)
    distance = (high + low) / 2.0 - (high.shift(1) + low.shift(1)) / 2.0
    box = (_series(volume) / 1e6) / (high - low).replace(0.0, np.nan)
    return sma(distance / box, length).rename(f"EOM_{_w(length)}")


def pvt(close, volume) -> pd.Series:
    """Price-volume trend."""
    return (_series(close).pct_change(fill_method=None).fillna(0.0) * _series(volume)).cumsum().rename("PVT")


def relative_volume(volume, length=20) -> pd.Series:
    """Volume divided by its rolling average of the previous `length` bars (spike if well above 1)."""
    volume = _series(volume)
    return (volume / volume.shift(1).rolling(length, min_periods=length).mean().replace(0.0, np.nan)).rename(f"RVOL_{_w(length)}")


def pivots(high, low, close) -> pd.DataFrame:
    """Classic, Fibonacci and Camarilla pivots for the NEXT bar from each bar's own high/low/close (pass daily OHLC)."""
    high, low, close = _series(high), _series(low), _series(close)
    p, r = (high + low + close) / 3.0, high - low
    return pd.DataFrame({
        "PIV_P": p, "PIV_R1": 2 * p - low, "PIV_S1": 2 * p - high, "PIV_R2": p + r, "PIV_S2": p - r, "PIV_R3": high + 2 * (p - low), "PIV_S3": low - 2 * (high - p),
        "FIB_R1": p + 0.382 * r, "FIB_R2": p + 0.618 * r, "FIB_R3": p + r, "FIB_S1": p - 0.382 * r, "FIB_S2": p - 0.618 * r, "FIB_S3": p - r,
        "CAM_R3": close + r * 1.1 / 4, "CAM_R4": close + r * 1.1 / 2, "CAM_S3": close - r * 1.1 / 4, "CAM_S4": close - r * 1.1 / 2})


def cpr(high, low, close) -> pd.DataFrame:
    """Central pivot range (pivot, bottom, top) for the next bar, and its width percent (narrow CPR = trending-day setup)."""
    high, low, close = _series(high), _series(low), _series(close)
    pivot = (high + low + close) / 3.0
    bottom = (high + low) / 2.0
    top = 2 * pivot - bottom
    low_edge, high_edge = np.minimum(bottom, top), np.maximum(bottom, top)
    return pd.DataFrame({"CPR_P": pivot, "CPR_BC": low_edge, "CPR_TC": high_edge, "CPR_width_pct": 100.0 * (high_edge - low_edge) / pivot.replace(0.0, np.nan)})


def fib_levels(high, low, length=60) -> pd.DataFrame:
    """Fibonacci retracement levels between the rolling-window high and low."""
    top, bottom = _series(high).rolling(length, min_periods=length).max(), _series(low).rolling(length, min_periods=length).min()
    span = top - bottom
    return pd.DataFrame({f"FIB_{int(r * 1000)}": top - r * span for r in (0.236, 0.382, 0.5, 0.618, 0.786)})


def swing_points(high, low, left=3, right=3) -> pd.DataFrame:
    """Confirmed swing highs/lows. A pivot is only flagged `right` bars AFTER it formed (no look-ahead): flag at t refers to bar t-right."""
    high, low = _series(high), _series(low)
    window = left + right + 1
    centre_high = high.rolling(window, min_periods=window).apply(lambda x: float(x[left] == x.max() and np.sum(x == x[left]) == 1), raw=True)
    centre_low = low.rolling(window, min_periods=window).apply(lambda x: float(x[left] == x.min() and np.sum(x == x[left]) == 1), raw=True)
    return pd.DataFrame({"SWING_HIGH_confirmed": centre_high, "SWING_LOW_confirmed": centre_low,
                         "SWING_HIGH_level": high.shift(right).where(centre_high == 1.0), "SWING_LOW_level": low.shift(right).where(centre_low == 1.0)})


def range_position(high, low, close, length=252) -> pd.DataFrame:
    """Distance from the rolling high/low (52-week by default) and position inside the range (0 = low, 1 = high)."""
    high, low, close = _series(high), _series(low), _series(close)
    top, bottom = high.rolling(length, min_periods=length).max(), low.rolling(length, min_periods=length).min()
    return pd.DataFrame({f"PCT_FROM_HIGH_{length}": 100.0 * (close / top - 1.0), f"PCT_FROM_LOW_{length}": 100.0 * (close / bottom - 1.0),
                         f"RANGE_POS_{length}": (close - bottom) / (top - bottom).replace(0.0, np.nan)})


def _align(close, benchmark):
    """Stock and benchmark on the STOCK's own dates. A Series is matched by date (nothing is filled from other dates); a list or array is taken as already aligned."""
    close = _series(close)
    if isinstance(benchmark, pd.Series):
        bench = _series(benchmark)
        if isinstance(bench.index, pd.DatetimeIndex) and isinstance(close.index, pd.DatetimeIndex):
            day = bench.index.tz_localize(None).normalize() if bench.index.tz is not None else bench.index.normalize()
            bench = bench.groupby(day).last()   # same session, any time of day, one value per date
            stock_day = close.index.tz_localize(None).normalize() if close.index.tz is not None else close.index.normalize()
            bench = pd.Series(bench.reindex(stock_day).to_numpy(), index=close.index)
        else:
            bench = bench.reindex(close.index)
    else:
        bench = pd.Series(np.asarray(benchmark, dtype=float), index=close.index)
    return close, bench.replace(0.0, np.nan)


def relative_strength(close, benchmark, length=55) -> pd.Series:
    """Ratio of stock to benchmark, and its `length`-bar percent change (positive = outperforming)."""
    stock, bench = _align(close, benchmark)
    ratio = stock / bench
    return (100.0 * (ratio / ratio.shift(_w(length)) - 1.0)).rename(f"RS_{_w(length)}")


def mansfield_rs(close, benchmark, length=200) -> pd.Series:
    """Mansfield relative strength: ratio over its own SMA, minus one, in percent (above 0 = stage-2 style leadership)."""
    stock, bench = _align(close, benchmark)
    ratio = stock / bench
    return (100.0 * (ratio / sma(ratio, length) - 1.0)).rename(f"MRS_{_w(length)}")


def rs_percentile(returns_by_symbol: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional percentile rank (0-100) of each symbol's return per row. Columns are symbols; compute within one industry for sector-relative strength."""
    return returns_by_symbol.rank(axis=1, pct=True) * 100.0


def candle_patterns(open_, high, low, close) -> pd.DataFrame:
    """Candlestick and range patterns as 0/1 flags (bullish/bearish named). Uses the current and previous two bars only; each flag is NaN only while its own history is missing (single-candle flags from the first bar, gap/inside-bar flags from the second, three-bar patterns from the third, NR7 from the seventh). Hammer = small body, almost no upper shadow (so the lower shadow is at least twice the body); shooting star is its mirror."""
    o, h, l, c = _series(open_), _series(high), _series(low), _series(close)
    body, rng = (c - o).abs(), (h - l).replace(0.0, np.nan)
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    bull, bear = c > o, c < o
    po, pc, ph, pl = o.shift(1), c.shift(1), h.shift(1), l.shift(1)
    pbody = (pc - po).abs()
    small = body <= 0.3 * rng
    out = {
        "CDL_doji": body <= 0.1 * rng,
        "CDL_hammer": small & (upper <= 0.1 * rng) & (body > 0),
        "CDL_shooting_star": small & (lower <= 0.1 * rng) & (body > 0),
        "CDL_marubozu_bull": bull & (body >= 0.95 * rng),
        "CDL_marubozu_bear": bear & (body >= 0.95 * rng),
        "CDL_engulfing_bull": bull & (pc < po) & (o <= pc) & (c >= po),
        "CDL_engulfing_bear": bear & (pc > po) & (o >= pc) & (c <= po),
        "CDL_harami_bull": bull & (pc < po) & (o > pc) & (c < po) & (body < pbody),
        "CDL_harami_bear": bear & (pc > po) & (o < pc) & (c > po) & (body < pbody),
        "CDL_piercing": bull & (pc < po) & (o < pc) & (c > (po + pc) / 2) & (c < po),
        "CDL_dark_cloud": bear & (pc > po) & (o > pc) & (c < (po + pc) / 2) & (c > po),
        "CDL_inside_bar": (h < ph) & (l > pl),
        "CDL_outside_bar": (h > ph) & (l < pl),
        "CDL_gap_up": l > ph,
        "CDL_gap_down": h < pl,
    }
    pp_o, pp_c = o.shift(2), c.shift(2)
    first_big, mid_small = (pp_c - pp_o).abs() > 0.5 * (h.shift(2) - l.shift(2)).replace(0.0, np.nan), pbody <= 0.3 * (ph - pl).replace(0.0, np.nan)
    out["CDL_morning_star"] = (pp_c < pp_o) & first_big & mid_small & bull & (c > (pp_o + pp_c) / 2)
    out["CDL_evening_star"] = (pp_c > pp_o) & first_big & mid_small & bear & (c < (pp_o + pp_c) / 2)
    out["CDL_three_white_soldiers"] = bull & (pc > po) & (pp_c > pp_o) & (c > pc) & (pc > pp_c) & (o > po) & (po > pp_o)
    out["CDL_three_black_crows"] = bear & (pc < po) & (pp_c < pp_o) & (c < pc) & (pc < pp_c) & (o < po) & (po < pp_o)
    narrow_floor = (h - l).rolling(7, min_periods=7).min()
    out["CDL_nr7"] = (h - l) == narrow_floor
    single = rng.notna()
    two_bars = single & pc.notna() & po.notna()
    three_bars = two_bars & pp_c.notna() & pp_o.notna()
    needs = {"CDL_inside_bar": ph.notna() & pl.notna(), "CDL_outside_bar": ph.notna() & pl.notna(), "CDL_gap_up": ph.notna(), "CDL_gap_down": pl.notna(),
             "CDL_morning_star": three_bars, "CDL_evening_star": three_bars, "CDL_three_white_soldiers": three_bars, "CDL_three_black_crows": three_bars,
             "CDL_nr7": narrow_floor.notna()}
    frame = pd.DataFrame(out).astype(float)
    for name in frame.columns:   # each flag is missing only while ITS OWN history (or range) is missing
        frame[name] = frame[name].where(needs.get(name, single if name in _ONE_BAR else two_bars))
    return frame


def compute_all(frame: pd.DataFrame, benchmark_close=None, anchor=None) -> pd.DataFrame:
    """Every indicator above at default parameters, as one wide frame. `frame` needs Open, High, Low, Close, Volume columns."""
    o, h, l, c, v = (frame[name] for name in ("Open", "High", "Low", "Close", "Volume"))
    parts = [
        pd.concat([sma(c, n) for n in (5, 10, 20, 50, 100, 200)] + [ema(c, n) for n in (5, 9, 13, 21, 50, 200)], axis=1),
        pd.concat([wma(c, 20), hma(c, 21), dema(c, 20), tema(c, 20), kama(c), vwma(c, v, 20), trix(c), dpo(c), linreg_slope(c)], axis=1),
        psar(h, l), ichimoku(h, l, c), aroon(h, l), vortex(h, l, c), adx(h, l, c), supertrend(h, l, c), macd(c), ppo(c), kst(c),
        rsi(c).to_frame(), stoch(h, l, c), stochrsi(c), pd.concat([cci(h, l, c), willr(h, l, c), roc(c), momentum(c), tsi(c), ultimate_oscillator(h, l, c),
                                                                    awesome_oscillator(h, l), cmo(c), coppock(c)], axis=1),
        atr(h, l, c).to_frame(), natr(h, l, c).to_frame(), bbands(c), keltner(h, l, c), donchian(h, l), hist_vol(c).to_frame(), ulcer_index(c).to_frame(), squeeze(h, l, c).to_frame(),
        pd.concat([obv(c, v), ad_line(h, l, c, v), cmf(h, l, c, v), mfi(h, l, c, v), vwap(h, l, c, v, anchor), force_index(c, v),
                   ease_of_movement(h, l, v), pvt(c, v), relative_volume(v)], axis=1),
        pivots(h, l, c), cpr(h, l, c), fib_levels(h, l), swing_points(h, l), range_position(h, l, c), candle_patterns(o, h, l, c),
    ]
    if benchmark_close is not None:
        parts.append(pd.concat([relative_strength(c, benchmark_close), mansfield_rs(c, benchmark_close)], axis=1))
    wide = pd.concat(parts, axis=1)
    return wide.loc[:, ~wide.columns.duplicated()]

import numpy as np
import pandas as pd
import pytest

import indicator_library as il


def make_frame(n=400, seed=1):
    """Random-walk OHLCV with consistent highs and lows."""
    rng = np.random.default_rng(seed)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1, n)), index=pd.date_range("2025-01-01", periods=n, freq="B"))
    frame = pd.DataFrame({"Open": close.shift(1).fillna(close.iloc[0]) + rng.normal(0, 0.3, n),
                          "High": close + abs(rng.normal(0, 1, n)), "Low": close - abs(rng.normal(0, 1, n)),
                          "Close": close, "Volume": rng.integers(100_000, 1_000_000, n).astype(float)})
    frame["High"] = frame[["Open", "High", "Close"]].max(axis=1)
    frame["Low"] = frame[["Open", "Low", "Close"]].min(axis=1)
    return frame


def test_moving_averages_known_values():
    """SMA and WMA of a small ramp match hand arithmetic."""
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert il.sma(s, 3).iloc[-1] == 4.0
    assert il.wma(pd.Series([1.0, 2, 3]), 3).iloc[-1] == pytest.approx(14 / 6)
    assert il.sma(s, 3).iloc[:2].isna().all()


def test_hull_lags_less_than_wma_on_a_ramp_and_kama_tracks_a_ramp_and_a_constant():
    """HMA is faster than WMA; KAMA equals a constant and follows a ramp closely."""
    ramp = pd.Series(np.arange(100, dtype=float))
    assert ramp.iloc[-1] - il.hma(ramp, 21).iloc[-1] < ramp.iloc[-1] - il.wma(ramp, 21).iloc[-1]
    assert il.kama(pd.Series([50.0] * 40)).iloc[-1] == 50.0
    assert abs(il.kama(ramp).iloc[-1] - ramp.iloc[-1]) < 12


def test_obv_and_pivots_and_cpr_known_values():
    """OBV adds or subtracts volume by close direction; pivots and CPR follow the standard formulas."""
    obv = il.obv(pd.Series([10.0, 11, 10, 10, 12]), pd.Series([100.0] * 5))
    assert list(obv) == [0.0, 100.0, 0.0, 0.0, 100.0]
    piv = il.pivots(pd.Series([110.0]), pd.Series([90.0]), pd.Series([100.0])).iloc[0]
    assert (piv.PIV_P, piv.PIV_R1, piv.PIV_S1, piv.PIV_R2, piv.PIV_S2) == (100.0, 110.0, 90.0, 120.0, 80.0)
    assert piv.PIV_R3 == 130.0 and piv.PIV_S3 == 70.0 and piv.CAM_R3 == pytest.approx(105.5)
    band = il.cpr(pd.Series([110.0]), pd.Series([90.0]), pd.Series([103.0])).iloc[0]
    assert (band.CPR_P, band.CPR_BC, band.CPR_TC) == (101.0, 100.0, 102.0) and band.CPR_width_pct == pytest.approx(200 / 101)


def test_oscillators_stay_inside_their_ranges():
    """Bounded indicators never leave their documented range."""
    f = make_frame()
    h, l, c, v = f.High, f.Low, f.Close, f.Volume
    k = il.stoch(h, l, c).dropna()
    assert k.min().min() >= -1e-9 and k.max().max() <= 100 + 1e-9
    assert il.willr(h, l, c).dropna().between(-100 - 1e-9, 1e-9).all()
    assert il.mfi(h, l, c, v).dropna().between(0, 100).all()
    assert il.aroon(h, l).dropna().iloc[:, :2].stack().between(0, 100).all()
    assert il.cmo(c).dropna().between(-100, 100).all() and il.ultimate_oscillator(h, l, c).dropna().between(0, 100).all()
    assert il.cmf(h, l, c, v).dropna().between(-1, 1).all()
    assert il.stochrsi(c).dropna().stack().between(-1e-9, 100 + 1e-9).all()


def test_williams_r_is_stochastic_without_smoothing():
    """%R equals raw %K minus 100."""
    f = make_frame()
    raw = il.stoch(f.High, f.Low, f.Close, k=14, d=1, smooth_k=1).iloc[:, 0]
    pd.testing.assert_series_equal((il.willr(f.High, f.Low, f.Close, 14) + 100.0).rename(None), raw.rename(None), check_names=False)


def test_psar_direction_on_trends_and_aroon_on_a_new_high():
    """A steady rise keeps SAR long below price; a falling series flips it short; a fresh high gives Aroon-up 100."""
    up = pd.Series(np.arange(1.0, 60))
    sar = il.psar(up + 0.5, up - 0.5)
    assert (sar.PSARd.iloc[5:] == 1.0).all() and (sar.PSAR.iloc[5:] < (up - 0.5).iloc[5:]).all()
    down = il.psar(100 - up + 0.5, 100 - up - 0.5)
    assert down.PSARd.iloc[-1] == -1.0
    assert il.aroon(up + 0.5, up - 0.5, 25).iloc[-1, 0] == 100.0


def test_vwap_restarts_for_each_anchor():
    """Session VWAP restarts at each new date; cumulative VWAP does not."""
    h = pd.Series([10.0, 12.0, 20.0, 22.0])
    l, c, v = h - 2, h - 1, pd.Series([1.0, 1.0, 1.0, 1.0])
    out = il.vwap(h, l, c, v, anchor=["a", "a", "b", "b"])
    assert out.iloc[2] == pytest.approx(19.0) and out.iloc[1] == pytest.approx(10.0)
    assert il.vwap(h, l, c, v).iloc[2] == pytest.approx((9 + 11 + 19) / 3)


def test_relative_volume_flags_a_spike_and_range_position_and_hist_vol():
    """A 5x bar gives RVOL near 5; flat prices give zero volatility; the 52-week range position is 1 at a new high."""
    v = pd.Series([100.0] * 25 + [500.0])
    assert il.relative_volume(v, 20).iloc[-1] == pytest.approx(5.0)
    assert il.hist_vol(pd.Series([100.0 * 1.01 ** i for i in range(40)]), 20).iloc[-1] == pytest.approx(0.0, abs=1e-9)
    p = pd.Series(np.arange(1.0, 300))
    pos = il.range_position(p + 1, p - 1, p, 252).iloc[-1]
    assert pos.PCT_FROM_HIGH_252 < 0 and pos.RANGE_POS_252 > 0.99


def test_relative_strength_mansfield_and_percentile():
    """A stock that mirrors its benchmark has zero relative strength; a stronger one is positive; ranks are 0-100."""
    bench = pd.Series(np.linspace(100, 150, 260))
    assert il.relative_strength(bench, bench, 55).dropna().abs().max() == 0.0
    assert il.mansfield_rs(bench * 1.0, bench, 200).dropna().abs().max() == pytest.approx(0.0, abs=1e-9)
    assert il.relative_strength(bench ** 1.1, bench, 55).iloc[-1] > 0
    ranks = il.rs_percentile(pd.DataFrame({"A": [1.0], "B": [3.0], "C": [2.0]}))
    assert list(ranks.iloc[0]) == pytest.approx([100 / 3, 100.0, 200 / 3])


def test_swing_points_are_flagged_only_after_confirmation():
    """A peak at bar 10 is flagged at bar 13 (right=3) with the peak level, never earlier."""
    h = pd.Series([1.0] * 10 + [5.0] + [1.0] * 10)
    out = il.swing_points(h, h - 0.5, left=3, right=3)
    assert out.SWING_HIGH_confirmed.iloc[:13].fillna(0).sum() == 0
    assert out.SWING_HIGH_confirmed.iloc[13] == 1.0 and out.SWING_HIGH_level.iloc[13] == 5.0


def test_candle_patterns_on_constructed_candles():
    """Hammer, bullish engulfing, inside bar and gap-up are detected on hand-built candles."""
    o = pd.Series([20.0, 20, 20, 10.0, 8.8, 10.0])
    c = pd.Series([19.0, 18, 17, 9.0, 14.0, 10.4])
    h = pd.Series([20.5, 20.5, 20.5, 10.2, 14.2, 10.5])
    l = pd.Series([18.5, 17.5, 16.5, 8.5, 8.6, 8.0])
    out = il.candle_patterns(o, h, l, c)
    assert out.CDL_engulfing_bull.iloc[4] == 1.0
    assert out.CDL_hammer.iloc[5] == 1.0 and out.CDL_shooting_star.iloc[5] == 0.0
    assert out.CDL_inside_bar.iloc[2] == 0.0 and out.CDL_gap_down.iloc[3] == 1.0


def test_squeeze_and_donchian_and_keltner_shapes():
    """Channels order correctly and the squeeze flag is 0/1."""
    f = make_frame()
    d, k = il.donchian(f.High, f.Low).dropna(), il.keltner(f.High, f.Low, f.Close).dropna()
    assert (d.iloc[:, 2] >= d.iloc[:, 1]).all() and (d.iloc[:, 1] >= d.iloc[:, 0]).all()
    assert (k.iloc[:, 2] > k.iloc[:, 0]).all()
    assert set(il.squeeze(f.High, f.Low, f.Close).dropna().unique()) <= {0.0, 1.0}


def test_compute_all_is_wide_complete_and_causal():
    """Every column is present, none is empty, and each value computed on a prefix equals the value computed on the full history."""
    f = make_frame()
    bench = f.Close * 0 + 100.0 + np.arange(len(f)) * 0.01
    full = il.compute_all(f, benchmark_close=bench)
    assert full.shape[1] >= 140 and not full.columns.duplicated().any() and not full.isna().all().any()
    for cut in (260, 330, 399):
        part = il.compute_all(f.iloc[:cut], benchmark_close=bench.iloc[:cut])
        a, b = part.iloc[-1], full.iloc[cut - 1]
        both = a.notna() & b.notna()
        assert (a.isna() == b.isna()).all(), list(a.index[a.isna() != b.isna()])
        np.testing.assert_allclose(a[both].to_numpy(float), b[both].to_numpy(float), rtol=1e-7, atol=1e-7,
                                   err_msg=str(list(a[both].index[~np.isclose(a[both].to_numpy(float), b[both].to_numpy(float), rtol=1e-7, atol=1e-7)])))


def test_shooting_star_is_the_mirror_of_the_hammer():
    """Small body with a long upper shadow and almost no lower shadow flags a shooting star, not a hammer."""
    o, c = pd.Series([10.0] * 4), pd.Series([10.4] * 4)
    h, l = pd.Series([12.4] * 4), pd.Series([9.95] * 4)
    out = il.candle_patterns(o, h, l, c).iloc[3]
    assert out.CDL_shooting_star == 1.0 and out.CDL_hammer == 0.0


def test_morning_and_evening_stars():
    """A big down bar, a small gap bar, then a close above the first bar's midpoint is a morning star; the mirror is an evening star."""
    morning = il.candle_patterns(pd.Series([20.0, 9.0, 9.5]), pd.Series([20.2, 9.4, 16.2]), pd.Series([9.8, 8.8, 9.4]), pd.Series([10.0, 9.1, 16.0])).iloc[2]
    assert morning.CDL_morning_star == 1.0 and morning.CDL_evening_star == 0.0
    evening = il.candle_patterns(pd.Series([10.0, 21.0, 20.5]), pd.Series([20.2, 21.4, 20.6]), pd.Series([9.8, 20.8, 14.0]), pd.Series([20.0, 20.9, 14.2])).iloc[2]
    assert evening.CDL_evening_star == 1.0 and evening.CDL_morning_star == 0.0


def test_kama_recovers_after_a_missing_close():
    """A NaN close inside the history delays KAMA but does not turn every later value into NaN."""
    close = pd.Series(np.arange(1.0, 80.0))
    close.iloc[15] = np.nan
    out = il.kama(close)
    first_missing = pd.Series(np.arange(1.0, 80.0))
    first_missing.iloc[10] = np.nan   # the very first bar the line would start on
    assert np.isfinite(il.kama(first_missing).iloc[11:]).all()
    assert out.iloc[-1] == pytest.approx(close.iloc[-1], abs=15) and np.isfinite(out.iloc[10:]).all()   # carried through the refill window, not NaN


def test_psar_first_bar_is_the_same_for_every_history_length():
    """A one-bar prefix gets the same first SAR and direction as the full history, and an empty input stays empty."""
    h, l = pd.Series([2.0, 3.0]), pd.Series([1.0, 2.0])
    pd.testing.assert_frame_equal(il.psar(h.iloc[:1], l.iloc[:1]), il.psar(h, l).iloc[:1])
    assert il.psar(h.iloc[:0], l.iloc[:0]).empty


def test_relative_strength_uses_the_stocks_own_dates():
    """Benchmark dates the stock lacks do not enter the ratio, and the result stays on the stock's index; a plain list is taken as aligned."""
    stock = pd.Series([100.0, 120.0, 150.0], index=["a", "c", "d"])
    bench = pd.Series([10.0, 99.0, 12.0, 15.0], index=["a", "b", "c", "d"])
    out = il.relative_strength(stock, bench, length=1)
    assert list(out.index) == ["a", "c", "d"] and out.iloc[1] == pytest.approx(0.0) and out.iloc[2] == pytest.approx(0.0)
    assert list(il.mansfield_rs(stock, bench, 2).index) == ["a", "c", "d"]
    assert il.relative_strength(stock, [10.0, 12.0, 15.0], length=1).iloc[1] == pytest.approx(0.0)


def test_pattern_flags_are_missing_only_while_their_own_history_is_missing():
    """Doji flags exist from the first bar, gaps from the second even on a zero-range candle, and NR7 only from the seventh bar."""
    o = pd.Series([9.5, 9.5, 12.0, 12.0, 12.0, 12.0, 12.0, 12.0])
    h, l, c = pd.Series([10.0, 10.0, 12.0, 13.0, 13.0, 13.0, 13.0, 13.0]), pd.Series([9.0, 9.0, 12.0, 11.0, 11.0, 11.0, 11.0, 11.0]), o.copy()
    out = il.candle_patterns(o, h, l, c)
    assert out.CDL_doji.iloc[0] == 1.0 and out.CDL_doji.iloc[1] == 1.0
    assert out.CDL_gap_up.iloc[2] == 1.0 and out.CDL_gap_up.iloc[0] != out.CDL_gap_up.iloc[0]
    assert out.CDL_nr7.iloc[:6].isna().all() and out.CDL_nr7.iloc[6] in (0.0, 1.0)
    assert out.CDL_morning_star.iloc[:2].isna().all()


def test_relative_strength_matches_benchmark_by_date_not_time_of_day():
    """A benchmark stamped 15:30 and a stock stamped midnight on the same sessions still line up."""
    days = pd.date_range("2026-01-01", periods=80, freq="D")
    stock = pd.Series(np.linspace(100, 180, 80), index=days)
    bench = pd.Series(np.linspace(100, 140, 80), index=days + pd.Timedelta(hours=15, minutes=30))
    same = il.relative_strength(stock, pd.Series(bench.to_numpy(), index=days), 20)
    assert il.relative_strength(stock, bench, 20).equals(same)
    assert il.mansfield_rs(stock, bench, 20).notna().sum() > 0

"""Technical view: cleaning, readings, levels, candle patterns, resampling and multi-timeframe alignment on invented bars (no network)."""
import ast
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import technical_view as tv


def bars(n=400, step=1.0, start=100.0, seed=3, end="2026-12-18"):
    """Invented daily bars: a straight line of closes with a small deterministic wiggle, business days ending at `end`."""
    rng = np.random.default_rng(seed)
    close = start + step * np.arange(n) + rng.normal(0, 0.05, n)
    idx = pd.bdate_range(end=end, periods=n)
    return pd.DataFrame({"Open": close - 0.2, "High": close + 1.0, "Low": close - 1.0, "Close": close, "Volume": rng.integers(100_000, 200_000, n).astype(float)}, index=idx)


def one_row(**values):
    """A one-row indicator frame holding just `values` (what readings() reads), so each rule is tested on an exact number."""
    return pd.DataFrame([values], index=pd.to_datetime(["2026-12-18"]))


def reading(frame, name):
    """The (value, reading) pair of one indicator row."""
    row = tv.readings(frame).set_index("indicator").loc[name]
    return row["value"], row["reading"]


def test_clean_bars_drops_bad_closes_sorts_dedups_and_refuses_missing_columns():
    """Rows with a zero, negative, NaN or text close go; dates are sorted and one row per date is kept (the last); a missing column raises."""
    b = bars(10)
    dirty = b.copy()
    dirty.iloc[2, dirty.columns.get_loc("Close")] = 0.0
    dirty.iloc[3, dirty.columns.get_loc("Close")] = -5.0
    dirty.iloc[4, dirty.columns.get_loc("Close")] = float("nan")
    dirty = dirty.astype({"Close": object})
    dirty.iloc[5, dirty.columns.get_loc("Close")] = "x"
    dup = pd.concat([dirty.iloc[::-1], dirty.iloc[[9]].assign(Close=777.0)])
    out = tv.clean_bars(dup)
    assert len(out) == 6 and out.index.is_monotonic_increasing and out["Close"].iloc[-1] == 777.0 and (out["Close"] > 0).all()
    with pytest.raises(ValueError, match="lack columns"):
        tv.clean_bars(b.drop(columns=["Volume"]))


def test_indicators_need_sixty_bars():
    """Fewer than 60 bars raise ValueError; 100 bars give the wide frame with RSI."""
    with pytest.raises(ValueError, match="at least 60"):
        tv.indicators(bars(59))
    assert "RSI_14" in tv.indicators(bars(100)).columns


def test_rsi_zones_are_inclusive_and_the_midline_side_is_named():
    """RSI 70 and 30 are the zones; 69.9 and 30.1 are not; exactly 50 is not 'above 50'."""
    assert "overbought" in reading(one_row(RSI_14=70.0), "RSI 14")[1] and "oversold" in reading(one_row(RSI_14=30.0), "RSI 14")[1]
    assert reading(one_row(RSI_14=69.9), "RSI 14")[1] == "above 50: momentum leans up" and reading(one_row(RSI_14=30.1), "RSI 14")[1].startswith("below 50")
    assert reading(one_row(RSI_14=50.0), "RSI 14")[1].startswith("at 50")


def test_a_missing_or_non_finite_indicator_reads_n_a_not_a_guess():
    """No column, NaN, inf or text: value None and reading 'n/a'; the other rows still read."""
    for bad in (float("nan"), float("inf"), "oops", None):
        value, text = reading(one_row(RSI_14=bad, Close=100.0, SMA_20=95.0), "RSI 14")
        assert pd.isna(value) and text == "n/a"
    value, text = reading(one_row(Close=100.0), "RSI 14")
    assert pd.isna(value) and text == "n/a"
    value, text = reading(one_row(Close=100.0, SMA_20=95.0), "Close vs SMA 20 (%)")
    assert value == pytest.approx(100 / 95 * 100 - 100) and text == "above the 20-day average"
    assert reading(one_row(Close=100.0, SMA_20=0.0), "Close vs SMA 20 (%)")[1] == "n/a"


def test_trend_rules_name_adx_strength_direction_and_the_cloud():
    """ADX under 20 / 20-25 / over 25 with the DI side; the cloud reads above, below or inside; Supertrend sign; 50 over 200."""
    assert "no clear trend" in reading(one_row(ADX_14=19.9, DMP_14=20.0, DMN_14=10.0), "ADX 14")[1] and "+DI above -DI" in reading(one_row(ADX_14=19.9, DMP_14=20.0, DMN_14=10.0), "ADX 14")[1]
    assert "developing" in reading(one_row(ADX_14=24.9, DMP_14=10.0, DMN_14=20.0), "ADX 14")[1] and "-DI above +DI" in reading(one_row(ADX_14=24.9, DMP_14=10.0, DMN_14=20.0), "ADX 14")[1]
    assert reading(one_row(ADX_14=25.0), "ADX 14")[1] == "trending (25 or more)"
    cloud = lambda close: reading(one_row(Close=close, ICH_senkou_a=100.0, ICH_senkou_b=90.0), "Close vs Ichimoku cloud (%)")[1]  # noqa: E731
    assert cloud(110.0) == "above the cloud" and cloud(80.0) == "below the cloud" and cloud(95.0) == "inside the cloud"
    assert reading(one_row(**{"SUPERTd_10_3.0": 1.0}), "Supertrend direction")[1].startswith("price above") and reading(one_row(**{"SUPERTd_10_3.0": -1.0}), "Supertrend direction")[1].startswith("price below")
    assert reading(one_row(SMA_50=110.0, SMA_200=100.0), "SMA 50 vs SMA 200 (%)")[1] == "50-day above 200-day"


def test_volatility_volume_and_position_rules():
    """%B outside 0-1, squeeze on, relative volume bands, money-flow sign, 52-week position and distance, relative strength sign."""
    assert reading(one_row(**{"BBP_20_2.0": 1.2}), "Bollinger %B (0-1)")[1] == "above the upper band" and reading(one_row(**{"BBP_20_2.0": -0.1}), "Bollinger %B (0-1)")[1] == "below the lower band"
    assert "40% of the way up" in reading(one_row(**{"BBP_20_2.0": 0.4}), "Bollinger %B (0-1)")[1]
    assert reading(one_row(SQUEEZE=1.0), "Squeeze (Bollinger inside Keltner)")[1].startswith("on") and reading(one_row(SQUEEZE=0.0), "Squeeze (Bollinger inside Keltner)")[1] == "off"
    rvol = lambda x: reading(one_row(RVOL_20=x), "Relative volume 20")[1]  # noqa: E731
    assert rvol(1.5).startswith("1.5x") and rvol(0.69).startswith("light") and rvol(1.0) == "near its average"
    assert reading(one_row(CMF_20=0.1), "Chaikin money flow 20")[1].startswith("positive") and reading(one_row(CMF_20=-0.1), "Chaikin money flow 20")[1].startswith("negative")
    assert "25% of the way" in reading(one_row(RANGE_POS_252=0.25), "52-week range position (0-1)")[1]
    assert reading(one_row(PCT_FROM_HIGH_252=-12.5), "Distance from 52-week high (%)")[1] == "12.5% below the high" and reading(one_row(PCT_FROM_HIGH_252=0.0), "Distance from 52-week high (%)")[1] == "at the high"
    assert reading(one_row(RS_55=3.0), "RS vs benchmark, 55 bars (%)")[1] == "outperforming" and reading(one_row(RS_55=-3.0), "RS vs benchmark, 55 bars (%)")[1] == "underperforming"


def test_bollinger_width_is_compared_with_its_own_past_year():
    """The newest width is the lowest of 300 rising-then-low widths: 'narrow'; the highest: 'wide'; fewer than 60 past values: too little history."""
    idx = pd.bdate_range(end="2026-12-18", periods=300)
    low = pd.DataFrame({"BBB_20_2.0": np.linspace(10, 1, 300)}, index=idx)
    high = pd.DataFrame({"BBB_20_2.0": np.linspace(1, 10, 300)}, index=idx)
    short = pd.DataFrame({"BBB_20_2.0": np.linspace(1, 10, 30)}, index=idx[-30:])
    assert reading(low, "Bollinger width (% of price)")[1].startswith("narrow") and reading(high, "Bollinger width (% of price)")[1].startswith("wide")
    assert reading(short, "Bollinger width (% of price)")[1] == "too little history to compare"


def test_readings_on_real_indicator_output_for_a_steady_climb():
    """A straight 400-bar climb: above every average, Supertrend up, RSI in the overbought zone, 50-day over 200-day; every row has the four fields."""
    b = bars(400)
    r = tv.readings(tv.indicators(b, benchmark_close=b["Close"] * 0.5 + 50)).set_index("indicator")
    assert list(tv.readings(one_row(Close=1.0)).columns) == ["group", "indicator", "value", "reading"]
    assert all(r.loc[f"Close vs SMA {n} (%)", "reading"].startswith("above") for n in (20, 50, 200))
    assert r.loc["Supertrend direction", "reading"].startswith("price above") and "overbought" in r.loc["RSI 14", "reading"]
    assert r.loc["SMA 50 vs SMA 200 (%)", "reading"] == "50-day above 200-day" and r.loc["Mansfield RS 200 (%)", "reading"] != "n/a"


def test_a_short_history_reads_n_a_for_the_long_averages():
    """100 bars: the 200-day average and the 52-week range are n/a while the 20-day average reads."""
    r = tv.readings(tv.indicators(bars(100))).set_index("indicator")
    assert r.loc["Close vs SMA 200 (%)", "reading"] == "n/a" and r.loc["52-week range position (0-1)", "reading"] == "n/a" and r.loc["Close vs SMA 20 (%)", "reading"] != "n/a"


def test_levels_are_sorted_nearest_first_with_the_side_and_distance():
    """Levels around a close of 100: sorted by distance, side above / below, non-positive or missing prices dropped, 52-week range only with 252 bars."""
    b = bars(300).assign(Close=100.0)
    wide = one_row(SMA_20=95.0, PIV_R1=110.0, PIV_S1=0.0, SMA_50=99.0, SWING_HIGH_level=104.0, SWING_LOW_level=float("nan"))
    out = tv.levels(b, wide)
    assert list(out["level"])[:2] == ["SMA 50", "Last swing high"] and list(out["side"][:2]) == ["below", "above"]
    assert out.set_index("level").loc["Pivot R1", "distance_pct"] == pytest.approx(10.0) and "Pivot S1" not in set(out["level"]) and "Last swing low" not in set(out["level"])
    assert out["distance_pct"].abs().is_monotonic_increasing and {"52-week high", "52-week low"} <= set(out["level"])
    assert not {"52-week high", "52-week low"} & set(tv.levels(b.tail(100), wide)["level"])


def test_the_last_swing_level_is_the_last_known_one_not_the_last_bar():
    """A swing level only appears on some bars: the newest non-NaN value is the one used."""
    b = bars(100)
    wide = pd.DataFrame({"SWING_HIGH_level": [120.0, float("nan"), 130.0, float("nan")]}, index=b.index[-4:])
    assert tv.levels(b, wide).set_index("level").loc["Last swing high", "price"] == 130.0


def test_candle_patterns_list_only_the_last_bars_and_only_flags_equal_to_one():
    """Flags on the last five bars are listed with their date and readable name; older flags, zeros and NaN are not."""
    idx = pd.bdate_range(end="2026-12-18", periods=8)
    wide = pd.DataFrame({"CDL_doji": [1, 0, 0, 0, 0, 0, 0, 1.0], "CDL_engulfing_bull": [0, 0, 0, 0, 1, 0, 0, 0.0], "CDL_nr7": [float("nan")] * 8, "RSI_14": [1.0] * 8}, index=idx)
    out = tv.candle_patterns(wide)
    assert sorted(out["pattern"]) == ["doji", "engulfing bull"] and out.set_index("pattern").loc["doji", "date"] == "2026-12-18"
    assert tv.candle_patterns(wide.assign(CDL_doji=0.0, CDL_engulfing_bull=0.0)).empty and list(tv.candle_patterns(wide.iloc[:0]).columns) == ["date", "pattern"]
    assert len(tv.candle_patterns(wide, bars_back=8)) == 3


def test_resample_aggregates_open_high_low_close_volume():
    """A week of five days becomes one bar: first open, max high, min low, last close, summed volume; None leaves the bars alone."""
    idx = pd.bdate_range("2026-12-07", periods=5)
    b = pd.DataFrame({"Open": [1, 2, 3, 4, 5.0], "High": [9, 8, 7, 6, 5.0], "Low": [1, 1, 0.5, 1, 1.0], "Close": [2, 3, 4, 5, 6.0], "Volume": [10, 20, 30, 40, 50.0]}, index=idx)
    w = tv.resample(b, "W-FRI")
    assert len(w) == 1 and w.iloc[0].to_dict() == {"Open": 1.0, "High": 9.0, "Low": 0.5, "Close": 6.0, "Volume": 150.0} and tv.resample(b, None) is b


def test_multi_timeframe_reads_three_timeframes_and_counts_alignment():
    """A long climb is above its 20-bar average on daily, weekly and monthly bars; alignment counts 3 of 3; a short history leaves the monthly row empty and counts 2 of 2."""
    close = 100.0 * 1.002 ** np.arange(1000)          # compounding growth: MACD keeps rising, so its histogram is positive on every timeframe
    idx = pd.bdate_range(end="2026-12-18", periods=1000)
    mtf = tv.multi_timeframe(pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1000.0}, index=idx))
    assert list(mtf.index) == ["Daily", "Weekly", "Monthly"] and (mtf["close_vs_sma20_pct"] > 0).all() and mtf["sma10_above_sma20"].all()
    assert tv.alignment(mtf) == {"above_sma20": 3, "of": 3, "macd_positive": 3, "macd_of": 3, "rsi_above_50": 3, "rsi_of": 3}
    short = tv.multi_timeframe(bars(100))
    assert short.loc["Monthly", "bars"] < 10 and pd.isna(short.loc["Monthly", "close_vs_sma20_pct"]) and tv.alignment(short)["of"] == 2


def test_alignment_counts_only_timeframes_with_a_value():
    """Handmade rows: positive and negative values are split, NaN rows are not counted at all."""
    mtf = pd.DataFrame({"close_vs_sma20_pct": [1.0, -1.0, float("nan")], "macd_hist": [0.5, float("nan"), -0.5], "rsi14": [60.0, 40.0, 50.0]}, index=["Daily", "Weekly", "Monthly"])
    assert tv.alignment(mtf) == {"above_sma20": 1, "of": 2, "macd_positive": 1, "macd_of": 2, "rsi_above_50": 1, "rsi_of": 3}


def test_module_has_no_streamlit_network_or_database_code():
    """The pure module imports no Streamlit, HTTP client or database driver."""
    tree = ast.parse((Path(__file__).resolve().parents[1] / "technical_view.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"streamlit", "requests", "urllib", "psycopg", "app"}


def test_figure_has_candles_averages_volume_and_rsi_and_skips_missing_columns():
    """The figure carries a candlestick, the three averages, two bands, volume and RSI (+ two RSI lines); without those columns only price and volume remain."""
    wide = tv.indicators(bars(400))
    fig = tv.figure(wide, 100)
    names = [t.name for t in fig.data]
    assert names == ["Price", "SMA 20", "SMA 50", "SMA 200", "Bollinger upper", "Bollinger lower", "Volume", "RSI 14"] and len(fig.data[0].x) == 100
    assert len(fig.layout.shapes) == 2
    bare = tv.figure(bars(50), 20)
    assert [t.name for t in bare.data] == ["Price", "Volume"] and len(bare.data[0].x) == 20 and len(tv.figure(bars(50), 3).data[0].x) == 10


# ---- the page -------------------------------------------------------------------------------------------------------------------------
import nse_industry  # noqa: E402

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Technical_Analysis.py"


def fresh_bars(n=400, **kw):
    """Invented bars whose last date is today (so the page's stale check passes)."""
    return bars(n, end=pd.Timestamp.now().normalize().date() if pd.Timestamp.now().weekday() < 5 else (pd.Timestamp.now().normalize() - pd.offsets.BDay(1)).date(), **kw)


def run_page(monkeypatch, auth=True, token="TOK", loader=None, in_window=False):
    """Run the page signed in or out with a patched price loader (no network); `loader(key)` serves bars or raises."""
    import momentum_paper
    import streamlit as st
    import swing_setups
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: in_window)
    calls, built = [], []
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda t, today, days, attempts=2, client=None: (built.append(attempts), lambda key: (calls.append(key), loader(key))[1])[1])
    app = AppTest.from_file(str(PAGE), default_timeout=90)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    out = app.run()
    out.calls, out.built = calls, built
    return out


def test_the_page_signs_in_first_and_has_no_order_or_database_write_code():
    """Gate order as on every page; no app import, orders, HTTP client, direct driver or SQL in the page (corporate actions come through the read-only reader)."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth" and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "psycopg", "SELECT ", "INSERT", "UPDATE ", "DELETE", "import requests"))


def test_signed_out_no_token_and_a_running_scan_each_stop_before_any_price_is_read(monkeypatch):
    """Signed out: authentication error. Signed in without a token: a warning. During the live scan: an info note. None of them reads a price."""
    monkeypatch.setattr("scan_guard.MOST", 0)          # the pages have had their share
    out = run_page(monkeypatch, auth=False, loader=lambda k: fresh_bars())
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title and out.calls == []
    out = run_page(monkeypatch, token="", loader=lambda k: fresh_bars())
    assert any("token is not configured" in w.value for w in out.warning) and out.calls == []
    out = run_page(monkeypatch, in_window=True, loader=lambda k: fresh_bars())
    assert any("their share of prices" in i.value for i in out.info) and out.calls == []


def test_a_stock_shows_its_tabs_the_chart_and_the_readings(monkeypatch):
    """The first NIFTY 500 stock: ten tabs, one chart, the readings table with RSI 14, the benchmark was read too."""
    first = sorted(nse_industry.members())[0]
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    out.selectbox[0].select(first).run()
    assert not out.exception and not out.error and len(out.tabs) == 10 and len(out.get("plotly_chart")) == 1
    assert any("RSI 14" in set(d.value.get("indicator", [])) for d in out.dataframe) and out.metric[0].label == "Last close"
    assert any(k.startswith("NSE_EQ|") for k in out.calls) and "NSE_INDEX|Nifty 50" in out.calls


def test_stocks_beside_each_other(monkeypatch):
    """Nothing more is read before a name is chosen; one that cannot be read is named and the others stay."""
    first, second, third = sorted(nse_industry.members())[:3]
    bad = "NSE_EQ|" + nse_industry.members()[third]["isin"]

    def load(key):
        """One share has no answer."""
        if key == bad:
            raise RuntimeError("secret")
        return fresh_bars()
    out = run_page(monkeypatch, loader=load)
    assert set(out.calls) == {"NSE_INDEX|Nifty 50"} and "NIFTY 50 (index)" not in out.multiselect(key="chart_beside").options and len(out.multiselect(key="chart_beside").options) > 400
    out.multiselect(key="chart_beside").select(second).select(third).run()
    assert not out.exception and any(f"Not read: {third}" in w.value and "secret" not in w.value for w in out.warning) and out.dataframe[-1].value["name"].tolist()[1] == second
    out.selectbox(key="chart_stock").set_value(first).run()
    assert not out.exception and any("Splits could not be checked for" in c.value and first in c.value and second in c.value for c in out.caption)          # no database here: also said for the stock of the page


def test_the_index_reads_only_nifty_and_has_no_swing_setup(monkeypatch):
    """The default instrument is the NIFTY 50 index: only its own key is requested and the swing setup says not applicable."""
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    assert not out.exception and set(out.calls) == {"NSE_INDEX|Nifty 50"} and any("Not applicable to an index" in w.value for w in out.markdown)


def test_a_failed_benchmark_only_hides_relative_strength(monkeypatch):
    """NIFTY's bars failing for a stock: a caption says so and everything else still renders."""
    first = sorted(nse_industry.members())[0]

    def loader(key):
        """Serve the stock, fail the index."""
        if key.startswith("NSE_INDEX"):
            raise RuntimeError("down")
        return fresh_bars()
    out = run_page(monkeypatch, loader=loader)
    out.selectbox[0].select(first).run()
    assert not out.exception and not out.error and any("relative strength is not shown" in c.value for c in out.caption) and len(out.get("plotly_chart")) == 1


def test_a_rejected_token_a_read_failure_and_a_short_history_each_end_the_page_plainly(monkeypatch):
    """PermissionError: token message; other error: its type name; 30 bars: the minimum is named. No traceback in any."""
    def deny(key):
        """Refuse."""
        raise PermissionError("no")

    def broken(key):
        """Fail."""
        raise ConnectionError("down")
    assert any("rejected the server's token" in e.value for e in run_page(monkeypatch, loader=deny).error)
    out = run_page(monkeypatch, loader=broken)
    assert any("ConnectionError" in e.value for e in out.error) and not out.exception
    out = run_page(monkeypatch, loader=lambda k: fresh_bars(30))
    assert any("at least 60" in i.value for i in out.info) and not out.exception


def test_stale_bars_raise_a_warning_but_still_show(monkeypatch):
    """Bars that end a month ago: a stale warning naming the date, and the tabs still render."""
    out = run_page(monkeypatch, loader=lambda k: bars(400, end=(pd.Timestamp.now().normalize() - pd.Timedelta(days=30)).date()))
    assert not out.exception and any("may be suspended" in w.value for w in out.warning) and len(out.tabs) == 10


def test_a_scan_window_that_opens_before_the_benchmark_read_skips_only_the_benchmark(monkeypatch):
    """Window closed at the page's first check, open before the NIFTY request: the stock still shows, NIFTY is not requested and a caption says relative strength is missing."""
    monkeypatch.setattr("scan_guard.MOST", 0)          # the pages have had their share
    import itertools
    import swing_setups
    first = sorted(nse_industry.members())[0]
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    import streamlit as st
    answers = itertools.chain([False] * 4, itertools.repeat(True))      # every check asks twice (now, and now + the lead): page check, then the stock's read; the NIFTY read finds it open
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: next(answers))
    st.cache_data.clear()
    out.calls.clear()
    out.selectbox[0].select(first).run()
    assert not out.exception and not out.error and "NSE_INDEX|Nifty 50" not in out.calls
    assert any("live scan started" in c.value for c in out.caption) and len(out.get("plotly_chart")) == 1


def test_the_timeframe_macd_value_is_the_histogram_not_the_signal_line():
    """A climb then a short dip leaves the MACD signal line positive but the histogram negative: the Daily row must carry the histogram (negative), equal to the library's own column."""
    import indicator_library as il
    close = np.r_[np.linspace(100, 150, 80), np.linspace(150, 143, 6)]
    idx = pd.bdate_range(end="2026-12-18", periods=len(close))
    b = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000.0}, index=idx)
    macd = il.macd(b["Close"])
    assert macd["MACDs_12_26_9"].iloc[-1] > 0 > macd["MACDh_12_26_9"].iloc[-1]
    assert tv.multi_timeframe(b).loc["Daily", "macd_hist"] == pytest.approx(macd["MACDh_12_26_9"].iloc[-1])
    assert tv.alignment(tv.multi_timeframe(b))["macd_positive"] == 0


def test_a_python_bool_is_not_a_number_and_equal_obv_reads_flat():
    """True / False are refused by the number gate (they are flags, not readings); an OBV equal to its 20-bar average is 'flat', not 'falling'."""
    assert tv._num(True) is None and tv._num(False) is None and tv._num(2) == 2.0 and tv._num("3.5") == 3.5 and tv._num(float("inf")) is None
    flat = pd.DataFrame({"OBV": [5.0] * 25}, index=pd.bdate_range(end="2026-12-18", periods=25))
    assert reading(flat, "OBV vs its 20-bar average")[1] == "flat"
    assert reading(flat.assign(OBV=list(range(25))), "OBV vs its 20-bar average")[1] == "rising" and reading(flat.assign(OBV=list(range(25, 0, -1))), "OBV vs its 20-bar average")[1] == "falling"


def test_with_enough_bars_and_a_benchmark_no_reading_is_na_so_every_indicator_name_is_real():
    """500 noisy bars plus a benchmark: all 25 rows have a value and words. A renamed or misspelled indicator column would turn its row into n/a and fail here."""
    rng = np.random.default_rng(5)
    close = 100 * np.cumprod(1 + rng.normal(0.0005, 0.012, 500))
    idx = pd.bdate_range(end="2026-12-18", periods=500)
    b = pd.DataFrame({"Open": close * 0.998, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": rng.integers(100_000, 200_000, 500).astype(float)}, index=idx)
    r = tv.readings(tv.indicators(b, benchmark_close=pd.Series(100 * np.cumprod(1 + rng.normal(0.0003, 0.008, 500)), index=idx)))
    assert len(r) == 25 and (r["reading"] != "n/a").all() and r["value"].notna().all()


def test_duplicate_dates_keep_the_last_row_even_on_a_long_unsorted_frame():
    """300 rows in reverse order plus a second row for the newest date: after sorting, the later-listed duplicate (777) is the one kept, however the sort treats ties."""
    b = bars(300)
    dup = pd.concat([b.iloc[::-1], b.iloc[[299]].assign(Close=777.0)])
    out = tv.clean_bars(dup)
    assert len(out) == 300 and out.index.is_monotonic_increasing and out["Close"].iloc[-1] == 777.0


def test_exactly_sixty_bars_are_enough_and_zero_is_not_above_the_average():
    """60 bars is the minimum that works; a timeframe whose close sits exactly on its 20-bar average is not counted as above it."""
    assert "RSI_14" in tv.indicators(bars(60)).columns
    mtf = pd.DataFrame({"close_vs_sma20_pct": [0.0, 0.5], "macd_hist": [0.0, 0.5], "rsi14": [50.0, 50.1]}, index=["Daily", "Weekly"])
    assert tv.alignment(mtf) == {"above_sma20": 1, "of": 2, "macd_positive": 1, "macd_of": 2, "rsi_above_50": 1, "rsi_of": 2}


def test_the_pivot_is_a_listed_level_and_a_middling_band_width_is_not_narrow():
    """PIV_P appears as 'Pivot'; a Bollinger width at the 40th percentile of its past year reads 'mid-range', not 'narrow' (narrow is the lowest fifth only)."""
    out = tv.levels(bars(300).assign(Close=100.0), one_row(PIV_P=101.0))
    assert "Pivot" in set(out["level"]) and out.set_index("level").loc["Pivot", "distance_pct"] == pytest.approx(1.0)
    idx = pd.bdate_range(end="2026-12-18", periods=300)
    widths = np.r_[np.linspace(1, 10, 299), 4.6]          # newest width is below roughly 40% of the year
    assert reading(pd.DataFrame({"BBB_20_2.0": widths}, index=idx), "Bollinger width (% of price)")[1] == "mid-range for its past year"


def test_the_swing_setup_is_shown_for_a_stock_and_never_for_the_index(monkeypatch):
    """With the setup detector patched to report FORMING: a stock shows the setup table; the index shows 'Not applicable' and no table, whatever the detector says."""
    import swing_setups
    monkeypatch.setattr(swing_setups, "setup_state", lambda bars: {"state": "FORMING", "close": 100.0, "trigger": 101.0, "stop": 95.0, "risk_pct": 5.9})
    first = sorted(nse_industry.members())[0]
    index_run = run_page(monkeypatch, loader=lambda k: fresh_bars())
    assert any("Not applicable to an index" in m.value for m in index_run.markdown) and not any("state" in d.value.columns for d in index_run.dataframe)
    stock_run = run_page(monkeypatch, loader=lambda k: fresh_bars())
    stock_run.selectbox[0].select(first).run()
    assert any("state" in d.value.columns and list(d.value["state"]) == ["FORMING"] for d in stock_run.dataframe)


def test_the_reason_names_the_http_status_and_never_another_errors_message():
    """Our own fixed text is shown, 429 is explained, and any other error gives only its name."""
    import scan_guard as sg
    from daily_candles import HistoryUnavailable
    assert sg.reason(HistoryUnavailable("Historical candle API returned HTTP 503")) == "Historical candle API returned HTTP 503"
    assert sg.reason(HistoryUnavailable("minute candles returned HTTP 429")) == "minute candles returned HTTP 429: too many requests, try again in half an hour"
    assert sg.reason(ConnectionError("https://host/secret")) == "ConnectionError"


def test_scan_guard_blocks_inside_the_lead_and_the_window_and_checks_before_every_attempt(monkeypatch):
    """blocked() asks now and now plus 15 minutes; guarded() checks before each attempt, retries a failure once after a pause, never retries a rejected token, and stops when the window opens between attempts."""
    monkeypatch.setattr("scan_guard.MOST", 0)          # the pages have had their share
    import datetime as dt
    import scan_guard as sg
    import swing_setups
    t0 = dt.datetime(2026, 12, 21, 9, 30, tzinfo=sg.IST)
    opens = dt.datetime(2026, 12, 21, 9, 55, tzinfo=sg.IST)
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: now >= opens)
    assert not sg.blocked(t0 + dt.timedelta(minutes=9)) and sg.blocked(t0 + dt.timedelta(minutes=10)) and sg.blocked(t0 + dt.timedelta(minutes=30))
    pauses, tries = [], []
    monkeypatch.setattr("time.sleep", pauses.append)
    flaky = iter([RuntimeError("x"), "ok"])
    def load(key):
        """Fail once, then serve."""
        tries.append(key)
        item = next(flaky)
        if isinstance(item, Exception):
            raise item
        return item
    assert sg.guarded(load, "K", clock=lambda: t0) == "ok" and tries == ["K", "K"] and pauses == [1.0]
    tries.clear(); pauses.clear()
    def denied(key):
        """Token refused."""
        tries.append(key)
        raise PermissionError("no")
    with pytest.raises(PermissionError):
        sg.guarded(denied, "K", clock=lambda: t0)
    assert tries == ["K"] and pauses == []
    times = iter([t0, opens])
    tries.clear()
    def broken(key):
        """Always fails."""
        tries.append(key)
        raise RuntimeError("down")
    with pytest.raises(sg.ScanWindowOpen):
        sg.guarded(broken, "K", clock=lambda: next(times))
    assert tries == ["K"]
    with pytest.raises(RuntimeError):
        sg.guarded(broken, "K", attempts=2, clock=lambda: t0)


def test_around_a_scan_the_pages_have_a_share_and_no_more(monkeypatch):
    """Fifty-nine reads in ten minutes leave room, the sixtieth fills the share; ten minutes later there is room again. Outside a scan nothing is refused, however much was read."""
    import datetime as dt
    import scan_guard as sg
    import swing_setups
    t0 = dt.datetime(2026, 12, 21, 10, 7, tzinfo=sg.IST)
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: True)
    monkeypatch.setattr(sg, "_reads", type(sg._reads)(maxlen=sg.MOST))
    for n in range(sg.MOST):
        assert not sg.blocked(t0) and sg.guarded(str, "K", clock=lambda: t0) == "K", n
    assert sg.blocked(t0) and not sg.blocked(t0 + sg.SPAN)
    with pytest.raises(sg.ScanWindowOpen):
        sg.guarded(str, "K", clock=lambda: t0)
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: False)
    assert not sg.blocked(t0)


def test_the_page_builds_its_loader_with_one_attempt_and_stops_when_a_window_opens_within_the_lead(monkeypatch):
    """The loader must not retry on its own (the guarded retry does); a scan window opening 10 minutes from now already blocks the page, though in_scan_window(now) itself is False."""
    monkeypatch.setattr("scan_guard.MOST", 0)          # the pages have had their share
    import datetime as dt
    import swing_setups
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    assert out.built and set(out.built) == {1}
    ref = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    st_clear = __import__("streamlit").cache_data.clear
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: now >= ref + dt.timedelta(minutes=10))
    st_clear()
    out.calls.clear()
    out = out.run()
    assert any("their share of prices" in i.value for i in out.info) and out.calls == []


def test_equal_values_are_described_as_equal_not_as_below_or_negative():
    """Close equal to its average, equal averages, equal DI lines, RSI/Stochastic/MFI at 50, CCI at 0, Mansfield at 0 and a level at the close: each says level/at, never 'below' or 'negative'."""
    out = tv.readings(one_row(Close=100.0, SMA_20=100.0, SMA_50=100.0, SMA_200=100.0, DMP_14=20.0, DMN_14=20.0, ADX_14=30.0, RSI_14=50.0, STOCHk_14_3_3=50.0, MFI_14=50.0, CCI_20=0.0, MRS_200=0.0)).set_index("indicator")["reading"]
    assert out["Close vs SMA 20 (%)"] == "level with the 20-day average" and out["SMA 50 vs SMA 200 (%)"] == "50-day level with 200-day"
    assert "+DI level with -DI" in out["ADX 14"]
    assert all(out[n].startswith("at ") for n in ("RSI 14", "Stochastic %K", "MFI 14")) and out["CCI 20"] == "at 0: neither side"
    assert out["Mansfield RS 200 (%)"] == "on its own 200-bar average"
    lv = tv.levels(bars(300).assign(Close=100.0), one_row(PIV_P=100.0)).set_index("level")
    assert lv.loc["Pivot", "side"] == "at" and lv.loc["Pivot", "distance_pct"] == 0.0


def test_the_setup_minimum_matches_the_detector_and_a_sixty_bar_stock_page_does_not_break(monkeypatch):
    """swing_setups answers None at 252 bars and does not at SETUP_MIN_BARS; and a stock with exactly 60 bars renders (no slider with equal bounds) and says setup history is too short."""
    import swing_setups
    b = bars(300)
    assert swing_setups.setup_state(b.tail(tv.SETUP_MIN_BARS - 1)) is None
    monkeypatch.setattr(swing_setups, "features", lambda bars: (_ for _ in ()).throw(RuntimeError("reached the detector")))
    with pytest.raises(RuntimeError, match="reached"):
        swing_setups.setup_state(b.tail(tv.SETUP_MIN_BARS))      # the first length the detector accepts
    monkeypatch.undo()
    first = sorted(nse_industry.members())[0]
    out = run_page(monkeypatch, loader=lambda k: fresh_bars(60))
    out.selectbox[0].select(first).run()
    assert not out.exception and not out.error
    assert any("Too little history for a setup read: 60 daily bars" in m.value for m in out.markdown)


def test_the_regime_reading_names_the_state_counts_recent_stress_days_and_says_when_it_cannot():
    """400 calm days (+/-0.1%) then 100 wild ones (+/-4%): stress now, the last 60 (never more) flagged, near-certain; the mirror image is calm with no stress day in the last 60. 100 closes: no reading."""
    calm, wild = np.tile([0.001, -0.001], 200), np.tile([0.04, -0.04], 50)
    jitter = np.random.default_rng(1)
    def path(*parts):
        """Closes that follow the parts' returns, each scaled a little so no value repeats exactly."""
        r = np.concatenate(parts)
        return pd.Series(100 * np.cumprod(1 + np.concatenate([[0.0], r * jitter.uniform(0.7, 1.3, len(r))])))
    now = tv.regime(path(calm, wild))
    assert now["status"] == "OK" and now["regime"] == "STRESS" and 59 <= now["stress_days_60"] <= 60 and now["probability"] > 0.95 and now["usual_run"] > 5
    then = tv.regime(path(wild, calm))
    assert then["regime"] == "CALM" and then["stress_days_60"] == 0 and then["usual_run"] > 50
    bursts = tv.regime(path(*[part for _ in range(8) for part in (calm[:60], wild[:10])], calm[:20]))        # calm stretches of 60, stress stretches of 10; now calm
    assert bursts["regime"] == "CALM" and 30 < bursts["usual_run"] < 120
    short = tv.regime(path(calm[:99]))
    assert short["status"] == "INSUFFICIENT_HISTORY" and short["regime"] is None and short["stress_days_60"] is None


def stock_page(monkeypatch, rows, loader, listed=()):
    """The page for the first stock with stored corporate actions `rows` (a list, or an exception to raise) and NSE's own rows `listed` (the stock's, unless they name another symbol)."""
    import fundamentals_view
    import production_repository
    first = sorted(nse_industry.members())[0]
    def read(repo):
        """Serve or fail."""
        if isinstance(rows, Exception):
            raise rows
        return [{**r, "isin": nse_industry.members()[first]["isin"] if r.get("isin") is None else r["isin"]} for r in rows]
    monkeypatch.setattr(fundamentals_view, "read_actions", read)
    monkeypatch.setattr(fundamentals_view, "read_ex_dates", lambda repo: [{"symbol": first, "observed_at": 1, **r} for r in listed])
    monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **k: object())
    out = run_page(monkeypatch, loader=loader)
    monkeypatch.setenv("DATABASE_URL", "postgresql://hidden-host/db")
    out.selectbox[0].select(first).run()
    return out


def test_a_bonus_the_price_history_missed_is_corrected_on_the_page_and_said(monkeypatch):
    """Closes halve on the ex-date of a stored 1:1 bonus: a warning names it, the table says MISSED, and the 52-week high level is the corrected one. Another stock's action is ignored."""
    b = fresh_bars(400, step=0.0, start=100.0)
    b.iloc[:-50, :4] *= 2
    day = b.index[-50].date()
    rows = [{"action_type": "Bonus", "ratio": "1:1", "amount": 0, "ex_date": day, "details": []},
            {"action_type": "Dividend", "ratio": None, "amount": 5.0, "ex_date": day, "details": [], "isin": "INE000000000"}]
    out = stock_page(monkeypatch, rows, lambda k: b)
    assert not out.exception and any("had missed Bonus 1:1" in w.value for w in out.warning)
    table = next(d.value for d in out.dataframe if "price_factor" in d.value.columns)
    assert len(table) == 1 and table["check"].iloc[0].startswith("MISSED")
    high = next(d.value for d in out.dataframe if "level" in d.value.columns).set_index("level").loc["52-week high", "price"]
    assert high < 110


def test_a_split_known_only_from_the_exchange_list_is_corrected_once(monkeypatch):
    """The per-stock table never reached this stock: NSE's own row corrects the prices, once, even when the provider's row turns up a day off. Another stock's row changes nothing."""
    b = fresh_bars(400, step=0.0, start=100.0)
    b.iloc[:-50, :4] *= 2
    day = b.index[-50].date()
    late = {"action_type": "Bonus", "ratio": "1:1", "amount": 0, "ex_date": b.index[-49].date(), "details": []}
    out = stock_page(monkeypatch, [late], lambda k: b, [{"ex_date": day, "purpose": "Bonus 1:1"}, {"ex_date": day, "purpose": "Bonus 5:1", "symbol": "OTHER"}])
    table = next(d.value for d in out.dataframe if "price_factor" in d.value.columns)
    assert not out.exception and len(table) == 1 and table["check"].iloc[0].startswith("MISSED")
    assert next(d.value for d in out.dataframe if "level" in d.value.columns).set_index("level").loc["52-week high", "price"] < 110


def test_a_failed_corporate_action_read_leaves_the_page_up_and_shows_no_secret(monkeypatch):
    """The database fails: the tab names the error class only and the chart is still there."""
    out = stock_page(monkeypatch, RuntimeError("hidden-host is down"), lambda k: fresh_bars())
    assert not out.exception and any("could not be checked (RuntimeError)" in i.value for i in out.info) and len(out.get("plotly_chart")) == 1
    assert "hidden" not in " ".join(e.value for kind in (out.info, out.warning, out.error, out.caption, out.markdown) for e in kind)


def test_the_corporate_action_tab_says_when_nothing_is_stored(monkeypatch):
    """No rows for the stock: a plain note, no table."""
    out = stock_page(monkeypatch, [], lambda k: fresh_bars())
    assert any("No corporate action is stored" in i.value for i in out.info) and not any("price_factor" in d.value.columns for d in out.dataframe)


def test_only_a_short_history_is_told_to_bring_more_bars(monkeypatch):
    """100 bars: the regime tab names the minimum. A fit that did not converge on 400 bars does not blame the length."""
    out = run_page(monkeypatch, loader=lambda k: fresh_bars(100))
    assert any("insufficient history). It needs at least 251" in i.value for i in out.info)
    monkeypatch.setattr(tv, "regime", lambda close: {"status": "NOT_CONVERGED"})
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    note = next(i.value for i in out.info if "not converged" in i.value)
    assert "251" not in note and not out.exception


def test_the_average_price_paid_since_a_day_is_weighted_by_volume():
    """Two days since the anchor at typical prices 100 (volume 1) and 110 (volume 3): 107.5. Earlier days play no part; without volume there is no figure. Both ends of the year appear among the levels."""
    b = pd.DataFrame({"High": [900.0, 101, 111], "Low": [900.0, 99, 109], "Close": [900.0, 100, 110], "Volume": [9.0, 1, 3]}, index=pd.bdate_range("2026-12-16", periods=3))
    assert tv.anchored_vwap(b, b.index[1]) == pytest.approx(107.5) and tv.anchored_vwap(b.assign(Volume=0.0), b.index[1]) is None
    year = bars(400)
    names = set(tv.levels(year, tv.indicators(year))["level"])
    assert {"VWAP since the 52-week high", "VWAP since the 52-week low"} <= names


def test_the_regime_tab_reads_the_trendiness_or_says_why_not(monkeypatch):
    """500 bars: a Hurst figure with its words. 100 bars: the reason."""
    assert any("Hurst exponent" in m.value for m in run_page(monkeypatch, loader=lambda k: fresh_bars(500)).markdown)
    assert any("at least 400" in m.value for m in run_page(monkeypatch, loader=lambda k: fresh_bars(100)).markdown)


def test_volume_by_price_is_drawn_with_the_highest_price_on_top(monkeypatch):
    """The chart keeps the order it is given, the first price is the highest, and each label sits on its own axis."""
    import json

    import streamlit as st
    import volume_profile as vp
    minute = pd.DataFrame({"Open": 100.0, "High": [102.0, 110], "Low": [100.0, 108], "Close": [102.0, 110], "Volume": [10.0, 90]}, index=pd.date_range("2026-12-23 09:15", periods=2, freq="min"))
    monkeypatch.setattr(vp, "read", lambda *a, **k: minute)
    drawn, chart = [], st.bar_chart
    monkeypatch.setattr(st, "bar_chart", lambda data, **kw: (drawn.append(data), chart(data, **kw))[1])
    out = run_page(monkeypatch, loader=lambda k: fresh_bars())
    out.selectbox[0].select_index(1).run()
    out.button(key="vp_run").click().run()
    prices = list(drawn[-1].index)
    spec = next(json.loads(e.proto.spec) for tab in out.tabs for e in tab.children.values() if getattr(e, "type", "").endswith("vega_lite_chart"))["encoding"]
    assert not out.exception and prices == sorted(prices, reverse=True) and spec["y"]["sort"] is None and spec["y"]["title"] == "price" and spec["x"]["title"] == "% of shares"


def test_an_index_without_shares_has_no_volume_reading():
    """No volume at all: money flow is not 100 ("overbought"), it is not there; a price that never moved has none either."""
    days = pd.bdate_range("2025-01-01", periods=120)
    close = pd.Series([100.0 + i % 7 for i in range(120)], index=days)
    bars = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 0.0})
    read = tv.readings(tv.indicators(bars)).set_index("indicator")["reading"]
    assert set(read[["MFI 14", "Relative volume 20", "Chaikin money flow 20", "OBV vs its 20-bar average"]]) == {"n/a"} and read["RSI 14"] != "n/a"
    still = bars.assign(Open=100.0, High=100.0, Low=100.0, Close=100.0, Volume=5.0)
    assert tv.readings(tv.indicators(still)).set_index("indicator")["reading"]["MFI 14"] == "n/a"

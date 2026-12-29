"""The moving chart, on invented prices."""
import json

import numpy as np
import pandas as pd
import pytest

import price_picture as pp


def frame(rows) -> pd.DataFrame:
    """Bars from (open, high, low, close) lines."""
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=pd.bdate_range("2026-01-01", periods=len(rows)), dtype=float).assign(Volume=1000.0)


def walk(n: int = 300, seed: int = 3) -> pd.DataFrame:
    """A random walk by the day."""
    rng = np.random.default_rng(seed)
    c = 500 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    o = np.r_[500, c[:-1]] * (1 + rng.normal(0, 0.006, n))
    return frame(np.c_[o, np.maximum(o, c) * 1.004, np.minimum(o, c) * 0.996, c])


def test_an_open_gap_shrinks_and_a_filled_one_goes():
    rows = [(100, 101, 99, 100), (101, 106, 100, 106), (106, 108, 104, 107)]
    assert pp.gaps(frame(rows)) == [{"at": 1, "up": True, "bottom": 101.0, "top": 104.0}]
    assert pp.gaps(frame([*rows, (107, 107, 102, 105)]))[0]["top"] == 102.0
    assert not pp.gaps(frame([*rows, (107, 107, 100.5, 105)]))


def test_a_break_is_seen_only_when_the_top_could_be_known():
    """The top of the third day is known on the fifth: a close above it on the fourth does not count, one on the sixth does."""
    day = [(10, 11, 9, 10), (10, 12, 9.5, 11), (11, 14, 10, 13), (13, 13.5, 11, 12), (12, 13, 11, 12), (12, 16, 12, 15)]
    found = pp.breaks(frame(day))
    assert [(b["at"], b["up"], b["level"], b["since"], b["turns"]) for b in found] == [(5, True, 14.0, 2, False)]


def test_what_was_seen_stays_when_later_days_are_added():
    bars = walk()
    whole, part = pp.breaks(bars), pp.breaks(bars.iloc[:200])
    assert part == [b for b in whole if b["at"] < 200] and pp.sweeps(bars.iloc[:200]) == [s for s in pp.sweeps(bars) if s["at"] < 200]
    assert {b["up"] for b in whole} == {True, False}


def test_a_block_ends_with_a_close_through_it_and_only_the_nearest_are_drawn():
    bars = walk()
    price, close = bars["Close"].iloc[-1], bars["Close"].to_numpy()
    found = pp.blocks(bars, pp.breaks(bars))
    assert found and all(z["bottom"] < z["top"] for z in found)
    assert all((close[z["at"] + 1:] >= z["bottom"]).all() for z in found if z["up"] and z["at"] > 200)
    drawn = pp.zones(bars)
    assert len(drawn["gaps"]) <= pp.MOST_GAPS and len(drawn["blocks"]) <= pp.MOST_BLOCKS
    assert pp.nearest([{"bottom": 1, "top": 2}, {"bottom": price - 1, "top": price + 1}], price, 1)[0]["bottom"] == price - 1
    assert any("Structure" in w for w in pp.words(bars, drawn))


def test_the_page_carries_its_library_and_loads_nothing(monkeypatch):
    bars = walk(60)
    bars.loc[bars.index[5], "Volume"] = np.nan
    text = pp.page(bars)
    assert "TradingView Lightweight Charts" in text and "src=" not in text.split("<body>")[1].split("<script>")[0] and "/*DATA*/" not in text and "attributionLogo:true" in text
    assert len(json.loads(json.dumps(pp.data(bars), allow_nan=False))["candles"]) == 60 and pp.data(bars.iloc[:20])["averages"][-1]["name"] == "20"
    pp.library.cache_clear()
    monkeypatch.setattr(pp, "SHA256", "0" * 64)
    with pytest.raises(ValueError, match="not the file"):
        pp.library()
    pp.library.cache_clear()


def test_rsi_of_a_price_that_only_rises():
    assert pp.rsi(pd.Series(np.arange(1.0, 40.0))).iloc[-1] == 100.0 and pp.rsi(pd.Series(np.arange(1.0, 40.0))).iloc[:13].isna().all()


def test_the_index_begins_at_the_stocks_price_and_the_last_week_and_month_have_their_lines():
    """Scaled to the first shared day, blank before it; the levels are those of the finished week and month; weekly candles have none."""
    days = pd.bdate_range("2026-10-01", "2026-12-16")
    n = np.arange(len(days), dtype=float)
    bars = pd.DataFrame({"Open": 100 + n, "High": 102 + n, "Low": 98 + n, "Close": 101 + n, "Volume": 1.0}, index=days)
    bench = pd.Series(np.arange(len(days)) * 10.0 + 24_000, index=days.tz_localize("Asia/Kolkata")).iloc[3:]
    found = pp.data(bars, bench)
    assert found["index"][0] == {"time": "2026-10-06", "value": 104.0} and len(found["index"]) == len(days) - 3 and found["index"][-1]["value"] == pytest.approx(104.0 * bench.iloc[-1] / bench.iloc[0], abs=0.01)
    levels = {z["name"]: z["price"] for z in found["levels"]}
    week, month = bars.loc["2026-12-07":"2026-12-11"], bars.loc["2026-11"]
    assert levels == {"last week high": week["High"].max(), "last week low": week["Low"].min(), "last month high": month["High"].max(), "last month low": month["Low"].min()}
    assert pp.data(bars)["index"] == [] and pp.data(bars.iloc[::5].iloc[-20:] if len(bars) >= 100 else bars.iloc[::5])["levels"] == []
    early = pp.data(bars, bench.iloc[:-1], pd.Timestamp("2026-12-16").date())
    assert early["index"][-1]["time"] == "2026-12-15"          # yesterday's index is not drawn as today's
    until = bars.loc[:"2026-11-30"]
    for day, week, month in (("2026-12-01", "2026-11-23", "2026-11"), ("2026-11-30", "2026-11-23", "2026-10"), ("2026-12-05", "2026-11-30", "2026-11")):
        seen = {z["name"]: z["price"] for z in pp.data(until, None, pd.Timestamp(day).date())["levels"]}
        asked = until[until.index.to_period("W") == pd.Period(week, freq="W")]
        assert seen["last week high"] == asked["High"].max() and seen["last month low"] == until.loc[month]["Low"].min(), day
    assert "NIFTY beside it" in pp.page(bars, bench) and '"index":[]' in pp.page(bars)

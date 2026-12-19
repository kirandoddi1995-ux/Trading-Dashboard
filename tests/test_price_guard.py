"""price_guard: bad-bar flags, window veto and raw-price back-adjustment on invented bars (no data files)."""
import math

import numpy as np
import pandas as pd
import pytest

import price_guard as pg


def _bars(closes, *, spread=0.01, volume=1000.0):
    """Daily bars whose Open equals the previous Close and whose High/Low sit `spread` around the Close."""
    index = pd.bdate_range("2024-01-01", periods=len(closes))
    close = np.array(closes, dtype=float)
    open_ = np.concatenate([[close[0]], close[:-1]])
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * (1 + spread),
                         "Low": np.minimum(open_, close) * (1 - spread), "Close": close,
                         "Volume": volume, "OI": np.nan}, index=index)


def test_clean_bars_have_no_flags():
    """Ordinary bars raise no flag in any reason column."""
    flags = pg.bar_flags(_bars([100, 101, 99, 103, 102, 105]))
    assert not flags.to_numpy().any()
    assert list(flags.columns) == list(pg.REASONS)


def test_a_wrong_low_is_a_range_flag():
    """A bar with only a wrong Low is flagged RANGE and reason_at names it."""
    bars = _bars([100, 101, 102, 103])
    bars.iloc[2, bars.columns.get_loc("Low")] = 0.05          # Open and Close stay normal
    flags = pg.bar_flags(bars)
    assert flags["RANGE"].tolist() == [False, False, True, False]
    assert pg.reason_at(flags, 2) == "RANGE" and pg.reason_at(flags, 1) is None


def test_open_and_low_both_wrong_is_range_not_a_baseline_entry():
    """The 7 Dec shape: Open = Low = tiny while High is normal still fails (High / Low is huge)."""
    bars = _bars([100, 101, 102])
    bars.iloc[1, [bars.columns.get_loc("Open"), bars.columns.get_loc("Low")]] = 0.01
    assert pg.reason_at(pg.bar_flags(bars), 1) in {"RANGE", "JUMP"}


@pytest.mark.parametrize("last, reason", [(40.0, "JUMP"), (210.0, "JUMP"), (50.0, "RATIO"), (60.0, "RATIO")])
def test_jumps_and_unadjusted_ratios(last, reason):
    """A move of 2x or more either way is a JUMP; a clean 1:1 bonus (x0.5, Open and Close both) is a RATIO."""
    bars = _bars([100, 100, 100, last])
    bars.iloc[3, bars.columns.get_loc("Open")] = last      # gapped to the new level and stayed
    flags = pg.bar_flags(bars)
    assert flags.iloc[3][reason] and pg.reason_at(flags, 3) in pg.REASONS[:4]
    assert not flags.iloc[:3].to_numpy().any()


def test_a_half_price_bonus_is_flagged_even_above_the_jump_line():
    """0.51 is not a 2x move but both Open and Close sit within 3% of the 1:1 bonus ratio."""
    bars = _bars([100, 100, 51, 51.5])
    bars.iloc[2, bars.columns.get_loc("Open")] = 51
    assert pg.bar_flags(bars)["RATIO"].tolist() == [False, False, True, False]


def test_a_normal_big_day_is_not_flagged():
    """A 20% circuit-sized day (x0.8 and x1.2) is real data, not a guard hit."""
    assert not pg.bar_flags(_bars([100, 120, 96, 110])).to_numpy().any()


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_prices_are_flagged_and_do_not_poison_the_next_bar(bad):
    """Zero, negative, NaN and inf are INVALID; the bar after one is not judged against it."""
    bars = _bars([100, 101, 102, 103, 104])
    bars.iloc[2, bars.columns.get_loc("Close")] = bad
    flags = pg.bar_flags(bars)
    assert flags["INVALID"].tolist() == [False, False, True, False, False]
    assert not flags.iloc[3:][["JUMP", "RATIO"]].to_numpy().any()      # no comparison with an invalid previous Close


def test_first_suspect_windows_and_lookback():
    """The window is first-lookback..last, clipped to the frame; empty or inverted windows are no hit."""
    bars = _bars([100] * 12)
    bars.iloc[6, bars.columns.get_loc("Low")] = 0.01
    assert pg.first_suspect(bars, 0, 5) is None
    assert pg.first_suspect(bars, 0, 6) == (6, "RANGE")
    assert pg.first_suspect(bars, 7, 11) is None
    assert pg.first_suspect(bars, 7, 11, lookback=1) == (6, "RANGE")        # the lookback reaches back one bar
    assert pg.first_suspect(bars, 7, 11, lookback=0) is None
    # clipped to the frame; an empty or inverted window is no hit
    assert pg.first_suspect(bars, 0, 999) == (6, "RANGE")
    assert pg.first_suspect(bars, 9, 3) is None
    assert pg.first_suspect(bars.iloc[0:0], 0, 3) is None


def test_slice_evaluation_equals_precomputed_flags():
    """Passing flags and evaluating only the needed slice give the same answer, including the first bar of the slice."""
    rng = np.random.default_rng(3)
    closes = 100 * np.cumprod(1 + rng.normal(0, 0.01, 80))
    bars = _bars(list(closes))
    bars.iloc[40, bars.columns.get_loc("Close")] = bars["Close"].iloc[39] * 2.5
    flags = pg.bar_flags(bars)
    for first, last, look in [(0, 79, 0), (35, 45, 0), (41, 60, 2), (41, 60, 0), (40, 40, 0)]:
        assert pg.first_suspect(bars, first, last, lookback=look) == pg.first_suspect(bars, first, last, lookback=look, flags=flags)


@pytest.mark.parametrize("kind, kw, want", [
    ("BONUS", {"a": 1, "b": 1}, 0.5), ("bonus", {"a": 1, "b": 2}, 2 / 3), ("BONUS", {"a": 2, "b": 3}, 0.6),
    ("SPLIT", {"old_fv": 10, "new_fv": 2}, 0.2), ("SPLIT", {"old_fv": 10, "new_fv": 5}, 0.5),
    ("CONSOLIDATION", {"old_fv": 1, "new_fv": 10}, 10.0)])
def test_adjustment_factors(kind, kw, want):
    """Bonus, split and consolidation factors come out as documented."""
    assert pg.adjustment_factor(kind, **kw) == pytest.approx(want)


@pytest.mark.parametrize("kind, kw", [
    ("BONUS", {}), ("BONUS", {"a": 0, "b": 1}), ("BONUS", {"a": 1, "b": -1}), ("SPLIT", {"old_fv": 0, "new_fv": 2}),
    ("SPLIT", {"old_fv": 10}), ("SPLIT", {"old_fv": 10, "new_fv": 0}), ("SPLIT", {"old_fv": 10, "new_fv": float("nan")}),
    ("DIVIDEND", {"a": 1, "b": 1}), ("", {})])
def test_bad_actions_raise_never_guess(kind, kw):
    with pytest.raises(ValueError):
        pg.adjustment_factor(kind, **kw)


def test_back_adjust_moves_only_bars_before_the_ex_date_and_divides_volume():
    """Bars before the ex-date are scaled, volume is divided, the input is untouched and the result is clean."""
    bars = _bars([100, 100, 100, 50, 50, 50])                     # raw: a 1:1 bonus on bar 3
    bars.iloc[3, [bars.columns.get_loc(c) for c in ("Open", "High", "Low")]] = [50, 50.5, 49.5]   # opens at the new level
    ex = bars.index[3]
    fixed = pg.back_adjust(bars, [{"ex_date": ex, "kind": "BONUS", "a": 1, "b": 1}])
    assert fixed["Close"].tolist() == [50, 50, 50, 50, 50, 50]
    assert fixed["Volume"].tolist() == [2000, 2000, 2000, 1000, 1000, 1000]
    assert bars["Close"].tolist()[:3] == [100, 100, 100]           # the input is not mutated
    assert not pg.bar_flags(fixed).to_numpy().any()
    assert pg.bar_flags(bars)["RATIO"].any()                       # and the raw series did trip the guard


def test_back_adjust_compounds_actions_and_accepts_a_ready_factor():
    """Two actions compound; a ready factor works like a named action."""
    bars = _bars([400, 400, 200, 40, 40])
    actions = [{"ex_date": bars.index[2], "factor": 0.5}, {"ex_date": bars.index[3], "kind": "SPLIT", "old_fv": 10, "new_fv": 2}]
    out = pg.back_adjust(bars, actions)
    assert out["Close"].tolist() == pytest.approx([40, 40, 40, 40, 40])
    assert out["Volume"].tolist() == pytest.approx([10000, 10000, 5000, 1000, 1000])


def test_back_adjust_ex_date_forms_and_errors():
    """Ex-date may be a Timestamp, date, string or tz-aware; a missing or bad action raises."""
    bars = _bars([10, 10, 5])
    day = bars.index[2]
    for ex in (day, day.date(), str(day.date()), day.tz_localize("Asia/Kolkata")):
        assert pg.back_adjust(bars, [{"ex_date": ex, "factor": 0.5}])["Close"].tolist() == [5, 5, 5]
    assert pg.back_adjust(bars, [])["Close"].tolist() == [10, 10, 5]
    for bad in ({"factor": 0.5}, {"ex_date": None, "factor": 0.5}, {"ex_date": "not a date", "factor": 0.5},
                {"ex_date": day, "factor": 0}, {"ex_date": day, "factor": float("inf")}, {"ex_date": day}, "text"):
        with pytest.raises(ValueError):
            pg.back_adjust(bars, [bad])


def test_back_adjust_handles_tz_aware_bars():
    """tz-aware bar indexes adjust the same as naive ones."""
    bars = _bars([10, 10, 5])
    bars.index = bars.index.tz_localize("Asia/Kolkata")
    assert pg.back_adjust(bars, [{"ex_date": bars.index[2], "factor": 0.5}])["Close"].tolist() == [5, 5, 5]


def test_summarise_vetoes_counts_in_reason_order():
    """Counts per reason, in REASONS order, omitting absent reasons; all KNOWN_RATIOS are usable."""
    assert pg.summarise_vetoes(["JUMP", "RANGE", "JUMP"]) == {"RANGE": 1, "JUMP": 2}
    assert list(pg.summarise_vetoes(["RATIO", "INVALID"])) == ["INVALID", "RATIO"]
    assert pg.summarise_vetoes([]) == {}
    assert all(math.isfinite(r) and r > 0 for r in pg.KNOWN_RATIOS)


def _col(bars, name):
    return pg.bar_flags(bars)[name].tolist()


def test_range_line_is_two_times():
    """A wide-but-real bar (High/Low 1.9) passes; 3x fails, with Open and Close both normal."""
    for low, expect in ((52.5, False), (33.0, True)):
        bars = _bars([100, 100, 100], spread=0.0)
        bars.iloc[1, bars.columns.get_loc("Low")] = low
        assert _col(bars, "RANGE")[1] == expect


@pytest.mark.parametrize("column, value, expect", [
    ("Open", 250.0, True), ("Open", 199.0, False), ("Open", 40.0, True), ("Open", 51.0, False),
    ("Close", 250.0, True), ("Close", 199.0, False), ("Close", 40.0, True), ("Close", 51.0, False)])
def test_jump_each_side_and_each_price(column, value, expect):
    """Open and Close are each checked, in both directions; the line is 2x (and 1/2x) of the previous Close."""
    bars = _bars([100, 100, 100], spread=0.0)
    row = bars.index[1]
    bars.loc[row, column] = value
    bars.loc[row, "High"] = max(100.0, value)
    bars.loc[row, "Low"] = min(100.0, value)
    assert _col(bars, "JUMP")[1] == expect


def test_ratio_needs_both_open_and_close_and_is_relative():
    """RATIO needs Open and Close both near a ratio; the tolerance is relative (10.2x hits, 10.4x does not)."""
    bars = _bars([100, 100, 100], spread=0.0)
    row = bars.index[1]
    only_open = bars.copy()
    only_open.loc[row, ["Open", "High", "Low"]] = [50.0, 100.0, 50.0]
    assert not _col(only_open, "RATIO")[1]
    only_close = bars.copy()
    only_close.loc[row, ["Close", "High", "Low"]] = [50.0, 100.0, 50.0]
    assert not _col(only_close, "RATIO")[1]
    big = bars.copy()                                           # 10.2x: 2% off the 10:1 consolidation, still a hit
    big.loc[row, ["Open", "High", "Low", "Close"]] = 1020.0
    assert _col(big, "RATIO")[1]
    off = bars.copy()                                           # 4% off any known ratio is a real move, not a hit
    off.loc[row, ["Open", "High", "Low", "Close"]] = 1040.0
    assert not _col(off, "RATIO")[1]


def test_first_suspect_lookback_longer_than_the_start_is_clipped():
    """A lookback past the first bar is clipped to 0, not wrapped to the end of the frame."""
    bars = _bars([100] * 12)
    bars.iloc[11, bars.columns.get_loc("Low")] = 0.01
    assert pg.first_suspect(bars, 2, 5, lookback=10) is None


def test_summarise_vetoes_follows_reason_order_not_alphabet():
    """Report keys follow REASONS order."""
    assert list(pg.summarise_vetoes(["RATIO", "RANGE", "JUMP", "INVALID"])) == list(pg.REASONS)


def test_ratio_needs_one_common_ratio_not_two_different_ones():
    """Open at 0.667x and Close at 0.6x of the previous Close each sit near a known ratio, but not the same one."""
    bars = _bars([100, 100, 100], spread=0.0)
    row = bars.index[1]
    bars.loc[row, ["Open", "High", "Low", "Close"]] = [66.7, 66.7, 60.0, 60.0]
    assert not _col(bars, "RATIO")[1]
    bars.loc[row, ["Open", "High", "Low", "Close"]] = [66.7, 66.7, 66.0, 66.0]      # both near 2:3 bonus
    assert _col(bars, "RATIO")[1]

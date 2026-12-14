"""Tests for the rule-based regime label (synthetic series only)."""
import math

import numpy as np
import pytest

from regime_context import PCT_WINDOW, RegimeError, regime_label


def _walk(days, drift, wiggle, start=100.0):
    """Closes with a steady daily drift and an alternating wiggle (gives the realised volatility a known level)."""
    return [start * math.exp(drift * i + (wiggle if i % 2 else -wiggle)) for i in range(days)]


def test_steady_rise_is_bull_steady_fall_is_bear_flat_is_sideways():
    """The trend state follows the close vs its 50-day average and that average vs 20 sessions earlier."""
    assert regime_label(_walk(300, 0.002, 0.001))["trend"] == "BULL"
    assert regime_label(_walk(300, -0.002, 0.001))["trend"] == "BEAR"
    assert regime_label(_walk(300, 0.0, 0.001))["trend"] == "SIDEWAYS"


def test_calm_then_wild_realised_vol_is_high_and_wild_then_calm_is_low():
    """Realised volatility is ranked against the previous 252 sessions' own levels."""
    calm_then_wild = _walk(280, 0.001, 0.001) + _walk(30, 0.001, 0.03, start=140.0)
    wild_then_calm = _walk(280, 0.001, 0.03) + _walk(30, 0.001, 0.001, start=140.0)
    hi, lo = regime_label(calm_then_wild), regime_label(wild_then_calm)
    assert (hi["vol"], hi["vol_source"], hi["status"]) == ("HIGH", "REALISED", "OK") and hi["label"].endswith("_HIGH")
    assert lo["vol"] == "LOW" and 0 <= lo["vol_percentile"] < 1 / 3


def test_vix_is_used_when_given_and_overrides_realised_vol():
    """With India VIX supplied the volatility state comes from it, even if the index itself is calm."""
    closes = _walk(300, 0.001, 0.001)
    vix = [12.0] * 280 + [30.0] * 20
    out = regime_label(closes, vix)
    assert (out["vol_source"], out["vol"]) == ("VIX", "HIGH") and out["vol_percentile"] == pytest.approx(242.5 / 252)


def test_tercile_edges():
    """A level equal to the top third's edge counts HIGH; one just below stays MID; the very lowest is LOW."""
    history = list(np.linspace(10, 30, PCT_WINDOW))
    closes = _walk(300, 0.001, 0.001)
    mid = lambda i: (history[i] + history[i + 1]) / 2  # a level between two history values: no ties
    edge = PCT_WINDOW * 2 // 3  # 168 of 252 values below = exactly two thirds
    assert regime_label(closes, history + [mid(edge - 2)])["vol"] == "MID"      # 167 below
    assert regime_label(closes, history + [mid(edge - 1)])["vol"] == "HIGH"     # 168 below
    assert regime_label(closes, history + [1.0])["vol"] == "LOW"


def test_short_history_reports_insufficient_not_a_guess():
    """Too few sessions for the trend or for the percentile window gives no label."""
    short = regime_label(_walk(60, 0.001, 0.001))
    assert short["status"] == "INSUFFICIENT_HISTORY" and short["label"] is None and short["trend"] is None
    no_vol = regime_label(_walk(120, 0.001, 0.001))
    assert no_vol["trend"] is not None and no_vol["vol"] is None and no_vol["status"] == "INSUFFICIENT_HISTORY"


@pytest.mark.parametrize("bad", [[1.0, float("nan")], [1.0, 0.0], [1.0, -2.0], [1.0, float("inf")], [True, 2.0], ["a", 2.0], [[1.0], [2.0]], [None, 2.0]])
def test_malformed_series_raise_without_echoing_values(bad):
    """NaN, inf, zero, negative, boolean and non-numeric inputs are refused with a digit-free message."""
    with pytest.raises(RegimeError) as err:
        regime_label(bad)
    assert not any(ch.isdigit() for ch in str(err.value))
    with pytest.raises(RegimeError):
        regime_label(_walk(300, 0.001, 0.001), bad)


def test_inputs_are_not_modified_and_result_is_deterministic():
    """The same inputs give the same label and the lists are left as given."""
    closes, vix = _walk(300, 0.001, 0.001), [15.0] * 300
    before = (list(closes), list(vix))
    assert regime_label(closes, vix) == regime_label(closes, vix) and (closes, vix) == before


def test_ties_count_half_and_a_flat_history_gives_no_volatility_state():
    """A level equal to every previous value ranks 0.5 only when the history has spread; a flat or stale history gives no state."""
    closes = _walk(300, 0.001, 0.001)
    spread = [10.0] * 126 + [20.0] * 126
    assert regime_label(closes, spread + [10.0])["vol_percentile"] == pytest.approx(63 / 252)   # 0 below + half of 126 equal
    flat = regime_label(closes, [15.0] * (PCT_WINDOW + 1))
    assert flat["vol"] is None and flat["vol_percentile"] is None and flat["status"] == "INSUFFICIENT_HISTORY"
    frozen_index = regime_label([100.0] * 320)
    assert frozen_index["vol"] is None and frozen_index["label"] is None


def test_vix_dated_differently_from_the_closes_is_misaligned():
    """When VIX is used, its last date must equal the last close's date; undated use (both None) is allowed."""
    closes, vix = _walk(300, 0.001, 0.001), [12.0] * 280 + [30.0] * 20
    assert regime_label(closes, vix, asof="2026-12-12", vix_asof="2026-12-12")["status"] == "OK"
    off = regime_label(closes, vix, asof="2026-12-12", vix_asof="2026-12-11")
    assert off["status"] == "MISALIGNED" and off["label"] is None
    assert regime_label(closes, vix)["status"] == "OK"
    assert regime_label(closes, asof="2026-12-12", vix_asof="2026-12-11")["status"] == "OK"   # realised vol: dates not compared


def test_iterators_work_and_odd_numbers_and_strings_are_refused():
    """Generators are read once and fully; huge ints, numeric strings and numpy booleans raise RegimeError."""
    closes = _walk(300, 0.001, 0.001)
    assert regime_label(iter(closes)) == regime_label(closes)
    for bad in ([10 ** 400, 1.0], ["1", "2"], [np.bool_(True), 2.0], [b"1"]):
        with pytest.raises(RegimeError):
            regime_label(bad)


def test_a_close_equal_to_its_average_or_a_mixed_signal_is_sideways():
    """BULL/BEAR need both conditions strictly; a close on its average, or price and average disagreeing, is SIDEWAYS."""
    assert regime_label([1.0] * 20 + [3.0] * 50)["trend"] == "SIDEWAYS"   # close == 50-day average, average rising
    assert regime_label([5.0] * 20 + [3.0] * 50)["trend"] == "SIDEWAYS"   # close == 50-day average, average falling
    rising_then_dip = [100 + i for i in range(69)] + [20.0]               # average still rising, close far below it
    assert regime_label(rising_then_dip)["trend"] == "SIDEWAYS"
    falling_then_pop = [200 - i for i in range(69)] + [900.0]             # average still falling, close far above it
    assert regime_label(falling_then_pop)["trend"] == "SIDEWAYS"


def test_exact_one_third_is_mid_and_lowest_level_has_percentile_zero():
    """84 of 252 previous values at or below is exactly one third (MID); a level under all of them ranks 0.0, not counting itself."""
    history = list(np.linspace(10, 30, PCT_WINDOW))
    closes = _walk(300, 0.001, 0.001)
    assert regime_label(closes, history + [(history[83] + history[84]) / 2])["vol"] == "MID"   # 84 below = one third
    assert regime_label(closes, history + [(history[82] + history[83]) / 2])["vol"] == "LOW"   # 83 below
    low = regime_label(closes, history + [1.0])
    assert low["vol_percentile"] == 0.0 and low["vol"] == "LOW"


def test_exact_window_edges_give_no_label():
    """252 volatility values are not enough (need 252 previous plus today); 20 closes are too few for realised volatility."""
    closes = _walk(300, 0.001, 0.001)
    ramp = list(np.linspace(10, 30, PCT_WINDOW + 1))
    assert regime_label(closes, ramp[:PCT_WINDOW])["vol"] is None
    assert regime_label(closes, ramp)["vol"] == "HIGH"
    assert regime_label(_walk(20, 0.001, 0.001))["status"] == "INSUFFICIENT_HISTORY"
    assert regime_label(_walk(PCT_WINDOW + 20, 0.001, 0.001))["vol"] is None      # 272 closes = 252 returns windows: still one short
    assert regime_label(_walk(PCT_WINDOW + 21, 0.001, 0.001))["vol"] is not None


def test_equal_averages_with_a_low_close_is_sideways_not_bear():
    """BEAR needs the 50-day average strictly below its value 20 sessions earlier; equal averages give SIDEWAYS."""
    closes = [12.0] * 20 + [10.0] * 30 + [12.0] * 18 + [19.0] + [5.0]
    assert regime_label(closes)["trend"] == "SIDEWAYS"

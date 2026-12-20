"""exit_engine: ratcheting stop, gap fills, partial, time stop and refusals (invented bars)."""
import pandas as pd
import pytest

import exit_engine as ee


def bars(*rows):
    """Rows of (Open, High, Low, Close, ATR)."""
    return pd.DataFrame(rows, columns=list(ee.NEEDED))


def test_plain_stop_fills_at_the_stop_and_a_gap_fills_at_the_open():
    """A touch fills at the stop; a bar that opens below the stop fills at its open and says so."""
    hit = ee.simulate_long(bars((99, 100, 94, 96, 2)), 100, 95)
    assert (hit["exit_price"], hit["r_multiple"], hit["reason"], hit["bars_held"]) == (95, -1.0, "STOP", 1)
    gap = ee.simulate_long(bars((90, 92, 89, 91, 2)), 100, 95)
    assert (gap["exit_price"], gap["r_multiple"], gap["reason"]) == (90, -2.0, "GAP_STOP")


def test_break_even_lifts_the_stop_to_entry_plus_cost_and_the_next_bar_uses_it():
    """After +1R the stop is entry (here plus a 1% cost), and it only acts from the NEXT bar (no look-ahead)."""
    run = bars((100, 106, 100, 105, 4), (101, 102, 99.5, 100, 4))
    assert ee.simulate_long(run, 100, 95)["exit_price"] == 100
    assert ee.simulate_long(run, 100, 95, ee.ExitRules(cost_pct=0.01))["exit_price"] == 101


def test_stop_ratchets_up_only_and_uses_the_atr_known_before_the_bar():
    """+2R books half at the target; a later huge ATR must not pull the stop down; the exit is at the stop set earlier."""
    run = bars((100, 110, 100, 109, 1), (108, 109, 107.5, 108, 50), (108, 108, 106.9, 107, 50))
    out = ee.simulate_long(run, 100, 95)
    assert out["partial_booked"] and out["reason"] == "STOP" and out["bars_held"] == 3
    assert out["exit_price"] == pytest.approx(0.5 * 110 + 0.5 * 107) and out["r_multiple"] == pytest.approx(1.7)


def test_stop_and_target_in_one_bar_counts_as_the_stop():
    """Intrabar order is unknown, so the worst case is taken and no partial is booked."""
    out = ee.simulate_long(bars((100, 111, 94, 100, 2)), 100, 95)
    assert out["reason"] == "STOP" and not out["partial_booked"] and out["r_multiple"] == -1.0


def test_tight_trail_after_three_r_beats_the_wide_chandelier():
    """At +3R the stop is high minus 0.75 ATR, so a modest pullback exits with most of the gain."""
    run = bars((100, 115, 100, 114, 4), (114, 114.5, 111, 112, 4))
    wide = ee.simulate_long(run, 100, 95, ee.ExitRules(tight_r=99, lock_r=98, breakeven_r=97))
    tight = ee.simulate_long(run, 100, 95)
    assert tight["reason"] == "STOP" and tight["exit_price"] == pytest.approx(0.5 * 110 + 0.5 * 112) and wide["reason"] == "OPEN"


def test_time_stop_exits_flat_trades_at_the_close_and_open_trades_are_marked_to_the_last_close():
    """Three flat bars with the best profit under 0.5R exit at the third close; with no rule the position stays open."""
    flat = bars(*[(100, 101, 99, 100, 1)] * 3)
    out = ee.simulate_long(flat, 100, 90, ee.ExitRules(time_stop_bars=3))
    assert (out["reason"], out["bars_held"], out["r_multiple"]) == ("TIME", 3, 0.0)
    assert ee.simulate_long(flat, 100, 90)["reason"] == "OPEN"


def test_compare_runs_each_variant_on_the_same_trade():
    """Same bars, several rule sets, results keyed by the caller's names."""
    run = bars((100, 106, 100, 105, 4), (101, 102, 99.5, 100, 4))
    out = ee.compare(run, 100, 95, {"flat": ee.ExitRules(), "cost": ee.ExitRules(cost_pct=0.01)})
    assert set(out) == {"flat", "cost"} and out["cost"]["exit_price"] > out["flat"]["exit_price"]


@pytest.mark.parametrize("make", [
    lambda: (bars(), 100, 95),
    lambda: (pd.DataFrame({"Open": [1]}), 100, 95),
    lambda: (bars((100, 101, 99, float("nan"), 1)), 100, 95),
    lambda: (bars((100, 101, 99, 100, 0)), 100, 95),
    lambda: (bars((100, 101, 99, 100, float("inf"))), 100, 95),
    lambda: (bars((100, 98, 99, 100, 1)), 100, 95),
    lambda: (bars((100, 101, 102, 100, 1)), 100, 95),
    lambda: (bars((100, 101, 99, 100, 1)), 100, 100),
    lambda: (bars((100, 101, 99, 100, 1)), 100, 0),
    lambda: (bars((100, 101, 99, 100, 1)), float("nan"), 95),
    lambda: ("not a frame", 100, 95),
])
def test_bad_input_raises_instead_of_being_skipped(make):
    """Nothing is skipped silently: a bad bar, price or stop is a ValueError."""
    with pytest.raises(ValueError):
        ee.simulate_long(*make())


@pytest.mark.parametrize("kwargs", [{"chandelier_mult": 0}, {"partial_frac": 1.0}, {"breakeven_r": 3.0}, {"cost_pct": 0.5}, {"cost_pct": float("nan")}, {"time_stop_bars": 0}, {"time_stop_bars": float("nan")}, {"time_stop_bars": 2.5}, {"time_stop_bars": True}, {"time_stop_bars": 3, "time_stop_min_r": float("nan")}])
def test_bad_rules_are_refused(kwargs):
    """Rule constants are validated when the rules are made."""
    with pytest.raises(ValueError):
        ee.ExitRules(**kwargs)


def test_each_bar_check_catches_its_own_fault():
    """High below the bar's own close, and Low above its own open, are each refused on their own."""
    for row in ((100, 99, 98, 100, 1), (100, 101, 101, 100, 1)):
        with pytest.raises(ValueError, match="High below"):
            ee.simulate_long(bars(row), 100, 95)


def test_a_nan_rule_value_is_refused():
    """NaN passes a plain `<= 0` test, so it needs its own check."""
    with pytest.raises(ValueError):
        ee.ExitRules(chandelier_mult=float("nan"))


def test_ladder_edges_equal_levels_are_refused():
    """Break-even equal to lock would make two rungs the same level."""
    with pytest.raises(ValueError):
        ee.ExitRules(breakeven_r=2.0, lock_r=2.0)


def test_touching_the_stop_exactly_counts_and_opening_on_it_is_not_a_gap():
    """Low equal to the stop is a hit; an open equal to the stop fills at the stop and is a plain STOP."""
    assert ee.simulate_long(bars((99, 100, 95, 97, 2)), 100, 95)["reason"] == "STOP"
    assert ee.simulate_long(bars((95, 96, 94, 95, 2)), 100, 95)["reason"] == "STOP"


def test_the_partial_is_booked_once_and_a_gap_up_books_at_the_open():
    """Two bars above the target book half once; opening at 112 above a 110 target books at 112."""
    run = bars((112, 113, 111, 112, 1), (112, 114, 111, 113, 1))
    out = ee.simulate_long(run, 100, 95)
    assert out["exit_price"] == pytest.approx(0.5 * 112 + 0.5 * 113) and out["reason"] == "OPEN"


def test_open_position_is_marked_to_the_last_close_not_the_first():
    """Mark-to-market uses the final bar."""
    out = ee.simulate_long(bars((100, 101, 99, 100, 1), (100, 102, 99, 101.5, 1)), 100, 90)
    assert out["exit_price"] == 101.5 and out["r_multiple"] == pytest.approx(0.15)


def test_the_time_stop_only_applies_to_trades_that_have_not_worked():
    """A trade already above 0.5R at the time-stop bar is kept."""
    run = bars(*[(100, 106, 99.5, 104, 5)] * 3)
    assert ee.simulate_long(run, 100, 90, ee.ExitRules(time_stop_bars=3))["reason"] == "OPEN"


def test_break_even_arms_at_exactly_one_r():
    """+1R exactly (high 105 on a 5 risk) already lifts the stop to entry."""
    run = bars((100, 105, 100, 104, 40), (101, 102, 99, 99.9, 40))
    assert ee.simulate_long(run, 100, 95)["exit_price"] == 100


def test_lock_rung_holds_entry_plus_risk_after_two_r_even_with_a_wide_atr():
    """After +2R the stop is at least entry plus risk (105), not the 80 the wide Chandelier would give."""
    run = bars((100, 110, 100, 109, 10), (108, 108, 104, 105, 10))
    out = ee.simulate_long(run, 100, 95)
    assert out["reason"] == "STOP" and out["exit_price"] == pytest.approx(0.5 * 110 + 0.5 * 105)

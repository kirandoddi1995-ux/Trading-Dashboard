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


def test_a_quick_profit_sells_everything_only_inside_its_window():
    """2R (110) reached on day 2 of a 3-day window: all sold at 110. Opening above it sells at the open. On day 4 the window is shut. A bar that also touches the stop counts as the stop."""
    rules = ee.ExitRules(fast_r=2.0, fast_bars=3)
    quiet, spike = (100, 101, 99, 100, 5), (100, 111, 99, 108, 5)
    out = ee.simulate_long(bars(quiet, spike), 100, 95, rules)
    assert (out["exit_price"], out["reason"], out["bars_held"], out["partial_booked"]) == (110, "QUICK_PROFIT", 2, False)
    assert ee.simulate_long(bars((112, 113, 111, 112, 5)), 100, 95, rules)["exit_price"] == 112
    assert ee.simulate_long(bars(quiet, quiet, spike), 100, 95, rules)["reason"] == "QUICK_PROFIT"
    assert ee.simulate_long(bars(quiet, quiet, quiet, spike), 100, 95, rules)["reason"] == "OPEN"
    assert ee.simulate_long(bars((100, 111, 94, 100, 5)), 100, 95, rules)["reason"] == "STOP"


def test_a_closing_stop_ignores_a_wick_but_not_a_close_or_a_crash():
    """Stop 95, hard stop 1.5R = 92.5. A wick to 94 that closes at 97 holds. A close at 95 sells at 95; at 93.5 sells at 93.5. A fall to 92 sells at 92.5, an open at 90 at 90."""
    rules = ee.ExitRules(hard_mult=1.5)
    assert ee.simulate_long(bars((99, 100, 94, 97, 5)), 100, 95, rules)["reason"] == "OPEN"
    for close in (95, 93.5):
        out = ee.simulate_long(bars((99, 100, 93, close, 5)), 100, 95, rules)
        assert (out["exit_price"], out["reason"]) == (close, "CLOSED_BELOW_STOP")
    assert ee.simulate_long(bars((99, 100, 92, 97, 5)), 100, 95, rules)["exit_price"] == 92.5
    between = ee.simulate_long(bars((94, 97, 92, 96, 5)), 100, 95, rules)
    assert (between["exit_price"], between["reason"]) == (92.5, "STOP")          # opened under the soft stop but above the hard one: no gap
    gap = ee.simulate_long(bars((90, 97, 89, 96, 5)), 100, 95, rules)
    assert (gap["exit_price"], gap["reason"]) == (90, "GAP_STOP")


def test_the_average_exit_waits_for_one_r_and_a_close_below():
    """Before +1R a close below the average does nothing. After it (high 106), a close at 103 under an average of 104 ends the trade at 103; a close on the average does not."""
    never = dict(chandelier_mult=1e6, breakeven_r=1.0, lock_r=1e6, tight_r=2e6, partial_r=1e6)
    rules = ee.ExitRules(average_exit=True, **never)
    def held(*rows):
        """Bars with an average."""
        return pd.DataFrame(rows, columns=[*ee.NEEDED, "AVERAGE"])
    assert ee.simulate_long(held((100, 102, 99, 100, 5, 104)), 100, 95, rules)["reason"] == "OPEN"
    out = ee.simulate_long(held((100, 106, 100, 105, 5, 104), (105, 105, 102, 103, 5, 104)), 100, 95, rules)
    assert (out["exit_price"], out["reason"], out["bars_held"]) == (103, "CLOSED_BELOW_AVERAGE", 2)
    assert ee.simulate_long(held((100, 106, 100, 105, 5, 104), (105, 105, 102, 104, 5, 104)), 100, 95, rules)["reason"] == "OPEN"
    with pytest.raises(ValueError, match="AVERAGE"):
        ee.simulate_long(bars((100, 106, 100, 105, 5)), 100, 95, rules)
    with pytest.raises(ValueError, match="missing"):
        ee.simulate_long(held((100, 106, 100, 105, 5, float("nan"))), 100, 95, rules)


def test_impossible_new_rules_are_refused():
    """A zero quick target, a zero or half-day window, a hard stop that is not lower than the soft one."""
    for bad in (dict(fast_r=0), dict(fast_r=float("nan")), dict(fast_bars=0), dict(fast_bars=True), dict(fast_bars=1.5), dict(hard_mult=1.0), dict(hard_mult=float("inf"))):
        with pytest.raises(ValueError):
            ee.ExitRules(**bad)


def flipped(frame, about=200.0):
    """The same path upside down: every price p becomes about - p, highs and lows swapped."""
    out = pd.DataFrame({"Open": about - frame["Open"], "High": about - frame["Low"], "Low": about - frame["High"], "Close": about - frame["Close"], "ATR": frame["ATR"]})
    return out.assign(AVERAGE=about - frame["AVERAGE"]) if "AVERAGE" in frame else out


def test_a_short_trade_by_hand():
    """Short at 100, stop 105. Falls to 90 (+2R): half bought back at 90, the stop comes down to 95 and the rest leaves there on the bounce: 92.5, +1.5R."""
    out = ee.simulate_short(bars((100, 100.5, 90, 91, 5), (92, 96, 91, 95.5, 5)), 100, 105)
    assert out["exit_price"] == pytest.approx(92.5) and out["r_multiple"] == pytest.approx(1.5) and out["reason"] == "STOP" and out["partial_bar"] == 1
    assert out["fills"] == [(1, 0.5, 90.0), (2, 0.5, 95.0)]
    gap = ee.simulate_short(bars((110, 111, 108, 109, 5)), 100, 105)
    assert (gap["exit_price"], gap["r_multiple"], gap["reason"]) == (110, -2.0, "GAP_STOP")


def test_a_short_break_even_stop_sits_under_the_entry_by_the_cost():
    """After +1R the stop is 99 with a 1% cost: buying back there pays the cost."""
    out = ee.simulate_short(bars((100, 100, 94, 95, 4), (96, 99.5, 96, 97, 4)), 100, 105, ee.ExitRules(cost_pct=0.01))
    assert out["exit_price"] == pytest.approx(99.0) and out["reason"] == "STOP"


@pytest.mark.parametrize("rules", [ee.ExitRules(), ee.ExitRules(time_stop_bars=3), ee.ExitRules(hard_mult=1.5), ee.ExitRules(fast_r=2.0, fast_bars=3), ee.ExitRules(average_exit=True, breakeven_r=0.5)])
def test_every_rule_treats_a_short_as_the_mirror_of_a_long(rules):
    """60 random paths (no cost, which is a share of the entry): same R, same day, mirrored price, for each rule."""
    import numpy as np
    rng = np.random.default_rng(7)
    seen = set()
    for _ in range(60):
        close = 100 + np.cumsum(rng.normal(0, 2, 12))
        opens = close + rng.normal(0, 1, 12)
        frame = pd.DataFrame({"Open": opens, "High": np.maximum(opens, close) + 1, "Low": np.minimum(opens, close) - 1, "Close": close, "ATR": 2.0, "AVERAGE": close + rng.normal(0, 2, 12)})
        long, short = ee.simulate_long(frame, 100, 95, rules), ee.simulate_short(flipped(frame), 100, 105, rules)
        assert short["r_multiple"] == pytest.approx(long["r_multiple"]) and short["bars_held"] == long["bars_held"] and short["exit_price"] == pytest.approx(200 - long["exit_price"])
        assert short["reason"] == long["reason"].replace("BELOW", "ABOVE") and short["partial_bar"] == long["partial_bar"]
        seen.add(short["reason"])
    assert len(seen) >= 2 and not any("BELOW" in r for r in seen)


def test_a_stop_on_the_wrong_side_is_refused_either_way():
    """A long stop above, a short stop below, and a stop at the entry."""
    b = bars((100, 101, 99, 100, 1))
    for run, stop in ((ee.simulate_long, 105), (ee.simulate_short, 95), (ee.simulate_long, 100), (ee.simulate_short, 100)):
        with pytest.raises(ValueError, match="stop must be below entry for a long trade and above it"):
            run(b, 100, stop)


def test_the_fills_add_up_to_the_average_exit():
    """Fractions sum to one and an open trade is marked at the last close."""
    out = ee.simulate_long(bars((100, 111, 100, 109, 5), (108, 109, 107, 108, 5)), 100, 95)
    assert out["fills"] == [(1, 0.5, 110.0), (2, 0.5, 108.0)] and out["exit_price"] == pytest.approx(109.0) and out["reason"] == "OPEN"


def test_compare_can_replay_shorts():
    """The same call with `short`."""
    b = bars((100, 106, 99, 105, 2))
    assert ee.compare(b, 100, 105, {"a": ee.ExitRules()}, short=True)["a"]["r_multiple"] == -1.0


def test_the_half_is_booked_on_the_first_day_that_reaches_it():
    """Two days above the 2R target: the half stays with the first day and its price, for a long and a short."""
    out = ee.simulate_long(bars((100, 111, 100, 109, 5), (112, 113, 109, 112, 5)), 100, 95)
    assert out["fills"][0] == (1, 0.5, 110.0) and out["partial_bar"] == 1
    out = ee.simulate_short(bars((100, 100, 89, 91, 5), (88, 91, 87, 88, 5)), 100, 105)
    assert out["fills"][0] == (1, 0.5, 90.0)


def test_the_stop_before_results_moves_at_that_close_only_and_never_down():
    """Close 104 on the last bar before results, ATR 2, 1.5 ATR: the stop goes from 95 to 101 and acts from the next bar. A stop that is already higher stays. Without the mark nothing moves."""
    off = {"chandelier_mult": 1e6, "breakeven_r": 1e6, "lock_r": 2e6, "tight_r": 3e6, "partial_r": 1e6}
    run = bars((100, 104, 100, 104, 2), (103, 103, 100, 100.5, 2))
    tight = ee.ExitRules(results_mult=1.5, **off)
    assert ee.simulate_long(run.assign(RESULTS=[True, False]), 100, 95, tight)["exit_price"] == 101
    assert ee.simulate_long(run.assign(RESULTS=[False, False]), 100, 95, tight)["reason"] == "OPEN"
    assert ee.simulate_long(run.assign(RESULTS=[True, False], ATR=20.0), 100, 95, tight)["reason"] == "OPEN"
    slump = bars((100, 100, 96, 96, 2), (96, 96.5, 94.5, 95.5, 2)).assign(RESULTS=[True, False])          # 96 less 3 is under the stop at 95: it stays
    assert ee.simulate_long(slump, 100, 95, tight)["exit_price"] == 95
    out = ee.simulate_long(run.assign(RESULTS=[True, False]), 100, 95, ee.ExitRules(results_exit=True, **off))
    assert (out["exit_price"], out["reason"], out["bars_held"]) == (104, "OUT_BEFORE_RESULTS", 1)
    down = bars((100, 100, 96, 96, 2), (97, 100, 97, 99.5, 2)).assign(RESULTS=[True, False])
    assert ee.simulate_short(down, 100, 105, tight)["exit_price"] == 99 and ee.simulate_short(down, 100, 105, ee.ExitRules(results_exit=True, **off))["exit_price"] == 96
    with pytest.raises(ValueError, match="RESULTS"):
        ee.simulate_long(run, 100, 95, tight)
    for bad in (0.0, float("nan")):
        with pytest.raises(ValueError, match="results_mult"):
            ee.ExitRules(results_mult=bad)

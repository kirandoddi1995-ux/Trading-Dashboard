"""Option positions worked out by hand."""
import pytest

import option_strategy as st
from iv_surface import black_scholes_greeks, black_scholes_price


def legs(*rows):
    """(kind, side, strike, premium, units) rows, cleaned."""
    return st.clean([dict(zip(("kind", "side", "strike", "premium", "units"), r)) for r in rows])


def test_a_bull_call_spread():
    """Buy 100 at 3, sell 105 at 1, 100 units: 200 paid; makes (5 - 2) x 100 = 300, loses 200, breaks even at 102."""
    s = st.summary(legs(("CE", "BUY", 100, 3, 100), ("CE", "SELL", 105, 1, 100)))
    assert s == {"net_premium": 200.0, "max_profit": 300.0, "max_loss": 200.0, "breakevens": [102.0]}


def test_an_iron_condor_has_two_breakevens_and_receives_premium():
    """Sell 95 put and 105 call at 2, buy 90 put and 110 call at 0.5: 3 received; loses 5 - 3 = 2 outside; breaks even at 92 and 108."""
    s = st.summary(legs(("PE", "BUY", 90, 0.5, 1), ("PE", "SELL", 95, 2, 1), ("CE", "SELL", 105, 2, 1), ("CE", "BUY", 110, 0.5, 1)))
    assert s == {"net_premium": -3.0, "max_profit": 3.0, "max_loss": 2.0, "breakevens": [92.0, 108.0]}


def test_unlimited_sides_and_the_floor_at_zero():
    """A bought call: no limit up, loses its premium. A sold call: no limit down. A sold put loses at most strike less premium (the price cannot go below 0). A bought future gains without limit, loses its price."""
    assert st.summary(legs(("CE", "BUY", 100, 4, 1))) == {"net_premium": 4.0, "max_profit": None, "max_loss": 4.0, "breakevens": [104.0]}
    assert st.summary(legs(("CE", "SELL", 100, 4, 1))) == {"net_premium": -4.0, "max_profit": 4.0, "max_loss": None, "breakevens": [104.0]}
    assert st.summary(legs(("PE", "SELL", 100, 4, 1))) == {"net_premium": -4.0, "max_profit": 4.0, "max_loss": 96.0, "breakevens": [96.0]}
    assert st.summary(legs(("FUT", "BUY", 100, None, 1))) == {"net_premium": 0.0, "max_profit": None, "max_loss": 100.0, "breakevens": [100.0]}


def test_a_position_that_never_loses_or_never_breaks_even():
    """A free call never loses. Two legs that cancel leave a fixed loss of 1 and no break-even."""
    assert st.summary(legs(("CE", "BUY", 100, 0, 1)))["max_loss"] == 0.0
    assert st.summary(legs(("CE", "BUY", 100, 3, 1), ("CE", "SELL", 100, 4, 1)))["max_loss"] == 0.0          # always 1 ahead: a loss of 0, not of -1
    s = st.summary(legs(("CE", "BUY", 100, 3, 1), ("CE", "SELL", 100, 2, 1)))
    assert s["max_profit"] == -1.0 and s["max_loss"] == 1.0 and s["breakevens"] == []


def test_a_breakeven_at_a_price_of_zero_is_shown():
    """Bought 100 straddle for 100 in all: nothing made at 0 or at 200."""
    assert st.summary(legs(("CE", "BUY", 100, 50, 1), ("PE", "BUY", 100, 50, 1)))["breakevens"] == [0.0, 200.0]


def test_the_curve_holds_the_true_corners():
    """Both strikes are on the curve with their exact values, in price order; a strike far outside the window is not."""
    position = legs(("CE", "BUY", 100, 3, 1), ("CE", "SELL", 105, 1, 1), ("CE", "BUY", 500, 0, 1))
    points = dict(st.curve(position, 101.0))
    assert points[100.0] == -2.0 and points[105.0] == 3.0 and list(points) == sorted(points) and 500.0 not in points and min(points) == pytest.approx(80.8) and max(points) == pytest.approx(121.2)


def test_greeks_add_up_with_signs_and_a_future_counts_one_for_one():
    """Long 2 calls, short 1 put, long 3 of the future."""
    call = black_scholes_greeks(100, 100, 30 / 365, 0.2, option_type="CE")
    put = black_scholes_greeks(100, 95, 30 / 365, 0.2, option_type="PE")
    g = st.greeks(legs(("CE", "BUY", 100, 3, 2), ("PE", "SELL", 95, 1, 1), ("FUT", "BUY", 100, 0, 3)), 100, 30, 20)
    assert g["delta"] == pytest.approx(2 * call["delta"] - put["delta"] + 3) and all(g[k] == pytest.approx(2 * call[k] - put[k]) for k in ("gamma", "vega", "theta"))
    for bad in ((0, 30, 20), (100, 0, 20), (100, 30, 0)):
        with pytest.raises(ValueError, match="above zero"):
            st.greeks(legs(("CE", "BUY", 100, 3, 1)), *bad)


def test_impossible_legs_are_named():
    """A bad type, side, strike, premium or size names its leg; no legs at all is refused; a zero premium is allowed."""
    good = ("CE", "BUY", 100, 3, 1)
    for bad in (("XX", *good[1:]), ("CE", "HOLD", 100, 3, 1), ("CE", "BUY", 0, 3, 1), ("CE", "BUY", None, 3, 1), ("CE", "BUY", 100, None, 1), ("CE", "BUY", 100, -1, 1), ("CE", "BUY", 100, 3, 0), ("CE", "BUY", 100, 3, float("nan")), ("CE", "BUY", 100, 3, True)):
        with pytest.raises(ValueError, match="leg 2"):
            legs(good, bad)
    with pytest.raises(ValueError, match="at least one"):
        legs()
    assert legs(("CE", "BUY", 100, 0, 1))[0]["premium"] == 0.0


def test_a_jump_overnight():
    """A sold put loses more the further it opens below, and more than its premium; a bought one gains; a future moves one for one; on the last day an option is worth what is inside it."""
    sold = {r["opens %"]: r["result"] for r in st.jumps(legs(("PE", "SELL", 100, 2, 50)), 100, 20, 25)}
    assert list(sold) == list(st.JUMPS) and sold[-20] < sold[-10] < sold[-5] < 0 < sold[5] and sold[-20] < -50 * 17 and sold[20] < 50 * 3
    bought = {r["opens %"]: r["result"] for r in st.jumps(legs(("PE", "BUY", 100, 2, 50)), 100, 20, 25)}
    assert all(bought[m] == pytest.approx(-sold[m]) for m in sold)
    assert [r["result"] for r in st.jumps(legs(("FUT", "SELL", 95, 0, 10)), 100, 20, 25, moves=(-10, 10))] == pytest.approx([100.0, -100.0])
    last = st.jumps(legs(("CE", "SELL", 100, 2, 1)), 100, 1, 25, moves=(10,))[0]
    assert last["price"] == pytest.approx(110) and last["result"] == pytest.approx(black_scholes_price(100, 100, 1 / 365, 0.25, option_type="CE") - 10)
    with pytest.raises(ValueError, match="above zero"):
        st.jumps(legs(("CE", "BUY", 100, 3, 1)), 100, 0, 25)

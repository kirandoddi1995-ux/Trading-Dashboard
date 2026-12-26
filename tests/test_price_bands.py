"""price_bands: tick-rounded limits, locks, out-of-band bars, ban and series refusals (invented numbers)."""
import pytest

import price_bands as pb


def bar(o, h, l, c, v=1000):
    return {"Open": o, "High": h, "Low": l, "Close": c, "Volume": v}


def test_limits_round_to_the_tick_upper_down_and_lower_up():
    """123.45 with a 10% band: upper 135.795 -> 135.75, lower 111.105 -> 111.15; None means no fixed band."""
    assert pb.band_limits(100, 5) == (95.0, 105.0)
    assert pb.band_limits(123.45, 10) == (111.15, 135.75)
    assert pb.band_limits(100, None) is None


@pytest.mark.parametrize("prev, band", [(100, 7), (0, 5), (-1, 5), (float("nan"), 5), (100, 0)])
def test_unknown_band_or_bad_price_raises(prev, band):
    """A band is never guessed and a bad previous close never gives limits."""
    with pytest.raises(ValueError):
        pb.band_limits(prev, band)


def test_locked_bars_refuse_the_side_that_cannot_trade():
    """Only at the upper limit: nobody can buy, a sell is fine; mirror at the lower limit."""
    up, down = bar(105, 105, 105, 105), bar(95, 95, 95, 95)
    assert pb.fill_check("BUY", up, 100, 5) == (False, "UPPER_LOCK") and pb.fill_check("SELL", up, 100, 5) == (True, "OK")
    assert pb.fill_check("SELL", down, 100, 5) == (False, "LOWER_LOCK") and pb.fill_check("BUY", down, 100, 5) == (True, "OK")
    assert pb.fill_check("BUY", bar(104, 105, 104, 105), 100, 5) == (True, "OK")


def test_a_bar_outside_the_band_is_bad_data_not_a_fill():
    """105.05 above a 105.00 limit, or 94.95 below 95.00, is OUT_OF_BAND; exactly at the limit is fine."""
    assert pb.fill_check("BUY", bar(100, 105.05, 100, 101), 100, 5) == (False, "OUT_OF_BAND")
    assert pb.fill_check("SELL", bar(100, 101, 94.95, 100), 100, 5) == (False, "OUT_OF_BAND")
    assert pb.fill_check("BUY", bar(100, 105, 100, 101), 100, 5) == (True, "OK")


def test_ban_blocks_opening_only_and_series_blocks_intraday_only():
    """New F&O positions in a banned stock are refused, closing is allowed; BE/BZ cannot be squared off the same day."""
    b = bar(100, 101, 99, 100)
    assert pb.fill_check("BUY", b, 100, None, banned=True) == (False, "BAN")
    assert pb.fill_check("SELL", b, 100, None, banned=True, opening=False) == (True, "OK")
    assert pb.fill_check("BUY", b, 100, None, series="BE", intraday=True) == (False, "SERIES")
    assert pb.fill_check("BUY", b, 100, None, series="BE") == (True, "OK")


def test_no_volume_and_bad_bars():
    """Zero volume cannot fill; a bad bar or side raises."""
    assert pb.fill_check("BUY", bar(100, 101, 99, 100, v=0), 100, 5) == (False, "NO_VOLUME")
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            pb.fill_check("BUY", bar(100, 101, 99, 100, v=bad), 100, 5)
    assert pb.fill_check("BUY", {"Open": 100, "High": 101, "Low": 99, "Close": 100}, 100, 5) == (True, "OK")
    with pytest.raises(ValueError):
        pb.fill_check("HOLD", bar(100, 101, 99, 100), 100, 5)
    with pytest.raises(ValueError):
        pb.fill_check("BUY", bar(100, 99, 101, 100), 100, 5)
    with pytest.raises(ValueError):
        pb.fill_check("BUY", bar(100, float("nan"), 99, 100), 100, 5)


def test_summarise_shows_every_reason_including_zeros_and_refuses_unknown_ones():
    """Counts for all reasons so a zero is visible; an unknown reason raises."""
    out = pb.summarise(["OK", "OK", "BAN"])
    assert out["OK"] == 2 and out["BAN"] == 1 and out["UPPER_LOCK"] == 0 and set(out) == set(pb.REASONS)
    with pytest.raises(ValueError):
        pb.summarise(["WHAT"])


@pytest.mark.parametrize("name", ["Open", "Close"])
def test_a_bad_open_or_close_is_refused_even_when_high_and_low_look_fine(name):
    """Each of the four prices is checked, not only High and Low."""
    row = bar(100, 101, 99, 100)
    row[name] = float("nan")
    with pytest.raises(ValueError):
        pb.fill_check("BUY", row, 100, 5)


@pytest.mark.parametrize("row", [bar(106, 101, 99, 100), bar(100, 101, 99, 94), bar(94, 101, 99, 100), bar(100, 101, 99, 106)])
def test_an_open_or_close_outside_the_band_is_out_of_band_even_with_high_and_low_inside(row):
    """The band applies to all four prices, so a bar whose Open or Close is outside it is refused as bad data."""
    assert pb.fill_check("BUY", row, 100, 5) == (False, "OUT_OF_BAND")
    assert pb.fill_check("SELL", row, 100, 5) == (False, "OUT_OF_BAND")


def test_a_cheap_stock_at_its_real_limit_is_locked_and_not_bad_data():
    """Previous close 20.03, band 5%: the limit is 21.03 in steps of 0.01 and was 21.00 in steps of 0.05."""
    for limit in (21.03, 21.00):
        assert pb.fill_check("BUY", bar(limit, limit, limit, limit), 20.03, 5) == (False, "UPPER_LOCK")
    assert pb.fill_check("BUY", bar(20.5, 21.03, 20.4, 21.03), 20.03, 5) == (True, "OK")
    assert pb.fill_check("BUY", bar(20.5, 21.04, 20.4, 21.04), 20.03, 5) == (False, "OUT_OF_BAND")
    assert pb.fill_check("BUY", bar(100, 105.01, 100, 101), 100, 5) == (False, "OUT_OF_BAND")


def test_a_dear_stock_is_judged_on_its_own_step():
    """Previous close 2,345.70, band 10%: 2,580.27 is no price in steps of 0.10; the limit is 2,580.20."""
    assert pb.band_limits(2345.70, 10) == (2111.2, 2580.2)
    assert pb.fill_check("BUY", bar(2580.2, 2580.2, 2580.2, 2580.2), 2345.70, 10) == (False, "UPPER_LOCK")

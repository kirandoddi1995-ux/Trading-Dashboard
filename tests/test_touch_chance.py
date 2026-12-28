"""The chance of a touch as the app shows it: read back from the stored range, by hand on a simple table, the week alone, and the table of the look."""
import math

import numpy as np
import pytest

import stock_ranges as sr
import touch_chance as tc

EVEN = tuple(np.linspace(0.0, 4.0, 101))          # every way from 0 to 4 expected sizes equally often
SIZE = {1: 0.01, 5: 0.025, 20: 0.05}
FOUND = {"day": None, "price": 200.0, "ends": sr.ends(200.0, SIZE)}


@pytest.fixture()
def even(monkeypatch):
    """A table that can be worked out by hand."""
    monkeypatch.setattr(tc, "TABLE", {5: {"up": EVEN, "down": tuple(x / 2 for x in EVEN)}})


def test_the_stored_range_gives_its_expected_size_back():
    """No new figure is stored for it."""
    assert all(tc.expected(FOUND, h) == pytest.approx(SIZE[h]) for h in SIZE)


def test_a_chance_by_hand(even):
    """A rise of one expected size: three quarters of the cases went that far. The price where it stands is always touched, one far away never; other horizons are not known."""
    assert tc.chance(FOUND, 5, 200.0, 200.0 * math.exp(0.025)) == pytest.approx(0.75) and tc.chance(FOUND, 5, 500.0, 500.0 * math.exp(-0.025)) == pytest.approx(0.5)
    assert tc.chance(FOUND, 5, 200.0, 200.0) == 1.0 and tc.chance(FOUND, 5, 200.0, 400.0) == 0.0
    assert tc.chance(FOUND, 10, 200.0, 210.0) is None and tc.chance(FOUND, 1, 200.0, 210.0) is None and tc.chance(FOUND, 20, 200.0, 210.0) is None and tc.chance(FOUND, 5, 0.0, 210.0) is None
    assert [tc.in_words(x) for x in (0.004, 0.274, 0.995)] == ["under 1 in 100", "27 in 100", "over 99 in 100"]


def test_the_sentence_on_a_trade(even):
    """Stop and target, for a long and for a short; nothing when a price is none."""
    said = tc.said(FOUND, 100.0, 100.0 * math.exp(-0.025), 100.0 * math.exp(0.05))
    assert "your stop was touched in **50 in 100**" in said and "your target in **50 in 100**" in said and "first is not known" in said
    assert "stop was touched in **75 in 100**" in tc.said(FOUND, 100.0, 100.0 * math.exp(0.025), 100.0 * math.exp(-0.05)) and tc.said(FOUND, 100.0, 0.0, 110.0) == ""


def test_the_ladder():
    """Down first, then up; a nearer price is touched more often."""
    rows = tc.ladder(FOUND)
    assert rows["the price moves by"].tolist() == ["-12%", "-8%", "-5%", "-3%", "-2%", "+2%", "+3%", "+5%", "+8%", "+12%"] and rows["that is ₹"][0] == 176.0
    share = [tc.chance(FOUND, 5, 200.0, 200.0 * (1 + s)) for s in tc.STEPS]
    assert share == sorted(share, reverse=True) and 0 < share[-1] < share[0] < 1


def test_the_table_is_the_one_of_the_look():
    """The week alone, 101 rising points a side; a usual stock (expected size 4%) fits the shares of the look: a fall of 5% was touched in 27 of 100 cases over all stocks."""
    assert set(tc.TABLE) == {tc.WEEK} and all(len(p) == 101 and list(p) == sorted(p) and p[0] >= 0 for p in tc.TABLE[5].values())
    usual = {"price": 200.0, "ends": sr.ends(200.0, {**SIZE, 5: 0.04})}
    assert 0.22 < tc.chance(usual, 5, 200.0, 190.0) < 0.32 and 0.28 < tc.chance(usual, 5, 200.0, 210.0) < 0.40

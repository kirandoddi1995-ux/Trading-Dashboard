"""Fund costs worked out by hand."""
import datetime as dt

import pandas as pd
import pytest

import fund_costs as fc

D = dt.date


def test_xirr_of_simple_flows():
    """100 to 110 in 365 days is 10%; to 121 in 730 days 10%; halved in a year -50%. The rate zeroes an uneven set. One-sided or same-day flows have none."""
    assert fc.xirr([(D(2025, 1, 1), -100), (D(2026, 1, 1), 110)]) == pytest.approx(0.10) and fc.xirr([(D(2025, 1, 1), -100), (D(2027, 1, 1), 121)]) == pytest.approx(0.10)
    assert fc.xirr([(D(2025, 1, 1), -100), (D(2026, 1, 1), 50)]) == pytest.approx(-0.5)
    flows = [(D(2025, 1, 1), -100), (D(2025, 7, 1), -50), (D(2026, 3, 1), 170)]
    r = fc.xirr(flows)
    assert sum(a / (1 + r) ** ((d - D(2025, 1, 1)).days / 365) for d, a in flows) == pytest.approx(0, abs=1e-6)
    assert fc.xirr([]) is fc.xirr([(D(2025, 1, 1), -1)]) is fc.xirr([(D(2025, 1, 1), -1), (D(2025, 1, 1), 2)]) is None


def test_tax_rates_the_free_amount_and_loss_set_off():
    """Short 1 lakh: 20,800 with cess. Long 2.25 lakh: 1 lakh taxed, 13,000. Exactly 1.25 lakh: nothing. A short loss reduces the long gain; a long loss does not reduce the short gain."""
    assert fc.tax_due(100_000, 0) == pytest.approx(20_800) and fc.tax_due(0, 225_000) == pytest.approx(13_000) and fc.tax_due(0, 125_000) == 0
    assert fc.tax_due(-100_000, 325_000) == pytest.approx(13_000) and fc.tax_due(100_000, -50_000) == pytest.approx(20_800) and fc.tax_due(-5, -5) == 0


def nav(values, dates):
    """A NAV series."""
    return pd.Series(values, index=pd.to_datetime(dates), dtype=float)


def test_a_sip_splits_units_by_age_for_load_and_tax():
    """10,000 in Jan 2025 at 10 (1,000 units) and Dec 2025 at 20 (500 units), all sold on 31 Jan 2026 at 20. Worth 30,000. The first lot is over a year old: gain 10,000 long, under the free amount.
    The second pays 1% load (100) and has a short loss of 100. No tax. Kept 29,900. The January 2026 instalment on the last day itself is not made."""
    out = fc.sip(nav([10, 11, 20, 20], ["2025-01-02", "2025-01-20", "2025-12-01", "2026-01-31"]), 10_000, load_pct=1.0, load_days=365)
    assert (out["instalments"], out["invested"], out["value"], out["load"], out["tax"], out["kept"]) == (2, 20_000, pytest.approx(30_000), pytest.approx(100), 0, pytest.approx(29_900))
    assert out["xirr_before"] > out["xirr_after"] > 40


def test_units_held_exactly_a_year_are_short_term():
    """Bought 2 Jan 2025, sold 2 Jan 2026: not MORE than 12 months, so 20%. A day later: long term and free."""
    same = fc.sip(nav([10, 20], ["2025-01-02", "2026-01-02"]), 10_000)
    later = fc.sip(nav([10, 20], ["2025-01-02", "2026-01-03"]), 10_000)
    loaded = fc.sip(nav([10, 20], ["2025-01-02", "2025-06-02"]), 10_000, load_pct=1.0)
    assert loaded["tax"] == pytest.approx(9_800 * 0.2 * 1.04)          # the 200 of exit load is not taxed as gain
    assert same["tax"] == pytest.approx(10_000 * 0.2 * 1.04) and later["tax"] == 0


def test_the_load_stops_on_its_own_day():
    """Load on units held under 30 days: 29 days pays, 30 does not."""
    assert fc.sip(nav([10, 10], ["2025-01-01", "2025-01-30"]), 100, load_pct=1, load_days=30)["load"] == pytest.approx(1.0)
    assert fc.sip(nav([10, 10], ["2025-01-01", "2025-01-31"]), 100, load_pct=1, load_days=30)["load"] == 0


def test_impossible_sips_are_refused():
    """No instalment, a load of 100%, one point, a zero NAV."""
    good = nav([10, 11], ["2025-01-01", "2025-02-01"])
    for args, kw in (((good, 0), {}), ((good, 100), {"load_pct": 100}), ((good[:1], 100), {}), ((nav([10, 0], ["2025-01-01", "2025-02-01"]), 100), {})):
        with pytest.raises(ValueError):
            fc.sip(*args, **kw)


def test_expense_drag_compounds():
    """100 for 2 years at 10% is 121; 1% a year taken off leaves 121 x 0.99 squared."""
    out = fc.expense_drag(100, 2, 10, 1)
    assert out["without"] == pytest.approx(121) and out["with"] == pytest.approx(121 * 0.9801) and out["lost"] == pytest.approx(121 * 0.0199)
    with pytest.raises(ValueError):
        fc.expense_drag(100, 0, 10, 1)


def test_holdings_prefer_isin_and_refuse_bad_files():
    """ISIN beats name; % signs, commas and repeats are handled; no weight column, text weights, weights as fractions or over 101 in total are refused."""
    got = fc.parse_holdings("Name,ISIN,Weight %\nA Ltd,INE1,60%\nB,INE2,30\nB,INE2,9.5\n,,\n")
    assert got == {"INE1": 60.0, "INE2": 39.5}
    assert fc.parse_holdings("Company,% to NAV\n a  ltd ,99\n") == {"A LTD": 99.0}
    for text, why in (("ISIN,Weight\nINE1,60\nINE2\n", "line 3: no weight for 'INE2'"), ("ISIN,Weight\nINE1," + "9" * 140_000 + "\n", "not a readable CSV"), ("", "empty"), ("Name,Sector\nA,IT\n", "weight column"), ("Name,Weight\nA,x\n", "line 2: unreadable"), ("Name,Weight\nA,-5\n", "impossible"), ("Name,Weight\nA,0.6\nB,0.4\n", "add up"), ("Name,Weight\nA,80\nB,40\n", "add up")):
        with pytest.raises(ValueError, match=why):
            fc.parse_holdings(text)


def test_overlap_is_the_smaller_weight_of_each_shared_holding():
    """Shared A (10 and 4) and B (5 and 20): 4 + 5 = 9%. Largest shared part first. Nothing shared: 0."""
    share, table = fc.overlap({"A": 10, "B": 5, "C": 85}, {"A": 4, "B": 20, "D": 76})
    assert share == 9 and table["holding"].tolist() == ["B", "A"] and fc.overlap({"A": 100}, {"B": 100})[0] == 0

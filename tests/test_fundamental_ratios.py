import math

import pandas as pd
import pytest

import fundamental_ratios as fr

CUR = dict(revenue=1000.0, gross_profit=400.0, ebitda=200.0, ebit=150.0, interest_expense=30.0, pbt=120.0, net_profit=90.0, total_assets=1000.0,
           total_liabilities=500.0, current_assets=400.0, current_liabilities=200.0, inventory=100.0, receivables=150.0, payables=80.0, cash=50.0,
           total_debt=250.0, long_term_debt=150.0, equity=500.0, retained_earnings=300.0, cfo=130.0, capex=-60.0, dividends_paid=-18.0, shares_outstanding=1e8)
PREV = dict(revenue=900.0, gross_profit=330.0, net_profit=70.0, total_assets=900.0, current_assets=350.0, current_liabilities=200.0, total_debt=300.0, long_term_debt=200.0,
            equity=440.0, cfo=100.0, shares_outstanding=1e8)


def test_core_ratios_match_a_hand_worked_company():
    """Every headline ratio equals the figure worked out by hand for a 1,000-crore-revenue company at Rs 180 a share."""
    r = fr.compute_ratios(CUR, PREV, price=180.0)
    expected = dict(roe=90 / 470 * 100, roa=90 / 950 * 100, roce=18.75, gross_margin=40.0, ebitda_margin=20.0, ebit_margin=15.0, net_margin=9.0,
                    asset_turnover=1000 / 950, interest_coverage=5.0, debt_to_equity=0.5, net_debt_to_ebitda=1.0, current_ratio=2.0, quick_ratio=1.5,
                    cash_conversion_cfo_to_profit=130 / 90, fcf=70.0, fcf_margin=7.0, fcf_yield=70 / 1800 * 100, eps=9.0, pe=20.0, earnings_yield=5.0,
                    pb=3.6, ps=1.8, ev=2000.0, ev_ebitda=10.0, dividend_yield=1.0, dividend_payout=20.0, revenue_growth=100 / 900 * 100,
                    profit_growth=20 / 70 * 100, peg=20 / (20 / 70 * 100), accruals_ratio=-40 / 950, dso_days=54.75, dio_days=100 * 365 / 600,
                    dpo_days=80 * 365 / 600, altman_z=4.315)
    for name, value in expected.items():
        assert r[name] == pytest.approx(value, rel=1e-9), name
    assert r["ccc_days"] == pytest.approx(54.75 + 100 * 365 / 600 - 80 * 365 / 600)
    assert r["piotroski_f"] is None   # needs the year before prev
    assert isinstance(fr.compute_ratios(CUR, PREV, dict(total_assets=900.0), price=180.0)["piotroski_f"], float)


def test_undefined_ratios_are_none_not_numbers():
    """Missing inputs, negative equity and loss-making years give None, never NaN or a misleading value."""
    r = fr.compute_ratios(dict(CUR, equity=-50.0, net_profit=-10.0, ebitda=0.0), dict(PREV, equity=-60.0), price=100.0)
    assert r["roe"] is None and r["debt_to_equity"] is None and r["pe"] is None and r["peg"] is None and r["net_debt_to_ebitda"] is None
    assert r["profit_growth"] == pytest.approx(-80 / 70 * 100)   # a fall from a positive base to a loss is a real, defined change
    empty = fr.compute_ratios({}, None)
    assert all(v is None for v in empty.values()) and not any(isinstance(v, float) and math.isnan(v) for v in empty.values())


def test_growth_and_cagr_rules():
    """Growth needs a positive base; CAGR needs positive ends and a positive span."""
    assert fr.growth(120.0, 100.0) == 20.0 and fr.growth(5.0, -3.0) is None and fr.growth(None, 1.0) is None
    assert fr.cagr(100.0, 200.0, 5) == pytest.approx(14.8698, rel=1e-4)
    assert fr.cagr(-1.0, 5.0, 3) is None and fr.cagr(1.0, 0.0, 3) is None and fr.cagr(1.0, 2.0, 0) is None


def test_dupont_multiplies_back_to_roe():
    """Net margin x asset turnover x equity multiplier equals ROE on average balances."""
    d = fr.dupont(CUR, PREV)
    assert d["roe"] == pytest.approx(90 / 470 * 100) and d["dupont_net_margin"] == 9.0


def test_piotroski_perfect_and_deteriorating_company():
    """A company that improves on all nine tests scores 9; the reverse move with zero cash flow scores 2; prior-year CFO is not needed, current-year CFO and the year-before assets are."""
    good_prev = dict(PREV, net_profit=50.0, gross_profit=330.0, revenue=900.0, total_assets=1000.0, equity=440.0)
    year_before = dict(total_assets=1000.0)
    assert fr.piotroski(CUR, good_prev, year_before) == 9
    assert fr.piotroski(bad_cur := dict(good_prev, cfo=0.0), CUR, year_before) == 2 and bad_cur["cfo"] == 0.0
    assert fr.piotroski(CUR, {k: v for k, v in good_prev.items() if k != "cfo"}, year_before) == 9
    assert fr.piotroski({k: v for k, v in CUR.items() if k != "cfo"}, good_prev, year_before) is None
    assert fr.piotroski(CUR, good_prev, {}) is None


def test_piotroski_uses_opening_assets_and_long_term_debt():
    """ROA compares profit to BEGINNING assets (a smaller year-before base lifts last year's ROA past this year's); leverage is long-term debt, so shifting debt from short to long term is not an improvement."""
    good_prev = dict(PREV, net_profit=50.0, gross_profit=330.0, revenue=900.0, total_assets=1000.0, equity=440.0)
    assert fr.piotroski(CUR, good_prev, dict(total_assets=100.0)) == 7   # ROA 9% vs 50%, and turnover 1.0 vs 9.0, both lost
    assert fr.piotroski(CUR, dict(good_prev, long_term_debt=100.0, total_debt=900.0), dict(total_assets=1000.0)) == 8   # total debt fell a lot, long-term debt rose


def test_bank_ratios_match_hand_figures():
    """NIM, cost-to-income, asset quality, CASA, credit-deposit and credit cost follow the standard definitions."""
    cur = dict(interest_earned=1000.0, interest_expended=600.0, other_income=150.0, fee_income=60.0, opex=250.0, provisions=12.0, net_profit=100.0,
               gross_advances=1000.0, gnpa=30.0, nnpa=8.0, deposits=1250.0, casa_deposits=400.0, total_assets=6000.0, equity=700.0,
               interest_earning_assets=5000.0, provisions_held_npa=22.0, capital_adequacy=17.5, cet1=14.0, shares_outstanding=1e8)
    prev = dict(interest_earning_assets=4000.0, gross_advances=900.0, total_assets=5500.0, equity=650.0, net_profit=80.0, interest_earned=900.0, interest_expended=560.0, other_income=130.0)
    b = fr.bank_ratios(cur, prev, price=200.0)
    assert b["net_interest_margin"] == pytest.approx(400 / 4500 * 100) and b["cost_to_income"] == pytest.approx(250 / 550 * 100)
    assert (b["gross_npa_pct"], b["net_npa_pct"], b["casa_ratio"], b["credit_deposit_ratio"]) == pytest.approx((3.0, 8 / 978 * 100, 32.0, 80.0))
    assert b["provision_coverage"] == pytest.approx(22 / 30 * 100) and b["credit_cost"] == pytest.approx(12 / 950 * 100)
    assert b["bank_roa"] == pytest.approx(100 / 5750 * 100) and b["bank_roe"] == pytest.approx(100 / 675 * 100)
    assert (b["capital_adequacy"], b["cet1"]) == (17.5, 14.0) and b["pb"] == pytest.approx(2000 / 700) and b["pe"] == pytest.approx(20.0)
    assert b["fee_income_share"] == pytest.approx(60 / 550 * 100) and b["revenue_growth"] == pytest.approx((550 - 470) / 470 * 100)


def test_peer_group_splits_financial_services_and_leaves_unknowns_unranked():
    """Banks are never grouped with other financials; an unknown financial type or missing industry has no group."""
    assert fr.peer_group("Healthcare") == "Healthcare" and fr.peer_group(None) is None
    assert fr.peer_group("Financial Services", "Bank") == "Financial Services: Bank" and fr.peer_group("Financial Services") is None
    assert fr.peer_group("Financial Services", "Bank") != fr.peer_group("Financial Services", "NBFC")


def test_percentiles_rank_only_inside_the_peer_group_and_flip_lower_is_better():
    """The best ROE in a 6-company group gets 100 and the best (lowest) PE also gets 100; a 3-company group and an ungrouped stock stay NaN."""
    table = pd.DataFrame({"roe": [10, 12, 14, 16, 18, 20, 99, 98, 97, 5.0], "pe": [30, 25, 20, 18, 15, 10, 1, 2, 3, 4.0]},
                         index=list("ABCDEF") + ["X", "Y", "Z", "W"])
    groups = {**{s: "Steel" for s in "ABCDEF"}, "X": "Tiny", "Y": "Tiny", "Z": "Tiny", "W": None}
    out = fr.peer_percentiles(table, groups, ["roe", "pe"])
    assert out.loc["F", "roe_peer_pct"] == pytest.approx(100.0) and out.loc["A", "roe_peer_pct"] == pytest.approx(100 / 6)
    assert out.loc["F", "pe_peer_pct"] == pytest.approx(100.0) and out.loc["A", "pe_peer_pct"] == pytest.approx(100 / 6)
    assert out.loc[["X", "Y", "Z", "W"]].isna().all().all()
    assert fr.peer_percentiles(table, groups, ["dividend_payout"]).shape[1] == 0   # no fixed direction -> not ranked


def test_quality_composite_needs_at_least_half_the_columns():
    """The composite is the mean of the present percentile columns, and NaN when under half are present."""
    p = pd.DataFrame({"a": [100.0, 50.0, None], "b": [80.0, None, None], "c": [60.0, None, None], "d": [40.0, None, None]})
    out = fr.quality_composite(p, ["a", "b", "c", "d"])
    assert out.iloc[0] == pytest.approx(70.0) and math.isnan(out.iloc[1]) and math.isnan(out.iloc[2])


def test_net_npa_uses_net_advances_and_nim_keeps_a_reported_zero():
    """Net NPA is over net advances (reported, else gross less provisions held); a reported zero earning-asset balance makes NIM undefined, not a fallback to total assets."""
    base = dict(interest_earned=1000.0, interest_expended=600.0, gross_advances=1000.0, nnpa=8.0, provisions_held_npa=22.0, total_assets=6000.0, interest_earning_assets=5000.0)
    assert fr.bank_ratios(dict(base, net_advances=900.0))["net_npa_pct"] == pytest.approx(8 / 900 * 100)
    assert fr.bank_ratios({k: v for k, v in base.items() if k != "provisions_held_npa"})["net_npa_pct"] is None
    assert fr.bank_ratios(dict(base, interest_earning_assets=0.0))["net_interest_margin"] is None
    assert fr.bank_ratios({k: v for k, v in base.items() if k != "interest_earning_assets"})["net_interest_margin"] == pytest.approx(400 / 6000 * 100)


def test_quality_composite_counts_requested_columns_not_present_ones():
    """Asking for four columns when only one exists in the table gives NaN, not a one-column average."""
    p = pd.DataFrame({"a": [100.0, 50.0]})
    assert fr.quality_composite(p, ["a", "b", "c", "d"]).isna().all()
    assert fr.quality_composite(p, ["a"]).tolist() == [100.0, 50.0]


def test_roic_keeps_a_high_tax_rate_and_rejects_an_unusable_one():
    """A 60% derived tax rate is used as is; a negative derived rate makes ROIC undefined instead of being clipped."""
    base = dict(ebit=150.0, pbt=100.0, net_profit=40.0, equity=500.0, total_debt=250.0, cash=50.0)
    assert fr.compute_ratios(base)["roic"] == pytest.approx(60 / 700 * 100)
    assert fr.compute_ratios(dict(base, net_profit=130.0))["roic"] is None

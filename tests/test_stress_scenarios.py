"""stress_scenarios: shocks in the shape the portfolio check consumes, and refusals (invented numbers)."""
import pytest

import stress_scenarios as ss

EXPO = {"A": {"beta": 1.2, "sector": "IT", "kind": "EQUITY"}, "B": {"beta": 0.8, "sector": "BANK", "kind": "FUTURE"}}


def test_default_scenarios_scale_by_beta_and_add_sector_and_gap_shocks():
    """Return = beta x market + sector shock + gap, for every symbol in every scenario."""
    out = ss.shocks(EXPO)
    assert set(out) == set(ss.DEFAULT_SCENARIOS) and set(out["market_down_10"]) == {"A", "B"}
    assert out["market_down_10"] == pytest.approx({"A": -0.12, "B": -0.08})
    assert out["sector_crash_15"] == pytest.approx({"A": 1.2 * -0.03 - 0.15, "B": 0.8 * -0.03 - 0.15})
    assert out["stock_gap_down_10"] == pytest.approx({"A": -0.10, "B": -0.10})


def test_a_named_sector_shock_hits_only_that_sector_and_returns_are_capped_at_minus_one():
    """Sector IT -20% leaves BANK at 0; a beta of 5 on a -50% market is capped at -100%, never below."""
    assert ss.shocks(EXPO, {"it": {"sectors": {"IT": -0.2}}})["it"] == {"A": -0.2, "B": 0.0}
    assert ss.shocks({"X": {"beta": 5, "sector": "IT", "kind": "EQUITY"}}, {"c": {"market": -0.5}})["c"] == {"X": -1.0}


@pytest.mark.parametrize("expo, scen", [
    ({"O": {"beta": 1, "sector": "IT", "kind": "OPTION"}}, None),
    ({"A": {"beta": 1, "sector": "", "kind": "EQUITY"}}, None),
    ({"A": {"beta": None, "sector": "IT", "kind": "EQUITY"}}, None),
    ({"A": {"beta": float("nan"), "sector": "IT", "kind": "EQUITY"}}, None),
    ({"A": {"sector": "IT", "kind": "EQUITY"}}, None),
    ({}, None), (EXPO, {}), (EXPO, {"x": {"market": -1.5}}), (EXPO, {"x": {"sectors": {"IT": float("nan")}}}),
])
def test_anything_that_could_understate_the_loss_raises(expo, scen):
    """An option, a missing beta or sector, no scenarios or an impossible shock is a ValueError, never ignored."""
    with pytest.raises(ValueError):
        ss.shocks(expo, scen)


def test_portfolio_pnl_weights_longs_and_shorts_and_refuses_an_unshocked_symbol():
    """Weights are fractions of capital; a short (negative weight) gains when the stock falls; a symbol without a shock raises."""
    shocked = ss.shocks(EXPO)
    assert ss.portfolio_pnl({"A": 0.5, "B": 0.5}, shocked)["market_down_10"] == pytest.approx(-0.10)
    assert ss.portfolio_pnl({"A": -0.5}, shocked)["market_down_10"] == pytest.approx(0.06)
    with pytest.raises(ValueError):
        ss.portfolio_pnl({"A": 0.5, "Z": 0.5}, shocked)


def test_breaches_lists_scenarios_worse_than_the_limit():
    """A loss larger than the limit is a breach; the limit must be a positive finite fraction."""
    assert ss.breaches({"a": -0.12, "b": -0.05, "c": 0.01}, 0.10) == {"a": -0.12}
    for bad in (0, -0.1, float("nan")):
        with pytest.raises(ValueError):
            ss.breaches({}, bad)


def test_edges_are_allowed_but_a_true_bool_is_not_a_beta_and_an_exact_limit_is_not_a_breach():
    """A -100% shock is legal; True is not a beta; a loss exactly at the limit is within it."""
    assert ss.shocks({"A": {"beta": 1, "sector": "IT", "kind": "EQUITY"}}, {"x": {"market": -1.0}})["x"] == {"A": -1.0}
    with pytest.raises(ValueError):
        ss.shocks({"A": {"beta": True, "sector": "IT", "kind": "EQUITY"}})
    assert ss.breaches({"a": -0.10}, 0.10) == {}


def test_a_big_beta_cannot_push_a_gain_past_plus_one_hundred_percent():
    """Gains are capped at +100% as losses are at -100%."""
    assert ss.shocks({"X": {"beta": 5, "sector": "IT", "kind": "EQUITY"}}, {"c": {"market": 0.5}})["c"] == {"X": 1.0}


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_non_finite_weight_is_refused_rather_than_hiding_every_breach(bad):
    """NaN would make every scenario NaN and `breaches` would then report none."""
    with pytest.raises(ValueError):
        ss.portfolio_pnl({"A": bad}, ss.shocks(EXPO))

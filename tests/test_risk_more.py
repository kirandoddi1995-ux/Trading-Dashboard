"""The newer risk arithmetic: exact chances against counting, sizes by hand, the hedge, option positions against `option_strategy`, VaR judged by days before it, and the time to sell."""
import datetime as dt
import itertools
import math

import numpy as np
import pandas as pd
import pytest

import option_strategy as strategy
import risk_more as more

NOW = dt.datetime(2027, 1, 1, 11, 0, tzinfo=more.IST)
MARKET = {"NIFTY": {"spot": 25_000.0, "iv": 12.0}, "AAA": {"spot": 1_000.0, "iv": None}}


def leg(name="NIFTY", kind="CE", side="BUY", strike=25_000.0, premium=300.0, units=65.0, expiry=dt.date(2027, 1, 25), **more_):
    """One typed row."""
    return {"underlying": name, "kind": kind, "side": side, "strike": strike, "premium": premium, "units": units, "expiry": expiry, **more_}


def market_days(n=620, seed=1):
    """Invented returns whose wild days follow each other."""
    rng, h, out = np.random.default_rng(seed), 1e-4, []
    for _ in range(n):
        out.append(math.sqrt(h) * rng.standard_t(6) * math.sqrt(4 / 6))
        h = 2e-6 + 0.08 * out[-1] ** 2 + 0.9 * h
    return pd.Series(out, index=pd.bdate_range("2024-08-01", periods=n))


@pytest.mark.parametrize("p,n,k", [(0.6, 8, 3), (0.3, 10, 2), (0.5, 5, 5), (0.7, 4, 1), (0.2, 3, 4)])
def test_the_chance_of_a_run_equals_counting_every_case(p, n, k):
    """All 2^n orders, weighted."""
    counted = sum(math.prod(p if lost else 1 - p for lost in case) for case in itertools.product((0, 1), repeat=n) if "1" * k in "".join(map(str, case)))
    assert more.streak_chance(p, n, k) == pytest.approx(counted, abs=1e-12)


def test_the_ends_of_a_run_and_the_usual_one():
    """Never losing, always losing, and the median run; bad input is refused."""
    assert more.streak_chance(0.0, 50, 1) == 0.0 and more.streak_chance(1.0, 50, 50) == 1.0 and more.usual_streak(1.0, 12) == 12 and more.usual_streak(0.0, 12) == 0
    usual = more.usual_streak(0.6, 50)
    assert more.streak_chance(0.6, 50, usual) >= 0.5 > more.streak_chance(0.6, 50, usual + 1)
    for bad in ((1.5, 5, 1), (0.5, 0, 1), (0.5, 5, 0)):
        with pytest.raises(ValueError):
            more.streak_chance(*bad)


def test_the_money_after_a_run():
    """1% with costs of a tenth of it: three losses leave 0.989 to the power of 3; all money at risk leaves nothing, never less."""
    table = more.streak_table(0.6, 50, 50_000, 1.0, 0.1)
    assert table["money left ₹"].iloc[0] == pytest.approx(50_000 * 0.989 ** 3) and table["gain needed to come back %"].iloc[0] == pytest.approx((1 / 0.989 ** 3 - 1) * 100)
    ruined = more.streak_table(0.6, 50, 50_000, 100.0, 0.1)
    assert (ruined["money left ₹"] == 0).all() and np.isinf(ruined["gain needed to come back %"]).all() and list(more.streak_table(0.6, 6, 1, 1, 0)["losses in a row"]) == [3, 5]


def test_simulated_accounts_against_what_must_be():
    """Certain wins and certain losses by hand; more risk brings deeper falls; the same input gives the same answer."""
    won, lost = more.account_paths(1.0, 2.0, 1.0, 0.1, 10), more.account_paths(0.0, 2.0, 1.0, 0.0, 10)
    assert won["middle"] == pytest.approx((1.019 ** 10 - 1) * 100) and won["loss"] == 0 and set(won["falls"].values()) == {0.0}
    assert lost["middle"] == pytest.approx((0.99 ** 10 - 1) * 100) and lost["loss"] == 1 and lost["falls"] == {10: 0.0, 20: 0.0, 30: 0.0, 50: 0.0}
    small, large = more.account_paths(0.4, 2.0, 1.0, 0.1, 50), more.account_paths(0.4, 2.0, 5.0, 0.1, 50)
    assert small == more.account_paths(0.4, 2.0, 1.0, 0.1, 50) and all(large["falls"][k] >= small["falls"][k] for k in more.FALLS) and large["falls"][30] > 0.05
    wild = more.account_paths(0.99, 20.0, 50.0, 0.1, 1000)          # a product would overflow; money that is all gone stays gone
    assert wild["middle"] == pytest.approx(more.MOST_GAIN) and wild["loss"] == 0
    gone = more.account_paths(0.5, 1.0, 100.0, 0.0, 50)
    assert gone["middle"] == -100 and gone["loss"] == 1.0 and gone["falls"][50] == 1.0
    assert more.expected(0.4, 2.0, 0.1) == pytest.approx(0.1) and more.expected(0.5, 1.0, 0.0) == 0


def test_the_size_waits_for_thirty_trades_and_uses_the_low_end():
    """29 trades: nothing. 40 with half won: the low end is under the plain rate, a quarter of the formula, capped; no edge means no size."""
    assert more.size_from_record(29, 29, 2.0, 0.1) == {"enough": False, "trades": 29}
    found = more.size_from_record(20, 40, 2.0, 0.0)
    low = more.low_win_rate(20, 40)
    assert 0.39 < low < 0.5 and found["full_pct"] == pytest.approx(100 * (2 * low - (1 - low)) / 2) and found["used_pct"] == pytest.approx(found["full_pct"] / 4)
    assert more.size_from_record(100, 100, 5.0, 0.0)["used_pct"] == pytest.approx(10.0)
    assert more.size_from_record(12, 40, 2.0, 0.1)["used_pct"] == 0 and more.size_from_record(40, 40, 0.1, 0.5)["used_pct"] == 0
    with pytest.raises(ValueError):
        more.low_win_rate(5, 4)


def test_a_hedge_is_whole_lots_and_never_larger_than_asked():
    """₹40 lakh with beta 1.25 move like ₹50 lakh; a lot is ₹16.25 lakh: half of it is 1.54 lots, so one. ₹50,000 needs none."""
    found = more.hedge({"AAA": 4_000_000.0}, {"AAA": 1.25}, 25_000.0, 65, 50.0)
    assert found["moves_like"] == 5_000_000 and found["lot_worth"] == 1_625_000 and found["exact"] == pytest.approx(1.538, abs=0.001) and found["lots"] == 1
    assert more.hedge({"AAA": 50_000.0}, {"AAA": 1.0}, 25_000.0, 65, 100.0)["lots"] == 0 and more.hedge({"AAA": 50_000.0}, {"AAA": -1.0}, 25_000.0, 65, 100.0)["exact"] == 0
    assert more.hedge({"AAA": 1_625_000.0}, {"AAA": 1.0}, 25_000.0, 65, 100.0)["lots"] == 1
    table = more.hedge_table(1_625_000.0, 25_000.0, 65, 1, (24_000.0, 100.0, 1, 65)).set_index("NIFTY moves %")
    assert (table["with futures sold ₹"].abs() < 1e-6).all() and table.loc[-10, "shares alone ₹"] == -162_500
    assert table.loc[-10, "with puts ₹"] == pytest.approx(-162_500 + 65 * (1_500 - 100)) and table.loc[5, "with puts ₹"] == pytest.approx(81_250 - 6_500)


def test_how_much_nifty_explains():
    """The same series: all. Noise: next to nothing. Too few days: refused."""
    a, b = market_days(), market_days(seed=2)
    assert more.explained(a, a) == pytest.approx(1.0) and more.explained(a, b) < 0.05
    with pytest.raises(ValueError):
        more.explained(a.head(30), a)


def test_all_positions_together_add_up_to_each_alone():
    """The sums equal `option_strategy` at the leg's own volatility and time; a future moves one for one; the worst case is the lowest cell."""
    rows = [leg(), leg(kind="PE", strike=24_500.0, premium=200.0), leg("AAA", "FUT", "SELL", 1_010.0, None, 500.0)]
    found = more.option_book(rows, MARKET, NOW)
    days = more.years_left(dt.date(2027, 1, 25), NOW) * 365
    alone = strategy.greeks(strategy.clean(rows[:2]), 25_000.0, days, 12.0)
    line = found["by_name"].iloc[0]
    assert line["volatility 1 point up ₹"] == pytest.approx(alone["vega"]) and line["a day of waiting ₹"] == pytest.approx(alone["theta"])
    assert line["1% up ₹"] == pytest.approx(alone["delta"] * 250 + alone["gamma"] * 250 ** 2 / 2)
    assert found["by_name"].iloc[1]["1% up ₹"] == pytest.approx(-5_000) and found["total"]["1% down ₹"] == pytest.approx(found["by_name"]["1% down ₹"].sum())
    assert found["grid"].set_index("everything moves %").loc[0, "volatility as now"] == 0 and found["worst"][0] == found["grid"].drop(columns="everything moves %").min().min()
    assert found["most"] is None and pd.isna(found["by_name"].iloc[1]["most to lose ₹"]) and found["stored"] == ["NIFTY"]


def test_the_most_to_lose_over_two_expiries_is_added():
    """Bought options: the premiums. A call sold in the near month against a bought one in the far month is still without a limit."""
    found = more.option_book([leg(), leg(premium=500.0, expiry=dt.date(2027, 2, 22))], MARKET, NOW)
    assert found["most"] == pytest.approx(65 * 800)
    assert more.option_book([leg(side="SELL"), leg(expiry=dt.date(2027, 2, 22))], MARKET, NOW)["most"] is None


def test_the_volatility_comes_from_the_price_or_the_store_or_the_row_is_refused():
    """A typed price gives its own volatility back; an impossible price falls back to the stored one; without either the row is named."""
    from iv_surface import black_scholes_price
    years = more.years_left(dt.date(2027, 1, 25), NOW)
    price = black_scholes_price(1_000.0, 1_050.0, years, 0.33, option_type="CE")
    found = more.option_book([leg("AAA", strike=1_050.0, **{"price now": price})], MARKET, NOW)
    assert found["stored"] == [] and found["by_name"].iloc[0]["volatility 1 point up ₹"] == pytest.approx(strategy.greeks(strategy.clean([leg(strike=1_050.0)]), 1_000.0, years * 365, 33.0)["vega"], rel=1e-6)
    assert more.option_book([leg(strike=20_000.0, **{"price now": 10.0})], MARKET, NOW)["stored"] == ["NIFTY"]
    with pytest.raises(ValueError, match="row 2: no volatility"):
        more.option_book([leg(), leg("AAA", strike=1_000.0, **{"price now": math.nan})], MARKET, NOW)


@pytest.mark.parametrize("bad,words", [({"underlying": None}, "row 1: choose the stock"), ({"kind": None}, "row 1: choose CE"), ({"strike": math.nan}, "row 1: strike"), ({"units": 0.0}, "row 1: units"), ({"expiry": pd.NaT}, "row 1: the expiry day is missing"), ({"expiry": None}, "row 1: the expiry day is missing"),
                                       ({"expiry": dt.date(2026, 12, 31)}, "row 1: expired"), ({"strike": 100.0}, "far from the price of NIFTY"), ({"kind": "FUT", "strike": 100.0}, "far from the price of NIFTY")])
def test_a_bad_row_is_named(bad, words):
    """No figure from a half-typed row."""
    with pytest.raises(ValueError, match=words):
        more.option_book([{**leg(), **bad}], MARKET, NOW)
    with pytest.raises(ValueError):
        more.option_book([], MARKET, NOW)


def test_the_last_hour_and_a_timestamp_from_the_table():
    """Time never falls under an hour; the table's own kind of date is taken."""
    late = dt.datetime(2027, 1, 25, 15, 29, tzinfo=more.IST)
    assert more.years_left(dt.date(2027, 1, 25), late) == pytest.approx(1 / 24 / 365)
    assert more.option_book([leg(expiry=pd.Timestamp("2027-01-25"))], MARKET, NOW)["most"] == pytest.approx(65 * 300)


def test_each_day_is_judged_by_the_days_before_it_only():
    """A crash on the last day changes no figure, its own included; the first one is made from the first 250 days."""
    calm = market_days(330)
    crash = calm.copy()
    crash.iloc[-1] = -0.30
    one, two = more.rolling_var(calm), more.rolling_var(crash)
    figures = [c for c in one if c != "return"]
    pd.testing.assert_frame_equal(one[figures], two[figures])
    assert one["past days 95"].iloc[0] == pytest.approx(np.percentile(calm.iloc[:250], 5)) and len(one) == 80 and (one["model 99"] < one["model 95"]).all()
    with pytest.raises(ValueError, match="at least 310"):
        more.rolling_var(calm.head(309))


def judged(hits, way="past days"):
    """The verdict on days that are worse (1) or not."""
    frame = pd.DataFrame({"return": np.where(hits, -2.0, 0.0)})
    for name in ("past days", "model"):
        for level in (95, 99):
            frame[f"{name} {level}"] = -1.0 if name == way else np.nan
    return more.judged(frame).set_index("level")


def test_the_verdicts():
    """25 of 500: right for 95, far too many for 99. None of 500: 95 was too high. All in one bunch: said. A blank way gives no row."""
    spread, bunch = np.zeros(500, bool), np.zeros(500, bool)
    spread[::20], bunch[100:125] = True, True
    fine = judged(spread)
    assert len(fine) == 2 and fine.loc["VaR 95", "verdict"] == "about right" and fine.loc["VaR 95", "worse days"] == 25 and fine.loc["VaR 99", "verdict"].startswith("too low")
    assert judged(np.zeros(500, bool)).loc["VaR 95", "verdict"].startswith("too high") and "bunches" in judged(bunch).loc["VaR 95", "verdict"]
    assert judged(np.zeros(100, bool)).loc["VaR 99", "verdict"] == "too few days to tell"


def test_the_model_sees_a_wild_time():
    """After calm days its volatility is under the long-run level, after wild ones above; a constant series gives nothing."""
    calm = market_days()
    wild = pd.concat([calm, pd.Series([0.04, -0.05, 0.045, -0.04, 0.05], index=pd.bdate_range("2027-01-04", periods=5))])
    a, b = more.tomorrow(calm), more.tomorrow(wild)
    assert b["vol_pct"] > 2 * a["vol_pct"] and b["vol_pct"] > b["usual_pct"] and b["var99_pct"] > b["var95_pct"] > 0
    assert more.tomorrow(calm * 0) is None and more.tomorrow(calm.head(100)) is None


def test_the_time_to_sell_by_hand():
    """₹1 lakh of a stock that trades ₹10 lakh a day, at a tenth of the trading: one day; ten days on a quiet one. A single busy day changes nothing."""
    bars = pd.DataFrame({"Close": 100.0, "Volume": [10_000.0] * 16 + [1_000.0, 1_000.0, 1_000.0, 9e9]})
    found = more.time_to_sell(100_000.0, bars, 10.0)
    assert found == {"of_day_pct": pytest.approx(10.0), "sessions": pytest.approx(1.0), "quiet_sessions": pytest.approx(10.0)}
    for bad in (bars.drop(columns="Volume"), bars.head(10), bars.assign(Volume=0.0)):
        with pytest.raises(ValueError):
            more.time_to_sell(1.0, bad, 10.0)
    assert [more.how_long(x) for x in (0.0001, 0.05, 0.5, 2.25, math.inf)] == ["under a minute", "about 19 minutes", "about 3.1 hours", "about 2.2 days", "cannot be sold"]

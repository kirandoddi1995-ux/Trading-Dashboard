"""PREREG32, on invented prices only."""
import json
import types

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import funds_lab as fl
import nse_industry

DAYS = pd.bdate_range("2022-01-03", periods=690)


def bars(seed: int = 1, stocks: int = 70) -> dict[str, pd.DataFrame]:
    """Stocks that follow one market with a share of 0.4 to 1.6 each, and have a mind of their own."""
    rng, out = np.random.default_rng(seed), {}
    whole = rng.normal(0, 0.01, len(DAYS))
    for s in range(stocks):
        step = (0.4 + 1.2 * s / (stocks - 1)) * whole + rng.normal(0, 0.008, len(DAYS))
        close = 100 * np.exp(np.cumsum(step))
        opened = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.002, len(DAYS)))
        out[f"S{s:03}"] = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.004, "Low": np.minimum(opened, close) * 0.996, "Close": close, "Volume": 1e5 * rng.integers(1000, 9000, len(DAYS))}, index=DAYS)
    return out


@pytest.fixture(scope="module")
def market() -> fl.Market:
    """One market for all."""
    return fl.Market(bars())


@pytest.fixture(autouse=True)
def short(monkeypatch):
    """The judged months lie in the invented years."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-08", "2024-06"))
    monkeypatch.setattr(cl, "HALF", "2023-12")
    monkeypatch.setattr(cl, "TAUGHT_FROM", "2022-12")
    monkeypatch.setattr(cl, "SHOWN", 5)
    monkeypatch.setitem(cl.MODEL, "max_iter", 5)
    monkeypatch.setattr(fl, "DRAWS", 300)
    monkeypatch.setattr(fl, "LEAST_LONG", 200)
    monkeypatch.setattr(fl, "LONG", 300)


class Skip(Exception):
    """As the authors' own."""


def stand_in() -> types.SimpleNamespace:
    """Two formulas and one that cannot be worked out, with the names of the borrowed module."""
    def evaluate(number, data, group, typical):
        """The first is the close, the second its opposite, the third is not possible."""
        assert set(data) == {"open", "high", "low", "close", "volume"} and typical.shape == data["close"].shape and len(group) == data["close"].shape[1]
        if number == 3:
            raise Skip("no data")
        return data["close"] * (1 if number == 1 else -1)
    return types.SimpleNamespace(FORMULAS={1: "", 2: "", 3: ""}, evaluate=evaluate, Skip=Skip)


def test_only_the_worst_are_replaced_and_only_by_better_ones():
    """As Qlib does it: two at most, none when no new one is better, one without a score first."""
    score = np.array([9.0, 8, 7, 6, 5, 4, np.nan])
    assert fl.replace([], score, 3, 2) == ([], [0, 1, 2])
    assert fl.replace([0, 1, 2], score, 3, 2) == ([], [])
    assert fl.replace([3, 4, 5], score, 3, 2) == ([4, 5], [0, 1])
    assert fl.replace([0, 1, 6], score, 3, 1) == ([6], [2])
    assert fl.replace([0, 1, 4], score, 3, 2) == ([4], [2])


def test_the_answer_itself_gains_and_costs_little(market):
    """Known coming weeks: a gain; two of twenty changed a week cost a tenth of everything."""
    evenings = cl.weeks(market.index)
    came = market.moves.held(cl.WEEK)[evenings]
    made, cost, told = fl.few_changes(market, came, evenings)
    assert made.iloc[1:].min() > 0 and told["changed"] == pytest.approx(0.1, abs=0.01) and cost.iloc[1:].max() <= 5 * 2 * cl.SIDE * 0.13 * 100
    assert fl.few_changes(market, came, evenings, changes=20)[0].mean() > made.mean()
    guessed = np.random.default_rng(2).random(came.shape)
    assert abs(fl.few_changes(market, guessed, evenings)[0].mean()) < 0.6
    less = fl.few_changes(market, came, evenings, without=(told["best"],))
    assert less[2]["best"] != told["best"] and fl.few_changes(market, came, evenings, late=1)[0].mean() < made.mean()


def test_everything_held_alike_makes_what_the_average_makes(market):
    """Seventy held of seventy, never changed, against the average: nothing in the first period."""
    evenings = cl.weeks(market.index)[90:]
    made, _, _ = fl.few_changes(market, np.tile(np.arange(70.0), (len(evenings), 1)), evenings, held=70, changes=0)
    whole = fl.few_changes(market, np.tile(np.arange(70.0), (1, 1)), evenings[:1], held=70, changes=0)[0]
    assert abs(whole).max() < 1e-9 and abs(made).max() < 1.0


def test_beta_is_found_and_the_market_taken_out(market):
    """0.4 to 1.6 come back drawn towards 1; the calm list then has nothing left of the market."""
    ends = fl.month_ends(market.index)
    ends = ends[market.index[ends] >= pd.Timestamp("2023-07-01")]
    beta = fl.betas(market, ends)
    asked = 0.6 * np.linspace(0.4, 1.6, 70) + 0.4
    assert np.corrcoef(beta[-1], asked)[0, 1] > 0.95 and abs(beta[-1] - asked).max() < 0.25
    made, cost, told = fl.few_changes(market, -beta, ends, changes=20, beta=beta)
    plain = fl.few_changes(market, -beta, ends, changes=20)[0]
    average = market.by_month(market.average)
    assert abs(np.corrcoef(made, average)[0, 1]) < abs(np.corrcoef(plain, average)[0, 1]) and cost.mean() < 0.3


def test_the_distance_from_the_usual_place():
    """A stock that swings around its industry: far above it now, so the distance is positive; one with a hole is blank."""
    rng = np.random.default_rng(4)
    peers = rng.normal(0, 0.01, (60, 3))
    swing = np.zeros((61, 3))
    for d in range(60):
        swing[d + 1] = 0.7 * swing[d] + rng.normal(0, 0.005, 3)
    swing[-1, 0], swing[-1, 1] = 0.05, -0.05
    own = 1.2 * peers + np.diff(swing, axis=0)
    own[5, 2] = np.nan
    s, beta, speed = fl.distances(own, peers)
    assert s[0] > 1.25 > -1.25 > s[1] and np.isnan(s[2]) and beta[0] == pytest.approx(1.2, abs=0.35) and speed[1] > 0


def test_a_swing_beside_the_industry_is_earned_and_noise_is_not(market, monkeypatch):
    """Prices that come back within days: the rule gains before cost; on prices of chance it does not."""
    names = ["a" if s % 2 else "b" for s in range(70)]
    made, cost, told = fl.residual(market, names)
    assert abs(made.mean()) < 0.35 and cost.mean() > 0 and told["trades"] > 50
    b, rng = bars(3), np.random.default_rng(8)
    for frame in b.values():
        swing = np.zeros(len(DAYS))
        for d in range(1, len(DAYS)):
            swing[d] = 0.8 * swing[d - 1] + rng.normal(0, 0.012)
        frame[["Open", "High", "Low", "Close"]] = frame[["Open", "High", "Low", "Close"]].mul(np.exp(swing), axis=0)
        frame["Open"] = np.r_[frame["Open"].iloc[0], frame["Close"].iloc[:-1]]
        frame["High"], frame["Low"] = frame[["Open", "High", "Close"]].max(axis=1), frame[["Open", "Low", "Close"]].min(axis=1)
    back = fl.residual(fl.Market(b), names)
    assert back[0].mean() > 3 * abs(made.mean()) and back[0].min() > 0
    assert fl.residual(fl.Market(b), names, late=1)[0].mean() < back[0].mean()


def test_the_residual_rule_knows_no_later_day(market):
    """Other prices from one day on leave all months before it as they were."""
    b, other = bars(), bars(9)
    cut = int(np.searchsorted(DAYS, pd.Timestamp("2024-02-01")))
    for s in b:
        later = other[s].iloc[cut:].copy()
        later[["Open", "High", "Low", "Close"]] *= b[s]["Close"].iloc[cut - 1] / other[s]["Close"].iloc[cut - 1]
        b[s].iloc[cut:] = later
    names = ["a"] * 70
    one, two = fl.residual(market, names)[0], fl.residual(fl.Market(b), names)[0]
    assert np.allclose(one[:"2023-12"], two[:"2023-12"]) and not np.allclose(one["2024-03":], two["2024-03":])


def test_formulas_are_ranked_among_the_large_and_averaged(market):
    """A formula and its opposite leave (almost) nothing; the impossible one is not counted."""
    value, used = fl.formulas(market.f, market.large, cl.weeks(market.index)[-3:], stand_in())
    assert used == 2 and value.shape == (3, 70) and np.nanmax(abs(value)) < 0.02


def test_the_whole_way(market, monkeypatch):
    """All four rules with their variants run through and print plain figures."""
    monkeypatch.setattr(cl, "JUDGED", ("2024-01", "2024-07"))
    monkeypatch.setattr(cl, "HALF", "2024-03")
    out = fl.study(market, stand_in())
    assert set(out["judged"]) == {"qlib, few changes", "101 formulas, few changes", "low beta", "beside its industry"} and out["formulas"] == 2 and out["months"] == 7 and json.dumps(out)
    assert all("without its best stock" in r["critic"] and "best" not in r["described"] and len(r["critic"]) >= 6 for r in out["judged"].values())
    seen = fl.check(market, stand_in())
    assert seen["formulas_possible"] == 2 and not seen["ready"]


def test_the_look_asks_for_luck_halves_and_the_critic(monkeypatch):
    """One good rule, one of chance, one that hangs on its best stock."""
    monkeypatch.setattr(fl, "DRAWS", 20_000)
    monkeypatch.setattr(fl, "LEVEL", 0.001)
    index = pd.period_range("2016-01", "2025-01", freq="M")
    noise = np.random.default_rng(5)
    good, weak = pd.Series(1 + noise.normal(0, 1, 109), index), pd.Series(noise.normal(0, 1, 109), index)
    out = fl.look({"a": good, "b": weak, "c": good}, {"a": {"x": good}, "b": {"x": weak}, "c": {"x": good * -1}}, {k: {} for k in "abc"})
    assert [out[k]["status"] for k in "abc"] == ["CANDIDATE", "NOT SHOWN", "NOT SHOWN"]


def test_keys_and_borrowed_formulas_never_meet(monkeypatch, tmp_path):
    """Reading without keys stops; judging with a key stops before the borrowed module is loaded."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert fl.main(["--read", "--bars", str(tmp_path / "x")]) == 1
    monkeypatch.setenv("DATABASE_URL", "x")
    assert fl.main(["--study", "--bars", str(tmp_path / "x")]) == 1


def test_a_wrong_opening_price_is_counted():
    """Ten times too high on one day: two steps no share can make."""
    b = bars()
    b["S060"].iloc[600, 0] *= 10.0
    b["S060"].iloc[600, 1] = b["S060"].iloc[600, 0]
    seen = fl.odd_opens(fl.Market(b), ["a"] * 70)
    clean = fl.odd_opens(fl.Market(bars()), ["a"] * 70)
    assert seen["odd_steps_large"] == 2 and seen["largest_step_pct"] > 500 and clean["odd_steps_all"] == 0 and seen["largest_industry_step_pct"] > 7 > clean["largest_industry_step_pct"]


def test_a_wrong_opening_price_no_longer_moves_the_residual_rule():
    """Five of them in one stock of the industry leave the months as they are without them, but for the days themselves."""
    b, names = bars(), ["a" if s % 2 else "b" for s in range(70)]
    for day in (430, 470, 510, 550, 600):
        b["S061"].iloc[day, 0] *= 10.0
        b["S061"].iloc[day, 1] = b["S061"].iloc[day, 0]
    clean, odd = fl.residual(fl.Market(bars()), names)[0], fl.residual(fl.Market(b), names)[0]
    assert abs(odd - clean).max() < 0.05


def test_a_share_that_has_grown_counts_like_any_other():
    """The same days after a rise to thirty times the price: the same result."""
    names, grown = ["a" if s % 2 else "b" for s in range(70)], bars()
    for s, frame in grown.items():
        if s < "S035":
            path = np.minimum(np.exp(np.arange(len(DAYS)) * 0.02), 30.0)
            frame[["Open", "High", "Low", "Close"]] = frame[["Open", "High", "Low", "Close"]].mul(path, axis=0)
    one, two = fl.residual(fl.Market(bars()), names), fl.residual(fl.Market(grown), names)
    assert abs(one[0] - two[0]).max() < 0.02 and fl.Market(grown).moves.level[-1].max() > 20


def test_an_industry_with_few_stocks_is_no_failure(market):
    """Nothing to average: counts of zero."""
    seen = fl.odd_opens(market, [str(n) for n in range(70)])
    assert seen["industry_days_over_15_pct"] == 0 and seen["largest_industry_step_pct"] == 0.0


def test_the_second_run_holds_the_residual_rule_alone(market):
    """One line with its variants and the critic."""
    out = fl.again(market)
    assert set(out["judged"]) == {"beside its industry"} and out["judged"]["beside its industry"]["status"] in ("CANDIDATE", "NOT SHOWN") and json.dumps(out)


def test_every_member_has_an_industry():
    """The residual rule needs it."""
    known = nse_industry.members()
    assert len(known) > 450 and all(row["industry"] for row in known.values())

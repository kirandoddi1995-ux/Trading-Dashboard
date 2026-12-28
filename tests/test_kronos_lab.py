"""PREREG30, on invented prices and without the borrowed model."""
import json

import numpy as np
import pandas as pd
import pytest

import kronos_lab as kl

DAYS = pd.bdate_range("2023-01-02", "2025-02-28")


def bars(seed: int = 1, stocks: int = 80) -> dict[str, pd.DataFrame]:
    """Invented daily bars that do not depend on each other."""
    rng, out = np.random.default_rng(seed), {}
    for s in range(stocks):
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, len(DAYS))))
        opened = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.004, len(DAYS)))
        out[f"S{s:03}"] = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.004, "Low": np.minimum(opened, close) * 0.996, "Close": close, "Volume": 1e5 * rng.integers(1000, 9000, len(DAYS))}, index=DAYS)
    return out


@pytest.fixture(scope="module")
def market() -> kl.Market:
    """One market for all tests that do not change it."""
    return kl.Market(bars())


def test_only_sessions_after_the_models_own_candles_are_asked(market):
    """July 2024 to February 2025, though earlier bars are there."""
    coming = [market.index[e + 1] for e in market.evenings]
    assert str(coming[0].date()) == "2024-07-01" and str(coming[-1].date()) == "2025-02-27" and len(coming) >= kl.LEAST_DAYS


def test_the_question_does_not_know_the_answer():
    """Other prices from the next session on: the same stocks, the same question."""
    a, b = bars(), bars()
    evening = kl.Market(a).evenings[40]
    for s, other in bars(9).items():
        other[["Open", "High", "Low", "Close"]] *= b[s]["Close"].iloc[evening] / other["Close"].iloc[evening]          # goes on from the same price
        b[s].iloc[evening + 1:] = other.iloc[evening + 1:]
    one, two = kl.Market(a), kl.Market(b)
    mine = one.stocks(evening)
    assert (mine == two.stocks(evening)).all() and len(mine) == 80
    x, known, coming = one.question(evening, mine)
    assert all((p == q).all() for p, q in zip((x, known, coming), two.question(evening, mine), strict=True))
    assert x.shape == (80, kl.CONTEXT, 6) and known.shape == (kl.CONTEXT, 5) and coming.tolist()[0][3] == DAYS[evening + 1].day
    assert x[3, -1, 3] == a["S003"]["Close"].iloc[evening] and x[3, -1, 5] == pytest.approx(a["S003"][["Open", "High", "Low", "Close"]].iloc[evening].mean() * a["S003"]["Volume"].iloc[evening])


def test_a_stock_with_a_hole_is_not_asked():
    """One missing close within the year before the evening."""
    b = bars()
    b["S005"].iloc[300, 3] = np.nan
    market = kl.Market(b)
    evening = next(e for e in market.evenings if e > 330)
    assert 5 not in market.stocks(evening) and len(market.stocks(evening)) == 79


def test_one_who_knows_passes_and_one_who_guesses_does_not(market, monkeypatch):
    """The look with two invented models."""
    monkeypatch.setattr(kl, "DRAWS", 40_000)
    monkeypatch.setattr(kl, "LEVEL", 0.001)
    rng, turn = np.random.default_rng(2), iter(market.evenings)

    def knows(x, known, coming, seed):
        """Half of the answer, half noise."""
        evening = next(turn)
        came = market.day[evening + 1, market.stocks(evening)]
        return came + rng.normal(0, came.std() * 3, len(came))
    good = kl.look(kl.days(market, knows))
    assert good["status"] == "CANDIDATE" and good["rank_correlation"] > 0.2 and good["described"]["first_ten"] > 0 > good["described"]["last_ten"]
    bad = kl.look(kl.days(market, lambda x, known, coming, seed: np.random.default_rng(seed).normal(size=len(x))))
    assert bad["status"] == "NOT SHOWN" and bad["chance_of_luck"] > 0.001 and json.dumps(bad)


def test_too_few_sessions_give_no_verdict_and_a_flat_forecast_no_rank():
    """The two ends of the scale."""
    assert kl.look(pd.DataFrame({"model": [0.1] * 5}))["status"] == "NO VERDICT"
    assert kl.ranks(np.zeros(5), np.arange(5.0)) == 0.0 and kl.ranks(np.arange(5.0), np.arange(5.0) ** 3) == pytest.approx(1.0)


def test_the_borrowed_program_never_runs_beside_a_key(monkeypatch, tmp_path, caplog):
    """A key in the surroundings ends the run before anything is loaded; without keys nothing is read."""
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "x")
    assert kl.main(["--check", "--bars", str(tmp_path / "none")]) == 1 and "beside a key" in caplog.text
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert kl.main(["--read", "--bars", str(tmp_path / "none")]) == 1


class Sheet(np.ndarray):
    """As much of a tensor as the program uses."""

    def unsqueeze(self, dim):
        """One more axis."""
        return np.expand_dims(self, dim).view(Sheet)

    def repeat(self, *times):
        """The whole, repeated."""
        return np.tile(np.asarray(self), times).view(Sheet)

    def repeat_interleave(self, times, dim=0):
        """Each line, repeated."""
        return np.repeat(np.asarray(self), times, axis=dim).view(Sheet)

    def mean(self, dim=None, **kw):
        """The mean over one axis."""
        return np.asarray(self).mean(axis=dim, **kw).view(Sheet) if dim is not None else np.asarray(self).mean(**kw)

    def numpy(self):
        """A plain array."""
        return np.asarray(self)


class Torch:
    """As much of torch as the program uses."""

    @staticmethod
    def manual_seed(seed):
        """Nothing is drawn here."""

    @staticmethod
    def from_numpy(x):
        """An array as a sheet."""
        return x.view(Sheet)

    @staticmethod
    def cat(parts, dim):
        """Side by side."""
        return np.concatenate(parts, axis=dim).view(Sheet)

    class no_grad:
        """Nothing to switch off."""

        def __enter__(self):
            """In."""

        def __exit__(self, *_):
            """Out."""


class Echo:
    """Model and tokenizer in one: it forecasts that the last known step is made once more."""

    def encode(self, x, half):
        """The scaled closes as words; the second half says nothing."""
        return x[:, :, 3], 0 * x[:, :, 3]

    def decode_s1(self, rough, fine, when):
        """The next close, as the only 'logit' of each place."""
        assert when.shape == (len(rough), kl.CONTEXT, 5)
        nexts = np.zeros((*rough.shape, 1)).view(Sheet)
        nexts[:, -1, 0] = 2 * rough[:, -1] - rough[:, -2]
        return nexts, nexts

    def decode_s2(self, context, first):
        """Nothing new."""
        assert len(context) == len(first)
        return 0 * context

    def decode(self, whole, half):
        """The words as candles again."""
        out = np.zeros((*whole[0].shape, 6)).view(Sheet)
        out[:, :, 3] = whole[0]
        return out


def pick(likely, **how):
    """The only answer there is."""
    assert how["top_p"] == kl.SURE and how["temperature"] == kl.WARMTH
    return likely


def test_the_quick_way_asks_each_stock_for_itself_and_scales_back(market):
    """More stocks than fit in one batch; a price that goes on by its last step."""
    evening = market.evenings[3]
    mine = market.stocks(evening)
    x, known, coming = market.question(evening, mine)
    x = 100 + (x - x.mean(axis=1, keepdims=True)) / x.std(axis=1, keepdims=True)
    said = kl.asker(Echo(), Echo(), Torch, pick)(x, known, coming, 1)
    assert len(mine) > kl.BATCH and said == pytest.approx((2 * x[:, -1, 3] - x[:, -2, 3]) / x[:, -1, 3] - 1.0, abs=1e-6)


def test_the_comparison_sees_a_difference(market):
    """The authors' program is played by one that agrees and by one that is 1% off."""
    class Theirs:
        """Their predictor with the forecast of Echo."""
        off = 0.0

        def __init__(self, model, tokens, device, max_context):
            """As theirs is begun."""

        def predict_batch(self, frames, known, coming, ahead, **how):
            """One frame a stock."""
            assert ahead == 1 and how["top_k"] == 1 and len(known[0]) == kl.CONTEXT and coming[0].iloc[0] > known[0].iloc[-1]
            return [pd.DataFrame({"close": [(2 * f["close"].iloc[-1] - f["close"].iloc[-2]) * (1 + self.off)]}) for f in frames]
    assert kl.compare(market, Echo(), Echo(), Torch, Theirs, pick) < 0.001
    Theirs.off = 0.01
    assert kl.compare(market, Echo(), Echo(), Torch, Theirs, pick) == pytest.approx(1.0, abs=0.1)

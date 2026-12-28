"""factor_view on invented days: planted leans are found, chance is not, shares add up, missing figures are said."""
import datetime as dt
import re

import numpy as np
import pandas as pd
import pytest

import factor_view as fv

DAYS = pd.bdate_range("2025-10-31", periods=260)


def rows(seed=1, days=DAYS, leave_out=()):
    """Stored index closes as `index_analytics.stored_rows` gives them: a market and six indices with a way of their own."""
    r = np.random.default_rng(seed)
    market = r.normal(0.03, 0.8, len(days))
    own = {k: r.normal(0, 0.5, len(days)) for k in ("nifty smallcap 250", "nifty200 momentum 30", "nifty200 value 30", "nifty200 quality 30", "nifty100 low volatility 30")}
    series = {"nifty 500": market, "nifty 100": market + r.normal(0, 0.05, len(days)), "nifty 200": market + r.normal(0, 0.05, len(days)), **{k: market + v for k, v in own.items()}}
    return [{"name": k, "key": k, "date": d.date(), "change_pct": float(x[n]), "close": 1.0} for k, x in series.items() for n, d in enumerate(days) if (k, n) not in leave_out]


def book(styles, leans, noise=0.4, seed=5):
    """Daily returns (0.01 = 1%) of one stock with these leans."""
    r = np.random.default_rng(seed)
    return (styles.to_numpy() @ np.asarray(leans, dtype=float) + r.normal(0, noise, len(styles))) / 100.0


def test_planted_leans_are_found_and_the_rest_is_not_clear():
    """1.2 with the market, small companies +0.8, strong risers -0.6; nothing else."""
    styles = fv.style_returns(rows())
    assert list(styles.columns) == list(fv.STYLES) and len(styles) == 260
    rets = pd.DataFrame({"AAA": book(styles, [1.2, 0.8, -0.6, 0, 0, 0])}, index=styles.index)
    found = fv.fit(rets, {"AAA": 1000.0}, styles)
    lean, t = found["table"]["lean"], found["table"]["t"].abs()
    assert lean.to_numpy() == pytest.approx([1.2, 0.8, -0.6, 0, 0, 0], abs=0.17)
    assert (t.iloc[:3] > 8).all() and (t.iloc[3:] < fv.CLEAR).all()
    assert found["table"]["share"].sum() + found["own"] == pytest.approx(100.0)
    said = " ".join(fv.words(found, 1))
    assert "moved about **1.2%** the same way" in said and "behaves like small companies" in said and "When small companies did 1% better than large companies, it gained about 0." in said
    assert "behaves like stocks that lagged" in said and re.search(r"When strong risers did 1% better than the others, it lost about 0\.[567]%", said) and "Cheap" not in said and "The stock itself" in said
    table = fv.shown(found)
    assert table["clear?"].tolist() == ["yes", "yes", "yes", "not clear", "not clear", "not clear", ""] and table.iloc[-1, 0] == "The stocks' own news"


def test_the_market_sentence_follows_what_is_clear():
    """Chance: no clear tie. Clearly against it: said so."""
    styles = fv.style_returns(rows())
    for leans, noise, words in (([0.05, 0, 0, 0, 0, 0], 2.0, "no clear tie to the whole market"), ([-0.7, 0, 0, 0, 0, 0], 0.4, "moved about **0.7%** the other way")):
        found = fv.fit(pd.DataFrame({"AAA": book(styles, leans, noise=noise)}, index=styles.index), {"AAA": 1.0}, styles)
        assert words in fv.words(found, 1)[0]


def test_the_books_lean_is_the_average_of_its_stocks():
    """Weighted by money; the same figures as an ordinary regression."""
    styles = fv.style_returns(rows())
    rets = pd.DataFrame({"AAA": book(styles, [1, 1, 0, 0, 0, 0]), "BBB": book(styles, [0.5, 0, 0, 1, 0, 0], seed=6)}, index=styles.index)
    found = fv.fit(rets, {"AAA": 3000.0, "BBB": 1000.0}, styles)
    assert (found["stocks"].T @ [0.75, 0.25]).to_numpy() == pytest.approx(found["table"]["lean"].to_numpy())
    y = rets.to_numpy() @ [75.0, 25.0]
    beta, *_ = np.linalg.lstsq(np.c_[np.ones(260), styles.to_numpy()], y, rcond=None)
    assert found["table"]["lean"].to_numpy() == pytest.approx(beta[1:])
    assert "these 2 stocks' own news" in " ".join(fv.words(found, 2))


def test_a_book_like_the_index_is_said():
    """Almost no news of its own; no style."""
    styles = fv.style_returns(rows())
    rets = pd.DataFrame({s: book(styles, [1, 0, 0, 0, 0, 0], noise=0.05, seed=n) for n, s in enumerate("AB")}, index=styles.index)
    said = " ".join(fv.words(fv.fit(rets, {"A": 1.0, "B": 1.0}, styles), 2))
    assert "an index fund would have moved much the same" in said and "no clear lean" in said


def test_missing_days_are_left_out_and_too_few_are_said():
    """A day without one index is no day; under LEAST common days, no value and no movement: the reason."""
    styles = fv.style_returns(rows(leave_out={("nifty 100", 7), ("nifty200 value 30", 9)}))
    assert len(styles) == 258 and DAYS[7] not in styles.index
    late = pd.DataFrame({"AAA": np.full(100, 0.01)}, index=DAYS[-100:])
    with pytest.raises(ValueError, match="only 100 sessions"):
        fv.fit(late, {"AAA": 1.0}, styles)
    with pytest.raises(ValueError, match="no value"):
        fv.fit(late, {"AAA": 0.0}, styles)
    with pytest.raises(ValueError, match="do not move enough"):
        fv.fit(pd.DataFrame({"AAA": np.zeros(len(DAYS))}, index=DAYS), {"AAA": 1.0}, styles)
    assert fv.style_returns([]).empty
    with pytest.raises(ValueError, match="only 0 sessions"):
        fv.fit(late, {"AAA": 1.0}, fv.style_returns([]))


def test_it_reads_the_stored_shape(monkeypatch):
    """`index_analytics.read` gives {trade_date, detail}: names in any spelling, the change is the second figure."""
    detail = {"Nifty 500": [100.0, 0.5, None, None, None], "Nifty Smallcap 250": [1.0, 1.5, None, None, None], "Nifty 100": [1.0, 0.4, None, None, None], "Nifty 200": [1.0, 0.5, None, None, None], "Nifty200 Momentum 30": [1.0, 0.7, None, None, None],
              "Nifty200 Value 30": [1.0, 0.1, None, None, None], "NIFTY200 Quality 30": [1.0, 0.5, None, None, None], "Nifty100 Low Volatility 30": [1.0, 0.2, None, None, None]}
    monkeypatch.setattr(fv.ia, "read", lambda repo, since: [{"trade_date": dt.date(2026, 12, 28), "detail": detail}])
    got = fv.read(None, None)
    assert got.iloc[0].to_numpy() == pytest.approx([0.5, 1.1, 0.2, -0.4, 0.0, -0.2]) and got.index[0] == pd.Timestamp("2026-12-28")

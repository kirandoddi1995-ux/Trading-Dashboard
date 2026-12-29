"""Try your own rule: the sums, luck, and the page, on invented prices."""
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import try_rule as tr

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "Try_A_Rule.py"
AVERAGES, HIGHS, RSI, FALL = tr.RULES


def bars(seed: int = 1, days: int = 1500, swing: float = 0.0) -> pd.DataFrame:
    """Prices of chance; with `swing` they move in long waves that averages can follow."""
    rng = np.random.default_rng(seed)
    step = rng.normal(0.0003, 0.012, days) + swing * np.sin(np.arange(days) / 60.0)
    close = 100 * np.exp(np.cumsum(step))
    opened = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.002, days))
    return pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.003, "Low": np.minimum(opened, close) * 0.997, "Close": close, "Volume": 1e6}, index=pd.bdate_range("2020-01-01", periods=days))


def test_holding_is_what_the_price_did_and_a_rule_that_is_always_in_makes_the_same():
    """Always in: the same as holding, bought once, sold once, both with their cost."""
    b = bars()
    out = tr.judge(AVERAGES, b, (50, 200), 0.1, find=lambda rule, whole, first, second: np.ones(len(whole), dtype=bool))
    opened, last, days = b["Open"].iloc[tr.WARM_UP], b["Close"].iloc[-1], len(b) - tr.WARM_UP
    asked = ((last / opened * 0.999 ** 2) ** (tr.YEAR / days) - 1) * 100
    assert out["holding"] == pytest.approx(asked) and out["yours"] == pytest.approx(asked) and out["trades"] == 1 and out["in_market_pct"] == 100 and out["luck_pct"] == 100
    assert out["tried"] == 64 and out["better_than_holding"] == 0 and out["curves"]["Your rule"].iloc[-1] == pytest.approx(last / opened * 0.999 ** 2)


def test_a_signal_is_traded_at_the_next_opening_price():
    """In only on the evening of one day: what the next session made from its opening to the one after, less two costs."""
    b = bars()
    day = 700
    out = tr.judge(AVERAGES, b, (50, 200), 0.1, find=lambda rule, whole, first, second: np.arange(len(whole)) == day)
    assert out["trades"] == 1 and out["curves"]["Your rule"].iloc[-1] == pytest.approx(b["Open"].iloc[day + 2] / b["Open"].iloc[day + 1] * 0.999 ** 2)


@pytest.mark.parametrize("rule", list(tr.RULES))
def test_no_rule_knows_a_later_day(rule):
    """Other prices from day 900 on leave every decision before it as it was."""
    b, other = bars(), bars()
    other.iloc[900:, :4] *= 1.4
    for pair in tr.grid(rule)[::9]:
        one, two = tr.inside(rule, b, *pair), tr.inside(rule, other, *pair)
        assert len(one) == len(b) and np.array_equal(one[:900], two[:900])


def test_the_rules_do_what_they_say():
    """A new high goes in, a new low out; a low RSI in; after a fall in for so many days."""
    line = pd.Series(np.r_[np.full(300, 100.0), 101.0, np.full(20, 100.9), 90.0, np.full(30, 90.0)])
    b = pd.DataFrame({"Open": line, "High": line, "Low": line, "Close": line})
    high = tr.inside(HIGHS, b, 20, 10)
    assert not high[299] and high[300:321].all() and not high[321:].any()
    fell = tr.inside(FALL, b, 5, 3)
    assert np.flatnonzero(fell).tolist() == [321, 322, 323, 324, 325, 326]          # still five days under it when the first three are over
    low = tr.inside(RSI, b, 30, 70)
    assert not low[320] and low[321]


def test_luck_is_told_from_skill():
    """Waves can be followed; on chance the best of 64 looks good and is called luck."""
    good, chance = tr.judge(AVERAGES, bars(3, swing=0.012), (20, 80), 0.1), tr.judge(AVERAGES, bars(4), (20, 80), 0.1)
    assert good["yours"] > good["holding"] and good["luck_pct"] < 5 and "longer look, not money" in tr.in_words(good)
    assert chance["best_luck_pct"] > 5 and "longer look" not in tr.in_words(chance)
    several = [tr.judge(AVERAGES, bars(s), (20, 80), 0.1)["best_luck_pct"] for s in range(10, 30)]
    assert sum(x <= 5 for x in several) <= 4


def test_shifting_by_nothing_is_the_rule_itself():
    """The quick sum over all shifts against the plain one."""
    rng = np.random.default_rng(6)
    held, steps = rng.random((3, 200)) > 0.5, rng.normal(0, 0.01, 200)
    all_of_them = tr.shifted(held, steps)
    assert np.allclose(all_of_them[:, 0], (held * steps).sum(axis=1)) and np.allclose(all_of_them[:, 37], (np.roll(held, 37, axis=1) * steps).sum(axis=1))


def test_each_shifted_series_pays_for_its_own_trades():
    """Counted one by one for every shift; no shift is what the rule itself paid."""
    held = np.array([[0, 1, 1, 0, 0, 1, 0, 1], [1, 1, 0, 0, 0, 0, 0, 1], [1] * 8, [0] * 8], dtype=bool)
    counted = np.array([[np.abs(np.diff(np.r_[0, np.roll(row, k).astype(int), 0])).sum() for k in range(8)] for row in held])
    assert np.array_equal(tr.sides(held), counted)


def test_the_deepest_fall_counts_from_the_money_it_began_with():
    """A loss on the first day is a fall."""
    assert tr._deepest(np.array([0.8, 0.8, 0.9])) == pytest.approx(20.0) and tr._deepest(np.array([1.1, 0.99])) == pytest.approx(10.0)


def test_a_split_and_a_short_history_are_not_tried():
    """The history begins after the split; when too little is left it is said."""
    b = bars()
    b.iloc[400:, :4] /= 10.0
    assert len(tr.usable(b)) == 1100
    b.iloc[1200:, :4] /= 10.0
    with pytest.raises(ValueError, match="only 300 usable days"):
        tr.usable(b)


def test_the_words_never_praise_a_rule_that_stands_behind():
    """Each kind of answer; a rule that never bought is said."""
    base = tr.judge(AVERAGES, bars(4), (20, 80), 0.1)
    say = lambda **how: tr.in_words({**base, "trades": 9, "yours": 12.0, "holding": 8.0, "luck_pct": 1.0, "best_luck_pct": 1.0, "first_best_then": 9.0, "holding_then": 8.0, **how})
    assert "longer look" in say() and "Nothing here speaks for the rule" in say(yours=7.0) and "luck explains it" in say(best_luck_pct=30.0) and "That is no proof" in say(first_best_then=5.0) and "never bought" in say(trades=0) and "about the same" in say(yours=8.2)


@pytest.fixture
def page(monkeypatch):
    """Opens the page; `answer`: the bars, or what reading them raises."""
    import candle_relay
    import momentum_paper
    import page_stocks
    import scan_guard
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(answer=None):
        """Run it."""
        st.cache_data.clear()

        def load(key):
            """The bars or the failure."""
            if isinstance(answer, Exception):
                raise answer
            return bars() if answer is None else answer
        monkeypatch.setattr(candle_relay, "client", lambda url: None)
        monkeypatch.setattr(momentum_paper, "upstox_loader", lambda token, **how: load)
        monkeypatch.setattr(scan_guard, "guarded", lambda read, key: read(key))
        monkeypatch.setattr(page_stocks, "members", lambda url: {"AAA": {"isin": "INEAAA", "name": "Alpha", "industry": "X"}})
        for name, value in {"DATABASE_URL": "postgresql://x", "UPSTOX_ANALYTICS_TOKEN": "T", "QUANT_ALLOW_INSECURE_LOCAL": "1"}.items():
            monkeypatch.setenv(name, value)
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def test_the_page_answers_for_every_rule(page):
    """Nothing is read before a stock is chosen; then each rule gives its answer."""
    out = page()
    assert not out.exception and "Choose a stock to begin." in out.info[0].value and not out.metric
    out.selectbox[0].select("AAA: Alpha").run()
    for rule in tr.RULES:
        out.radio[0].set_value(rule).run()
        assert not out.exception and len(out.metric) == 4 and out.markdown[0].value and any("** settings did better than holding" in m.value for m in out.markdown), rule


def test_the_page_says_why_it_has_no_answer(page):
    """The scan, the token, a short history and any other failure, without the provider's text."""
    import scan_guard
    for fault, kind, words in ((scan_guard.ScanWindowOpen(), "info", "live scan"), (PermissionError(), "error", "rejected the server's token"), (bars(days=300), "warning", "only 300 usable days"), (OSError("secret"), "error", "could not be read")):
        out = page(fault)
        out.selectbox[0].select("AAA: Alpha").run()
        said = " ".join(e.value for e in getattr(out, kind))
        assert not out.exception and words in said and "secret" not in said and not out.metric


def test_the_page_signs_in_first_and_sends_nothing():
    """The rule for every page."""
    text = PAGE.read_text(encoding="utf-8")
    assert text.index("require_streamlit_auth(st)") < text.index("import page_stocks") and not any(w in text for w in ("import requests", "INSERT", "UPDATE ", "DELETE", "place_order", "order/place", "import app\n"))
    assert dt.date.today() and "no order is sent" in text

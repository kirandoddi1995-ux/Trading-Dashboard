"""The page "Top 3" on invented days: calls with their reasons, none, what came of them, an old or empty book, and one that cannot be read."""
import datetime as dt
from pathlib import Path

import pytest

import page_stocks
import top_three as three
import top_three_view as view
from tests.test_market_home_page import FAKE_URL

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Top_Three.py"
TODAY = dt.datetime.now(page_stocks.IST).date()
START = {n: w for n, (w, _, _) in three.REASONS.items()}
UP = {"s": "INFY", "side": 1, "score": 0.05, "chance": 52.0, "p": 1500.0, "low": 1432.4, "high": 1571.0, "why": [["profit", 0.02, 0.9], ["owners_buy", 0.02, 1.0]]}
DOWN = {"s": "TCS", "side": -1, "score": -0.05, "chance": 52.0, "p": 3000.0, "why": [["profit", -0.02, -0.5], ["trouble", -0.03, 1.0]]}


def book(calls=(), done=(), learned=0, order=()):
    """One morning."""
    return {"calls": list(calls), "weights": START, "learned": learned, "done": list(done), "order": list(order)}


def over(day, stock, side, made, lead):
    """One ended call."""
    return {"day": day.isoformat(), "s": stock, "side": side, "entry": 1.0, "exit": 1.0, "made": made, "lead": lead}


@pytest.fixture
def page(monkeypatch):
    """Opens the page with these rows."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(rows=(), fail=None, url=FAKE_URL):
        """Run it."""
        st.cache_data.clear()

        class Repo:
            """Answers the one question."""

            def __init__(self, *a, **k):
                """Nothing to open."""

            def ensure_schema(self):
                """There."""
                if fail:
                    raise fail

            def connect(self):
                """Itself."""
                return self

            __enter__ = connect

            def __exit__(self, *_):
                """Nothing to close."""
                return False

            def execute(self, sql, params=None):
                """The rows of this question."""
                self.rows = [(d, [b]) for d, b in rows] if sql == three.PAGE_SQL and params == ("models", "prereg45-v1") else []
                return self

            def fetchall(self):
                """All."""
                return self.rows
        monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def text(app):
    """All words."""
    return " ".join(str(x.value) for kind in ("markdown", "caption", "info", "warning", "subheader") for x in getattr(app, kind))


def test_two_calls_and_what_came_before(page):
    """Direction, chance, range and reasons in words; right, wrong and without a price apart; what still runs."""
    ago = lambda n: TODAY - dt.timedelta(days=n)          # noqa: E731
    app = page([(ago(9), book([UP, DOWN, UP | {"s": "ITC"}])), (ago(2), book([UP | {"s": "SBIN"}])), (ago(1), book([UP, DOWN], [over(ago(9), "INFY", 1, 2.0, 1.5), over(ago(9), "TCS", -1, 1.0, -0.5), over(ago(9), "ITC", 1, None, None)], 1, [[ago(9).isoformat(), 0.02, 490]]))])
    said = text(app)
    assert not app.exception and "May go up" in said and "May go down" in said and "₹1,432 to ₹1,571" in said
    assert "- profit higher than a year before" in said and "- profit lower than a year before" in said and "- trouble reported to the exchange" in said and "trial" in said
    assert [(m.label, m.value) for m in app.metric] == [("Chance", "52 in 100"), ("Chance", "52 in 100"), ("Calls that are over", "2"), ("Went the way it said", "50 in 100"), ("Beat the average stock", "100 in 100")]
    lines = app.dataframe[0].value
    assert list(lines["right?"]) == ["yes", "yes", ""] and list(lines["the stock"]) == ["+2.0%", "+1.0%", "no price"] and "**Still running:** SBIN (up" in said and "luck alone gives 0 to 100" in said
    assert [b.label for b in app.button if str(b.key).startswith("three_")] == ["Open INFY", "Open TCS"]
    assert len(app.dataframe[1].value) == len(three.REASONS)


def test_none_an_old_book_and_no_book(page):
    """No call is said so; a morning that failed warns; before the first day it says when."""
    app = page([(TODAY - dt.timedelta(days=1), book())])
    assert not app.exception and "None today" in text(app) and "No call is over yet" in text(app) and not app.warning
    assert "did not run" in page([(TODAY - dt.timedelta(days=6), book())]).warning[0].value and "4 January" in page().info[0].value


def test_what_cannot_be_read(page):
    """The kind of the error only, or that there is no database."""
    assert "OSError" in page(fail=OSError("postgres://secret")).error[0].value and "not configured" in page(url="").info[0].value


def test_the_verdict_is_told_only_after_the_last_day():
    """Counting before, the verdict from the registered day on, and no new calls."""
    class Said:
        """Keeps what is written."""

        def __init__(self):
            """Empty."""
            self.words = []

        def __getattr__(self, name):
            """Every way to write."""
            def write(*a, **k):
                """Keep it."""
                self.words.append(str(a[0]) if a else "")
                return [self] * 3 if name == "columns" else self
            return write

        __enter__ = lambda self: self          # noqa: E731

        def __exit__(self, *_):
            """Nothing."""
            return False
    for today, words in ((dt.date(2027, 6, 29), "Judged once"), (three.END, "The verdict of 30 June 2027"), (dt.date(2027, 7, 1), "The trial ended")):
        st = Said()
        view.show(st, [(dt.date(2027, 6, 28), book())], today, {}, None, lambda *a: (0.0, 0.0))
        assert any(words in w for w in st.words) and any("Judged once" in w for w in st.words) is (today < three.END)
        assert any("A trial" in w for w in st.words) is (today <= three.END)
    st = Said()
    view.show(st, [(dt.date(2027, 1, 4), book([UP]))], dt.date(2027, 1, 5), {}, lambda stock: None, None)
    first = [next(n for n, w in enumerate(st.words) if words in w) for words in ("A trial", "INFY", "May go up")]
    assert first == sorted(first)


def test_the_program_is_the_one_that_makes_them():
    """Words for every reason; the weights table has the start beside now."""
    lines = view.weight_lines(START)
    assert (lines["at the start"] == lines["now"]).all() and lines["reason"].is_unique
    assert view.score([])["n"] == 0 and view.score([over(TODAY, "A", -1, 1.0, 0.0)])["better"] == 0

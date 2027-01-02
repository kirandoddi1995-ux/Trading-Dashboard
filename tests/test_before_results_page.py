"""The page "Before the results" on invented days: what waits, what came back, an old and an empty list, one that cannot be read, the verdict."""
import ast
import datetime as dt
from pathlib import Path

import pytest

import page_stocks
import results_rebound as rr
import results_rebound_view as view
from tests.test_market_home_page import FAKE_URL

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Before_Results.py"
TODAY = dt.datetime.now(page_stocks.IST).date()


def ago(n):
    """A day before today."""
    return TODAY - dt.timedelta(days=n)


def case(s, z, side):
    """A stored case."""
    return {"s": s, "on": TODAY.isoformat(), "z": z, "w": 0.02, "p": 100.0, "side": side}


def over(day, s, z, side, lead):
    """One that ended."""
    return case(s, z, side) | {"day": day.isoformat(), "entry": 1.0, "exit": 1.0, "made": lead, "lead": lead}


def book(days=(), done=()):
    """What a morning tells."""
    return {"over": [d.isoformat() for d in days], "done": list(done), "results": TODAY.isoformat()}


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
                self.rows = [(d, m or [{}], [b]) for d, m, b in rows] if sql == rr.ROWS_SQL and params == ("models", "prereg46-v1") else []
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


def test_what_waits_and_what_came_back(page):
    """The deepest fall first, its size in %, the groups, and one without a price said apart."""
    done = [over(ago(9), "ITC", -1.0, 1, 2.0), over(ago(9), "SBIN", -2.0, 1, -1.0), over(ago(9), "LT", 1.5, -1, -3.0), over(ago(9), "WIPRO", -2.0, 1, None)]
    app = page([(ago(9), [case("ITC", -1.0, 1)], book()), (ago(1), [case("INFY", 0.1, 0), case("TCS", -1.5, 1)], book([ago(9)], done))])
    said = text(app)
    coming, groups, each = (d.value for d in app.dataframe)
    assert not app.exception and coming["stock"].tolist() == ["TCS", "INFY"] and coming["last 3 days against the market"].tolist() == ["-3.0%", "+0.2%"] and coming["before its results it"].tolist() == ["fell", "neither"]
    assert groups["cases"].tolist() == ["2", "0", "1"] and groups["beat the market"].tolist() == ["50 in 100", "", "0 in 100"] and groups["on average against the market"].tolist() == ["+0.5%", "", "-3.0%"]
    assert each["against the market"].tolist() == ["+2.0%", "-1.0%", "-3.0%", "no price"] and "1 ended without a price (a split or no trade) and is not" in said and "trial" in said and "3 of at least 300 cases, 2 of at least 60 that fell" in said


def test_a_company_can_be_opened(page, monkeypatch):
    """Only the button goes to the company's page."""
    import app_menu
    gone = []
    monkeypatch.setattr(app_menu, "go", lambda st, page, **k: gone.append((page, k["company_stock"])))
    app = page([(ago(1), [case("TCS", -1.5, 1)], book())])
    assert app.button(key="results_open").disabled
    app.selectbox(key="results_stock").select("TCS").run()
    assert gone == []          # choosing alone opens nothing, or the page could not be come back to
    app.button(key="results_open").click().run()
    assert gone == [(app_menu.COMPANIES, "TCS")]


def test_an_empty_list_an_old_one_and_none(page):
    """A quiet day is said; a morning that failed warns; before the first day it says when."""
    app = page([(ago(1), [], book())])
    assert not app.exception and "No large company has results" in text(app) and "No case is over yet" in text(app) and not app.warning
    assert "did not run" in page([(ago(6), [], book())]).warning[0].value and "4 January" in page().info[0].value


def test_what_cannot_be_read(page):
    """The kind of the error only, or that there is no database."""
    assert "OSError" in page(fail=OSError("postgres://secret")).error[0].value and "not configured" in page(url="").info[0].value


def test_the_verdict_is_told_only_after_the_last_day():
    """Counting before; from the registered day on the verdict; later no new lists."""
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
            return write
    for today, words in ((rr.END - dt.timedelta(days=1), "Judged once"), (rr.END, "too few cases to say"), (rr.END + dt.timedelta(days=1), "The trial ended")):
        st = Said()
        view.show(st, [(rr.END - dt.timedelta(days=2), [], book())], today, {}, None, lambda *a: (0.0, 0.0))
        assert any(words in w for w in st.words) and any("Judged once" in w for w in st.words) is (today < rr.END) and any("A trial" in w for w in st.words) is (today <= rr.END)


def test_the_page_signs_in_first_and_writes_nothing():
    """The same rule as every page."""
    code = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(code).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in code + Path(view.__file__).read_text(encoding="utf-8") for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))

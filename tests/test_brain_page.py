"""The page "The brain" on invented nights: what is open, mended and tested; an empty book, an old one, and one that cannot be read."""
import ast
import datetime as dt
from pathlib import Path

import pytest

import brain_view as view
import still_needed
from tests.test_market_home_page import FAKE_URL

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Brain.py"
TODAY = dt.datetime.now(view.IST).date()
AT = dt.datetime(2027, 1, 3, 20, 30, tzinfo=dt.timezone.utc)
ITEMS = [("page:app.py", "fault", "The page *app.py* did not open: [KeyError](x).", "open", None, AT, AT, None), ("run:a.yml", "fault", "The job a ended failure.", "mended", "A wrong date; PR 430", AT, AT, AT), ("data:x", "fault", "Not stored: x.", "gone", "an older answer", AT, AT, AT)]


def nights(day):
    """Three parts of one night, and a night before without an idea."""
    idea = {"tested": 5000, "status": "NOT SHOWN", "words": "Buy when: RSI(14) above 60. Hold 20 sessions.", "judged": {"lead": -0.123}}
    return [(day, "health", {"checks": {"jobs": 1, "pages": "could not be made"}}), (day, "ideas", idea), (day, "builder", {"did": ["Mended the job a (PR 430)"], "words": "One page waits."}), (day - dt.timedelta(days=1), "ideas", {"tested": 5000, "status": "NOTHING TO JUDGE", "idea": None})]


@pytest.fixture
def page(monkeypatch):
    """Opens the page with these rows."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(items=(), book=(), fail=None, url=FAKE_URL):
        """Run it."""
        st.cache_data.clear()

        class Repo:
            """Answers the four questions."""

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
                self.rows = {view.ITEMS_SQL: list(items), view.NIGHTS_SQL: list(book), view.SUM_SQL: [(len(book), 10_000, 0)], still_needed.SQL: [("models", "prereg45-v1", dt.date(2027, 1, 1), None)]}.get(sql, [])
                return self

            def fetchall(self):
                """All."""
                return self.rows

            def fetchone(self):
                """The first."""
                return self.rows[0]
        monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def test_a_night_is_told_in_plain_words(page):
    """One check of two made, one line open without marked-up text, what was done, the idea judged and a night without one."""
    app = page(ITEMS, nights(TODAY))
    assert not app.exception and [m.value for m in app.metric] == ["1 of 2", "1", "10,000", "0"]
    waiting, tested, counts, over = (t.value for t in app.table)
    assert len(counts) == len(still_needed.COUNTS) and counts.index[0] == "Top 3" and not any("[" in str(v) for v in counts.to_numpy().ravel())
    assert waiting.index.tolist() == ["The page app.py did not open: (KeyError)(x)."] and waiting["since"].tolist() == ["04 Jan"]
    assert tested["in other years"].tolist() == ["not shown", ""] and tested["a month there"].tolist() == ["-0.12%", ""] and "none was good enough" in tested.iloc[1, 0]
    assert over["how it ended"].tolist() == ["mended: A wrong date; PR 430", "over by itself"] and [t.value for t in app.text] == ["• Mended the job a (PR 430)", "One page waits."] and not app.warning


def test_an_empty_an_old_and_an_unread_book(page):
    """Each says what it is; a failure shows only its kind."""
    assert "first night" in page().info[0].value and "not running" in page(ITEMS[1:], nights(TODAY - dt.timedelta(days=3))).warning[0].value
    asleep = page(ITEMS, nights(TODAY - dt.timedelta(days=60)))
    assert "not running" in asleep.warning[0].value and asleep.metric[1].value == "1" and "current_date" not in view.NIGHTS_SQL and "(state = 'open') DESC" in view.ITEMS_SQL
    out = page(fail=OSError("postgres://secret"))
    assert "OSError" in out.error[0].value and "secret" not in out.error[0].value and "not configured" in page(url="").info[0].value
    assert any("Nothing is open." in m.value for m in page(ITEMS[1:], nights(TODAY)).markdown)


def test_the_page_signs_in_first_and_writes_nothing():
    """The same rule as every page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text + Path(view.__file__).read_text(encoding="utf-8") for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))

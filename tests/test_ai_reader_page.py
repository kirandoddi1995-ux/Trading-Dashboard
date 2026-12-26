"""The AI page on invented mornings: both sides, trial days, links, nothing stored, a failed read, signed out."""
import ast
import datetime as dt
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import ai_view as view

PAGE = Path(__file__).resolve().parents[1] / "pages" / "AI_Reader.py"
LINK = "https://nsearchives.nseindia.com/corporate/x.pdf"


def said(symbol, call="up", strength=4, **more):
    """One stored guess."""
    return {"symbol": symbol, "call": call, "strength": strength, "why": "profit doubled", "file": LINK, "by": "a-model", **more}


def run(monkeypatch, stored=(), counted=0, url="postgresql://x/y", auth=True):
    """The page with these stored mornings; an exception as `stored` is raised by the database."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()

    class Repo:
        """Answers the page's two reads."""

        def __init__(self, *args, **kw):
            """The restricted role is asked for."""
            assert kw["enforce_restricted_role"]

        def ensure_schema(self):
            """Fine."""

        @contextmanager
        def connect(self):
            """One read-only connection."""
            def execute(sql, args=()):
                """The stored mornings, their count, or the failure."""
                if isinstance(stored, Exception):
                    raise stored
                assert not args or args[:2] == ("models", "prereg18-v1")
                return SimpleNamespace(fetchall=lambda: [(counted,)] if sql == view.COUNT_SQL else list(stored))
            yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
    monkeypatch.setenv("DATABASE_URL", url)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    return app.run()


def test_the_page_signs_in_first_and_changes_nothing():
    """Gate order as on every page; no app import, order, HTTP client or write."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "INSERT", "UPDATE ", "DELETE", "import requests"))


def test_signed_out_nothing_is_read(monkeypatch):
    """The gate stops the page before the database is asked."""
    out = run(monkeypatch, RuntimeError("must not be read"), auth=False)
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title


def test_both_sides_the_count_and_an_older_morning(monkeypatch):
    """The newest morning first, the surest on top, unanswered ones named; an earlier morning can be chosen and is marked as a trial."""
    new = [said("TCS", strength=2), said("INFY", strength=5), said("ITC", "down", 3), said("SBIN", "none", 1, unanswered=True)]
    out = run(monkeypatch, [(dt.date(2026, 12, 31), new), (dt.date(2026, 12, 28), [said("LT", "down")])], counted=1)
    assert not out.exception and [m.value for m in out.metric] == ["4", "2", "1", "1"]
    up, down = (d.value for d in out.dataframe)
    assert up["stock"].tolist() == ["INFY", "TCS"] and down["stock"].tolist() == ["ITC"] and up["filing"].tolist() == [LINK] * 2 and up["company"].str.len().gt(3).all()
    captions = " ".join(c.value for c in out.caption)
    assert "1 of them were not answered" in captions and "Counted mornings so far: 1 of 100" in captions and "Do not trade" in out.warning[0].value
    out.selectbox[0].select(dt.date(2026, 12, 28)).run()
    assert [d.value["stock"].tolist() for d in out.dataframe] == [["LT"]] and "trial" in out.selectbox[0].options[1] and "trial" not in out.selectbox[0].options[0]


def test_a_link_leads_only_to_the_exchange():
    """Any other address is not shown as a link."""
    table = view.side([said("A", file="https://evil.example/nsearchives.nseindia.com/"), said("B", file=None), said("C")], "up", {})
    assert table["filing"].tolist() == [None, None, LINK] and view.side([], "up", {}).empty


@pytest.mark.parametrize("stored, url, where, words", [((), "postgresql://x/y", "info", "Nothing is stored yet"), ((), "", "info", "not configured"), (RuntimeError("secret"), "postgresql://x/y", "error", "could not be read (RuntimeError)")])
def test_nothing_to_show_is_said(monkeypatch, stored, url, where, words):
    """No guess yet, no database, a failed read: words, no detail."""
    out = run(monkeypatch, stored, url=url)
    assert not out.exception and any(words in x.value for x in getattr(out, where)) and not any("secret" in e.value for e in out.error)


def test_the_count_ends_with_the_look(monkeypatch):
    """Mornings after the hundredth or after 30 June 2027 are shown, not counted."""
    out = run(monkeypatch, [(dt.date(2027, 6, 28), [said("LT")])], counted=112)
    assert "Counted mornings so far: 100 of 100" in " ".join(c.value for c in out.caption)
    assert "list_date < %s" in view.COUNT_SQL and view.END == dt.date(2027, 6, 30)

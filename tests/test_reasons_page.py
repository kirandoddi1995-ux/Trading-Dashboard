"""The Reasons page on invented days: past look, newest guesses, scores, the count, no database, a failed read, signed out."""
import ast
import datetime as dt
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import reason_guesses as rg
import reason_view as view

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Reasons.py"


def day(when, scored=None, right=4):
    """One stored session: news calls two stocks up and one down, the coin only counts; `scored` = the session whose guesses it scores."""
    rows = [{"reason": "news", "up": ["ABC", "XYZ"], "down": ["DEF"]}, {"reason": "coin", "up": 100, "down": 117}]
    return when, rows + ([{"scored": str(scored), "of": {"news": {"guesses": 6, "right": right, "mean": 0.5}, "money": {"guesses": 0, "right": 0, "mean": None}}}] if scored else []), [217, 217]


def looked():
    """A first look: news is right, the trend is not."""
    r = {"days": 1200, "guesses": 9000, "mean": 0.2, "low": 0.1, "high": 0.3, "after_cost": -0.2, "right_1": 0.51, "right_5": 0.52, "right_20": 0.53, "status": "RIGHT"}
    return {"stocks": 217, "period": "2019-01-01 to 2023-12-31", "results_period": "2025-04-01 to 2026-12-16", "look": {n: r | ({"status": "NOT SHOWN"} if n == "trend" else {}) for n in (*rg.JUDGED, "coin")}, "results": {"days": 80, "guesses": 300, "status": "TOO FEW DAYS"}}


def run(monkeypatch, stored=(), url="postgresql://x/y", auth=True, old=None):
    """The page with these stored days; an exception as `stored` is raised by the database."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()

    class Repo:
        """Answers the page's one read."""

        def __init__(self, *args, **kw):
            """The restricted role is asked for."""
            assert kw["enforce_restricted_role"]

        def ensure_schema(self):
            """Fine."""

        @contextmanager
        def connect(self):
            """One read-only connection."""
            def execute(sql, args=()):
                """The stored days, or the failure."""
                if isinstance(stored, Exception):
                    raise stored
                assert not args or args == ("models", "prereg9-v1")
                return SimpleNamespace(fetchall=lambda: [s[:2] for s in stored])
            yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
    monkeypatch.setattr(view, "past_look", lambda: old)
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


def test_guesses_scores_and_the_count_are_shown(monkeypatch):
    """The newest guesses by name; the newest scored session first; only guesses from 28 December on are counted."""
    trial, start = dt.date(2026, 12, 24), rg.START
    out = run(monkeypatch, [day(trial), day(start), day(dt.date(2027, 1, 1), trial, 1), day(dt.date(2027, 1, 4), start)], old=looked())
    tables = [d.value for d in out.dataframe]
    past, newest, score, count = tables[1:]
    assert not out.exception and not out.error and any("Mon 04 Jan 2027" in h.value and "trial" not in h.value for h in out.header)
    assert past.set_index("reason")["verdict"].to_dict()["Company news"] == view.WORDS["RIGHT"] and past.set_index("reason").loc["Strong for months", "verdict"] == "no better than luck" and past.iloc[-1]["verdict"] == "control"
    assert past.set_index("reason").loc["Good results", "verdict"] == "too few days"
    assert newest.to_dict("records") == [{"reason": "Company news", "up": 2, "down": 1, "should do better than the average stock": "ABC, XYZ", "should do worse": "DEF"}]
    assert out.selectbox[0].value == str(start) and score.set_index("reason").loc["Company news", "right"] == 4 and score.set_index("reason")["right %"].isna()["Big buyers"]
    row = count.set_index("reason").loc["Company news"]
    assert (row["counted days"], row["guesses so far"], round(row["right so far %"]), row["verdict"]) == (1, 6, 67, "still counting")
    out.selectbox[0].select(str(trial)).run()
    assert out.dataframe[3].value.set_index("reason").loc["Company news", "right"] == 1


@pytest.mark.parametrize("stored, url, where, words", [((), "postgresql://x/y", "info", "No guess is stored yet"), ((), "", "info", "not configured"), (RuntimeError("secret"), "postgresql://x/y", "error", "(RuntimeError)"), ([day(dt.date(2026, 12, 24))], "postgresql://x/y", "info", "five sessions old")])
def test_nothing_to_show_is_said(monkeypatch, stored, url, where, words):
    """No guess yet, no database, a failed read, no score yet: words, no detail."""
    out = run(monkeypatch, stored, url=url)
    assert not out.exception and any(words in x.value for x in getattr(out, where)) and not any("secret" in e.value for e in out.error) and any("has not been run yet" in x.value for x in out.info)


def test_every_reason_and_verdict_has_words_and_the_look_file_reads(tmp_path):
    """Nothing the engine can say is without a plain word; a missing file is None."""
    assert set(view.NAMES) == {*rg.FORWARD, "coin"} and len(view.reasons_table()) == 10 and view.past_look(tmp_path / "none.json") is None
    (tmp_path / "look.json").write_text(json.dumps(looked()))
    assert view.past_look(tmp_path / "look.json") == looked()

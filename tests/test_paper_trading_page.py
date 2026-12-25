"""The Paper trading page on invented days: tables, the running account from the first counted day, the verdict only at 125 days, no database, no look yet."""
import ast
import datetime as dt
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import paper_models as pm
import paper_models_view as view

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Paper_Trading.py"


def members(rupees=100, result=-0.2):
    """One stored day: every model traded ten times, its account two trades; the hammer had no signal."""
    rows = []
    for m in pm.MODELS:
        if m == "hammer":
            rows.append({"model": m, "trades": 0, "day_result": None, "account": []})
            continue
        rows.append({"model": m, "trades": 10, "before_cost": result + 0.2, "after_cost": result, "winners": 0.4, "target": 0.3, "stop": 0.5, "15:10": 0.2, "day_result": result, "account": [{"stock": "ABC", "side": "buy", "in_at": "09:51", "in": 100.0, "out_at": "10:20", "out": 101.0, "why": "target", "shares": 10, "rupees": rupees}] * 2})
    return rows


def sessions(n, first=pm.START, **kw):
    """n stored days in a row."""
    return [(first + dt.timedelta(days=i), members(**kw), [210, 217]) for i in range(n)]


def look_file():
    """A first look: engulfing pays, the hammer beats the coin only, the gap has too few days."""
    r = {"days": 494, "mean": -0.2, "low": -0.3, "high": -0.1, "over_coin": 0.0, "over_low": -0.1, "over_high": 0.1, "pays": False, "beats_coin": False, "status": "NOT SHOWN"}
    look = {m: dict(r) for m in pm.MODELS} | {"engulfing": r | {"status": "CANDIDATE", "pays": True, "beats_coin": True}, "hammer": r | {"beats_coin": True}, "gap_go": {"status": "TOO FEW DAYS", "days": 50}, "coin": {"status": "CONTROL", "days": 494, "mean": -0.2, "low": -0.3, "high": -0.1}}
    return {"days": 105000, "period": "2024-01-01 to 2025-12-31", "look": look, "described": {m: {"trades": 5, "winners": 0.4, "before_cost": 0.0} for m in pm.MODELS}}


def run(monkeypatch, stored=(), url="postgresql://x/y", auth=True, old=None, gap=None, held=None):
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
                return SimpleNamespace(fetchall=lambda: stored)
            yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
    monkeypatch.setattr(view, "past_look", lambda: old)
    monkeypatch.setattr(view, "gap_look", lambda: gap)
    monkeypatch.setattr(view, "hold_look", lambda: held)
    monkeypatch.setenv("DATABASE_URL", url)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    return app.run()


def test_the_page_signs_in_first_and_cannot_order_or_write():
    """The same gate order as every page; nothing in it writes or trades."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "INSERT", "UPDATE ", "DELETE", "import requests"))


def test_signed_out_shows_nothing(monkeypatch):
    """No title before the sign-in."""
    out = run(monkeypatch, auth=False)
    assert not out.exception and not out.title and any("Authentication is not configured" in e.value for e in out.error)


def test_a_stored_day_and_its_trades(monkeypatch):
    """The trial day is marked and not in the running account; the newest day is shown first; a model without a signal says so."""
    out = run(monkeypatch, [(pm.TRIAL, members(rupees=9999), [210, 217]), *sessions(2)])
    assert not out.exception and [str(o)[-25:] for o in out.selectbox[0].options][-1].endswith("(trial, not counted)") and out.selectbox[0].value == pm.START + dt.timedelta(days=1)
    table = next(d.value for d in out.dataframe if "paper account, rupees" in d.value.columns)
    assert len(table) == 14 and table["paper account, rupees"].iloc[0] == 200 and table["hit stop %"].iloc[0] == 50 and any("210 of 217" in c.value for c in out.caption) and any("2 of 125 counted days" in c.value for c in out.caption)
    assert any("shares" in d.value.columns for d in out.dataframe) and any("has not been run" in i.value for i in out.info)
    out.selectbox[1].set_value("hammer").run()
    assert not out.exception and any("No signal that day" in m.value for m in out.markdown)


def test_the_first_look_is_told_in_words(monkeypatch):
    """A candidate is named; without one the page warns."""
    out = run(monkeypatch, old=look_file())
    table = next(d.value for d in out.dataframe if "verdict" in d.value.columns).set_index("model")["verdict"]
    assert any("Candle: engulfing" in s.value for s in out.success) and table["Candle: hammer"] == "beats the coin, not shown to pay after costs" and table["Gap that holds"] == "too few days" and table["Morning trend"] == "no use shown" and table["Coin toss (control)"] == "control"
    none = look_file()
    none["look"]["engulfing"] = none["look"]["hammer"]
    assert any("No model passed" in w.value for w in run(monkeypatch, old=none).warning)


@pytest.mark.parametrize("stored, url, where, words", [((), "postgresql://x/y", "info", "No session is stored yet"), ((), "", "info", "not configured"), (RuntimeError("secret"), "postgresql://x/y", "error", "(RuntimeError)")])
def test_nothing_to_show_is_said(monkeypatch, stored, url, where, words):
    """No day yet, no database, a failed read: words, no detail."""
    out = run(monkeypatch, stored, url=url)
    assert not out.exception and any(words in x.value for x in getattr(out, where)) and not any("secret" in e.value for e in out.error)


def test_the_running_account_adds_up_from_the_first_counted_day():
    """200 a day for three days; the trial day and the model without trades add nothing."""
    frame = view.running([(d, m) for d, m, _ in [(pm.TRIAL, members(9999), []), *sessions(3)]])
    assert frame["Morning trend"].tolist() == [200, 400, 600] and frame["Candle: hammer"].tolist() == [0, 0, 0] and view.running([]).empty


def test_the_verdict_comes_once_at_125_days(monkeypatch):
    """124 counted days: a count and no average. At 125 and after: the same first 125."""
    monkeypatch.setattr(pm.rl, "DRAWS", 50)
    days = [(d, m) for d, m, _ in sessions(130)]
    assert view.forward_look(days[:124]) == {"status": "COUNTING", "days": 124, "needed": 125}
    late = [(d, m if i < 125 else members(result=5.0)) for i, (d, m) in enumerate(days)]
    out = view.forward_look(late)
    assert out["status"] == "LOOK" and out["look"]["morning_trend"]["mean"] == pytest.approx(-0.2) and out["look"]["hammer"]["status"] == "TOO FEW DAYS" and out == view.forward_look(days[:125])
    assert len(view.look_table(out["look"])) == 14


def test_the_trades_read_stock_side_in_out_whatever_order_the_database_gives():
    """The stored fields come back in another order; a model without a trade is an empty table."""
    stored = [r | {"account": [dict(sorted(t.items(), reverse=True)) for t in r["account"]]} for r in members()]
    table = view.account_table(stored, "gap_go")
    assert list(table.columns) == ["stock", "side", "in_at", "in", "out_at", "out", "why", "shares", "rupees"] and table["rupees"].tolist() == [100, 100] and view.account_table(stored, "hammer").empty


def test_every_model_has_a_name_and_the_look_file_reads(tmp_path):
    """No model without words; a missing file is None."""
    assert set(view.NAMES) == set(pm.MODELS) and len(view.models_table()) == 14 and view.past_look(tmp_path / "none.json") is None
    (tmp_path / "look.json").write_text(json.dumps(look_file()))
    assert view.past_look(tmp_path / "look.json")["days"] == 105000


@pytest.mark.parametrize("status, words", [("NOT SHOWN", "did not pass"), ("CANDIDATE", "passed the first look"), ("TOO FEW DAYS", "counts as not passed")])
def test_the_gap_test_is_told_in_words(monkeypatch, tmp_path, status, words):
    """The verdict and the numbers of the tested group first; without its file the section is not there."""
    look = {"status": status, "days": 90} | ({} if status == "TOO FEW DAYS" else {"mean": -0.051, "low": -0.2, "high": 0.1})
    groups = {g: {"trades": n, "winners": 0.4, "before_cost": 0.1, "after_cost": -0.1} if n else {"trades": 0} for g, n in (("quiet", 7), ("no news, many traders", 5), ("news, few traders", 0), ("news, many traders", 3))}
    assert view.gap_look(tmp_path / "none.json") is None
    (tmp_path / "gap.json").write_text(json.dumps({"look": look, "described": groups}))
    text, table = view.gap_look(tmp_path / "gap.json")
    assert words in text and ("-0.05% (between -0.20% and +0.10%), on 90 days" in text) == (status != "TOO FEW DAYS")
    assert table["trades"].tolist() == [7, 5, 0, 3] and table["gap"].iloc[0] == "no news, few traders (the test)" and table["winners %"].iloc[0] == 40
    out = run(monkeypatch, gap=(text, table))
    assert not out.exception and any(words in m.value for m in out.markdown) and any("last intraday idea" in h.value for h in out.subheader)
    assert not any("last intraday idea" in h.value for h in run(monkeypatch).subheader)


def test_the_committed_gap_result_reads():
    """The one look of 25 December 2026: not passed, a loss after costs in the best case too."""
    text, table = view.gap_look()
    assert "did not pass" in text and "-0.14% (between -0.22% and -0.05%), on 449 days" in text and table["trades"].sum() == 8760


@pytest.mark.parametrize("status, words", [("NOT SHOWN", "this rule is closed"), ("CANDIDATE", "passed the first look"), ("TOO FEW DAYS", "counts as not passed")])
def test_the_results_test_is_told_in_words(monkeypatch, tmp_path, status, words):
    """The verdict in words, the tested group first; without its file the section is not there."""
    look = {"status": status, "days": 90, "guesses": 1200} | ({} if status == "TOO FEW DAYS" else {"after_cost": -0.051, "low": -0.2, "high": 0.1})
    group = {"guesses": 7, "right": 0.5, "mean": 0.1}
    described = {k: group for k in ("all", "after_10", "after_5", "up", "down")} | {"years": {"2016": group, "2017": {"guesses": 0}}}
    assert view.hold_look(tmp_path / "none.json") is None
    (tmp_path / "hold.json").write_text(json.dumps({"look": look, "described": described}))
    text, table = view.hold_look(tmp_path / "hold.json")
    assert words in text and ("-0.05% (between -0.20% and +0.10%), on 90 days with 1,200 guesses" in text) == (status != "TOO FEW DAYS")
    assert table["guesses of"].iloc[0] == "all, after 20 sessions" and len(table) == 7 and table["right %"].iloc[0] == 50
    out = run(monkeypatch, held=(text, table))
    assert not out.exception and any(words in m.value for m in out.markdown) and any("after company results" in h.value for h in out.subheader)
    assert not any("after company results" in h.value for h in run(monkeypatch).subheader)


def test_the_committed_results_test_reads():
    """The one look of 25 December 2026: not passed; the years add up to all guesses."""
    text, table = view.hold_look()
    assert "did not pass" in text and "-0.09% (between -0.72% and +0.45%), on 993 days with 4,021 guesses" in text and table["number"].iloc[5:].sum() == table["number"].iloc[0] == 4021

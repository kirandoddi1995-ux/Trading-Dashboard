"""The page "ETF, IPO and currency" on invented stored rows: the gate, each tab, nothing stored, an old day, a failed read."""
import ast
import datetime as dt
import sys
from pathlib import Path

import segments_view as sv

PAGE = Path(__file__).resolve().parents[1] / "pages" / "ETF_IPO_Currency.py"
TODAY = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()


def rows(day=TODAY):
    """One stored evening."""
    soon, done = (day + dt.timedelta(days=3)).isoformat(), (day - dt.timedelta(days=9)).isoformat()
    return {"funds": [{"trade_date": day, "detail": {"GOLDX": [110.0, 100.0, 9.8, 1.0, 2.0, 3.0, 5.0, "Gold"], "BANKX": [50.0, 50.0, 0.1, 1.0, None, None, 5.0, "Nifty Bank"]}}],
            "issues": [{"key": "coming", "trade_date": day, "detail": {"NEW": ["New Limited", "SME", soon, soon, "Rs.10 to Rs.11", "Fresh Issue"]}},
                       {"key": "past", "trade_date": day, "detail": {"OLD": ["Old Limited", "Equity", done, done, "Rs.90 to Rs.100", 100.0, done, 120.0]}}],
            "bids": [{"symbol": "OLD", "trade_date": day, "value": 3.0, "detail": {"institutions": 2.0}}], "currency": [{"trade_date": day, "detail": {"USDINR": [92.5, 93.0, 0.2, soon, 150.0, 20.0]}}]}


def run(monkeypatch, stored=None, auth=True, url="postgresql://x/y"):
    """The page with these rows; an exception as `stored` is raised by the read."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    st.cache_resource.clear()

    def read(repo, today):
        """The stored rows or the failure."""
        if isinstance(stored, Exception):
            raise stored
        return stored
    monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **kw: kw["enforce_restricted_role"])
    monkeypatch.setattr(sv, "read", read)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])          # the page runs as the main module: put back afterwards, or a test that starts a process loads the page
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


def test_signed_out_or_without_a_database_nothing_is_shown(monkeypatch):
    """No title before the sign-in; without a database the page says so."""
    out = run(monkeypatch, rows(), auth=False)
    assert not out.exception and not out.title and any("Authentication is not configured" in e.value for e in out.error)
    out = run(monkeypatch, rows(), url="")
    assert not out.exception and not out.tabs and any("not configured" in i.value for i in out.info)


def test_the_three_tabs(monkeypatch):
    """The dear fund carries its reason; words and the tick box narrow the list; the issues and the dollar are there."""
    out = run(monkeypatch, rows())
    assert not out.exception and not out.warning and len(out.tabs) == 3 and len(out.dataframe) == 4
    assert out.dataframe[0].value.set_index("fund").loc["GOLDX", "look twice"] == "costs 10% more than it holds" and any("100% of them are now above" in m.value for m in out.markdown)
    assert out.dataframe[2].value["asked for, times"].tolist() == [3.0] and out.dataframe[3].value["rate"].tolist() == [92.5]
    out.text_input[0].set_value("BANK").run()
    assert out.dataframe[0].value["fund"].tolist() == ["BANKX"]
    out.checkbox[0].check().run()
    assert not out.exception and out.dataframe[0].value.empty


def test_nothing_stored_an_old_day_and_a_failed_read(monkeypatch):
    """Each part names its own gap; an old day is marked; a failure shows its kind, never its text."""
    out = run(monkeypatch, {"funds": [], "issues": [], "bids": [], "currency": []})
    assert not out.exception and sum("stored yet" in i.value for i in out.info) == 4
    out = run(monkeypatch, rows() | {"currency": [{"trade_date": TODAY, "detail": {}}]})
    assert not out.exception and not out.selectbox
    out = run(monkeypatch, rows(TODAY - dt.timedelta(days=5)))
    assert not out.exception and sum("figures are old" in w.value for w in out.warning) == 4
    out = run(monkeypatch, RuntimeError("marker-db-host"))
    assert not out.exception and any("(RuntimeError)" in e.value for e in out.error) and "marker-db-host" not in out.error[0].value

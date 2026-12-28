"""The page Price alerts on an invented list: setting, removing, what is said without a price or a store, and that it holds no order code."""
import ast
import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

import equity_positions as journal

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Price_Alerts.py"
AT = dt.datetime(2026, 12, 28, 5, 0, tzinfo=dt.timezone.utc)


class Book:
    """The store."""
    rows: list = []
    done: list = []
    fail: Exception | None = None

    def __init__(self, repository):
        """No range is stored here."""
        self.repository = None

    def alerts(self, owner):
        """The list, or a failure."""
        if Book.fail:
            raise Book.fail
        return list(Book.rows)

    def add_alert(self, owner, ticker, *, level, last):
        """Keep it unless it is a slip."""
        if level > 2 * last:
            raise journal.PositionError("is it a slip?")
        Book.done.append((ticker, level, last))
        return True

    def remove_alert(self, owner, alert_id):
        """Take it off."""
        Book.done.append(alert_id)
        Book.rows = [r for r in Book.rows if r["alert_id"] != alert_id]


def alert(number, ticker, above, level, told=None):
    """One stored alert."""
    return {"alert_id": number, "ticker": ticker, "above": above, "level": Decimal(str(level)), "made_at": AT, "told_at": AT if told else None, "told_price": Decimal(str(told)) if told else None}


@pytest.fixture
def page(monkeypatch):
    """Opens the page with some alerts and prices."""
    import intraday_view
    import page_stocks
    import production_repository
    import scan_guard
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(rows=(), prices=None, fail=None, token="T", url="postgresql://x", scanning=False):
        """Run it."""
        st.cache_data.clear()
        Book.rows, Book.done, Book.fail = list(rows), [], fail
        prices = {"AAA": 100.0} if prices is None else prices
        monkeypatch.setattr(journal, "PositionRepository", Book)
        monkeypatch.setattr(journal, "owner_of", lambda key: "o")
        monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **kw: None)
        monkeypatch.setattr(page_stocks, "members", lambda url: {"AAA": {"isin": "INEAAA", "name": "Alpha", "industry": "X"}})
        monkeypatch.setattr(scan_guard, "blocked", lambda now: scanning)
        monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: prices if "error" in prices else {"read_at": 1.0, "quotes": {s: {"last_price": prices[s]} for s in keys if s in prices}})
        for name, value in {"DATABASE_URL": url, "UPSTOX_ANALYTICS_TOKEN": token, "UPSTOX_TOKEN": "", "QUANT_ALLOW_INSECURE_LOCAL": "1"}.items():
            monkeypatch.setenv(name, value)
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def test_an_alert_is_set_from_a_stock_and_a_price(page):
    """The side is said before it is set; a slip is refused with its reason."""
    out = page()
    assert not out.exception and "No alert waits." in out.info[0].value and "no stop-loss order" in out.caption[0].value
    out.selectbox(key="alert_stock").set_value("AAA").run()
    assert "₹100.00** now" in out.markdown[0].value
    out.number_input(key="alert_level_AAA").set_value(95.0).run()
    assert any("-5.0% from now" in c.value and "₹95.00 or lower" in c.value for c in out.caption)
    out.button(key="alert_set").click().run()
    assert not out.exception and Book.done == [("AAA", 95.0, 100.0)] and "the alert is set" in out.success[0].value
    out.number_input(key="alert_level_AAA").set_value(500.0).run()
    out.button(key="alert_set").click().run()
    assert "is it a slip?" in out.error[0].value


def test_the_list_shows_the_way_to_go_and_can_be_shortened(page):
    """Waiting with the distance, told in a table; Remove takes one off."""
    out = page(rows=[alert("1", "AAA", True, 110), alert("2", "GONE", False, 5), alert("3", "AAA", False, 90, told=89.5)])
    assert not out.exception and [s.value for s in out.subheader] == ["Waiting (2)", "Told"]
    assert "**AAA** at ₹110.00 or higher · now ₹100.00, +10.0% to go" in [m.value for m in out.markdown] and "**GONE** at ₹5.00 or lower" in [m.value for m in out.markdown]
    assert out.dataframe[0].value.iloc[0].tolist() == ["AAA", 90.0, 89.5, "28 Dec, 10:30"]
    out.button(key="alert_off_1").click().run()
    assert not out.exception and Book.done == ["1"] and "is removed" in out.success[0].value


def test_what_is_missing_is_said(page):
    """No store, a broken store, no token, a failed price, a scan: words, and nothing secret."""
    assert "database is not configured" in page(url="").error[0].value
    broken = page(fail=OSError("secret"))
    assert not broken.exception and "(OSError)" in broken.error[0].value and "secret" not in broken.error[0].value
    waiting = [alert("1", "AAA", True, 110)]
    assert "No Upstox token" in page(waiting, token="").warning[0].value and "could not be read (DOWN)" in page(waiting, prices={"error": "DOWN"}).warning[0].value
    assert "live scan uses Upstox" in page(waiting, scanning=True).info[0].value


def test_the_page_signs_in_first_and_has_no_order_or_write_code():
    """The same rule as every page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))

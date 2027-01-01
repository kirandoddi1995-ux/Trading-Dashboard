"""A past day again, on invented prices: nothing of the future shows, the map, the guesses, and the page."""
import ast
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

import page_stocks
import replay

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "Replay_A_Day.py"
DAY, BEFORE = dt.date(2026, 12, 30), dt.date(2026, 12, 29)


def session(day=DAY, step=0.1):
    """A whole session that climbs."""
    at = pd.date_range(f"{day} 09:15", periods=375, freq="min")
    close = pd.Series([100 + n * step for n in range(375)], index=at)
    return pd.DataFrame({"Open": close - step, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 10.0})


def test_only_what_was_known_is_given_out():
    bars = session()
    known = replay.seen(bars, 30)
    assert len(known) == 30 and known.index[-1].time() == dt.time(9, 44) and len(replay.seen(bars, 375)) == 375 and replay.clock(30) == "09:45" and replay.clock(375) == "15:30"
    changed = bars.copy()
    changed.iloc[30:] = 9999.0          # whatever comes later changes nothing that is shown
    for size in (5, 15, 30):
        assert replay.candles(known, size).equals(replay.candles(replay.seen(changed, 30), size))
    assert replay.figure(replay.seen(changed, 30), 5, 99.0).to_json() == replay.figure(known, 5, 99.0).to_json()
    assert replay.candles(replay.seen(bars, 32), 30).shape[0] == 2
    assert replay.average_price(known.assign(Volume=0.0)).isna().all() and replay.average_price(known).iloc[-1] == pytest.approx(known["Close"].mean())


def test_what_came_after():
    bars = session()
    assert replay.after(bars, 30) == pytest.approx((105.9 / 102.9 - 1) * 100) and replay.after(bars, 350) is None and replay.after(bars.iloc[:30], 30) is None and replay.after(bars.iloc[:31], 30) is None and replay.after(bars.drop(bars.index[56:60]), 30) is not None
    assert "**1 of 2**" in replay.score([True, False]) and "mostly luck" in replay.score([True]) and "luck" not in replay.score([True] * 50) and replay.score([]) == "" and replay.seen(bars.iloc[:0], 30).empty and replay.after(bars.iloc[:0], 30) is None


def stock(name, quarters):
    """One stored stock."""
    return {"s": name, "q": quarters, "r": [], "f": []}


def test_the_map_of_a_quarter_hour():
    now = {"A": stock("A", [101.0, 102.0, 50.0]), "B": stock("B", [99.0, 98.0]), "C": stock("C", [None, None]), "D": stock("D", [10.0, 10.0])}
    early = {"A": stock("A", [1.0] * 24 + [100.0]), "B": stock("B", [1.0] * 24 + [100.0]), "D": stock("D", [1.0] * 24 + [100.0])}
    rows, whole = replay.market(now, early, {"A": "Power"}, 2)
    assert whole and rows["stock"].tolist() == ["A", "B"] and rows["move"].round(6).tolist() == [2.0, -2.0] and rows["sector"].tolist() == ["Power", "Other"]          # D split, C has no price
    rows, whole = replay.market(now, {}, {}, 2)
    assert not whole and rows.set_index("stock")["move"].round(3).to_dict() == {"D": 0.0, "A": 0.99, "B": -1.01} and replay.quarters(now) == 3
    assert replay.market({}, {}, {}, 1)[0].empty


class Conn:
    """A database that answers the two questions."""

    def __enter__(self):
        """Itself."""
        return self

    def __exit__(self, *gone):
        """Nothing to close."""

    def execute(self, sql, params=()):
        """The stored rows."""
        self.rows = [] if sql.startswith("SET") else [(DAY,), (BEFORE,)] if "LIMIT" in sql else [(d, [stock("AAA", [100.0 + k] * 25)]) for k, d in enumerate((BEFORE, DAY)) if d in params[1]]
        return self

    def fetchall(self):
        """Them."""
        return self.rows


@pytest.fixture
def page(monkeypatch):
    """Opens the page with invented prices."""
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(minutes=None, url="postgresql://x"):
        """Run it."""
        st.cache_data.clear()
        st.cache_resource.clear()
        monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **kw: type("Repo", (), {"ensure_schema": lambda self: None, "connect": lambda self: Conn()})())
        monkeypatch.setattr(page_stocks, "members", lambda url: {"AAA": {"isin": "INEAAA", "name": "Alpha", "industry": "Power"}})
        monkeypatch.setattr(page_stocks, "minutes", minutes or (lambda key, day, token, url: session(day)))
        monkeypatch.setattr(page_stocks, "bars", lambda *a: pd.DataFrame({"Close": [99.0]}, index=pd.to_datetime(["2025-01-01"])))
        for name, value in {"DATABASE_URL": url, "UPSTOX_ANALYTICS_TOKEN": "T", "QUANT_ALLOW_INSECURE_LOCAL": "1"}.items():
            monkeypatch.setenv(name, value)
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def test_a_day_is_played_and_a_guess_is_judged(page):
    out = page()
    assert list(out.selectbox(key="replay_stock").options) == ["AAA"]          # no index: its minutes are sealed
    assert not out.exception and any("press Start" in i.value for i in out.info) and any("1** up" in m.value for m in out.markdown)
    next(b for b in out.button if b.label == "Start").click().run()
    time = lambda: next(m.value for m in out.metric if m.label == "Time")
    assert not out.exception and time() == "09:45"
    out.button(key="replay_up").click().run()
    assert not out.exception and time() == "10:15" and any(m.value.startswith("Right: it rose") for m in out.markdown) and any("**1 of 1**" in m.value for m in out.markdown)
    out.button(key="replay_on_15").click().run()
    assert time() == "10:30" and not any(m.value.startswith("Right") for m in out.markdown)
    for _ in range(11):
        if [b for b in out.button if b.key == "replay_down"]:
            out.button(key="replay_down").click().run()
    assert not out.exception and not [b for b in out.button if b.key == "replay_down"]
    assert time() == "15:30" and "The day is over." in out.success[0].value and out.button(key="replay_on_5").disabled
    next(b for b in out.button if b.label == "Surprise me").click().run()
    assert not out.exception and time() == "09:45"


def test_the_market_moves_with_the_time(page):
    out = page()
    slider = out.select_slider[0]
    slider.set_value(slider.options[-1] if not isinstance(slider.value, int) else 25).run()
    assert not out.exception and any("15:30" in m.value and "against the close of the day before" in m.value for m in out.markdown)


def test_what_cannot_be_read_is_said(page):
    def fails(*a):
        """No answer."""
        raise RuntimeError("secret")
    out = page(fails)
    next(b for b in out.button if b.label == "Start").click().run()
    assert not out.exception and "could not be read" in out.error[0].value and "secret" not in out.error[0].value
    out = page(lambda *a: session().iloc[:0], url="")
    next(b for b in out.button if b.label == "Start").click().run()
    assert not out.exception and any("a holiday" in i.value for i in out.info) and any("database is not configured" in i.value for i in out.info)


def test_the_page_signs_in_first_and_writes_nothing():
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))

"""The page of the live pretend trades, on invented trades: no network, no database."""
import datetime as dt
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import live_paper as lp
import live_paper_view as view
import paper_models as pm

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Live_Trades.py"
IST = lp.iv.IST
OPEN = {"s": "AAA", "side": 1, "in": 31, "entry": 100.0, "shares": 2000, "stop": 99.0, "target": 102.0, "with": True}
DONE = {"s": "BBB", "side": -1, "in": 40, "entry": 200.0, "shares": 1000, "stop": 202.0, "target": 196.0, "with": False, "out": 55, "exit": 196.0, "why": "target"}
TRADES = {"hammer": [OPEN, DONE], "coin": [DONE | {"exit": 203.0, "why": "stop"}], lp.DAY: [{"candles": 3}]}


def book(price):
    """Plenty of orders on both sides at one price."""
    return {"last_price": price, "depth": {"buy": [{"price": price, "quantity": 10**9}], "sell": [{"price": price, "quantity": 10**9}]}}


def day(when, counts, result=0.5):
    """A finished day as `live_paper.close_day` stores it."""
    members = [{"v": v, "trades": 6, "won": 3, "result": result} for v in [*lp.variants(), *(f"coin|{w}" for w in view.WAYS)]]
    return when, members, [{"counts": counts, "learner": result, "weights": {}}]


def test_a_trade_stands_at_what_leaving_now_gives():
    """Open: at the buyers' orders after costs; ended: at its price; the newest first; the counts of the day are no trade."""
    rows = view.standing(TRADES, {"AAA": book(101.0)})
    assert list(rows["in"]) == ["09:55", "09:55", "09:46"] and len(rows) == 3
    one = rows[rows["stock"] == "AAA"].iloc[0]
    assert one["left"] == "open" and one["result %"] == pytest.approx(lp.result(OPEN, 101.0)) and one["rupees"] == pytest.approx(one["result %"] * 2000)
    other = rows[(rows["stock"] == "BBB") & (rows["_model"] == "hammer")].iloc[0]
    assert other["left"] == "10:10, target" and other["way"] == "sold first" and 1.8 < other["result %"] < 2.0
    assert view.needed(TRADES) == ["AAA"] and list(rows.columns[:7]) == ["in", "stock", "model", "way", "result %", "rupees", "left"]


def test_an_open_trade_without_a_price_is_said_and_not_counted():
    """Neither a gain nor a loss."""
    rows = view.standing(TRADES, {})
    said = view.words(rows)
    assert "**2** trades today, **1** of them open" in said and "1 open trades have no price now" in said and "**1** stand or ended with a gain" in said and "coin toss: -1.5" in said
    table = view.models(rows).set_index("model")
    assert table.loc["Candle: hammer", ["trades", "open", "winning"]].tolist() == [2, 1, 1] and table.index[-1] == "Coin toss (control)" and len(table) == 14
    assert table.loc["Gap that holds", "average result %"] is None or table.loc["Gap that holds", "average result %"] != table.loc["Gap that holds", "average result %"]
    assert "No trade yet" in view.words(view.standing({}, {}))


def test_the_account_learns_from_whole_days_before_today_only():
    """The trial, a day that was not whole and today teach nothing."""
    first = lp.START
    stored = [day(first - dt.timedelta(days=1), True, 9.0), day(first, True), day(first + dt.timedelta(days=1), False, 9.0), day(first + dt.timedelta(days=2), True, 9.0)]
    share, learnt = view.tomorrow(stored, first + dt.timedelta(days=2))
    assert learnt == 1 and share == lp.weights([{v: 0.5 for v in lp.variants()}]) and share["cash"] < 1 / 53
    shown = view.money(share, 60)
    assert len(shown) == 53 and shown["share of the money %"].sum() == pytest.approx(100) and shown["part"].iloc[-1] == "Cash (at rest)"
    short = view.money(share)
    assert len(short) == 13 and short["part"].iloc[-1] == "The other 41 parts together" and short["share of the money %"].sum() == pytest.approx(100)
    past = view.past_days(stored)
    assert list(past["counts"]) == ["yes", "no, not whole", "yes", "yes"] and past["trades"].iloc[0] == 13 * 6 and view.past_days([]).empty
    assert view.past_days([day(first - dt.timedelta(days=1), False)])["counts"].iloc[0] == "trial"
    assert all(view.name_of(v) for v in lp.variants()) and view.name_of("cash") == "Cash (at rest)"


def run(monkeypatch, rows=(), days=(), newest=None, fails=None, url="postgresql://x/y", answer=None):
    """The page with these stored trades."""
    import intraday_view
    import page_stocks
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()

    class Repo:
        """Answers the page's three reads."""

        def __init__(self, *args, **kw):
            """The restricted role is asked for."""
            assert kw["enforce_restricted_role"]

        @contextmanager
        def connect(self):
            """One read-only connection."""
            def execute(sql, args=()):
                """By statement."""
                if fails:
                    raise fails
                found = {view.NEWEST_SQL: [(newest,)], view.LIVE_SQL: list(rows), pm.PAGE_SQL: list(days)}.get(sql, [])
                return SimpleNamespace(fetchall=lambda: found)
            yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
    monkeypatch.setattr(page_stocks, "members", lambda url: {"AAA": {"isin": "INE1", "name": "A"}})
    monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: answer if answer is not None else {"read_at": 0.0, "quotes": {s: book(101.0) for s in keys}})
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    import deployment_security
    monkeypatch.setattr(deployment_security, "require_streamlit_auth", lambda st: None)
    page = AppTest.from_file(str(PAGE), default_timeout=30).run()
    assert not page.exception
    return page, " ".join(str(x.value) for kind in ("markdown", "caption", "info", "warning", "error", "success") for x in getattr(page, kind))


def test_the_page_shows_the_trades_of_today(monkeypatch):
    """Tables, words and no advice; choosing a model keeps only its trades."""
    now = dt.datetime.now(IST)
    page, text = run(monkeypatch, rows=[(m, t, now) for m, t in TRADES.items()], newest=now.date(), days=[day(lp.START, True)])
    assert "**2** trades today" in text and "No order is ever sent" in text and len(page.dataframe) >= 3
    page.selectbox(key="live_model").select("Candle: hammer").run()
    assert not page.exception and set(page.dataframe[1].value["stock"]) == {"AAA", "BBB"} and len(page.dataframe[1].value) == 2


def test_the_page_says_what_is_missing(monkeypatch):
    """No trade ever, an older day, no price, no database, a failed read: words each time."""
    assert "No live trade has been made yet" in run(monkeypatch)[1]
    old = dt.date(2026, 12, 24)
    text = run(monkeypatch, rows=[("hammer", [DONE], dt.datetime(2026, 12, 24, 15, 10, tzinfo=IST))], newest=old)[1]
    assert "Today has no trades yet" in text and "trades on 24 December" in text and "trades today" not in text
    now = dt.datetime.now(IST)
    assert "could not be read (HTTP_500)" in run(monkeypatch, rows=[("hammer", [OPEN], now)], newest=now.date(), answer={"error": "HTTP_500"})[1]
    assert "database is not configured" in run(monkeypatch, url="")[1]
    text = run(monkeypatch, fails=RuntimeError("postgres://secret"))[1]
    assert "could not be read (RuntimeError)" in text and "secret" not in text


def test_the_page_signs_in_first_and_cannot_write():
    """The gate stands before everything else; no write and no order in the source."""
    text = PAGE.read_text(encoding="utf-8")
    assert text.index("require_streamlit_auth(st)\n") < text.index("import app_menu") and not any(w in text for w in ("INSERT", "UPDATE ", "DELETE", "place_order", "import requests", "import app\n"))

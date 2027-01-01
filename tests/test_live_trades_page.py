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
    asked = run.asked = []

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
                asked.append((sql, args))
                found = {view.DAYS_SQL: [(d,) for d in (newest if isinstance(newest, list) else [newest]) if d], view.LIVE_SQL: list(rows), pm.PAGE_SQL: list(days)}.get(sql, [])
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


def finished(model, pct, n, side=1, why="target", with_market=True):
    """n ended trades of a model, each about `pct` before costs and flat when held."""
    return [{"s": f"{model}{i}", "side": side, "in": 40, "entry": 100.0, "shares": 2000, "stop": 99.0, "target": 102.0, "with": with_market, "out": 60, "exit": 100.0 * (1 + side * pct / 100), "why": why, "last": 100.0} for i in range(n)]


SEEN = {"at": [[60, 0.4, 150, 217], [120, 0.3, 140, 217], [180, -0.6, 60, 217], [240, -0.5, 70, 217], [300, -0.5, 70, 217], [lp.OUT, -0.45, 80, 217]], "range": 1.62}


def test_the_observation_says_what_happened_that_day():
    """The market, who earned and lost beside the coin, sides, the market's direction and the exits; a few trades get no word."""
    trades = {"hammer": finished("hammer", 1.0, 6), "gap_go": finished("gap_go", -0.5, 5, side=-1, why="stop", with_market=False), "engulfing": finished("engulfing", 3.0, 4), "coin": finished("coin", 0.0, 5, why="15:10")}
    said = view.observation(view.standing(trades, {}), SEEN)
    text = "\n".join(said)
    assert "middle one of 217 stocks moved -0.45% from the open to 15:10. 80 stood higher than at the open, 137 did not" in text and "from 11:15 to 12:15: -0.90%" in text and "1.6% from its low" in text
    assert "Earned that day, after costs:** Candle: hammer (+0.9" in text and "Lost that day:** Gap that holds (-0.5" in text and "1 of 2 models did better" in text and "(under 5): " in text
    few = next(x for x in said if "Too few" in x)
    assert "Candle: engulfing" in few and "hammer" not in few and "Coin" not in few
    assert "purchases made" in text and "(10), sales -0.5" in text and "5 of 15 at the stop, 10 at the target, 0 at the end" in text and "without stop and target they would have made -0.0" in text
    assert "the prices alone gave +1.03% a trade" in text and "trades were up" not in text and "same trade twice" not in text
    twice = view.observation(view.standing({"hammer": finished("x", 0.03, 5), "engulfing": finished("x", 0.03, 2)}, {}))
    assert any("the 7 trades are 5 different ones" in x for x in twice) and any("the prices alone gave +0.03%" in x and "7 trades were up on the price and lost" in x for x in twice)
    assert not any(word in text for word in ("passed", "failed", "works"))


def test_the_observation_waits_for_the_end_and_stands_without_the_market():
    """An open trade: nothing yet. No stored market: the rest is said. Only losers: said too."""
    assert view.observation(view.standing(TRADES, {"AAA": book(101.0)}), SEEN) == [] and view.observation(view.standing({}, {}), SEEN) == []
    said = view.observation(view.standing({"hammer": finished("hammer", -1.0, 6)}, {}))
    assert "no model with enough" in said[0] and "Lost that day" in said[1] and not any("luck" in x or "market:**" in x for x in said)
    same = view.observation(view.standing({"hammer": finished("hammer", 1.0, 6) + finished("h", -1.0, 6, side=-1, with_market=False)}, {}))
    assert sum("purchases made" in x for x in same) == 1 and not any("With or against" in x for x in same)
    mixed = view.observation(view.standing({"hammer": finished("hammer", 1.0, 6) + finished("h", -1.0, 6, side=-1), "engulfing": finished("e", 1.0, 6, with_market=False)}, {}))
    assert any("With or against" in x for x in mixed) and any("purchases made" in x for x in mixed)
    thin = view.observation(view.standing({"hammer": finished("hammer", 1.0, 4), "engulfing": finished("engulfing", 1.0, 4)}, {}))
    assert not any("Earned" in x or "Lost" in x for x in thin) and "Too few" in thin[0]
    part = finished("hammer", 1.0, 7)
    del part[0]["last"]
    text = view.observation(view.standing({"hammer": part}, {}))[-1]
    assert "of 7 at the stop" in text and "The 6 whose price at 15:10 is known made" in text
    assert view.market_words({"at": SEEN["at"][:3], "range": None}) == "" == view.market_words(None) == view.market_words({"at": []})
    calm = view.market_words({"at": [[60, 0.01, 110, 217], [lp.OUT, 0.02, 111, 217]], "range": None})
    assert "+0.02%" in calm and "largest move" not in calm and "usual stock" not in calm


def test_the_page_tells_what_was_seen_and_opens_an_older_day(monkeypatch):
    """The box of the finished day; with two days a choice, and the chosen day is the one that is read."""
    first, second = dt.date(2026, 12, 23), dt.date(2026, 12, 24)
    rows = [("hammer", finished("hammer", 1.0, 6), dt.datetime(2026, 12, 24, 15, 10, tzinfo=IST))]
    when, members, stats = day(second, True)
    page, text = run(monkeypatch, rows=rows, newest=[second, first], days=[(when, members, [stats[0] | {"market": SEEN}])])
    assert "middle one of 217 stocks" in text and any("What the program saw on 24 December" in x.value for x in page.subheader) and "judged once" in text
    page.selectbox(key="live_day").select(first.isoformat()).run()
    assert not page.exception and (view.LIVE_SQL, (first,)) in run.asked and any("on 23 December" in x.value for x in page.subheader)


def test_a_day_that_does_not_count_says_so_and_why(monkeypatch):
    """29 December 2026: 169 of 217 stocks. The page said only that the day is over."""
    whole = {"counts": True, "stocks": 217, "usable": 216.7, "candles": 58, "trades": 1300, "left_open": 0}
    on = dt.date(2026, 12, 29)
    assert view.counted(on, whole) == (True, "This day counts.")
    assert view.counted(on, None) == (False, "") == view.counted(dt.date(2026, 12, 28), whole | {"counts": False})
    short, said = view.counted(on, whole | {"counts": False, "usable": 168.6})
    assert not short and "only 169 of the 217 stocks" in said and "candles" not in said and "nobody" not in said
    said = view.counted(on, whole | {"counts": False, "candles": 40, "left_open": 20})[1]
    assert "only 40 of 58" in said and "20 trades found nobody" in said and "followed" not in said
    rows = [("hammer", finished("hammer", 1.0, 6), dt.datetime(2026, 12, 29, 15, 10, tzinfo=IST))]
    _, members, _ = day(on, False)
    page, text = run(monkeypatch, rows=rows, newest=[on], days=[(on, members, [whole | {"counts": False, "usable": 168.6, "learner": 0.0, "market": SEEN}])])
    assert not page.exception and any("This day does not count for the test" in w.value for w in page.warning)


def test_the_page_signs_in_first_and_cannot_write():
    """The gate stands before everything else; no write and no order in the source."""
    text = PAGE.read_text(encoding="utf-8")
    assert text.index("require_streamlit_auth(st)\n") < text.index("import app_menu") and not any(w in text for w in ("INSERT", "UPDATE ", "DELETE", "place_order", "import requests", "import app\n"))


def test_the_careful_model_has_its_own_part(monkeypatch):
    """Not running, nothing passed, and trades: words each time; the thirteen models' figures do not change."""
    now = dt.datetime.now(IST)
    rows = [(m, t, now) for m, t in TRADES.items()]
    assert "It was not running on this day" in run(monkeypatch, rows=rows, newest=now.date())[1]
    page, text = run(monkeypatch, rows=[*rows, ("careful", [{"trades": [], "count": {}}], now)], newest=now.date())
    assert "nothing passed all six guards" in text and "**2** trades today" in text
    trade = {"s": "AAA", "side": 1, "in": 40, "entry": 100.0, "shares": 2500, "stop": 98.0, "cost": 0.1, "chance": 0.9, "sector": "X"}
    page, text = run(monkeypatch, rows=[*rows, ("careful", [{"trades": [trade | {"s": "BBB", "out": 60, "exit": 98.0, "why": "stop", "pct": -2.1}, trade], "count": {}}], now)], newest=now.date())
    assert "**2** trades. The finished ones made **-0.53%** of the account (-₹5,250)" in text and "**2** trades today" in text and any("stop" in d.value and len(d.value) == 2 for d in page.dataframe)

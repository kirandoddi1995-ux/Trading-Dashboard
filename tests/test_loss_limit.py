"""Stop for today: figures by hand on invented trades, the words, what is missing, the store and its table, and the tab."""
import datetime as dt
import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

import equity_positions as journal
import loss_limit as ll
import trade_cost as costs

ROOT = Path(__file__).resolve().parents[1]
WED = dt.date(2027, 1, 6)
NOW = dt.datetime(2027, 1, 6, 11, 0, tzinfo=ll.IST)
MINE = {"sb_investment_capital": 50_000.0, "sb_max_day_loss_pct": 3.0, "sb_max_week_loss_pct": 6.0, "sb_max_month_loss_pct": 10.0, "sb_max_risk_pct": 1.0, "sb_pause_after_two": True}
FOUND = {"day": 0.0, "week": 0.0, "month": 0.0, "unpriced": [], "no_price": [], "typed_today": True}


def at(day, hour=11):
    """A moment of an Indian day, stored in UTC as the database gives it."""
    return dt.datetime.combine(day, dt.time(hour), ll.IST).astimezone(dt.timezone.utc)


def row(ticker="AAA", entry=100, leave=None, units=10, begun=WED, ended=None):
    """One journal row."""
    return {"ticker": ticker, "entry_price": Decimal(str(entry)), "exit_price": None if leave is None else Decimal(str(leave)), "quantity": units, "recorded_at": at(begun), "closed_at": at(ended) if ended else None}


def test_each_window_counts_a_trade_once():
    """Ended today: its whole result after costs in both windows. Ended on Monday: only the week. Open: its move since the close before the window, or since the purchase inside it. Last week's: in none."""
    monday, last_week = WED - dt.timedelta(days=2), WED - dt.timedelta(days=6)
    ended = [row(leave=90, begun=last_week, ended=WED), row(leave=95, begun=monday, ended=monday), row(leave=1, begun=last_week, ended=last_week)]
    held = [row("BBB", begun=last_week), row("CCC", entry=50, begun=WED)]
    prices = {"BBB": {"last": 97.0, "day": 99.0, "week": 104.0, "month": 107.0}, "CCC": {"last": 48.0, "day": 40.0, "week": 30.0, "month": 20.0}}
    found = ll.figures(ended, held, {monday: Decimal("-300"), WED: Decimal("200"), last_week: Decimal("-9999")}, prices, WED)
    paid = lambda kind, leave: (p := costs.round_trip(kind, 100.0, leave, 10, 0.0))["all"] - p["slippage"]
    first, second = -100 - paid(ll.DELIVERY, 90.0), -50 - paid(ll.SAME_DAY, 95.0)
    assert found["parts"]["day"] == {"ended": pytest.approx(first), "open": pytest.approx(-20 - 20), "typed": 200.0}
    assert found["parts"]["week"] == {"ended": pytest.approx(first + second), "open": pytest.approx(-70 - 20), "typed": -100.0}
    assert found["parts"]["month"]["open"] == pytest.approx(-100 - 20) and found["month"] == pytest.approx(first + second - 120 - 100)
    assert found["day"] == pytest.approx(first - 40 + 200) and found["typed_today"] and not found["unpriced"] and not found["no_price"]


def test_what_is_missing_is_named_and_an_evening_trade_is_todays():
    """A close without a price, an open one without a price now; 23:30 IST belongs to the Indian day."""
    late = {**row(leave=None, ended=WED), "closed_at": dt.datetime(2027, 1, 6, 18, 0, tzinfo=dt.timezone.utc)}
    found = ll.figures([late], [row("BBB")], {}, {}, WED)
    assert found["unpriced"] == ["AAA"] and found["no_price"] == ["BBB"] and found["day"] == 0.0
    assert not ll.figures([], [], {WED: Decimal(0)}, {}, WED)["typed_today"] and "Today ₹0," in ll.words(ll.state(FOUND, MINE, NOW))[1]          # a figure taken back is none
    said = ll.gaps(found)
    kind, text = ll.words(ll.state(found, MINE, NOW))
    assert kind == "warning" and "Not all is known" in text and "AAA, BBB" in text and "You may trade" not in text
    assert "AAA" in said and "BBB" in said and "No result of other trades" in said and ll.gaps(FOUND) == ""


@pytest.mark.parametrize("day,week,kind,holds", [(0, 0, "success", "3 more losing trades at ₹500"), (-999, -999, "success", "1 more losing trade "), (-1000, -1000, "warning", "Close to your limit"), (-1499.99, -1499.99, "warning", "0 more losing trades"), (-1500, -1500, "error", "Stop for today"),
                                                 (0, -3000, "error", "Stop for this week"), (-1600, -3100, "error", "Stop for this week"), (100, -2800, "warning", "₹200 are left"), (5000, 5000, "success", "₹6,500 are left")])
def test_the_limits_of_fifty_thousand(day, week, kind, holds):
    """3% is ₹1,500 a day, 6% is ₹3,000 a week, one trade risks ₹500."""
    now = ll.state({**FOUND, "day": day, "week": week, "month": week}, MINE, NOW)
    assert ll.words(now)[0] == kind and holds in ll.words(now)[1]


def test_the_month_and_which_stop_ends_last():
    """10% is ₹5,000 a month. On the last day of a month in the middle of a week the week's stop is the longer one."""
    month = {**FOUND, "month": -5000.0}
    kind, text = ll.words(ll.state(month, MINE, NOW))
    assert kind == "error" and "Stop for this month" in text and "until 1 February" in text and "₹5,000" in text
    assert "You may trade" in ll.words(ll.state({**FOUND, "month": -4000.0 + 1000}, MINE, NOW))[1] and "Close to your limit" in ll.words(ll.state({**FOUND, "month": -4000.0}, MINE, NOW))[1]
    wednesday = dt.datetime(2027, 3, 31, 11, tzinfo=ll.IST)          # the month ends on Wednesday, the week on Sunday
    both = ll.state({**FOUND, "week": -5000.0, "month": -5000.0}, MINE, wednesday)
    assert both["stop"] == ["month", "week"] and "until Monday" in ll.words(both)[1]
    assert ll.over(dt.date(2026, 12, 31)) == {"day": dt.date(2027, 1, 1), "week": dt.date(2027, 1, 4), "month": dt.date(2027, 1, 1)}


def test_two_losses_in_a_row_mean_a_day_off():
    """The last two by the time they ended; a gain, a trade without a price or a day gone by ends it; it can be switched off; a stop says more."""
    hour = lambda n: NOW - dt.timedelta(hours=n)          # noqa: E731
    assert ll.second_loss([(hour(1), -5.0), (hour(3), -1.0), (hour(9), 50.0)]) == hour(1)
    for none in ([], [(hour(1), -5.0)], [(hour(1), -5.0), (hour(2), 0.0)], [(hour(1), -5.0), (hour(2), None)], [(hour(1), 3.0), (hour(2), -5.0), (hour(3), -5.0)]):
        assert ll.second_loss(none) is None
    found = ll.figures([row(leave=99, begun=WED - dt.timedelta(days=9), ended=WED - dt.timedelta(days=1)), row(leave=98, begun=WED - dt.timedelta(days=9), ended=WED)], [], {}, {}, WED)
    now = ll.state(found, MINE, NOW + dt.timedelta(hours=2))
    kind, text = ll.words(now)
    assert found["second_loss"] == at(WED) and kind == "error" and "Pause until Thu 7 Jan, 11:00" in text and "Settings" in text
    assert ll.state(found, MINE, NOW + dt.timedelta(hours=24))["pause"] is None and ll.state(found, {**MINE, "sb_pause_after_two": False}, NOW)["pause"] is None
    both = ll.words(ll.state({**found, "day": -2000.0}, MINE, NOW + dt.timedelta(hours=1)))[1]
    assert "Stop for today" in both and "until Thu 7 Jan, 11:00, because" in both and "both losses" in both          # the pause outlasts the day
    assert "until Monday." in ll.words(ll.state({**found, "week": -4000.0}, MINE, NOW))[1]


def test_no_money_means_no_limit_and_says_so():
    """Zero or an unusable figure is refused in words."""
    for money in (0.0, float("nan"), -5.0):
        with pytest.raises(ValueError, match="Enter your money"):
            ll.state(FOUND, {"sb_investment_capital": money}, NOW)


def test_prices_come_from_the_closes_before_each_window():
    """The last price from the quote, the closes of Tuesday and of Friday; a stock that cannot be read is missing, a missing quote leaves the last close."""
    days = pd.DatetimeIndex(["2027-01-01", "2027-01-04", "2027-01-05", "2027-01-06"], tz="Asia/Kolkata")
    frame = pd.DataFrame({"Close": [10.0, 11.0, 12.0, 13.0]}, index=days)

    def bars(key):
        """Bars, or a failure for one key."""
        if key == "bad":
            raise RuntimeError("secret")
        return frame
    got = ll.prices_of({"A": "a", "B": "bad", "C": "c"}, WED, bars, lambda keys: {"A": {"last_price": 13.5}}, True)
    fresh = ll.prices_of({"A": "a"}, dt.date(2027, 1, 1), bars, lambda keys: {}, True)["A"]          # nothing before that Friday
    assert fresh == {"last": 13.0} and ll.figures([], [row("A", entry=10, begun=dt.date(2027, 1, 1))], {}, {"A": fresh}, dt.date(2027, 1, 1))["day"] == 30.0
    older = ll.figures([], [row("A", begun=dt.date(2026, 12, 1))], {}, {"A": fresh}, dt.date(2027, 1, 1))
    assert older["no_price"] == ["A"] and older["day"] == 0
    later = WED + dt.timedelta(days=1)          # Thursday without a quote: before the opening Wednesday's close is the price, afterwards it is not known
    assert ll.prices_of({"A": "a"}, later, bars, lambda keys: {}, False)["A"]["last"] == 13.0 and ll.prices_of({"A": "a"}, later, bars, lambda keys: {}, True) == {}
    assert got == {"A": {"last": 13.5, "day": 12.0, "week": 10.0}, "C": {"last": 13.0, "day": 12.0, "week": 10.0}}


def test_a_trade_ended_between_the_two_readings_counts_once(monkeypatch):
    """It stands in both lists for a moment: only its result counts; after a change of the journal it is read again."""
    import page_stocks
    import streamlit as st
    st.cache_data.clear()
    asked, today = [], dt.datetime.now(ll.IST).date()
    same = {**row("AAA", leave=90, begun=today, ended=today), "position_id": "p1"}

    class Book:
        """The same trade, open and ended."""
        def list_open(self, owner):
            """Read first."""
            asked.append(1)
            return [{**same, "closed_at": None, "exit_price": None}]

        def list_closed(self, owner):
            """Read a moment later."""
            return [same]

        def day_results(self, owner, since):
            """None typed."""
            return {}
    monkeypatch.setattr(ll, "_book", lambda url: Book())
    monkeypatch.setattr(ll, "_owner", lambda: "me")
    monkeypatch.setattr(page_stocks, "members", lambda url: {})
    found = ll._read(today.isoformat(), "id", "postgresql://x", "T")
    assert found["parts"]["day"]["open"] == 0 and found["day"] == pytest.approx(ll.ended_result(same)) and found["no_price"] == []
    ll._read(today.isoformat(), "id", "postgresql://x", "T")
    ll.forget()
    ll._read(today.isoformat(), "id", "postgresql://x", "T")
    assert len(asked) == 2


def test_practice_trades_follow_the_same_rule():
    """Ended ones only, after costs; the page speaks only near a limit."""
    trade = {"kind": "share", "label": "AAA", "bought_first": True, "units": 100, "entry": Decimal(100), "entered_at": at(WED), "leave": Decimal(80), "left_at": at(WED, 14), "expiry": None}
    choices = {"sb_investment_capital": 50_000, "sb_max_day_loss_pct": 3.0, "sb_max_week_loss_pct": 6.0, "sb_max_risk_pct": 1.0}

    class Where:
        """Keeps what is said."""
        def __init__(self):
            """Nothing yet."""
            self.said = []

        def error(self, text):
            """Keep it."""
            self.said.append(text)
    where = Where()
    ll.practice_line(where, [trade], NOW, choices)
    assert len(where.said) == 1 and "Pretend money" in where.said[0] and "Stop for today" in where.said[0]
    ll.practice_line(where, [{**trade, "left_at": None, "leave": None}], NOW, choices)
    ll.practice_line(where, [trade], NOW + dt.timedelta(days=7), choices)
    assert len(where.said) == 1


def test_the_store_keeps_one_signed_figure_a_day():
    """The owner's transaction; a loss is negative; an impossible amount is refused before the database is asked."""
    from tests.test_equity_positions import OWNER, repo
    book, conn, _ = repo()
    book.keep_day_result(OWNER, WED, -250.5)
    assert conn.calls[-1][1] == (OWNER, WED, Decimal("-250.5")) and "ON CONFLICT (owner_id,day)" in conn.calls[-1][0] and conn.commits == 1
    with pytest.raises(journal.PositionError):
        repo()[0].keep_day_result(OWNER, WED, float("nan"))
    book, conn, _ = repo()
    conn.fetchall_values = [[(WED, Decimal("-1"))]]
    assert book.day_results(OWNER, WED) == {WED: Decimal("-1")} and conn.calls[-1][1] == (OWNER, WED)


@pytest.fixture
def tab(monkeypatch):
    """The tab alone, with an invented reading and store."""
    from streamlit.testing.v1 import AppTest
    kept = []

    class Book:
        """Takes what is kept."""
        def keep_day_result(self, owner, day, amount):
            """Keep it, or fail."""
            if amount == 13:
                raise RuntimeError("postgres://secret")
            kept.append((owner, day, amount))

    def go(found=None, error=None):
        """Run it with these figures or this failure."""
        import streamlit as st
        st.cache_data.clear()

        def read(*a):
            """The invented reading."""
            if error:
                raise error
            return found
        read.clear = lambda: None
        monkeypatch.setattr(ll, "_read", read)
        monkeypatch.setattr(ll, "_book", lambda url: Book())
        monkeypatch.setattr(ll, "_owner", lambda: "me")

        def page():
            """The page under test."""
            import datetime as dt
            import loss_limit as ll
            ll.show("postgresql://x", "T", dt.datetime(2027, 1, 6, 11, tzinfo=ll.IST), {"sb_investment_capital": 50_000.0, "sb_max_day_loss_pct": 3.0, "sb_max_week_loss_pct": 6.0, "sb_max_risk_pct": 1.0})
        return AppTest.from_function(page, default_timeout=30).run()
    return go, kept


def test_the_tab_says_stop_and_keeps_a_typed_loss(tab):
    """Over the limit: stop, three figures. A typed loss is stored negative and the words say what was kept; a failure shows only its kind."""
    go, kept = tab
    found = ll.figures([], [], {WED: Decimal("-1600")}, {}, WED)
    out = go(found)
    assert not out.exception and "Stop for today" in out.error[0].value and [m.value for m in out.metric] == ["-₹1,600", "-₹1,600", "-₹1,600", "0"]
    out.number_input(key="limit_amount").set_value(700.0)
    out.button[0].click().run()
    assert not out.exception and kept == [("me", WED, -700.0)] and "loss of ₹700" in out.success[0].value
    out.radio(key="limit_way").set_value("gain")
    out.number_input(key="limit_amount").set_value(13.0)
    out.button[0].click().run()
    assert any("RuntimeError" in e.value and "secret" not in e.value for e in out.error)


def test_an_unread_state_is_never_shown_as_free_to_trade(tab):
    """A failed read says that nothing is known, without its text."""
    out = tab[0](error=RuntimeError("postgres://secret"))
    assert not out.exception and not out.success and not out.metric and any("says nothing about whether you may trade" in c.value and "secret" not in c.value for c in out.caption)


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE") or not shutil.which("node"), reason="needs PGlite")
def test_the_table_in_a_real_postgres():
    """Only the owner's own rows; a second figure replaces the first; nothing is removed; nobody else reads."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE equity_research_collector;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA equity_operations;GRANT USAGE ON SCHEMA equity_operations TO quant_app_runtime,anon`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const me='a'.repeat(64),other='b'.repeat(64),T='equity_operations.day_results';
 const put=(o,d,a)=>db.query(`INSERT INTO ${T}(owner_id,day,amount) VALUES ($1,$2,$3) ON CONFLICT (owner_id,day) DO UPDATE SET amount=excluded.amount,saved_at=clock_timestamp()`,[o,d,a]);
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal: '+f);};
 const own=o=>db.query("SELECT set_config('app.position_owner',$1,false)",[o]);
 await denied(()=>put(me,'2027-01-01',5));await own(me);await put(me,'2027-01-01',-500);await put(me,'2027-01-01',-700);
 const rows=(await db.query(`SELECT amount FROM ${T}`)).rows;if(rows.length!==1||Number(rows[0].amount)!==-700)throw Error('Not replaced');
 await denied(()=>put(other,'2027-01-01',5));await denied(()=>db.exec(`DELETE FROM ${T}`));
 await own(other);if((await db.query(`SELECT * FROM ${T}`)).rows.length)throw Error('Owner leak');
 if((await db.query(`UPDATE ${T} SET amount=1 RETURNING 1`)).rows.length)throw Error('Changed another owner');
 await db.exec('RESET ROLE;SET ROLE anon');await denied(()=>db.exec(`SELECT * FROM ${T}`));
 console.log('DAY_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"]], input=(ROOT / "sql" / "day_results.sql").read_text(encoding="utf-8"), capture_output=True, text=True, timeout=90)
    assert "DAY_SQL_PASS" in out.stdout, out.stderr

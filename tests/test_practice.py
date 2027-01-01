"""The owner's practice trades on invented prices: what an order gets, results after costs by hand, the end of a contract, the words, the box, the page, and the table in a real Postgres."""
import ast
import datetime as dt
import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

import equity_positions as journal
import practice as pr
import trade_cost as costs

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "My_Practice.py"
NOW = dt.datetime(2026, 12, 28, 11, 0, tzinfo=pr.IST)


def quote(bid=99.0, ask=101.0, size=100, last=100.0):
    """A quote with two levels a side."""
    return {"last_price": last, "depth": {"buy": [{"price": bid, "quantity": size}, {"price": bid - 1, "quantity": size}], "sell": [{"price": ask + 1, "quantity": size}, {"price": ask, "quantity": size}]}}


def trade(kind="share", entry=100, units=10, long=True, leave=None, days=0, **more):
    """One stored trade, begun so many days ago."""
    extra = {"behind_key": None, "expiry": None, "strike": None, "is_call": None, "stop": None, "target": None}
    if kind != "share":
        extra |= {"behind_key": "NSE_EQ|X", "expiry": dt.date(2026, 12, 29)}
    if kind == "option":
        extra |= {"strike": Decimal("105"), "is_call": True}
    return {"trade_id": "t1", "kind": kind, "label": "AAA", "instrument_key": "K", "bought_first": long, "units": units, "entry": Decimal(str(entry)), "entered_at": NOW - dt.timedelta(days=days), "leave": None if leave is None else Decimal(str(leave)),
            "left_at": None if leave is None else NOW} | extra | more


def test_an_order_takes_what_the_other_side_offers():
    """Level by level; more than is visible takes the worst seen price and says so; an empty side is refused."""
    assert pr.fill(quote(), 100, True) == (101.0, True) and pr.fill(quote(), 150, True) == (pytest.approx((101 * 100 + 102 * 50) / 150), True) and pr.fill(quote(), 100, False) == (99.0, True)
    assert pr.fill(quote(), 400, True) == (pytest.approx((101 * 100 + 102 * 300) / 400), False)
    for bad in ({}, {"depth": {"sell": []}}, {"depth": {"sell": [{"price": 0, "quantity": 0}]}}):
        with pytest.raises(ValueError):
            pr.fill(bad, 1, True)


def test_the_result_after_costs_by_hand():
    """Shares left the same day pay the taxes of a day trade, later those of a delivery; a future sold first gains when it falls."""
    same, later = pr.result(trade(), 110.0, NOW.date()), pr.result(trade(days=3), 110.0, NOW.date())
    parts = costs.round_trip(pr.SAME_DAY, 100.0, 110.0, 10, 0.0)
    assert same["before"] == 100.0 and same["costs"] == pytest.approx(parts["all"] - parts["slippage"]) and same["after"] == pytest.approx(100 - same["costs"]) and later["costs"] > same["costs"]
    assert pr.result(trade("future", long=False), 90.0, NOW.date())["before"] == 100.0 and pr.result(trade("option", entry=5), 0.0, NOW.date())["before"] == -50.0


def test_the_end_of_a_contract():
    """A future at the close, a call and a put at what they are worth, never below nothing; ended from 15:30 of the last day."""
    call = trade("option")
    assert pr.worth_at_the_end(trade("future"), 98.0) == 98.0 and pr.worth_at_the_end(call, 108.0) == 3.0 and pr.worth_at_the_end(call, 90.0) == 0.0 and pr.worth_at_the_end(call | {"is_call": False}, 90.0) == 15.0
    last = dt.datetime(2026, 12, 29, 15, 30, tzinfo=pr.IST)
    assert pr.ended(call, last) and not pr.ended(call, last - dt.timedelta(minutes=1)) and not pr.ended(trade(), last)


def test_the_summary_and_its_words():
    """Wins and losses after costs; few trades are called luck; none is said."""
    found = pr.summary([trade(leave=150), trade(leave=80), trade()])
    assert found["trades"] == 2 and found["won"] == 1 and found["win"] > 0 > found["loss"]
    assert "**2** ended, **1** of them with a gain" in pr.in_words(found) and "mostly luck" in pr.in_words(found) and "mostly luck" not in pr.in_words(found | {"trades": 30})
    assert [pr.rupees(x) for x in (1250.4, -48.2, -0.3)] == ["+₹1,250", "-₹48", "+₹0"]
    assert pr.in_words(pr.summary([trade()])) == "No practice trade has ended yet." and pr.tied_up([trade(), trade("future"), trade(leave=5)]) == 1000.0


class Book:
    """The store."""
    rows: list = []
    done: list = []
    fail = False

    def __init__(self, repository=None):
        """Nothing to open."""

    def choices(self, owner):
        """The real capital."""
        return {"sb_investment_capital": 50_000.0}

    def practice(self, owner):
        """The trades."""
        return list(Book.rows)

    def begin_practice(self, owner, **fields):
        """Keep it, or fail."""
        if Book.fail:
            raise OSError("secret")
        Book.done.append(fields)
        Book.rows = [*Book.rows, trade(entry=fields["entry"], units=fields["units"], label=fields["label"])]

    def end_practice(self, owner, trade_id, *, leave):
        """End it."""
        Book.done.append((trade_id, leave))
        Book.rows = [r | {"leave": Decimal(str(leave)), "left_at": NOW} for r in Book.rows]
        return True


@pytest.fixture
def page(monkeypatch):
    """Opens the page with some trades at a fixed moment."""
    import fundamentals_view
    import intraday_view
    import page_stocks
    import production_repository
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    def go(rows=(), now=NOW, answer=None, close=None, url="postgresql://x", broken=False):
        """Run it."""
        import pandas as pd

        class Clock(dt.datetime):
            """A clock that stands still."""
            @classmethod
            def now(cls, tz=None):
                """The fixed moment."""
                return now if tz else now.replace(tzinfo=None)
        st.cache_data.clear()
        Book.rows, Book.done, Book.fail = list(rows), [], broken
        monkeypatch.setattr(dt, "datetime", Clock)
        monkeypatch.setattr(journal, "PositionRepository", Book)
        monkeypatch.setattr(journal, "owner_of", lambda key: "o")
        monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **kw: None)
        monkeypatch.setattr(page_stocks, "members", lambda url: {"AAA": {"isin": "INEAAA", "name": "Alpha", "industry": "X"}})
        monkeypatch.setattr(page_stocks, "bars", lambda *a: pd.DataFrame({"Close": [1.0] if close is None else [1.0, close]}, index=pd.to_datetime(["2026-12-24"] if close is None else ["2026-12-24", "2026-12-29"])))
        monkeypatch.setattr(fundamentals_view, "in_nse_session", lambda at: 9 <= at.hour < 15)
        monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: answer or {"read_at": 1.0, "quotes": {s: quote() for s in keys}})
        for name, value in {"DATABASE_URL": url, "UPSTOX_ANALYTICS_TOKEN": "T", "QUANT_ALLOW_INSECURE_LOCAL": "1"}.items():
            monkeypatch.setenv(name, value)
        app = AppTest.from_file(str(PAGE), default_timeout=60)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
        return app.run()
    return go


def test_a_trade_is_begun_at_the_asked_price(page):
    """Bought at what the sellers ask, not at the last price; more than the real money is said; a store that fails says so without its text."""
    out = page()
    assert not out.exception and "No practice trade has ended yet." in out.markdown[0].value
    out.number_input(key="share_lots").set_value(5).run()
    out.button(key="share_go").click().run()
    assert not out.exception and Book.done[0]["entry"] == 101.0 and Book.done[0]["units"] == 5 and Book.done[0]["bought_first"] is True and "Bought 5 AAA at ₹101.00 with pretend money." in out.success[0].value
    assert "Open (1)" in [s.value for s in out.subheader] and any("**AAA** · bought 5 at ₹101.00" in m.value for m in out.markdown)
    Book.rows = []
    out.number_input(key="share_lots").set_value(1000).run()
    out.button(key="share_go").click().run()
    assert "a real order would get a worse price" in out.success[0].value and "more than your real ₹50,000" in out.warning[0].value
    failing = page(broken=True)
    failing.button(key="share_go").click().run()
    assert "(OSError)" in failing.error[0].value and "secret" not in failing.error[0].value


def test_futures_and_options_hand_over_what_a_practice_trade_needs(monkeypatch):
    """The stock futures of the shown month and the strikes of the shown side, with lot, last day and what is behind them; a future can be sold first, an option cannot."""
    import option_lots
    from tests import test_option_lots, test_stock_futures
    from streamlit.testing.v1 import AppTest
    import stock_futures
    one = stock_futures.future("AAA future", "NSE_FO|1", 100, "NSE_EQ|X", dt.date(2027, 1, 25))
    assert one == {"kind": "future", "label": "AAA future", "instrument_key": "NSE_FO|1", "lot": 100, "behind_key": "NSE_EQ|X", "expiry": dt.date(2027, 1, 25), "strike": None, "is_call": None}
    assert test_stock_futures.sf.contracts(test_stock_futures.master(), dt.date(2026, 12, 28))["behind"].unique().tolist() == ["NSE_EQ|INE1"]
    given = []
    rows = [r | {"call_options": (r.get("call_options") or {}) | {"instrument_key": f"NSE_FO|C{r['strike_price']}"}} for r in test_option_lots.chain() if r["strike_price"]]
    monkeypatch.setattr(option_lots, "GIVEN", (rows, given.append), raising=False)

    def options():
        """The option part with a box."""
        import datetime
        import streamlit
        import option_lots as part
        part.show(streamlit, part.GIVEN[0], "AAA", 100.0, 100, "2026-12-29", datetime.date(2026, 12, 28), 50_000.0, 1.0, True, behind="NSE_EQ|X", practise=part.GIVEN[1])
    assert not AppTest.from_function(options, default_timeout=30).run().exception
    assert list(given[0]) == [f"AAA {s} call" for s in (90, 95, 100, 105, 110)] and given[0]["AAA 105 call"] == {"kind": "option", "label": "AAA 105 call 29 Dec 2026", "instrument_key": "NSE_FO|C105", "lot": 100, "behind_key": "NSE_EQ|X", "expiry": dt.date(2026, 12, 29), "strike": 105.0, "is_call": True}
    Book.done, Book.fail = [], False
    monkeypatch.setattr(pr, "GIVEN", ({"AAA Jan": one, "AAA 105 call": given[0]["AAA 105 call"]}, Book()), raising=False)

    def box():
        """The box alone."""
        import datetime
        import streamlit
        import practice
        practice.offer(streamlit, choices=practice.GIVEN[0], fetch=lambda keys: {"quotes": {s: {"depth": {"buy": [{"price": 99, "quantity": 500}], "sell": [{"price": 101, "quantity": 500}]}} for s in keys}}, book=practice.GIVEN[1], owner=lambda: "o",
                       now=datetime.datetime.now(practice.IST), open_now=True, capital=50_000.0, key="x")
    out = AppTest.from_function(box, default_timeout=30).run()
    out.radio(key="x_side").set_value("fall (sell first)").run()
    out.number_input(key="x_lots").set_value(2).run()
    out.button(key="x_go").click().run()
    assert not out.exception and Book.done[0] == {k: v for k, v in one.items() if k != "lot"} | {"bought_first": False, "units": 200, "entry": 99.0, "stop": None, "target": None} and "Sold 200 AAA future at ₹99.00" in out.success[0].value and not out.warning
    out.selectbox(key="x_what").set_value("AAA 105 call").run()
    assert not out.radio


def test_what_was_done_is_said_even_when_the_box_is_not_drawn():
    """Once, from any place on the page."""
    said = []
    st = type("St", (), {"session_state": {"opt_said": [("success", "Bought"), ("warning", "Too much")]}, "success": staticmethod(said.append), "warning": staticmethod(said.append)})
    pr.told(st, "fut", "opt")
    pr.told(st, "fut", "opt")
    assert said == ["Bought", "Too much"] and st.session_state == {}
    assert 'practice.told(st, "fut", "ifut", "opt")' in (ROOT / "app.py").read_text(encoding="utf-8")


def test_nothing_is_traded_when_the_market_is_closed(page):
    """No button to begin, and the one to leave is locked."""
    out = page([trade()], now=dt.datetime(2026, 12, 28, 18, 0, tzinfo=pr.IST))
    assert not out.exception and any(pr.CLOSED in i.value for i in out.info) and any("cannot be left now; at the last price of ₹100.00" in m.value for m in out.markdown) and not [b for b in out.button if b.key == "share_go"] and out.button(key="practice_off_t1").disabled


def test_an_open_trade_shows_its_result_and_can_be_left(page):
    """At what the buyers bid, after costs; then it stands in the table."""
    out = page([trade()])
    assert any("if left now at ₹99.00" in m.value for m in out.markdown)
    out.button(key="practice_off_t1").click().run()
    assert not out.exception and Book.done == [("t1", 99.0)] and "left at ₹99.00" in out.success[0].value and out.dataframe[-1].value["out at"].tolist() == [99.0]
    empty = page([trade()], answer={"quotes": {"t1": {"last_price": 100.0, "depth": {"buy": [], "sell": []}}}})
    assert not empty.exception and any("cannot be left now; at the last price of ₹100.00" in m.value for m in empty.markdown) and not any("if left now" in m.value for m in empty.markdown)
    dark = page([trade()], answer={"error": "DOWN"})
    assert not dark.exception and "could not be read (DOWN)" in dark.warning[0].value and any("no price now" in m.value for m in dark.markdown)


def test_an_ended_contract_is_settled_once_its_close_is_known(page):
    """The option at strike 105 with a close of 108 is worth 3; without the close it waits."""
    after = dt.datetime(2026, 12, 30, 11, 0, tzinfo=pr.IST)
    assert not page([trade("option", entry=5)], now=after, close=108.0).exception and Book.done == [("t1", 3.0)]
    waiting = page([trade("option", entry=5)], now=after)
    assert not waiting.exception and Book.done == [] and any("waiting for the closing price" in m.value for m in waiting.markdown)


def test_the_page_signs_in_first_and_has_no_order_or_write_code(page):
    """The same rule as every page; without a store it says so."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))
    assert "database is not configured" in page(url="").error[0].value


def test_the_store_names_the_owner_and_takes_only_whole_trades():
    """Read, begin and end inside the owner's transaction."""
    from tests.test_equity_positions import OWNER, repo
    book, conn, _ = repo()
    fields = {"kind": "share", "label": "AAA", "instrument_key": "K", "bought_first": True, "units": 1, "entry": 5.0, "behind_key": None, "expiry": None, "strike": None, "is_call": None, "stop": 4.0, "target": None}
    book.begin_practice(OWNER, **fields)
    sql, params = conn.calls[-1]
    assert sql.count("%s") == 13 == len(params) and params[:3] == (OWNER, "share", "AAA") and conn.commits == 1
    with pytest.raises(journal.PositionError):
        repo()[0].begin_practice(OWNER, kind="share")
    book, conn, _ = repo()
    conn.rowcount = 1
    assert book.end_practice(OWNER, "t1", leave=5.0) is True and conn.calls[-1][1] == (5.0, OWNER, "t1")
    book, conn, _ = repo()
    conn.fetchall_values = [[tuple(range(len(journal.PRACTICE)))]]
    assert book.practice(OWNER)[0]["target"] == len(journal.PRACTICE) - 1


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE") or not shutil.which("node"), reason="needs PGlite")
def test_the_table_in_a_real_postgres():
    """Only the owner's own; a trade is ended once and never changed or removed; the fields must fit the kind."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE equity_research_collector;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA equity_operations;GRANT USAGE ON SCHEMA equity_operations TO quant_app_runtime,anon;`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const me='a'.repeat(64),other='b'.repeat(64),T='equity_operations.practice_trades';
 const add=`INSERT INTO ${T}(owner_id,kind,label,instrument_key,bought_first,units,entry,behind_key,expiry,strike,is_call) VALUES ($1,$2,'AAA','NSE_EQ|X',$3,10,100,$4,$5,$6,$7)`;
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal: '+f);};
 const own=o=>db.query("SELECT set_config('app.position_owner',$1,false)",[o]);
 const share=[me,'share',true,null,null,null,null],future=[me,'future',false,'NSE_EQ|X','2027-01-25',null,null],option=[me,'option',true,'NSE_EQ|X','2027-01-25',105,true];
 await denied(()=>db.query(add,share));await own(me);
 for(const v of [share,future,option])await db.query(add,v);
 for(const v of [[other,...share.slice(1)],[me,'share',false,null,null,null,null],[me,'share',true,'NSE_EQ|X','2027-01-25',null,null],[me,'future',true,null,null,null,null],[me,'option',true,'NSE_EQ|X','2027-01-25',null,null],[me,'option',false,'NSE_EQ|X','2027-01-25',105,true]])await denied(()=>db.query(add,v));
 const plan=(b,s,t)=>db.query(`INSERT INTO ${T}(owner_id,kind,label,instrument_key,bought_first,units,entry,behind_key,expiry,stop,target) VALUES ($1,'future','PLAN','NSE_FO|1',$2,10,100,'NSE_EQ|X','2027-01-25',$3,$4)`,[me,b,s,t]);
 await plan(true,95,110);await plan(false,105,90);await plan(true,null,110);
 for(const v of [[true,100,null],[true,105,null],[false,95,null],[true,95,99],[false,null,101],[true,0,null]])await denied(()=>plan(...v));
 await denied(()=>db.exec(`UPDATE ${T} SET stop=1`));
 await denied(()=>db.exec(`UPDATE ${T} SET entry=1`));await denied(()=>db.exec(`DELETE FROM ${T}`));await denied(()=>db.exec(`UPDATE ${T} SET leave=5`));
 const end=async()=>(await db.query(`UPDATE ${T} SET leave=0,left_at=clock_timestamp() WHERE kind='option' AND left_at IS NULL RETURNING 1`)).rows.length;
 if(await end()!==1||await end()!==0)throw Error('Ended more than once');
 if((await db.query(`UPDATE ${T} SET leave=9,left_at=clock_timestamp() WHERE kind='option' RETURNING 1`)).rows.length)throw Error('An ended trade was changed');
 await own(other);if((await db.query(`SELECT * FROM ${T}`)).rows.length)throw Error('Owner leak');
 await db.exec('RESET ROLE;SET ROLE anon');await denied(()=>db.exec(`SELECT * FROM ${T}`));
 console.log('PRACTICE_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"]], input="".join((ROOT / "sql" / f"practice_{n}.sql").read_text(encoding="utf-8") for n in ("trades", "plan")), capture_output=True, text=True, timeout=90)
    assert "PRACTICE_SQL_PASS" in out.stdout, out.stderr

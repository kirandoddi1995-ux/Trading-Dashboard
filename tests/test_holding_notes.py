"""Checklist, return calculator, notes and the option range on invented figures; the notes table on a real local database."""
import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path

import pandas as pd
import pytest

import equity_positions as ep
import fo_positioning as fop
import holding_notes as hn
from test_equity_positions import OWNER, repo

ROOT = Path(__file__).resolve().parents[1]


def readings(latest=None, history=None, **kw):
    """{check: reading}."""
    t = hn.checklist(latest or {}, pd.DataFrame() if history is None else history, **kw)
    return dict(zip(t["check"], t["reading"]))


def years(**lines):
    """Yearly lines, oldest first."""
    n = len(next(iter(lines.values())))
    return pd.DataFrame(lines, index=[f"{2022 + i}-03-31" for i in range(n)])


def test_a_missing_figure_is_not_known():
    """Nothing filed: every line says so, none says good."""
    got = readings()
    assert len(got) == 10 and set(got.values()) == {hn.UNKNOWN}
    assert set(readings({"roe": float("nan")}, promoters=[float("nan"), 50.0], pledged=[float("nan"), 0.0]).values()) == {hn.UNKNOWN}


def test_each_limit_from_both_sides():
    """At the limit is good; beyond it, look closer."""
    good = {"roe": 15, "roce": 15, "cash_conversion_cfo_to_profit": 0.8, "debt_to_equity": 1, "interest_coverage": 3}
    bad = {"roe": 14.9, "roce": 14.9, "cash_conversion_cfo_to_profit": 0.79, "debt_to_equity": 1.01, "interest_coverage": 2.99}
    names = [c[1] for c in hn.RATIO_CHECKS]
    assert [readings(good)[n] for n in names] == [hn.GOOD] * 5 and [readings(bad)[n] for n in names] == [hn.LOOK] * 5


def test_growth_margin_owners_and_pledge():
    """Three years back; from a loss there is no growth figure; owners compare the newest with the oldest quarter; any pledge is a reason to look."""
    up = readings(history=years(revenue=[100, 90, 80, 101], net_profit=[-5, 1, 2, 3], net_margin=[1.0, 2.0, 3.0, 3.0]).iloc[::-1], promoters=[49.96, 60.0, 50.0], pledged=[0.0, 9.0])
    assert up["Sales against 3 years before"] == hn.GOOD and up["Profit against 3 years before"] == hn.UNKNOWN and up["Profit kept from each 100 of sales"] == hn.GOOD and up["Promoters' share of the company"] == hn.GOOD and up["Promoter shares pledged"] == hn.GOOD
    down = readings(history=years(revenue=[100, 110, 120, 100], net_profit=[5, 1, 2, 3], net_margin=[1.0, 2.0, 3.0, 2.9]), promoters=[49.9, 50.0], pledged=[0.1])
    assert [down[k] for k in ("Sales against 3 years before", "Profit against 3 years before", "Profit kept from each 100 of sales", "Promoters' share of the company", "Promoter shares pledged")] == [hn.LOOK] * 5
    assert readings(history=years(revenue=[1, 2, 3]))["Sales against 3 years before"] == hn.UNKNOWN


def test_the_return_by_hand():
    """Profit doubles in one year at the same P/E: +100%. Two years of 10% at the same P/E: 10% a year. A P/E that halves eats a doubling. A loss or no price: None."""
    assert hn.yearly_return(100, 10, 100, 10, 1) == pytest.approx(100) and hn.yearly_return(100, 5, 10, 20, 2) == pytest.approx(10) and hn.yearly_return(100, 5, 100, 10, 1) == pytest.approx(0)
    assert [hn.yearly_return(*a) for a in ((0, 5, 10, 20, 5), (100, -5, 10, 20, 5), (100, 5, 10, 0, 5), (100, 5, -100, 20, 5))] == [None] * 4
    table = hn.return_table(100, 5, 10, 20, 5)
    assert table.shape == (3, 3) and list(table.index) == ["P/E 15.0", "P/E 20.0", "P/E 25.0"] and table.iloc[1, 1] == pytest.approx(10) and table.iloc[2, 2] > table.iloc[1, 1] > table.iloc[0, 0]


def test_the_range_the_options_allow():
    """20% a year over a quarter of a year is 10% each way. Blank without a price, a volatility or days left."""
    day = dt.date(2026, 1, 1)
    low, high = fop.likely_range(100.0, 20.0, day, (day + dt.timedelta(days=365) / 4).isoformat())
    assert low == pytest.approx(90, abs=0.05) and high == pytest.approx(110, abs=0.05)
    assert all(fop.likely_range(*a) == (None, None) for a in ((None, 20.0, day, "2026-02-01"), (100.0, None, day, "2026-02-01"), (100.0, 20.0, day, None), (100.0, 20.0, day, "2026-01-01")))


def note(**over):
    """A complete note."""
    return {"reason": " good business ", "must_hold": "profit grows", "look_again": dt.date(2027, 3, 1), "answers": {"edge": " brand ", "risk": ""}, **over}


def test_a_note_is_added_and_read_newest_first():
    """Trimmed, empty answers left out, inside the owner's own transaction; the reader groups by stock."""
    journal, conn, _ = repo()
    journal.add_note(OWNER, "M&M", **note())
    sql, params = conn.calls[-1]
    assert sql.startswith("INSERT INTO equity_operations.holding_notes") and params == (OWNER, "M&M", "good business", "profit grows", dt.date(2027, 3, 1), '{"edge": "brand"}') and conn.commits == 1
    journal, conn, _ = repo()
    conn.fetchall_values = [[("TCS", 2, "new", "b", None, {}), ("TCS", 1, "old", "b", None, {})]]
    assert [n["reason"] for n in journal.notes(OWNER)["TCS"]] == ["new", "old"] and "saved_at DESC" in conn.calls[-1][0] and any("app.position_owner" in q for q, _ in conn.calls)


@pytest.mark.parametrize("ticker, over", [("a';--", {}), ("TCS", {"reason": " "}), ("TCS", {"must_hold": ""}), ("TCS", {"answers": {"edge": "x" * 2001}})])
def test_an_incomplete_note_never_reaches_the_database(ticker, over):
    """An odd symbol, an empty reason or condition, an endless answer."""
    journal, conn, _ = repo()
    with pytest.raises(ep.PositionError):
        journal.add_note(OWNER, ticker, **note(**over))
    assert conn.calls == []


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE"), reason="Local SQL harness not configured")
def test_an_owner_sees_only_his_notes_and_cannot_change_them():
    """Row security, no update or delete, the checks on empty text and shape."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE equity_research_collector;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA equity_operations;GRANT USAGE ON SCHEMA equity_operations TO quant_app_runtime,anon;`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const me='a'.repeat(64),other='b'.repeat(64),add='INSERT INTO equity_operations.holding_notes(owner_id,ticker,reason,must_hold,look_again,answers) VALUES ($1,$2,$3,$4,$5,$6::jsonb)';
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal');};
 await denied(()=>db.query(add,[me,'TCS','a','b','2027-01-01','{}']));
 await db.query("SELECT set_config('app.position_owner',$1,false)",[me]);
 await db.query(add,[me,'TCS','a','b','2027-01-01','{"edge":"x"}']);await new Promise(done=>setTimeout(done,20));await db.query(add,[me,'TCS','c','d','2027-01-01','{}']);
 for(const v of [[other,'TCS','a','b'],[me,'tcs','a','b'],[me,'TCS','','b'],[me,'TCS','a','x'.repeat(2001)]])await denied(()=>db.query(add,[...v,'2027-01-01','{}']));
 await denied(()=>db.query(add,[me,'TCS','a','b','2027-01-01','[]']));
 await db.query(add,[me,'M&M','a','b','2027-01-01',JSON.stringify(Object.fromEntries([1,2,3,4,5,6,7,8].map(i=>[i,Array.from({length:1000},(_,j)=>String.fromCodePoint(0x900+(j*7+i)%120)).join('')])))]);
 await denied(()=>db.exec("UPDATE equity_operations.holding_notes SET reason='z'"));await denied(()=>db.exec('DELETE FROM equity_operations.holding_notes'));
 if((await db.query('SELECT * FROM equity_operations.holding_notes')).rows.length!==3)throw Error('Own notes missing');
 await db.query("SELECT set_config('app.position_owner',$1,false)",[other]);
 if((await db.query('SELECT * FROM equity_operations.holding_notes')).rows.length)throw Error('Owner leak');
 await db.exec('RESET ROLE;SET ROLE anon');await denied(()=>db.exec('SELECT * FROM equity_operations.holding_notes'));
 console.log('NOTES_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"]], input=(ROOT / "sql" / "holding_notes.sql").read_text(encoding="utf-8"), capture_output=True, text=True, timeout=90)
    assert "NOTES_SQL_PASS" in out.stdout, out.stderr


def test_every_question_can_be_stored():
    """All answers at the longest the journal takes, in a script of four bytes a character, fit the table's limit."""
    limit = int(re.search(r"pg_column_size\(answers\) <= (\d+)", (ROOT / "sql" / "holding_notes.sql").read_text(encoding="utf-8"))[1])
    assert len(json.dumps({k: "\U0001F4C8" * 2000 for k in hn.QUESTIONS}, ensure_ascii=False).encode()) < limit


def test_the_tax_is_taken_from_the_gain_at_the_end():
    """100% in one year: 13% (12.5% and its 4% cess) of the gain goes, 87% stays. 10% a year for two years: a gain of 21 leaves 18.27. A loss is not taxed."""
    assert hn.after_tax(100, 1) == pytest.approx(87) and hn.after_tax(10, 2) == pytest.approx((1.1827 ** 0.5 - 1) * 100) and hn.after_tax(-10, 3) == pytest.approx(-10)


def test_a_price_read_backwards_gives_back_the_wanted_return():
    """The growth it asks for, put into the forward calculator, earns exactly the wanted return, up and down in P/E; an unchanged P/E asks for the return itself."""
    for pe, later, wanted, years in ((60.0, 25.0, 12.0, 5), (8.0, 20.0, 12.0, 5), (30.0, 30.0, 15.0, 1)):
        growth = hn.needed_growth(pe, later, wanted, years)
        assert hn.yearly_return(pe * 10.0, 10.0, growth, later, years) == pytest.approx(wanted)
    assert hn.needed_growth(30, 30, 15, 7) == pytest.approx(15) and hn.needed_growth(8, 20, 12, 5) < 0 < hn.needed_growth(60, 25, 12, 5)
    assert all(hn.needed_growth(*bad, 12, 5) is None for bad in ((None, 20), (20, None), (-5, 20), (20, 0), (float("nan"), 20)))


def test_a_company_that_fell_into_a_loss_did_not_manage():
    """Counted, never as one that grew."""
    assert hn.managed(pd.Series({"A": 20.0, "B": 5.0, "C": -100.0}), 5.0) == (2, 3) and hn.managed(pd.Series(dtype=float), 5.0) == (0, 0)

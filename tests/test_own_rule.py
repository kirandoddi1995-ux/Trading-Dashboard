"""The owner's own rule for two weeks: whose trades belong to it, the count, the page with it, the store, and its tables in a real Postgres."""
import datetime as dt
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import equity_positions as journal
import own_rule as own
from tests import test_practice
from tests.test_practice import NOW, Book, trade

ROOT = Path(__file__).resolve().parents[1]
page = test_practice.page          # the fixture that opens the page


def rule(days=3, answers=None, ended=None, name="r1"):
    """A rule begun so many days ago."""
    return {"rule_id": name, "words": "I write a stop before I begin", "begun_at": NOW - dt.timedelta(days=days), "ended_at": ended, "answers": answers or {}}


def one(name, days, **more):
    """A practice trade with its own number."""
    return trade(days=days, **more) | {"trade_id": name}


def test_two_weeks_and_no_more():
    """It runs until the fourteenth day is over or it is ended; only trades begun in that time belong to it."""
    assert own.going([rule(3)], NOW) and own.going([rule(13.9)], NOW) and own.going([rule(14)], NOW) is None and own.going([rule(3, ended=NOW - dt.timedelta(days=1))], NOW) is None and own.going([], NOW) is None
    trades = [one("a", 2), one("b", 3), one("c", 3.1), one("d", 0)]
    assert [t["trade_id"] for t in own.trades_of(rule(3), trades)] == ["b", "a", "d"] and [t["trade_id"] for t in own.trades_of(rule(3, ended=NOW - dt.timedelta(days=1)), trades)] == ["b", "a"]
    assert own.end_of(rule(20, ended=NOW)) == NOW - dt.timedelta(days=6)          # ended after its time: the time counts


def test_the_count_and_its_words():
    """Kept, broken, did not apply and open are four things; money only of ended trades, and few of them are called luck."""
    trades = [one("a", 2, leave=150), one("b", 2, leave=80), one("c", 1), one("d", 1), one("e", 1, leave=101)]
    found = own.count(rule(3, {"a": True, "b": False, "c": True, "e": None}), trades)
    assert (found["trades"], found["open"], found["kept"], found["broken"]) == (5, 1, 2, 1) and found["ended"] == {True: 1, False: 1} and found["made"][True] > 0 > found["made"][False]
    said = own.words(found)
    assert "**2 of 3**" in said and "1 waits for your answer" in said and "can be luck" in said
    assert "luck" not in own.words(found | {"ended": {True: 20, False: 20}}) and "No practice trade" in own.words(own.count(rule(3), [])) and "After costs" not in own.words(own.count(rule(3, {"a": True}), trades))


class Rules(Book):
    """The store with rules."""
    rules: list = []
    said: list = []
    broken = full = False

    def own_rules(self, owner):
        """The rules, or a failure."""
        if Rules.broken:
            raise OSError("postgres://secret")
        return list(Rules.rules)

    def begin_rule(self, owner, words):
        """Keep it, or refuse it as the store does."""
        if len(words) < 5:
            raise journal.PositionError("Write the rule in 5 to 200 characters")
        Rules.said.append(words)
        Rules.rules = [{"rule_id": "new", "words": words, "begun_at": NOW, "ended_at": None, "answers": {}}, *Rules.rules]

    def end_rule(self, owner, rule_id):
        """End it."""
        Rules.said.append(("end", rule_id))
        Rules.rules = [r | {"ended_at": NOW} if r["rule_id"] == rule_id else r for r in Rules.rules]
        return True

    def answer_rule(self, owner, rule_id, trade_id, kept):
        """Keep the answer."""
        if Rules.full:
            raise OSError("postgres://secret")
        Rules.said.append((rule_id, trade_id, kept))
        for r in Rules.rules:
            if r["rule_id"] == rule_id:
                r["answers"][trade_id] = kept


@pytest.fixture
def with_rules(page, monkeypatch):
    """Opens the page with trades and rules."""
    def go(trades=(), rules=(), broken=False):
        """Run it."""
        Rules.rules, Rules.said, Rules.broken = list(rules), [], broken
        monkeypatch.setattr(test_practice, "Book", Rules)
        return page(trades)
    return go


def test_a_rule_is_begun_answered_put_right_and_ended(with_rules):
    """Each step is stored and shown; the answers of an open rule stay changeable."""
    app = with_rules()
    app.text_input(key="rule_words").set_value("abc")
    button = lambda a, label: next(b for b in a.button if b.label == label)          # noqa: E731
    button(app, "Begin the two weeks").click().run()
    assert not app.exception and any("5 to 200" in e.value for e in app.error)
    app.text_input(key="rule_words").set_value("No trade after a loss")
    button(app, "Begin the two weeks").click().run()
    assert not app.exception and Rules.said == ["No trade after a loss"] and any("Begun." in s.value for s in app.success) and any("No trade after a loss" in t.value for t in app.text)
    app = with_rules([one("a", 1), one("b", 9)], [rule(3)])
    box = next(s for s in app.selectbox if "Did I keep" in s.label)
    assert sum("Did I keep" in s.label for s in app.selectbox) == 1 and box.options[0] == own.OPEN and any("1 waits for your answer" in m.value for m in app.markdown)
    box.set_value("not kept").run()
    assert not app.exception and Rules.said == [("r1", "a", False)] and any("**0 of 1**" in m.value for m in app.markdown)
    box = next(s for s in app.selectbox if "Did I keep" in s.label)
    assert own.OPEN not in box.options and box.value == "not kept"
    box.set_value("did not apply").run()
    assert Rules.said[-1] == ("r1", "a", None)
    button(app, "End this rule now").click().run()
    assert not app.exception and Rules.said[-1] == ("end", "r1") and any(b.label == "Begin the two weeks" for b in app.button) and any("Ended." in s.value for s in app.success)


def test_an_earlier_rule_is_put_right_after_its_last_answer(with_rules):
    """Its answers stay changeable when none is open; a rule without trades is not offered; the button to end a rule belongs to that rule."""
    app = with_rules([one("a", 20)], [rule(3), rule(25, {"a": True}, name="old"), rule(60, name="empty")])
    assert not app.exception and [b.key for b in app.button if b.key and b.key.startswith("rule_end")] == ["rule_end_r1"]
    picked, box = next(s for s in app.selectbox if s.key == "rule_earlier"), next(s for s in app.selectbox if "Did I keep" in s.label)
    assert len(picked.options) == 1 and "0 not answered" in picked.options[0] and box.value == "kept"
    box.set_value("not kept").run()
    assert not app.exception and Rules.said == [("old", "a", False)]


def test_an_answer_that_was_not_stored_is_not_shown_as_stored(with_rules, monkeypatch):
    """The box goes back to what is stored, and the words name the trade; the next try counts."""
    app = with_rules([one("a", 1)], [rule(3)])
    monkeypatch.setattr(Rules, "full", True)
    box = lambda a: next(s for s in a.selectbox if "Did I keep" in s.label)          # noqa: E731
    box(app).set_value("kept").run()
    assert not app.exception and box(app).value == own.OPEN and Rules.said == [] and any("AAA was not stored (OSError)" in e.value and "secret" not in e.value for e in app.error)
    monkeypatch.setattr(Rules, "full", False)
    box(app).set_value("kept").run()
    assert Rules.said == [("r1", "a", True)] and box(app).value == "kept" and not app.error


def test_unread_rules_do_not_take_the_page_down(with_rules):
    """A failure shows its kind only, and the rest of the page is there."""
    app = with_rules([one("a", 1, leave=90)], broken=True)
    assert not app.exception and any("OSError" in w.value and "secret" not in w.value for w in app.warning) and any("Did I follow my plan?" in s.value for s in app.subheader)


def test_the_store_speaks_for_the_owner_only():
    """Words are trimmed and measured first; each call names the owner; answers land at their rule."""
    from tests.test_equity_positions import OWNER, repo
    for bad in ("", "abcd", "x" * 201, None):
        with pytest.raises(journal.PositionError):
            repo()[0].begin_rule(OWNER, bad)
    book, conn, _ = repo()
    book.begin_rule(OWNER, "  no   trade after a loss ")
    assert conn.calls[-1][1] == (OWNER, "no trade after a loss") and conn.commits == 1
    book, conn, _ = repo()
    conn.fetchall_values = [[("r1", "words", 1, None), ("r2", "older", 0, 1)], [("r2", "t1", False), ("r1", "t1", None), ("gone", "t2", True)]]
    assert [r["answers"] for r in book.own_rules(OWNER)] == [{"t1": None}, {"t1": False}] and all(c[1] == (OWNER,) for c in conn.calls[-2:])
    book, conn, _ = repo()
    conn.rowcount = 1
    assert book.end_rule(OWNER, "r1") and conn.calls[-1][1] == (OWNER, "r1")
    book, conn, _ = repo()
    book.answer_rule(OWNER, "r1", "t1", None)
    assert conn.calls[-1][1] == (OWNER, "r1", "t1", None) and "ON CONFLICT (rule_id,trade_id)" in conn.calls[-1][0]


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE") or not shutil.which("node"), reason="needs PGlite")
def test_the_tables_in_a_real_postgres():
    """Only the owner's own; words and beginning never change; a rule is ended once; an answer needs the owner's own rule and trade and can be put right."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE equity_research_collector;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA equity_operations;GRANT USAGE ON SCHEMA equity_operations TO quant_app_runtime,anon`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const me='a'.repeat(64),other='b'.repeat(64),R='equity_operations.own_rules',A='equity_operations.own_rule_answers',T='equity_operations.practice_trades';
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal: '+f);};
 const as=o=>db.query("SELECT set_config('app.position_owner',$1,false)",[o]);
 const rule=async o=>(await db.query(`INSERT INTO ${R}(owner_id,words) VALUES ($1,'no trade after a loss') RETURNING rule_id`,[o])).rows[0].rule_id;
 const trade=async o=>(await db.query(`INSERT INTO ${T}(owner_id,kind,label,instrument_key,bought_first,units,entry) VALUES ($1,'share','AAA','NSE_EQ|X',true,1,5) RETURNING trade_id`,[o])).rows[0].trade_id;
 const answer=(o,r,t,k)=>db.query(`INSERT INTO ${A}(owner_id,rule_id,trade_id,kept) VALUES ($1,$2,$3,$4) ON CONFLICT (rule_id,trade_id) DO UPDATE SET kept=excluded.kept,answered_at=clock_timestamp()`,[o,r,t,k]);
 await denied(()=>rule(me));await as(other);const theirs=[await rule(other),await trade(other)];
 await as(me);const mine=[await rule(me),await trade(me)];await denied(()=>rule(other));
 await denied(()=>db.query(`INSERT INTO ${R}(owner_id,words) VALUES ($1,'x')`,[me]));
 await answer(me,...mine,true);await answer(me,...mine,null);await answer(me,...mine,false);
 const seen=(await db.query(`SELECT kept FROM ${A}`)).rows;if(seen.length!==1||seen[0].kept!==false)throw Error('The answer was not put right');
 await denied(()=>answer(me,theirs[0],mine[1],true));await denied(()=>answer(me,mine[0],theirs[1],true));await denied(()=>answer(other,...mine,true));
 await denied(()=>db.exec(`UPDATE ${R} SET words='another one'`));await denied(()=>db.exec(`UPDATE ${R} SET begun_at=now()`));await denied(()=>db.exec(`DELETE FROM ${R}`));await denied(()=>db.exec(`DELETE FROM ${A}`));await denied(()=>db.exec(`UPDATE ${A} SET trade_id=trade_id`));
 const end=async()=>(await db.query(`UPDATE ${R} SET ended_at=clock_timestamp() WHERE ended_at IS NULL RETURNING 1`)).rows.length;
 if(await end()!==1||await end()!==0)throw Error('Ended more than once, or not the own one only');
 await as(other);if((await db.query(`SELECT * FROM ${A}`)).rows.length||(await db.query(`SELECT * FROM ${R}`)).rows.length!==1)throw Error('Owner leak');
 await db.exec('RESET ROLE;SET ROLE anon');await denied(()=>db.exec(`SELECT * FROM ${R}`));await denied(()=>db.exec(`SELECT * FROM ${A}`));
 console.log('RULE_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    sent = "".join((ROOT / "sql" / f"{n}.sql").read_text(encoding="utf-8") for n in ("practice_trades", "practice_plan", "own_rule"))
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"]], input=sent, capture_output=True, text=True, timeout=90)
    assert "RULE_SQL_PASS" in out.stdout, out.stderr

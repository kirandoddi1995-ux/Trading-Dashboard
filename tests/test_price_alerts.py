"""The owner's own price alerts: which side counts, old quotes, one message each, failures of the phone, the store and the provider, the end of the day, and the table's rights in a real Postgres."""
import datetime as dt
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import intraday_view as iv
import price_alerts as pa

ROOT = Path(__file__).resolve().parents[1]
DAY = dt.date(2026, 12, 28)
KEYS = {"AAA": "NSE_EQ|INEAAA", "BBB": "NSE_EQ|INEBBB"} | pa.INDICES


def quote(last, day=DAY):
    """A quote last traded on `day`."""
    return {"last_price": last, "last_trade_time": str(int(dt.datetime.combine(day, dt.time(10), iv.IST).timestamp() * 1000))}


class World:
    """A clock that moves only by sleeping, a store, a phone and a provider that answers a list of quotes, the last one again and again."""

    def __init__(self, alerts, answers, *, start=dt.time(9, 14), phone=None, broken_store=False):
        """Everything that happens is kept."""
        self.now, self.open, self.answers, self.phone, self.broken = dt.datetime.combine(DAY, start, iv.IST), list(alerts), list(answers), list(phone or []), broken_store
        self.sent, self.marked, self.asked = [], [], []

    def sleep(self, seconds):
        """Time goes on."""
        self.now += dt.timedelta(seconds=seconds)

    def told(self, alert, last):
        """Mark one, or fail."""
        if self.broken:
            raise OSError("secret")
        self.marked.append((alert, last))
        self.open = [a for a in self.open if a[0] != alert]

    def fetch(self, wanted):
        """The next answer."""
        self.asked.append((self.now, sorted(wanted)))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if "error" in answer else {"read_at": self.now.timestamp(), "quotes": answer}

    def send(self, words):
        """The phone takes it unless told otherwise."""
        good = self.phone.pop(0) if self.phone else True
        if good:
            self.sent.append(words)
        return good

    def run(self):
        """The watch in this world."""
        return pa.watch(waiting=lambda: list(self.open), told=self.told, fetch=self.fetch, send=self.send, keys=KEYS, clock=lambda: self.now, sleep=self.sleep)


def test_which_side_counts():
    """At the level counts as reached, on both sides."""
    assert [pa.reached(*x) for x in ((True, 100.0, 100.0), (True, 100.0, 99.95), (False, 100.0, 100.0), (False, 100.0, 100.05))] == [True, False, True, False]


def test_a_price_of_another_day_is_no_price():
    """A stock that has not traded today is not told; an index quote carries no last trade and is taken as it is."""
    assert pa.price("AAA", quote(5.0), DAY) == 5.0 and pa.price("AAA", quote(5.0, dt.date(2026, 12, 24)), DAY) is None and pa.price("NIFTY", {"last_price": 25000.0}, DAY) == 25000.0
    assert [pa.price("AAA", q, DAY) for q in ({}, {"last_price": "x"}, quote(0), quote(float("nan")), {"last_price": 5.0})] == [None] * 5


def test_each_alert_speaks_once_and_the_watch_ends_when_none_waits():
    """Nothing before 9:15:30; the jump past the level is told with the price of that moment; the run ends with the last alert."""
    world = World([("1", "AAA", True, 100.0), ("2", "BBB", False, 50.0)], [{"AAA": quote(99.0), "BBB": quote(51.0)}, {"AAA": quote(104.5), "BBB": quote(51.0)}, {"BBB": quote(50.0)}])
    assert world.run() == {"no_code": 0, "readings": 3, "told": 2}
    assert world.asked[0][0].time() >= pa.FROM and [a[1] for a in world.asked] == [["AAA", "BBB"], ["AAA", "BBB"], ["BBB"]] and world.marked == [("1", 104.5), ("2", 50.0)]
    assert world.sent[0].startswith("AAA is at ₹104.50 (09:16). You asked to be told at ₹100.00 or higher.") and "₹50.00 or lower" in world.sent[1] and "not advice" in world.sent[0]


def test_a_silent_phone_is_tried_again_and_a_broken_store_does_not_repeat():
    """Not sent: still open at the next reading. Sent but not marked: this run does not say it again, and the count says so."""
    world = World([("1", "AAA", True, 100.0)], [{"AAA": quote(101.0)}], phone=[False, True])
    assert world.run() == {"no_code": 0, "readings": 2, "send_failed": 1, "told": 1} and len(world.sent) == 1
    world = World([("1", "AAA", True, 100.0)], [{"AAA": quote(101.0)}], broken_store=True)
    assert world.run() == {"no_code": 0, "readings": 1, "told": 1, "not_marked": 1} and len(world.sent) == 1


def test_the_provider_fails():
    """One failure is skipped, ten in a row or a refused token end the run."""
    world = World([("1", "AAA", True, 100.0)], [{"error": "HTTP_500"}, OSError("x"), {"AAA": quote(101.0)}])
    assert world.run()["told"] == 1
    with pytest.raises(pa.NoWatch, match="10 readings"):
        World([("1", "AAA", True, 100.0)], [{"error": "HTTP_500"}]).run()
    with pytest.raises(pa.NoWatch, match="token"):
        World([("1", "AAA", True, 100.0)], [{"error": "AUTH_REQUIRED"}]).run()


def test_the_end_of_the_day_and_of_a_long_run():
    """Watched to 15:30 and no longer; a run leaves before GitHub ends it; a stock without a code is counted and asks nothing."""
    late = World([("1", "AAA", True, 100.0)], [{"AAA": quote(99.0)}], start=dt.time(15, 20))
    assert late.run() == {"no_code": 0, "readings": 10} and late.asked[-1][0].time() < pa.UNTIL
    early = World([("1", "AAA", True, 100.0)], [{"AAA": quote(99.0)}], start=dt.time(8, 40))
    early.run()
    assert early.now - dt.datetime.combine(DAY, dt.time(8, 40), iv.IST) <= pa.LONGEST + dt.timedelta(seconds=60) and early.now.time() < pa.UNTIL
    assert World([("1", "ZZZ", True, 100.0)], [{}]).run() == {"no_code": 1}


def test_open_today():
    """A holiday or after the close: nothing to do. An unreviewed year: red."""
    at = lambda *x: dt.datetime(*x, tzinfo=iv.IST)          # noqa: E731
    assert pa.open_today(at(2026, 12, 28, 15, 29)) and not pa.open_today(at(2026, 12, 28, 15, 30)) and not pa.open_today(at(2026, 12, 27, 11, 0))
    with pytest.raises(pa.NoWatch):
        pa.open_today(at(2035, 1, 1, 11, 0))


def test_the_command_line(monkeypatch, capsys, caplog):
    """Without its secrets: 2. No alert: 0 without a price asked. A failure names its kind only. Otherwise the counts, never a stock."""
    import fundamental_load
    import run_failure_alert as phone
    import share_codes
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    assert pa.main([]) == 2
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    monkeypatch.setattr(phone, "_destination", lambda env: ("a", "b"))
    monkeypatch.setattr(phone, "send_text", lambda env, words: "RUN_ALERT_SENT")
    monkeypatch.setattr(fundamental_load, "Db", lambda url: None)
    monkeypatch.setattr(share_codes, "read", lambda repo, day: {"AAA": "INEAAA"})
    monkeypatch.setattr(pa, "open_today", lambda now: False)
    assert pa.main([]) == 0
    monkeypatch.setattr(pa, "open_today", lambda now: True)
    monkeypatch.setattr(pa, "read_open", lambda repo: [])
    assert pa.main([]) == 0
    monkeypatch.setattr(pa, "read_open", lambda repo: [("1", "AAA", True, 100.0)])
    monkeypatch.setattr(pa, "watch", lambda **kw: kw["told"]("1", 5.0) or {"told": int(kw["keys"]["AAA"] == "NSE_EQ|INEAAA"), "not_marked": 1})
    monkeypatch.setattr(pa, "mark", lambda repo, alert, last: None)
    assert pa.main([]) == 1 and '"told": 1' in capsys.readouterr().out
    monkeypatch.setattr(pa, "watch", lambda **kw: 1 / 0)
    assert pa.main([]) == 1 and "ZeroDivisionError" in caplog.text and "AAA" not in caplog.text


def test_the_store_is_asked_through_the_two_functions_only():
    """Reading and marking name no table; a mark is committed."""
    said = []

    class Conn:
        """Keeps what is asked."""
        def __enter__(self):
            """Open."""
            return self

        def __exit__(self, *exc):
            """Close."""

        def execute(self, sql, params=None):
            """Keep it."""
            said.append((sql, params))
            return self

        def fetchall(self):
            """One alert."""
            return [("id", "AAA", True, 5)]

        def commit(self):
            """Keep it."""
            said.append("commit")
    repo = type("Repo", (), {"connect": lambda self: Conn()})()
    assert pa.read_open(repo) == [("id", "AAA", True, 5.0)]
    pa.mark(repo, "id", 6.0)
    assert said == [(pa.OPEN_SQL, None), (pa.TOLD_SQL, ("id", 6.0)), "commit"] and "price_alerts " not in pa.OPEN_SQL


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE") or not shutil.which("node"), reason="needs PGlite")
def test_the_table_in_a_real_postgres():
    """The owner sees, adds and removes only his own and cannot mark one himself; the watching job reads all and marks each once; others reach neither."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE equity_research_collector;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA equity_operations;GRANT USAGE ON SCHEMA equity_operations TO quant_app_runtime,anon;`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const me='a'.repeat(64),other='b'.repeat(64),T='equity_operations.price_alerts',add=`INSERT INTO ${T}(owner_id,ticker,above,level) VALUES ($1,$2,$3,$4)`;
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal: '+f);};
 const own=o=>db.query("SELECT set_config('app.position_owner',$1,false)",[o]);
 await denied(()=>db.query(add,[me,'TCS',true,100]));await own(me);
 await db.query(add,[me,'TCS',true,100]);await db.query(add,[me,'M&M',false,50.5]);
 for(const v of [[me,'TCS',true,100],[other,'TCS',true,100],[me,'tcs',true,1],[me,'TCS',true,0]])await denied(()=>db.query(add,v));
 await denied(()=>db.exec(`UPDATE ${T} SET told_at=now(),told_price=1`));
 await denied(()=>db.query(`INSERT INTO ${T}(owner_id,ticker,above,level,told_at,told_price) VALUES ($1,'TCS',true,7,now(),7)`,[me]));
 await own(other);if((await db.query(`SELECT * FROM ${T}`)).rows.length)throw Error('Owner leak');
 await db.query(add,[other,'TCS',true,100]);await db.query(`DELETE FROM ${T} WHERE owner_id=$1`,[me]);
 await own('');const open=(await db.query('SELECT * FROM equity_operations.price_alerts_open()')).rows;
 if(open.length!==3||open[0].ticker!=='TCS'||open[0].level!==100||'owner_id' in open[0])throw Error('Open alerts '+JSON.stringify(open));
 const told=async p=>(await db.query('SELECT equity_operations.price_alert_told($1,$2) AS ok',[open[0].alert_id,p])).rows[0].ok;
 if(await told(0)||!(await told(101.239))||await told(102))throw Error('Told more than once, or without a price');
 if((await db.query('SELECT * FROM equity_operations.price_alerts_open()')).rows.length!==2)throw Error('Still open');
 await own(me);const mine=(await db.query(`SELECT ticker,told_price::float8 AS p FROM ${T} ORDER BY ticker`)).rows;
 if(JSON.stringify(mine)!=='[{"ticker":"M&M","p":null},{"ticker":"TCS","p":101.24}]')throw Error(JSON.stringify(mine));
 await db.query(add,[me,'TCS',true,100]);
 await db.exec('RESET ROLE;SET ROLE anon');for(const q of [`SELECT * FROM ${T}`,'SELECT * FROM equity_operations.price_alerts_open()'])await denied(()=>db.exec(q));
 console.log('ALERTS_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"]], input=(ROOT / "sql" / "price_alerts.sql").read_text(encoding="utf-8"), capture_output=True, text=True, timeout=90)
    assert "ALERTS_SQL_PASS" in out.stdout, out.stderr

"""The brain's book-keeping and the page check: what becomes a line, what closes one, what stays unknown; pages opened read-only in a made-up app; the two tables in a real Postgres; and the night from start to end."""
import datetime as dt
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

import brain
import page_check as pc

ROOT = Path(__file__).resolve().parents[1]
NOW = dt.datetime(2027, 1, 4, 21, 0, tzinfo=dt.timezone.utc)          # Tuesday 5 January, 02:30 in India


def run(path="a.yml", conclusion="success", hour=1, branch="main", event="workflow_dispatch", number=7):
    """One finished run as GitHub tells it."""
    return {"path": f".github/workflows/{path}", "name": path, "conclusion": conclusion, "created_at": f"2027-01-04T{hour:02d}:00:00Z", "head_branch": branch, "event": event, "id": number}


def test_only_the_newest_finished_run_counts():
    """A failure repeated well is over; a pull request's and a cancelled one say nothing; a job without a run is not spoken about."""
    found, speaks = brain.runs([run("a.yml", "failure", 1), run("a.yml", "success", 2), run("b.yml", "success", 1), run("b.yml", "timed_out", 3, "release"), run("b.yml", "cancelled", 4), run("c.yml", "failure", 5, event="pull_request"), run("c.yml", "failure", 5, branch="other")])
    assert list(found) == ["run:b.yml"] and "timed_out" in found["run:b.yml"] and speaks("run:a.yml") and speaks("run:b.yml") and not speaks("run:c.yml") and not speaks("page:x")


def test_the_runs_are_read_page_by_page():
    """A full page asks for the next one."""
    asked = []

    def fetch(path):
        """A hundred rows, then two."""
        asked.append(path)
        return {"workflow_runs": [run()] * (100 if "page=1&" in path else 2)}
    assert len(brain.github(fetch, NOW)) == 102 and len(asked) == 2 and "created=%3E%3D2026-12-27" in asked[0]


def test_github_is_asked_about_this_repository(monkeypatch):
    """A fixed host, the run's own token."""
    import io
    asked = []
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/app")
    monkeypatch.setenv("GITHUB_TOKEN", "T")
    monkeypatch.setattr(brain.urllib.request, "urlopen", lambda ask, timeout: asked.append((ask.full_url, ask.headers["Authorization"])) or io.BytesIO(b'{"workflow_runs": []}'))
    assert brain.ask_github("/actions/runs") == {"workflow_runs": []} and asked == [("https://api.github.com/repos/me/app/actions/runs", "Bearer T")]


def test_pages_prices_and_room():
    """A page that raises, one that says what it could not read, one that is well; prices that differ in more than three stocks; a database that fills up."""
    found, speaks = brain.seen_pages({"pages/A.py": {"raised": ["KeyError"], "said": []}, "pages/B.py": {"raised": [], "said": ["Prices could not be read (Timeout) <script>"]}, "app.py": {"raised": [], "said": []}})
    assert set(found) == {"page:pages/A.py", "page:pages/B.py"} and "KeyError" in found["page:pages/A.py"] and "<" not in found["page:pages/B.py"] and speaks("page:app.py") and not speaks("page:pages/C.py")
    rows = [(f"S{i}", 100.0, 100.0 if i > 3 else 106.0) for i in range(150)]
    assert "4 of 150" in brain.prices(rows)[0]["prices:two sources"] and brain.prices(rows[1:])[0] == {} and brain.prices([*rows[4:], ("X", None, 5.0)])[0] == {}
    with pytest.raises(RuntimeError, match="too few"):
        brain.prices(rows[:50])
    assert brain.room(360_000_000)[0] == {} and "430 of 500 MB" in brain.room(430_000_000)[0]["room:database"]


def test_missing_rows_judge_the_day_before(monkeypatch):
    """At 02:30 on Tuesday Monday is the day; each missing thing has a name without its count."""
    import data_watch as watch
    asked = {}
    monkeypatch.setattr(watch, "measure", lambda url, params: asked.update(params) or {})
    monkeypatch.setattr(watch, "missing", lambda found, last, today, regular, now: ["delivery 12 of 400", "today's ten o'clock list"])
    found, speaks = brain.rows_missing("x", NOW)
    assert asked["today"] == dt.date(2027, 1, 4) and asked["last"] == dt.date(2027, 1, 1) and set(found) == {"data:delivery", "data:todays ten oclock list"} and "12 of 400" in found["data:delivery"] and speaks("data:delivery")


def test_a_check_that_cannot_be_made_closes_nothing():
    """Its own line appears, its old lines stay; a check that was made closes what it does not see, and its own old line."""
    def broken():
        """A check without an answer."""
        raise OSError("postgres://secret")
    checks = {"jobs": broken, "room": lambda: ({}, lambda item: item.startswith("room:")), "pages": lambda: ({"page:b": "It is bad."}, lambda item: item.startswith("page:"))}
    seen, over, said = brain.health(checks, ["run:a.yml", "room:database", "check:room", "page:a", "page:b", "check:jobs"])
    assert set(seen) == {"check:jobs", "page:b"} and "secret" not in seen["check:jobs"] and sorted(over) == ["check:room", "page:a", "room:database"] and said == {"checks": {"jobs": "could not be made", "room": 0, "pages": 1}, "seen": 2, "over": 3}


def test_only_a_passed_idea_becomes_a_line():
    """And the line says what must come before any signal."""
    found = {"night": "2027-01-05", "status": "PASSED", "words": "Buy when: RSI(14) above 60. Hold 20 sessions.", "judged": {"lead": 0.9}}
    line = brain.idea_line(found)["idea:2027-01-05"]
    assert line[0] == "idea" and "may be luck" in line[1] and "no signal" in line[1] and brain.idea_line(found | {"status": "NOT SHOWN"}) == {}


class Base:
    """A database that keeps what it is told."""
    told: list = []
    answers: dict = {}

    def __init__(self, url):
        """Nothing to open."""

    def connect(self):
        """Itself."""
        return self

    __enter__ = connect

    def __exit__(self, *_):
        """Nothing to close."""
        return False

    def transaction(self):
        """A step of its own."""
        Base.told.append(("step", ()))
        return self

    def commit(self):
        """Kept."""
        Base.told.append("commit")

    def execute(self, sql, params=()):
        """Keep it and give the prepared answer."""
        Base.told.append((sql, params))
        Base.rows = Base.answers.get(sql, [])
        return self

    def fetchall(self):
        """All rows."""
        return Base.rows

    def fetchone(self):
        """The first row."""
        return Base.rows[0] if Base.rows else None


@pytest.fixture
def base(monkeypatch):
    """The commands with that database."""
    import fundamental_load as fl
    Base.told, Base.answers = [], {}
    monkeypatch.setattr(fl, "Db", Base)
    return Base


def test_the_night(base, tmp_path, monkeypatch, capsys, caplog):
    """Whether tonight is still to be done; the faults are written, closed and counted; an idea is kept; a fault of the program says its kind only."""
    monkeypatch.setattr(brain, "SEARCH_ENDS", dt.date(2999, 1, 1))
    assert brain.main(["--tonight"]) == 0 and len(capsys.readouterr().out.strip()) == 10
    monkeypatch.setattr(brain, "SEARCH_ENDS", dt.date(2026, 1, 1))
    assert brain.main(["--tonight"]) == 0 and capsys.readouterr().out.strip() == ""          # the search is over
    monkeypatch.setattr(brain, "SEARCH_ENDS", dt.date(2999, 1, 1))
    base.answers = {brain.DONE_SQL: [(1,)]}
    assert brain.main(["--tonight"]) == 0 and capsys.readouterr().out.strip() == ""
    pages = tmp_path / "pages.json"
    pages.write_text(json.dumps({"app.py": {"raised": ["KeyError"], "said": []}}))
    monkeypatch.setattr(brain, "github", lambda fetch, now: [run("x.yml", "failure")])
    monkeypatch.setattr(brain, "rows_missing", lambda url, now: ({}, lambda item: item.startswith("data:")))
    base.answers, base.told = {brain.OPEN_SQL: [("data:old",), ("run:y.yml",)], brain.SIZE_SQL: [(1,)], brain.PRICES_SQL: [("A", 1.0, 1.0)] * 120}, []
    assert brain.main(["--health", str(pages)]) == 0
    seen = {p[0]: p[1] for s, p in (t for t in base.told if t != "commit") if s == brain.SEE_SQL}
    assert base.told.count(("step", ())) == 2          # prices and room, each in a step of its own
    assert seen == {"run:x.yml": "fault", "page:app.py": "fault"} and (brain.OVER_SQL, (["data:old"],)) in base.told and base.told[-1] == "commit"
    idea = tmp_path / "idea.json"
    idea.write_text(json.dumps({"night": "2027-01-05", "status": "PASSED", "words": "w", "judged": {"lead": 1.0}}))
    base.told = []
    assert brain.main(["--ideas", str(idea)]) == 0 and [s for s, _ in base.told[:-1]] == [brain.SEE_SQL, brain.NIGHT_SQL]
    assert brain.main(["--ideas", str(tmp_path / "none")]) == 1 and "broke off: FileNotFoundError" in caplog.text


def test_pages_are_opened_read_only_and_closed_sites_are_not_asked(tmp_path, monkeypatch):
    """A made-up app: one page well, one that raises, one that says what it could not read, one that wants the exchange's site, one that only failed to write. Its own modules are used, not those beside the checking file."""
    app = tmp_path / "live"
    (app / "pages").mkdir(parents=True)
    write = lambda name, text: (app / name).write_text("import streamlit as st\n" + text)          # noqa: E731
    names = ["app.py", "pages/Bad.py", "pages/Both.py", "pages/Said.py", "pages/Site.py", "pages/Write.py"]
    (app / "app_menu.py").write_text(f"GROUPS = (('', tuple((n, n, n) for n in {names})),)\n")
    (app / "brain.py").write_text("MINE = 'live'\n")
    write("app.py", "import brain\nst.write(brain.MINE)\nassert st.secrets['APP_ENV'] == 'development'")
    write("pages/Bad.py", "raise KeyError('a price of 5')")
    write("pages/Said.py", "st.error('Your stop is reached.')\nst.warning('The list could not be read (OSError).')")
    write("pages/Both.py", "import socket\ntry:\n    socket.getaddrinfo('www.nseindia.com', 443)\nexcept OSError as e:\n    st.error(f'It could not be read ({type(e).__name__}).')\ntry:\n    socket.create_connection(('127.0.0.1', 1), 5)\nexcept OSError:\n    st.warning('Prices could not be read (ConnectionError).')")
    write("pages/Site.py", "import socket\ntry:\n    socket.getaddrinfo('www.nseindia.com', 443)\nexcept OSError as e:\n    st.error(f'It could not be read ({type(e).__name__}).')\nst.warning('The list could not be read (OSError).')")
    write("pages/Write.py", "class ReadOnlySqlTransaction(Exception): pass\nst.error('It could not be kept (ReadOnlySqlTransaction).')\nraise ReadOnlySqlTransaction()")
    out = tmp_path / "pages.json"
    assert pc.main(["--app", str(app), "--out", str(out)]) == 0
    found = json.loads(out.read_text())
    assert found["app.py"] == {"raised": [], "said": [], "closed": 0} and found["pages/Bad.py"]["raised"] == ["KeyError"] and found["pages/Said.py"]["said"] == ["The list could not be read (OSError)."]
    assert found["pages/Both.py"]["said"] == ["It could not be read (gaierror).", "Prices could not be read (ConnectionError)."] and found["pages/Both.py"]["closed"] == 1          # another site failed too: nothing is excused
    assert found["pages/Site.py"] == {"raised": [], "said": ["The list could not be read (OSError)."], "closed": 1} and found["pages/Write.py"] == {"raised": [], "said": [], "closed": 0}


def test_one_page_here(tmp_path, monkeypatch):
    """The same in this process: the page's last words about a failure, and its own folder first on the path."""
    import sys

    import psycopg
    (tmp_path / "Page.py").write_text("import streamlit as st\nimport sys\nst.error('It could not be read (KeyError).')\nst.session_state['first'] = sys.path[0]\n1 / 0")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", socket.socket.connect)
    monkeypatch.setattr(psycopg, "connect", psycopg.connect)
    assert pc.one("Page.py") == {"raised": ["ZeroDivisionError"], "said": ["It could not be read (KeyError)."], "closed": 0} and sys.path[0] == str(tmp_path) and str(ROOT) not in sys.path


def test_connections_are_made_read_only(monkeypatch):
    """Whatever the page asks for."""
    import psycopg

    class Conn:
        """A connection."""
        read_only = None
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: Conn())
    pc.read_only()
    assert psycopg.connect("x").read_only is True
    def names(host, *args):
        """Every name but one."""
        if host == "gone.example":
            raise socket.gaierror("no such name")
        return host

    def reach(sock, address):
        """The outcome its address asks for."""
        if address:
            raise address[0]
    monkeypatch.setattr(socket, "getaddrinfo", names)
    monkeypatch.setattr(socket.socket, "connect", reach)
    asked, failed = [], []
    pc.shut(asked, failed)
    assert socket.getaddrinfo("api.upstox.com", 443) == "api.upstox.com" and socket.getaddrinfo("notnseindia.com", 1) == "notnseindia.com"
    with pytest.raises(OSError):
        socket.getaddrinfo("nsearchives.nseindia.com", 443)
    assert asked == ["nsearchives.nseindia.com"] and failed == []
    with pytest.raises(OSError):
        socket.getaddrinfo("gone.example", 443)
    for family, address in ((socket.AF_INET, None), (socket.AF_INET, (BlockingIOError(),)), (socket.AF_INET6, (OSError("no IPv6"),)), (socket.AF_INET, (ConnectionRefusedError(),))):
        sock = type("Sock", (), {"family": family})()          # this machine may have no IPv6
        if address:
            with pytest.raises(OSError):
                socket.socket.connect(sock, address)
        else:
            socket.socket.connect(sock, address)
    assert failed == ["gone.example", str((ConnectionRefusedError(),))]


@pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE") or not shutil.which("node"), reason="needs PGlite")
def test_the_tables_in_a_real_postgres():
    """A line opens, is closed, opens again; one left on purpose stays left; the app's role cannot answer, rename or delete; a night is kept once; nobody else reads."""
    script = r"""
const {PGlite}=require(process.argv[1]);let input='';process.stdin.on('data',c=>input+=c);process.stdin.on('end',async()=>{const db=new PGlite();const q=JSON.parse(process.argv[2]);try{
 await db.exec(`CREATE ROLE quant_app_runtime NOSUPERUSER NOBYPASSRLS;CREATE ROLE anon;CREATE ROLE authenticated;CREATE ROLE service_role;CREATE SCHEMA quant_app;GRANT USAGE ON SCHEMA quant_app TO quant_app_runtime,anon`);
 await db.exec(input);await db.exec('SET ROLE quant_app_runtime');
 const number=s=>{let n=0;return s.replace(/%s/g,()=>'$'+(++n));};
 const see=(i,w)=>db.query(number(q.see),[i,'fault',w]),state=async i=>(await db.query('SELECT state,words,closed_at FROM quant_app.brain_items WHERE item=$1',[i])).rows[0];
 const denied=async f=>{let bad=false;try{await f();}catch(e){bad=true;}if(!bad)throw Error('Expected a refusal: '+f);};
 await see('run:a.yml','first');await db.query(number(q.over),[['run:a.yml']]);if((await state('run:a.yml')).state!=='gone')throw Error('not closed');
 await see('run:a.yml','again');const a=await state('run:a.yml');if(a.state!=='open'||a.words!=='again'||a.closed_at)throw Error('not opened again');
 await db.exec("RESET ROLE;UPDATE quant_app.brain_items SET state='left',answer='on purpose',closed_at=now();SET ROLE quant_app_runtime");
 await see('run:a.yml','third');const b=await state('run:a.yml');if(b.state!=='left'||!b.closed_at)throw Error('not left');
 await denied(()=>db.exec("UPDATE quant_app.brain_items SET answer='mine'"));await denied(()=>db.exec("UPDATE quant_app.brain_items SET item='run:b'"));await denied(()=>db.exec('DELETE FROM quant_app.brain_items'));
 await denied(()=>see('Run b','words'));await denied(()=>db.exec("INSERT INTO quant_app.brain_items(item,kind,words,state,closed_at) VALUES ('run:c','fault','words','left',now())"));await denied(()=>see('run:b','x'));
 const night=s=>db.query(number(q.night),['2027-01-05','ideas',s]);await night('{"a":1}');await night('{"a":2}');
 if((await db.query('SELECT said FROM quant_app.brain_nights')).rows[0].said.a!==1)throw Error('a night was changed');await denied(()=>db.exec("UPDATE quant_app.brain_nights SET part='health'"));await denied(()=>night('[1]'));
 await db.exec('RESET ROLE;SET ROLE anon');await denied(()=>db.exec('SELECT * FROM quant_app.brain_items'));await denied(()=>db.exec('SELECT * FROM quant_app.brain_nights'));
 console.log('BRAIN_SQL_PASS');}catch(e){console.error(e.message);process.exitCode=1;}finally{await db.close();}});"""
    out = subprocess.run(["node", "-e", script, os.environ["EQUITY_TEST_PGLITE_MODULE"], json.dumps({"see": brain.SEE_SQL, "over": brain.OVER_SQL, "night": brain.NIGHT_SQL})], input=(ROOT / "sql" / "brain.sql").read_text(encoding="utf-8"), capture_output=True, text=True, timeout=90)
    assert "BRAIN_SQL_PASS" in out.stdout, out.stderr


def test_the_workflow_keeps_keys_and_counting_apart():
    """Only main starts it; the step that counts has no key; the live app gets no secret of an AI or of Telegram."""
    text = (ROOT / ".github" / "workflows" / "brain.yml").read_text(encoding="utf-8")
    assert text.count("github.ref == 'refs/heads/main' && github.event.workflow_run.event != 'pull_request'") == 2
    step = text[text.index("Search and judge"):text.index("Keep what was found")]
    assert "secrets." not in step and "idea_lab.py" in step
    opened = text[text.index("Open every page"):text.index("Install the database driver")]
    assert "TELEGRAM" not in opened and "GEMINI" not in opened
    assert "Verified Drive archive (nightly restore-proven retention when enabled)" in text and (ROOT / ".github" / "workflows" / "drive-archive.yml").read_text(encoding="utf-8").startswith("name: Verified Drive archive (nightly restore-proven retention when enabled)")

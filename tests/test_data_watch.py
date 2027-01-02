"""The stored-data watchdog: names what a session should have stored and did not, knows holidays, one message, never a silent pass."""
import datetime as dt
import json
import re
from pathlib import Path

import pytest

import ai_news
import book_open
import data_watch as dw
import intraday_list
import live_paper
import paper_models
import ranked_lists
import reason_guesses
import results_rebound
import stock_ranges
import top_three
import weak_live

WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/run-watchdog.yml").read_text(encoding="utf-8")
NOW = dt.datetime(2026, 12, 24, 6, 0, tzinfo=dt.timezone.utc)          # Thursday 11:30 IST
LAST, BEFORE, TODAY = dt.date(2026, 12, 23), dt.date(2026, 12, 22), dt.date(2026, 12, 24)
ENV = {"DATABASE_URL": "postgresql://runtime@db.example/postgres", "GITHUB_REPOSITORY": "owner/repo", "TELEGRAM_BOT_TOKEN": "123456789:" + "A" * 35, "TELEGRAM_CHAT_ID": "-1001234567890"}


def full(last=LAST, today=TODAY, **changes):
    """Everything stored as it should be, unless changed."""
    lists = [(*key, last) for key in (*dw.EVENING, *dw.BEFORE_OPEN)] + [(*key, today) for key in dw.MORNING]
    return {"facts": list(dw.FACTS.items()), "short_sale": [(1,)], "lists": lists, "alerts": [(1,)], "snapshots": [(27,)], "weekly": [(NOW - dt.timedelta(days=2),)]} | changes


def run(reply, now=NOW, env=ENV):
    """(printed lines, messages sent, questions asked, waits) of one check; a list of replies is used one read at a time."""
    sent, asked, waits = [], [], []

    def measure(url, params):
        """The next prepared reply, raised when it is an error."""
        asked.append(params)
        item = reply.pop(0) if isinstance(reply, list) else reply
        if isinstance(item, Exception):
            raise item
        return item

    def post(path, body):
        """Accept the message the way Telegram does."""
        text = json.loads(body)["text"]
        sent.append(text)
        return 200, json.dumps({"ok": True, "result": {"text": text, "chat": {"id": -1001234567890}}}).encode()
    return dw.check(env, measure_fn=measure, post=post, sleep=waits.append, clock=lambda: now), sent, asked, waits


def test_a_complete_session_says_ok_and_sends_nothing():
    """The questions name the last session, the one before it and today."""
    lines, sent, asked, _ = run(full())
    assert lines == ["stored data: OK for 2026-12-23 and this morning"] and sent == []
    assert asked == [{"last": LAST, "before": BEFORE, "today": TODAY, "days": [LAST, TODAY], "kinds": list(dw.FACTS)}]


@pytest.mark.parametrize("changes, said", [
    ({"facts": [(k, n - (k == "delivery")) for k, n in dw.FACTS.items()]}, "delivery 399 of 400"),
    ({"facts": [(k, n) for k, n in dw.FACTS.items() if k != "fo_chain"]}, "fo_chain 0 of 150"),
    ({"short_sale": [(0,)]}, "short_sale 0 of 1"),
    ({"lists": [x for x in full()["lists"] if x[0] != "swing"]}, "evening swing list"),
    ({"lists": [x for x in full()["lists"] if x[1] != "prereg9-v1"]}, "reason guesses"),
    ({"lists": [x for x in full()["lists"] if x[1] != "prereg18-v1"]}, "today: the AI's morning (or no company filed anything that counts)"),
    ({"lists": [x for x in full()["lists"] if x[1] != "book-open-v1"]}, "today's order book after the open"),
    ({"lists": [(a, b, BEFORE if a == "sectors" else c) for a, b, c in full()["lists"]]}, "evening sector list"),
    ({"lists": [x for x in full()["lists"] if x[0] != "intraday"]}, "today's ten o'clock list"),
    ({"alerts": [(0,)]}, "today's phone alert watch"),
    ({"snapshots": [(11,)]}, "today's price snapshots 11 of 12"),
    ({"weekly": [(None,)]}, "weekly load (Saturday 18:00)"),
    ({"weekly": [(NOW - dt.timedelta(days=8, seconds=1),)]}, "weekly load (Saturday 18:00)"),
])
def test_each_gap_is_named_alone(changes, said):
    """One thing missing: that thing and nothing else, in one message."""
    lines, sent, _, _ = run(full(**changes))
    assert lines == [f"stored data: MISSING 1: {said}", "alert: RUN_ALERT_SENT"]
    assert sent == [f"MISSING DATA: session of 23 Dec, checked 24 Dec 11:30 IST - {said}. Check: https://github.com/owner/repo/actions"]


def test_the_limits_themselves_pass():
    """Exactly enough snapshots and a weekly load exactly 8 days old are fine."""
    assert run(full(snapshots=[(12,)], weekly=[(NOW - dt.timedelta(days=8),)]))[1] == []


def test_a_holiday_checks_the_session_before_it_and_not_the_morning():
    """Christmas: 24 December is still judged, this morning's lists are not expected. The Monday after looks back over the long weekend."""
    christmas = dt.datetime(2026, 12, 25, 6, 0, tzinfo=dt.timezone.utc)
    nothing_today = full(last=TODAY, lists=[(*key, TODAY) for key in dw.EVENING], alerts=[(0,)], snapshots=[(0,)])
    lines, sent, asked, _ = run(nothing_today, now=christmas)
    assert lines == ["stored data: OK for 2026-12-24"] and sent == [] and asked[0]["before"] == LAST
    assert dw.last_sessions(dt.date(2026, 12, 28)) == (TODAY, LAST)


def test_a_run_before_eleven_judges_the_day_before():
    """GitHub can start its own run after midnight: the ten o'clock list of a day that has not begun is not missing."""
    for now, today, last in ((dt.datetime(2026, 12, 23, 20, 0, tzinfo=dt.timezone.utc), LAST, BEFORE), (dt.datetime(2026, 12, 24, 5, 29, 59, tzinfo=dt.timezone.utc), LAST, BEFORE), (dt.datetime(2026, 12, 24, 5, 30, tzinfo=dt.timezone.utc), TODAY, LAST)):
        lines, sent, asked, _ = run(full(last=last, today=today), now=now)
        assert sent == [] and asked[0]["today"] == today and lines == [f"stored data: OK for {last} and this morning"]


def test_special_hours_are_passed_over_and_an_unreviewed_year_is_an_alert():
    """A Muhurat session has other files. A year without a calendar must not be read as no holidays."""
    assert dw.last_sessions(dt.date(2026, 11, 9)) == (dt.date(2026, 11, 6), dt.date(2026, 11, 5))          # Sunday the 8th was Muhurat trading
    assert dw.last_sessions(dt.date(2026, 11, 11)) == (dt.date(2026, 11, 9), dt.date(2026, 11, 6))
    lines, sent, asked, _ = run(full(), now=dt.datetime(2028, 1, 5, 6, 0, tzinfo=dt.timezone.utc))
    assert lines[0] == "stored data: CHECK_FAILED CALENDAR_NOT_REVIEWED" and "holiday list" in sent[0] and asked == []


def test_one_failed_read_is_tried_again_and_two_are_an_alert_without_the_reason():
    """The driver's text could carry the address: only the fixed code is said."""
    lines, sent, _, waits = run([OSError("blip"), full()])
    assert lines == ["stored data: OK for 2026-12-23 and this morning"] and waits == [dw.RETRY_WAIT] and sent == []
    lines, sent, _, waits = run([OSError("host db.secret"), {"facts": None}])          # an unexpected answer is unreadable too
    assert lines == ["stored data: CHECK_FAILED DATABASE_UNREADABLE", "alert: RUN_ALERT_SENT"] and waits == [dw.RETRY_WAIT]
    assert "secret" not in sent[0] and "nothing was checked" in sent[0]
    lines, sent, asked, _ = run(full(), env=ENV | {"DATABASE_URL": " "})
    assert lines[0] == "stored data: CHECK_FAILED DATABASE_CONNECTION_REQUIRED" and asked == [] and len(sent) == 1


def test_the_exit_code_is_red_only_when_the_alert_was_not_delivered(monkeypatch, capsys):
    """An alert that went out is enough; a mute watchdog must be loud."""
    for lines, code in ((["stored data: OK"], 0), (["stored data: MISSING 1", "alert: RUN_ALERT_SENT"], 0), (["stored data: MISSING 1", "alert: RUN_ALERT_DELIVERY_UNVERIFIED"], 1)):
        monkeypatch.setattr(dw, "check", lambda env, found=lines: found)
        assert dw.main([], ENV) == code and capsys.readouterr().out.splitlines() == lines


def test_the_watched_lists_are_the_ones_the_programs_store():
    """A new version of a list must change this file too, or it alerts every day (or watches nothing)."""
    assert dw.EVENING.keys() == {("swing", ranked_lists.VERSION), ("sectors", ranked_lists.VERSION), (paper_models.LANE, paper_models.VERSION), (reason_guesses.LANE, reason_guesses.VERSION),
                                 (stock_ranges.LANE, stock_ranges.VERSION), (weak_live.LANE, weak_live.VERSION), (live_paper.LANE, live_paper.VERSION), (top_three.LANE, top_three.VERSION), (results_rebound.LANE, results_rebound.VERSION)}
    assert dw.BEFORE_OPEN.keys() == {(ai_news.LANE, ai_news.VERSION)}
    assert dw.MORNING.keys() == {(intraday_list.LANE, intraday_list.VERSION), (book_open.LANE, book_open.VERSION)}


def test_a_count_that_is_over_is_not_missed():
    """The day's three and the results end with June; the other lists go on."""
    key, other = (top_three.LANE, top_three.VERSION), (results_rebound.LANE, results_rebound.VERSION)
    assert dw.UNTIL == {key: top_three.END, other: results_rebound.END}
    for last, said in ((top_three.END, True), (top_three.END + dt.timedelta(days=1), False)):
        found = {"facts": [], "short_sale": [(1,)], "lists": [], "alerts": [(1,)], "snapshots": [(99,)], "weekly": [(None,)]}
        assert (dw.EVENING[key] in dw.missing(found, last, last, False, NOW)) is (dw.EVENING[other] in dw.missing(found, last, last, False, NOW)) is said and "ranges" in dw.missing(found, last, last, False, NOW)


def test_the_questions_only_read_and_name_every_value():
    """Six SELECTs; every value they need is given."""
    params = {"last", "before", "today", "days", "kinds"}
    assert all(sql.startswith("SELECT ") and ";" not in sql for sql in dw.SQL.values())
    assert set(re.findall(r"%\((\w+)\)s", " ".join(dw.SQL.values()))) == params and "%" not in re.sub(r"%\(\w+\)s", "", " ".join(dw.SQL.values()))
    assert set(dw.SQL) == set(full())


def test_the_workflow_runs_it_at_half_past_eleven_and_by_hand():
    """Its own job: the morning slot or a manual run, the driver first, a failure step last."""
    job = WORKFLOW.split("\n  data:\n")[1]
    assert "if: ${{ contains(fromJSON('[\"0 6 * * 1-5\", \"\"]'), github.event.schedule || inputs.slot || '') }}" in job
    steps = job.split("      - ")
    assert "run: python data_watch.py" in steps[-2] and "secrets.DATABASE_URL" in steps[-2] and 'psycopg[binary]' in steps[-3]
    assert "if: failure() || cancelled()" in steps[-1] and "run_failure_alert.py --label stored-data-watch" in steps[-1]


def test_a_morning_with_special_hours_expects_no_morning_lists():
    """Only a regular session has a ten o'clock list."""
    assert [dw.regular(dt.date(2026, 11, 8)), dw.regular(dt.date(2026, 12, 25)), dw.regular(TODAY)] == [False, False, True]


def test_the_database_is_read_over_tls_and_read_only(monkeypatch):
    """Every question is asked once with the values, after a time limit, on a read-only connection."""
    asked = []

    class Fake:
        """A connection and its cursor in one."""

        read_only = False

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def cursor(self):
            """Itself."""
            assert self.read_only
            return self

        def execute(self, sql, params=None):
            """Keep the question."""
            asked.append((sql, params))
            return self

        def fetchall(self):
            """One row."""
            return [(1,)]

    def connect(url, **options):
        """The options that matter."""
        assert url == "address" and options == {"connect_timeout": 10, "sslmode": "require"}
        return Fake()
    monkeypatch.setitem(__import__("sys").modules, "psycopg", type("psycopg", (), {"connect": staticmethod(connect)}))
    assert dw.measure("address", {"today": TODAY}) == {name: [(1,)] for name in dw.SQL}
    assert asked == [("SET LOCAL statement_timeout = '20s'", None)] + [(sql, {"today": TODAY}) for sql in dw.SQL.values()]

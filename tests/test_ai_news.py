"""PREREG18's reader with invented companies, filings and answers; no network, no key."""
import datetime as dt
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import ai_news as an
import exchange_daily as ed
import month_live as ml
import ranked_lists as rl

NAMES = {f"CO{i:02d}": {"name": f"Company {i}", "industry": "Steel", "isin": f"INE{i:09d}"} for i in range(25)}
MONDAY = dt.datetime(2026, 12, 28, 7, 30, tzinfo=ed.IST)
PDF = "https://nsearchives.nseindia.com/corporate/x.pdf"


def filed(symbol, kind="Outcome of Board Meeting", at="25-Dec-2026 18:00:00", number=None, said="profit doubled", file=PDF):
    """One record of the exchange's list."""
    return {"symbol": symbol, "desc": kind, "an_dt": at, "seq_id": number or f"{symbol}{kind}{at}", "attchmntText": said, "attchmntFile": file}


class Repo:
    """The table of lists in memory."""

    def __init__(self):
        """Nothing stored."""
        self.rows, self.commits = [], 0

    @contextmanager
    def connect(self):
        """One connection."""
        yield self

    cursor = connect

    def commit(self):
        """Counted."""
        self.commits += 1

    def execute(self, sql, params):
        """The two statements the run may use."""
        if sql == rl.INSERT_SQL:
            self.rows.append(params)
            return None
        assert sql == ml.BEFORE_SQL and params == (an.LANE, an.VERSION)
        return SimpleNamespace(fetchone=lambda: (self.rows[-1][2], []) if self.rows else None)


def says(call="up", strength=4):
    """A reader that answers every stock it is asked about, and remembers what it got."""
    got = []

    def read(sent):
        """One request."""
        got.append(sent)
        return json.dumps([{"symbol": p.split()[1].rstrip(":"), "call": call, "strength": strength, "why": "profit doubled"} for p in sent if isinstance(p, str) and p.startswith("STOCK")])
    read.got = got
    return read


@pytest.fixture
def exchange(monkeypatch):
    """The exchange's list, to be filled by the test, and its files."""
    records = []
    monkeypatch.setattr(an.rh, "_ask", lambda get, path, a, b: records)
    return records


def door(url):
    """A small PDF for every address."""
    return 200, b"%PDF-1.7 small"


def test_the_last_close():
    """Before 15:30 it is the session before, over a weekend and a holiday (Christmas, a Friday); after it today's."""
    assert an.last_close(MONDAY.replace(tzinfo=None)) == dt.datetime(2026, 12, 24, 15, 30)
    assert an.last_close(dt.datetime(2026, 12, 28, 18, 0)) == dt.datetime(2026, 12, 28, 15, 30) and an.last_close(dt.datetime(2026, 12, 29, 7, 0)) == dt.datetime(2026, 12, 28, 15, 30)


def test_which_filings_are_read():
    """Not: other companies, routine kinds, told before the close or after now, the same number twice. A stock is one case, its loud filings first."""
    since, until = dt.datetime(2026, 12, 24, 15, 30), dt.datetime(2026, 12, 28, 7, 30)
    records = [filed("CO01", "Updates"), filed("CO01"), filed("CO01"), filed("OTHER"), filed("CO02", "Copy of Newspaper Publication"), filed("CO03", at="24-Dec-2026 15:30:00"), filed("CO04", at="28-Dec-2026 07:31:00"),
               filed("CO05", "General Updates", file="https://example.com/x.pdf"), filed("CO06", at="no date")]
    out = an.cases(records, NAMES, since, until)
    unnumbered = [{**filed(s), "seq_id": None} for s in ("CO07", "CO08", "CO08")]
    assert [(c["symbol"], len(c["filings"])) for c in an.cases(unnumbered, NAMES, since, until)] == [("CO07", 1), ("CO08", 1)]
    assert [c["symbol"] for c in out] == ["CO01", "CO05"] and [f["kind"] for f in out[0]["filings"]] == ["Outcome of Board Meeting", "Updates"] and out[1]["filings"][0]["file"] is None


def test_what_is_sent():
    """The words and the PDF; a file that is no PDF, too large or not there is left out, and the request has a limit."""
    case = an.cases([filed("CO01"), filed("CO02")], NAMES, dt.datetime(2026, 12, 24, 15, 30), MONDAY.replace(tzinfo=None))
    sent = an.parts(case, door)
    assert [type(p) for p in sent] == [str, str, bytes] * 2 and "Company 1 (Steel)" in sent[0] and "profit doubled" in sent[1]
    for answer in ((200, b"<html>"), (404, b""), (200, b"%PDF" + b"x" * an.PDF_BYTES)):
        assert not [p for p in an.parts(case, lambda u, a=answer: a) if isinstance(p, bytes)]
    ten = an.cases([filed(f"CO{i:02d}") for i in range(10)], NAMES, dt.datetime(2026, 12, 24, 15, 30), MONDAY.replace(tzinfo=None))
    files = [p for p in an.parts(ten, lambda u: (200, b"%PDF" + b"x" * 2_500_000)) if isinstance(p, bytes)]
    assert len(files) == 5 and sum(map(len, files)) * 4 / 3 <= an.REQUEST_BYTES


def test_only_clean_answers_count():
    """A stock nobody asked about, another word, a strength out of range or true for 1, text that is no JSON: thrown away. The first entry of a stock stays."""
    batch = [{"symbol": "CO01"}, {"symbol": "CO02"}, {"symbol": "CO03"}]
    good = {"symbol": "CO01", "call": "down", "strength": 3, "why": "x " * 200}
    out = an.answers(json.dumps([good, {**good, "call": "up"}, {**good, "symbol": "EVIL"}, {**good, "symbol": "CO02", "call": "BUY NOW"}, {**good, "symbol": "CO03", "strength": 9}, {**good, "symbol": "CO03", "strength": True}, "x"]), batch)
    assert set(out) == {"CO01"} and out["CO01"]["call"] == "down" and len(out["CO01"]["why"]) <= an.WHY
    assert an.answers("no", batch) == {} and an.answers('{"a": 1}', batch) == {}


def test_a_morning_is_stored_once(exchange):
    """25 stocks, three requests with pauses; stored under the last session, before nine, once; a second run stops."""
    exchange.extend(filed(s) for s in NAMES)
    repo, read, waits = Repo(), says(), []
    out = an.run(repo, door, read, NAMES, lambda: MONDAY, sleep=waits.append)
    assert out == {"status": "STORED", "stocks": 25, "loud": 25, "said": {"up": 25}, "strong": 25, "unanswered": 0} and waits == [an.PAUSE] * 2 and repo.commits == 1
    lane, version, day, members, universe, _ = repo.rows[0]
    assert (lane, version, day, json.loads(universe)) == ("models", "prereg18-v1", dt.date(2026, 12, 24), [25, an.MODEL]) and json.loads(members)[0]["file"] == PDF
    assert an.run(repo, door, read, NAMES, lambda: MONDAY)["status"] == "STORED BEFORE" and len(repo.rows) == 1


def test_not_at_other_times(exchange):
    """Evening, nine o'clock, a Sunday, a holiday: nothing. Nine o'clock reached while reading: an error, nothing stored."""
    exchange.append(filed("CO01"))
    for at in (MONDAY.replace(hour=19), MONDAY.replace(hour=9), MONDAY.replace(day=27), MONDAY.replace(day=25)):
        assert an.run(Repo(), door, says(), NAMES, lambda at=at: at) == {"status": "NOT NOW"}
    times, repo = iter([MONDAY, MONDAY.replace(hour=9, minute=0)]), Repo()
    with pytest.raises(RuntimeError, match="too late"):
        an.run(repo, door, says(), NAMES, lambda: next(times))
    assert repo.rows == []


def test_silence_is_not_none(exchange):
    """One failing request of three is asked again; a reader that never answers stores nothing and stays inside the day's requests."""
    exchange.extend(filed(s) for s in NAMES)
    good, calls = says(), []

    def once(sent):
        """Fails the first time."""
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the reader answered 429")
        return good(sent)
    repo = Repo()
    assert an.run(repo, door, once, NAMES, lambda: MONDAY, sleep=lambda s: None)["unanswered"] == 0 and len(calls) == 4
    with pytest.raises(RuntimeError, match="only 0 of 25"):
        an.run(Repo(), door, lambda sent: "[]", NAMES, lambda: MONDAY, sleep=lambda s: None)
    tried = []
    many = [{"symbol": f"S{i}", "name": "n", "industry": "i", "filings": []} for i in range(an.MOST)]
    an.ask_all(many, door, lambda sent: tried.append(1) or "[]", lambda s: None)
    assert len(tried) == an.MAX_REQUESTS


def test_a_few_unanswered_become_none():
    """Four of five is enough; the fifth is stored as none and marked."""
    todo = [{"symbol": f"S{i}", "filings": [{"kind": "k", "file": None}]} for i in range(5)]
    said = {f"S{i}": {"call": "up", "strength": 3, "why": "w"} for i in range(4)}
    rows = an.rows_of(todo, said)
    assert rows[4]["call"] == "none" and rows[4]["unanswered"] and "unanswered" not in rows[0]


def test_without_a_key_it_only_gathers(exchange, monkeypatch):
    """A dry run at any hour stores nothing; without a key nothing is asked. The default run without a key or at another hour ends quietly."""
    exchange.append(filed("CO01", at="28-Dec-2026 16:00:00"))
    evening = MONDAY.replace(hour=20)
    assert an.run(Repo(), door, None, NAMES, lambda: evening, dry=True) == {"status": "GATHERED", "stocks": 1, "loud": 1}
    repo = Repo()
    assert an.run(repo, door, says("down", 2), NAMES, lambda: evening, dry=True) == {"status": "DRY RUN", "stocks": 1, "loud": 1, "said": {"down": 1}, "strong": 0, "unanswered": 0} and repo.rows == []
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert an.main([]) == 2
    monkeypatch.setenv("DATABASE_URL", "x")
    assert an.main([]) == 0


def test_the_request(monkeypatch):
    """The key goes in a header, the PDF as data, the rules as the fixed text; a refusal names only its number."""
    import requests
    seen = {}

    def post(url, headers, json, timeout):
        """Google's answer."""
        seen.update(url=url, headers=headers, json=json)
        return SimpleNamespace(status_code=200, json=lambda: {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "[]"}]}}]})
    monkeypatch.setattr(requests, "post", post)
    assert an.gemini("secret")(["words", b"%PDF"]) == "[]"
    assert "secret" not in seen["url"] and seen["headers"] == {"x-goog-api-key": "secret"} and an.MODEL in seen["url"]
    assert seen["json"]["contents"][0]["parts"][1]["inline_data"] == {"mime_type": "application/pdf", "data": "JVBERg=="} and seen["json"]["system_instruction"]["parts"][0]["text"] == an.ASK
    monkeypatch.setattr(requests, "post", lambda *a, **k: SimpleNamespace(status_code=429, text="secret"))
    with pytest.raises(RuntimeError, match="^the reader answered 429$"):
        an.gemini("secret")(["words"])


def test_the_registered_rules_match_the_code():
    """The document names the numbers the code uses."""
    here = Path(an.__file__).parent
    text = (here / "PREREG18_AI_READS_FILINGS_2026-12-26.md").read_text(encoding="utf-8")
    assert all(x in text for x in (an.MODEL, an.VERSION, "between 06:00 and 09:00", "At most 160 cases", "at most 10 stocks a request", "smaller than 3 MB", "more than a fifth", "temperature 0"))
    assert (an.MOST, an.AT_ONCE, an.PDF_BYTES, an.HOURS) == (160, 10, 3_000_000, (6, 9))
    job = (here / ".github/workflows/ai-news.yml").read_text(encoding="utf-8")
    assert "secrets.GEMINI_API_KEY" in job and "--dry-run" in job

"""nse_fundamental_load: choosing filings, building rows, pacing/cookies, and the run loop (fake NSE, fake database, invented numbers)."""
import json
from datetime import date, datetime, timezone

import pytest

import exchange_probe as ep
import nse_fundamental_load as nl
from tests.test_nse_xbrl import xbrl

NSE = "https://nsearchives.nseindia.in/"
NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)


def rec(year, *, consolidated="Consolidated", fmt="New", filed="26-Apr-2024 18:01", bank="N", period="Annual", name="a"):
    """A results-API record for the fiscal year ending 31-Mar-<year>."""
    return {"bank": bank, "period": period, "consolidated": consolidated, "format": fmt, "filingDate": filed, "broadCastDate": filed + ":23",
            "financialYear": f"01-Apr-{year - 1} To 31-Mar-{year}", "xbrl": f"{NSE}{name}_{year}_{consolidated[:3]}_{fmt}.xml"}


def test_fiscal_end_and_available_at_parse_nse_text():
    """The fiscal end is the date after 'To'; availability is the later of filing and broadcast time, IST converted to UTC; junk gives None."""
    assert nl.fiscal_end({"financialYear": "01-Apr-2023 To 31-Mar-2024"}) == date(2024, 3, 31)
    assert nl.fiscal_end({"financialYear": "garbage"}) is None and nl.fiscal_end({}) is None and nl.fiscal_end({"financialYear": "01-Apr-2023 To 31-Foo-2024"}) is None
    got = nl.available_at({"filingDate": "26-Apr-2024 18:01", "broadCastDate": "26-Apr-2024 18:01:23"})
    assert got == datetime(2024, 4, 26, 12, 31, 23, tzinfo=timezone.utc) and got.utcoffset().total_seconds() == 0
    assert nl.available_at({"filingDate": "26-Apr-2024 18:01"}) == datetime(2024, 4, 26, 12, 31, tzinfo=timezone.utc)
    assert nl.available_at({"filingDate": "x", "broadCastDate": "y"}) is None and nl.available_at({}) is None


def test_choose_takes_new_format_then_newest_per_year_and_basis_and_skips_banks_quarters_and_foreign_links():
    """One filing per (year, basis): New format beats Old, then the later filing; banks, quarterly and non-NSE links are dropped; at most YEARS_PER_BASIS newest years per basis."""
    records = [rec(2024, fmt="Old", filed="30-Apr-2024 10:00"), rec(2024, fmt="New", filed="26-Apr-2024 18:01"), rec(2024, fmt="New", filed="27-Apr-2024 09:00", name="b"),
               rec(2024, consolidated="Non-Consolidated"), rec(2024, bank="B"), rec(2024, period="Quarterly"),
               dict(rec(2024), xbrl="https://evil.example.com/x.xml"), dict(rec(2024), financialYear="junk"), dict(rec(2024), filingDate="x", broadCastDate="y")]
    records = [dict(r, filingDate="29-Apr-2024 10:00", broadCastDate="29-Apr-2024 10:00:01") if i in (4, 5, 6) else r for i, r in enumerate(records)]   # the distractors are the newest, so only the filters keep them out
    got = nl.choose(records)
    assert [(e, b) for e, b, _, _ in got] == [(date(2024, 3, 31), "consolidated"), (date(2024, 3, 31), "standalone")]
    assert got[0][2]["xbrl"].startswith(NSE + "b_2024") and got[0][2]["format"] == "New"
    many = nl.choose([rec(y) for y in range(2015, 2025)])
    assert [e.year for e, _, _, _ in many] == [2024, 2023, 2022, 2021, 2020] and all(b == "consolidated" for _, b, _, _ in many)
    assert nl.choose([]) == []


def fake_get(files, results):
    """A get() serving a results-API body for any results URL and XBRL bodies by file name."""
    def get(url):
        """Return (status, body) for the URL."""
        if "corporates-financial-results" in url:
            return results
        for name, body in files.items():
            if url.endswith(name):
                return body
        return 404, b""
    return get


def test_load_company_builds_point_in_time_rows_and_tallies_lines():
    """Each parsed filing gives one row per statement with the filing's own availability date; an unreadable filing is skipped; a non-200 results call raises."""
    records = [rec(2024, name="a"), rec(2023, name="a", filed="25-Apr-2023 17:00")]
    good = xbrl()
    get = fake_get({"a_2024_Con_New.xml": (200, good), "a_2023_Con_New.xml": (200, b"junk")}, (200, json.dumps(records).encode()))
    rows = nl.load_company("ABC", get, observed_at=NOW)
    assert {r["statement"] for r in rows} == {"profit-loss", "balance-sheet", "cash-flow"} and {r["period_end"] for r in rows} == {date(2024, 3, 31)}
    assert all(r["basis"] == "consolidated" and r["source"] == nl.SOURCE and r["observed_at"] == NOW and r["available_at"] == datetime(2024, 4, 26, 12, 31, 23, tzinfo=timezone.utc) for r in rows)
    with pytest.raises(RuntimeError, match="403"):
        nl.load_company("ABC", fake_get({}, (403, b"")), observed_at=NOW)
    assert nl.load_company("ABC", fake_get({}, (200, b"[]")), observed_at=NOW) == []


class FakeFetch:
    """Stands in for exchange_probe.fetch: answers from a script of (status, error) per call and records urls."""

    def __init__(self, script, clock=None):
        """script maps a substring of the url to a list of answers consumed in order; the last repeats; `clock` stamps each call."""
        self.script, self.urls, self.clock, self.times = script, [], clock, []

    def __call__(self, opener, url, **kwargs):
        """Return a fetch-style dict."""
        self.urls.append(url)
        self.times.append(self.clock() if self.clock else None)
        for key, answers in self.script.items():
            if key in url:
                status, body = answers.pop(0) if len(answers) > 1 else answers[0]
                out = {"status": status, "body": body}
                if status is None:
                    out["error"] = "URLError"
                return out
        return {"status": 404, "body": b""}


def clock_and_sleep():
    """A fake clock that sleep() advances, with the sleep log."""
    t, slept = [0.0], []
    def sleep(s):
        """Advance the fake clock."""
        slept.append(s)
        t[0] += s
    return (lambda: t[0]), sleep, slept


def test_make_get_primes_cookies_paces_reprimes_on_403_and_retries(monkeypatch):
    """The home page is visited first; requests are at least PACE_SECONDS apart; a 403 re-primes the cookies and retries; network errors and 429 are retried with backoff; the last failure is returned."""
    clock, sleep, slept = clock_and_sleep()
    fake = FakeFetch({ep.NSE_HOME: [(200, b"")], "/a": [(403, b""), (200, b"ok")], "/b": [(429, b""), (None, b""), (200, b"fine")], "/c": [(500, b"")]}, clock)
    monkeypatch.setattr(ep, "fetch", fake)
    get = nl.make_get(lambda *a: None, sleep=sleep, clock=clock)
    assert get("https://x/a") == (200, b"ok") and fake.urls.count(ep.NSE_HOME) == 2   # primed at start and again after the 403
    assert get("https://x/b") == (200, b"fine")
    assert get("https://x/c") == (500, b"") and fake.urls.count("https://x/c") == 4
    assert get("https://x/d") == (404, b"")
    stamps = [t for u, t in zip(fake.urls, fake.times) if u != ep.NSE_HOME]   # cookie visits are not paced requests
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert all(g >= nl.PACE_SECONDS for g in gaps)   # never two requests closer than the pace


def test_a_body_that_stalls_after_a_200_is_tried_again(monkeypatch):
    """The headers came, the body did not: the next try is used. A file over the size limit is final."""
    clock, sleep, _ = clock_and_sleep()
    answers = {ep.NSE_HOME: [{"status": 200}], "/a": [{"status": 200, "error": "DeadlineExceeded"}, {"status": 200, "body": b"ok"}], "/big": [{"status": 200, "error": "TooLarge"}, {"status": 200, "body": b"never"}]}
    monkeypatch.setattr(ep, "fetch", lambda opener, url, **kw: next(v for k, v in answers.items() if url.endswith(k)).pop(0))
    get = nl.make_get(lambda *a: None, sleep=sleep, clock=clock)
    assert get("https://x/a") == (200, b"ok") and get("https://x/big") == (None, b"")


def test_make_get_raises_blocked_when_the_home_page_keeps_refusing(monkeypatch):
    """Three refusals of the home page raise NseBlocked."""
    clock, sleep, slept = clock_and_sleep()
    monkeypatch.setattr(ep, "fetch", FakeFetch({ep.NSE_HOME: [(403, b"")]}))
    with pytest.raises(nl.NseBlocked):
        nl.make_get(lambda *a: None, sleep=sleep, clock=clock)
    assert slept == [5, 10, 15]


class FakeRepo:
    """A repository whose connection records inserts; `state` rows answer the loaded-state query; `fail` makes executing an insert raise."""

    def __init__(self, state=(), fail=None):
        """Remember rows and the failure to raise."""
        self.state, self.fail, self.inserted = list(state), fail, []

    def connect(self):
        """A context manager yielding self as the connection."""
        return self

    def __enter__(self):
        """Enter."""
        return self

    def __exit__(self, *exc):
        """Exit."""
        return False

    def cursor(self):
        """Self doubles as cursor."""
        return self

    def execute(self, sql, row=None):
        """Answer the state query or record an insert."""
        if row is None:
            self.rows = list(self.state)
            return
        if self.fail:
            raise self.fail
        self.inserted.append(row)
        self.rowcount = 1

    def fetchall(self):
        """State rows."""
        return self.rows

    def commit(self):
        """No-op."""


MEMBERS = {"AAA": {"name": "Aaa Ltd", "industry": "Capital Goods"}, "BBB": {"name": "Bbb Ltd", "industry": "Capital Goods"}, "BANK": {"name": "Bank", "industry": "Financial Services"}}


def good_get():
    """A get() where every symbol has one consolidated 2024 filing that parses."""
    return fake_get({"a_2024_Con_New.xml": (200, xbrl())}, (200, json.dumps([rec(2024)]).encode()))


def test_run_dry_run_writes_nothing_and_reports_counts_and_line_coverage():
    """A dry run fetches and parses but never opens the database; financial companies are not planned; coverage counts lines."""
    out = nl.run(MEMBERS, repo=None, get=good_get(), limit=10, now=NOW)
    assert out["planned"] == 2 and out["loaded"] == 2 and out["rows_offered"] == 6 and out["rows_new"] == 0 and out["dry_run"] is True
    assert out["line_coverage"]["revenue"] == 2 and "BANK" not in json.dumps(out)


def test_run_writes_rows_skips_loaded_companies_and_honours_symbols_and_limit():
    """A real run inserts every row; companies loaded recently are skipped; --symbols and --limit narrow the plan."""
    repo = FakeRepo()
    out = nl.run(MEMBERS, repo=repo, get=good_get(), limit=10, dry_run=False, now=NOW)
    assert out["loaded"] == 2 and out["rows_new"] == 6 and len(repo.inserted) == 6
    recent = FakeRepo(state=[("AAA", datetime(2026, 12, 1, tzinfo=timezone.utc), None, date(2026, 3, 31))])
    out = nl.run(MEMBERS, repo=recent, get=good_get(), limit=10, dry_run=False, now=NOW)
    assert out["planned"] == 1 and {r["symbol"] for r in recent.inserted} == {"BBB"}
    assert nl.run(MEMBERS, repo=None, get=good_get(), limit=10, symbols=["BBB"], now=NOW)["planned"] == 1
    assert nl.run(MEMBERS, repo=None, get=good_get(), limit=1, now=NOW)["planned"] == 1


def test_run_counts_empty_and_failing_companies_and_goes_on():
    """A company with no usable filings is skipped, one whose results call fails is counted failed, and the next company still loads."""
    def get(url):
        """AAA empty, BBB fine."""
        if "symbol=AAA" in url:
            return 200, b"[]"
        return good_get()(url)
    out = nl.run(MEMBERS, repo=None, get=get, limit=10, now=NOW)
    assert out["skipped"] == 1 and out["loaded"] == 1 and out["failed"] == 0
    out = nl.run(MEMBERS, repo=None, get=lambda url: (500, b""), limit=10, now=NOW)
    assert out["failed"] == 2 and out["loaded"] == 0


def test_run_stops_on_block_database_refusal_and_deadline_but_not_on_company_local_errors():
    """NseBlocked and a connection-type database error stop the run; a data error (SQLSTATE 22/23) costs only that company; a passed deadline stops before the next company."""
    def blocked(url):
        """Always blocked."""
        raise nl.NseBlocked("no")
    out = nl.run(MEMBERS, repo=None, get=blocked, limit=10, now=NOW)
    assert out["aborted_on_block"] and out["failed"] == 1

    class Boom(Exception):
        """A database error with a SQLSTATE."""
        def __init__(self, state):
            """Remember the state."""
            self.sqlstate = state
    out = nl.run(MEMBERS, repo=FakeRepo(fail=Boom("08006")), get=good_get(), limit=10, dry_run=False, now=NOW)
    assert out["aborted_on_database_error"] and out["failed"] == 1 and out["loaded"] == 0
    out = nl.run(MEMBERS, repo=FakeRepo(fail=Boom("23505")), get=good_get(), limit=10, dry_run=False, now=NOW)
    assert "aborted_on_database_error" not in out and out["failed"] == 2
    out = nl.run(MEMBERS, repo=None, get=good_get(), limit=10, now=NOW, deadline=5.0, clock=lambda: 6.0)
    assert out["stopped_at_deadline"] and out["loaded"] == 0


def test_main_dry_run_prints_json_and_real_run_needs_database_url(monkeypatch, capsys):
    """A dry run needs no secrets and prints one JSON summary; a real run without DATABASE_URL exits 2; a blocked home page exits 1; failures of every company exit 1 only on a real run."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(nl, "make_get", lambda opener: good_get())
    monkeypatch.setattr(nl.nse_industry, "members", lambda: MEMBERS)
    assert nl.main(["--dry-run", "--limit", "5"]) == 0
    assert json.loads(capsys.readouterr().out)["planned"] == 2
    assert nl.main([]) == 2
    monkeypatch.setattr(nl, "make_get", lambda opener: (_ for _ in ()).throw(nl.NseBlocked("x")))
    assert nl.main(["--dry-run"]) == 1
    monkeypatch.setattr(nl, "make_get", lambda opener: (lambda url: (500, b"")))
    assert nl.main(["--dry-run"]) == 0
    monkeypatch.setattr(nl.nse_industry, "members", lambda: {})
    assert nl.main(["--dry-run"]) == 2


def test_main_real_run_uses_the_database_and_exits_1_when_it_is_refused(monkeypatch, capsys):
    """With DATABASE_URL set a real run inserts through fundamental_load.Db and exits 0; a connection-type database error exits 1."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setattr(nl, "make_get", lambda opener: good_get())
    monkeypatch.setattr(nl.nse_industry, "members", lambda: MEMBERS)
    repo = FakeRepo()
    monkeypatch.setattr(nl.fl, "Db", lambda url: repo)
    assert nl.main(["--limit", "5", "--symbols", "aaa"]) == 0 and {r["symbol"] for r in repo.inserted} == {"AAA"}
    capsys.readouterr()

    class Down(Exception):
        """A connection fault."""
        sqlstate = "08006"
    monkeypatch.setattr(nl.fl, "Db", lambda url: FakeRepo(fail=Down()))
    assert nl.main([]) == 1


def test_state_query_reads_only_nse_sourced_rows():
    """The skip state counts a company as loaded only through NSE-sourced rows."""
    assert f"source LIKE '{nl.SOURCE}%'" in nl.STATE_SQL and "GROUP BY symbol" in nl.STATE_SQL


def test_main_real_run_exits_1_when_nse_blocks_midway(monkeypatch):
    """A block that stops the run exits 1 even though not every company failed."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setattr(nl, "make_get", lambda opener: (lambda url: (_ for _ in ()).throw(nl.NseBlocked("x"))))
    monkeypatch.setattr(nl.nse_industry, "members", lambda: MEMBERS)
    monkeypatch.setattr(nl.fl, "Db", lambda url: FakeRepo())
    assert nl.main([]) == 1


def test_retryable_download_failure_fails_the_company_but_a_404_or_unreadable_file_is_skipped_for_good():
    """One filing answering 503 (or a network error, 429, 403) raises so nothing is stored half-loaded; a 404 or junk body skips only that filing."""
    records = [rec(2024, name="a"), rec(2023, name="a", filed="25-Apr-2023 17:00")]
    results = (200, json.dumps(records).encode())
    for status in (503, 429, 403, None):
        with pytest.raises(RuntimeError, match="download answered"):
            nl.load_company("ABC", fake_get({"a_2024_Con_New.xml": (200, xbrl()), "a_2023_Con_New.xml": (status, b"")}, results), observed_at=NOW)
    rows = nl.load_company("ABC", fake_get({"a_2024_Con_New.xml": (200, xbrl()), "a_2023_Con_New.xml": (404, b"")}, results), observed_at=NOW)
    assert {r["period_end"] for r in rows} == {date(2024, 3, 31)}


def test_unreadable_filing_warning_carries_the_structure_diagnosis(caplog):
    """The skip warning for a 200 file includes the diagnosis JSON so a real-file failure can be understood from the log."""
    get = fake_get({"a_2024_Con_New.xml": (200, b"junk")}, (200, json.dumps([rec(2024, name="a")]).encode()))
    with caplog.at_level("WARNING"):
        nl.load_company("ABC", get, observed_at=NOW)
    assert "unreadable" in caplog.text and '"parsed": false' in caplog.text


def test_quarter_format_filing_is_skipped_with_a_clear_reason(caplog):
    """A parsed file with no 12-month P&L is skipped (no rows) and the warning names that reason, not 'unbalanced'."""
    quarter = xbrl().replace(b"2023-04-01", b"2024-01-01")
    get = fake_get({"a_2024_Con_New.xml": (200, quarter)}, (200, json.dumps([rec(2024, name="a")]).encode()))
    with caplog.at_level("WARNING"):
        assert nl.load_company("ABC", get, observed_at=NOW) == []
    assert "no 12-month profit-and-loss" in caplog.text and "unbalanced" not in caplog.text


def test_retryable_classification():
    """Network error, 429, 5xx, 401 and 403 are retryable; 200, 404 and 400 are not."""
    assert all(nl.RETRYABLE(s) for s in (None, 429, 500, 503, 401, 403)) and not any(nl.RETRYABLE(s) for s in (200, 404, 400))


def test_make_get_does_not_retry_a_404(monkeypatch):
    """A 404 is returned after one request, with no backoff sleep."""
    clock, sleep, slept = clock_and_sleep()
    fake = FakeFetch({ep.NSE_HOME: [(200, b"")], "/gone": [(404, b"")]})
    monkeypatch.setattr(ep, "fetch", fake)
    assert nl.make_get(lambda *a: None, sleep=sleep, clock=clock)("https://x/gone") == (404, b"") and fake.urls.count("https://x/gone") == 1 and 3 not in slept


def test_line_coverage_counts_only_stored_companies():
    """A company whose insert is rejected adds nothing to the coverage tally."""
    class Reject(Exception):
        """A data error."""
        sqlstate = "23505"
    out = nl.run(MEMBERS, repo=FakeRepo(fail=Reject()), get=good_get(), limit=10, dry_run=False, now=NOW)
    assert out["failed"] == 2 and out["line_coverage"] == {}

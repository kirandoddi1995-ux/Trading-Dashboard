import io
import re
import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import fundamental_ingest as fi
import fundamental_load as fl

NOW = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
MEMBERS = {"AAA": {"industry": "Chemicals", "isin": "INE000000001", "name": "Alpha Chem Ltd."}, "BBB": {"industry": "Financial Services", "isin": "INE000000002", "name": "Beta Bank Ltd."},
           "CCC": {"industry": "Auto", "isin": "INE000000003", "name": "Gamma Motors Limited"}, "DDD": {"industry": "Auto", "isin": "INE000000004", "name": "Delta Autos Ltd."}}


def _payload(statement):
    """A tiny provider-shaped payload for one statement."""
    items = {"profit-loss": {"TotalOperatingRevenues": [100, 90], "ProfitLossForThePeriod": [10, 9]},
             "balance-sheet": {"TotalAssets": [200, 180]}, "cash-flow": {"NetCashFlowFromOperatingActivities": [15, 14]}}[statement]
    return {"basis": "consolidated", "periods": ["Mar 26", "Mar 25"], "line_items": [{"key": k, "values": v} for k, v in items.items()]}


class FakeCall:
    """Stands in for the Firecrawl call: records calls, answers searches from `ids`, can fail for chosen ids."""
    def __init__(self, ids, fail_for=()):
        self.ids, self.fail_for, self.calls = ids, set(fail_for), []

    def __call__(self, capability, options):
        """Answer one fake capability call."""
        self.calls.append((capability, dict(options)))
        if capability == "equities/search":
            query = options["query"]
            sc = None if re.search(r"\b(ltd|limited)\b", query, re.I) else self.ids.get(query)   # like the real provider: a legal suffix finds nothing
            return {"results": [{"kind": "stock", "id": sc, "name": query}] if sc else []}
        if options["sc_id"] in self.fail_for:
            raise RuntimeError("provider down")
        return _payload(options["statement"])


class FakeRepo:
    """Records inserts, serves `state` rows for the loaded-state query, and counts commits."""
    def __init__(self, state=()):
        self.state, self.inserted, self.commits = list(state), [], 0

    def connect(self):
        """A context manager yielding this repo as the connection."""
        repo = self

        class Ctx:
            def __enter__(self_inner):
                return repo

            def __exit__(self_inner, *a):
                return False
        return Ctx()

    def cursor(self):
        """This object doubles as cursor and context manager."""
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    rowcount = 1

    def execute(self, sql, row=None):
        """Remember inserted rows."""
        if row is not None:
            self.inserted.append(row)

    def fetchall(self):
        """The state rows."""
        return self.state

    def commit(self):
        """Count commits."""
        self.commits += 1


def test_names_normalise_and_only_one_exact_match_is_accepted():
    """Legal suffixes and punctuation do not matter; zero or several matches give no id (a wrong company is worse than a missing one)."""
    assert fl.normalise("Larsen & Toubro Ltd.") == fl.normalise("larsen & toubro limited") == "larsen & toubro"
    hit = {"kind": "stock", "id": "X1", "name": "Alpha Chem"}
    assert fl.pick_id("Alpha Chem Ltd.", [hit, {"kind": "stock", "id": "X2", "name": "Alpha Chem Hotels"}]) == "X1"
    assert fl.pick_id("Alpha Chem Ltd.", [{"kind": "stock", "id": "X2", "name": "Alpha Chemicals"}]) is None   # a near name is not a match
    assert fl.pick_id("Alpha Chem Ltd.", [hit, dict(hit, id="X3")]) is None and fl.pick_id("Alpha Chem", []) is None
    assert fl.pick_id("Alpha Chem", [dict(hit, kind="mutual fund")]) is None


def test_financial_services_are_left_out_and_budget_never_overspends():
    """Banks and insurers need their own loader; the budget refuses a call that would pass the cap and reserves nothing then."""
    assert [s for s, _ in fl.candidates(MEMBERS)] == ["AAA", "CCC", "DDD"]
    b = fl.Budget(12)
    assert b.take() and b.take() and not b.take() and b.spent == 10


def test_plan_skips_fresh_reloads_stale_and_puts_new_first():
    """Companies loaded within the age limit are skipped, older ones come after never-loaded ones, and the limit cuts the list."""
    old_end = (NOW - timedelta(days=500)).date()
    state = {"AAA": (NOW - timedelta(days=10), "A1", old_end), "CCC": (NOW - timedelta(days=200), "C1", old_end)}
    todo = fl.plan(MEMBERS, state, now=NOW, max_age_days=90, limit=10)
    assert todo == [("DDD", "Delta Autos Ltd.", None), ("CCC", "Gamma Motors Limited", "C1")]
    assert len(fl.plan(MEMBERS, {}, now=NOW, max_age_days=90, limit=1)) == 1


def test_loaded_state_reads_the_remembered_id_from_source():
    """The Moneycontrol id is remembered in `source`; rows without it give None."""
    end = NOW.date()
    repo = FakeRepo([("AAA", NOW, f"{fi.SOURCE}#sc_id=A1", end), ("CCC", NOW, fi.SOURCE, end)])
    assert fl.loaded_state(repo) == {"AAA": (NOW, "A1", end), "CCC": (NOW, None, end)}


def test_unchanged_refresh_is_not_bought_again_until_a_newer_annual_can_exist():
    """Re-buying unchanged statements adds no row and no new observed_at, so age alone would re-buy them every run: a company is due only if old enough AND its newest fiscal year end is over 425 days back."""
    seen = NOW - timedelta(days=120)
    recent_end, old_end = (NOW - timedelta(days=300)).date(), (NOW - timedelta(days=430)).date()
    assert not fl.due((seen, "A1", recent_end), now=NOW, max_age_days=90)       # no newer annual can exist yet
    assert fl.due((seen, "A1", old_end), now=NOW, max_age_days=90)               # a newer annual may exist
    assert not fl.due((NOW - timedelta(days=10), "A1", old_end), now=NOW, max_age_days=90)   # bought recently
    assert fl.due((seen, "A1", None), now=NOW, max_age_days=90)                  # no period known: age rule only
    assert fl.plan(MEMBERS, {"AAA": (seen, "A1", recent_end)}, now=NOW, max_age_days=90, limit=10)[0][0] == "CCC"
    assert "AAA" not in [t[0] for t in fl.plan(MEMBERS, {"AAA": (seen, "A1", recent_end)}, now=NOW, max_age_days=90, limit=10)]


def test_a_company_with_one_empty_statement_is_not_stored_or_marked_loaded():
    """If any statement yields no usable rows nothing is returned (the credits already spent stay counted), so the company is retried on the next run instead of looking loaded."""
    class EmptyCashFlow(FakeCall):
        """A provider whose cash-flow statement has no usable line items."""
        def __call__(self, capability, options):
            """Answer normally except an empty cash-flow payload."""
            out = super().__call__(capability, options)
            return {"basis": "consolidated", "periods": ["Mar 26"], "line_items": []} if options.get("statement") == "cash-flow" else out
    rows, spent = fl.load_company("AAA", "Alpha Chem Ltd.", "A1", call=EmptyCashFlow({}), budget=fl.Budget(100), observed_at=NOW)
    assert rows == [] and spent == 15


def test_load_company_costs_and_rows():
    """A known id costs 3 calls (15 credits), an unknown one 4 (20); rows carry the id in source; an ambiguous id costs only the search and returns nothing."""
    call, budget = FakeCall({"alpha chem": "A1"}), fl.Budget(1000)
    rows, spent = fl.load_company("AAA", "Alpha Chem Ltd.", None, call=call, budget=budget, observed_at=NOW)
    assert spent == 20 and len(rows) == 6 and {r["source"] for r in rows} == {f"{fi.SOURCE}#sc_id=A1"} and budget.spent == 20
    rows, spent = fl.load_company("AAA", "Alpha Chem Ltd.", "A1", call=call, budget=budget, observed_at=NOW)
    assert spent == 15 and budget.spent == 35
    assert call.calls[0] == ("equities/search", {"query": "alpha chem"})   # searched without the legal suffix
    assert fl.load_company("ZZZ", "Unknown Co", None, call=FakeCall({}), budget=fl.Budget(100), observed_at=NOW) == ([], 5)


def test_load_company_with_too_little_budget_spends_nothing_more():
    """If the budget cannot cover the three statements nothing is fetched and no partial company is returned."""
    call = FakeCall({})
    assert fl.load_company("AAA", "Alpha Chem Ltd.", "A1", call=call, budget=fl.Budget(14), observed_at=NOW) == ([], 0) and call.calls == []


def test_dry_run_makes_no_calls_and_reports_worst_case():
    """A dry run touches neither the API nor the database and prices the plan (new companies cost 20, known ones 15)."""
    out = fl.run(MEMBERS, repo=None, call=None, limit=10, max_credits=100, dry_run=True, now=NOW)
    assert out["planned"] == 3 and out["worst_case_credits"] == 60 and out["credits"] == 0 and out["dry_run"] is True


def test_real_run_inserts_continues_after_a_failure_and_respects_the_cap():
    """One company failing does not stop the others; rows are inserted per company; the credit cap ends the run before it is exceeded."""
    ids = {"alpha chem": "A1", "gamma motors": "C1", "delta autos": "D1"}
    call, repo = FakeCall(ids, fail_for={"C1"}), FakeRepo()
    out = fl.run(MEMBERS, repo=repo, call=call, limit=10, max_credits=1000, now=NOW, dry_run=False)
    assert (out["loaded"], out["failed"], out["planned"]) == (2, 1, 3) and out["rows_new"] == len(repo.inserted) == 12 and repo.commits == 2
    capped = fl.run(MEMBERS, repo=FakeRepo(), call=FakeCall(ids), limit=10, max_credits=45, now=NOW, dry_run=False)
    assert capped["credits"] <= 45 and capped["loaded"] == 2 and capped["skipped"] == 1


class _Resp(io.BytesIO):
    """urlopen response stand-in."""
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_firecrawl_call_parses_retries_transient_errors_and_stops_on_others(monkeypatch):
    """A 429 is retried then succeeds; a 400 raises at once; a provider error field raises; the request carries the bearer key and the alexandria body."""
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    seen, outcomes = [], [urllib.error.HTTPError("u", 429, "x", {}, None), _Resp(json.dumps({"data": {"alexandria": [{"data": {"ok": 1}}]}}).encode())]

    def fake_open(request, timeout):
        """Record the request, then raise or return the next scripted outcome."""
        seen.append(request)
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(fl.urllib.request, "urlopen", fake_open)
    assert fl.firecrawl_call("equities/search", {"query": "x"}, key="K") == {"ok": 1} and len(seen) == 2
    assert seen[0].headers["X-request-id"] and seen[0].headers["X-request-id"] == seen[1].headers["X-request-id"]   # same key on the retry
    assert seen[0].headers["Authorization"] == "Bearer K" and json.loads(seen[0].data)["alexandria"]["capability"] == "equities/search"
    monkeypatch.setattr(fl.urllib.request, "urlopen", lambda r, timeout: (_ for _ in ()).throw(urllib.error.HTTPError("u", 400, "x", {}, None)))
    with pytest.raises(RuntimeError, match="HTTP 400"):
        fl.firecrawl_call("c", {}, key="K")
    monkeypatch.setattr(fl.urllib.request, "urlopen", lambda r, timeout: _Resp(json.dumps({"data": {"alexandria": [{"error": "nope"}]}}).encode()))
    with pytest.raises(RuntimeError, match="provider error"):
        fl.firecrawl_call("c", {}, key="K")


def test_main_requires_keys_for_a_real_run_and_prints_a_plan_for_a_dry_run(monkeypatch, capsys):
    """Without both secrets a real run refuses (exit 2); a dry run needs none and prints the plan as JSON."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    monkeypatch.setattr(fl.nse_industry, "members", lambda: MEMBERS)
    assert fl.main(["--limit", "2"]) == 2
    assert fl.main(["--dry-run", "--limit", "2"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["planned"] == 2
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setattr(fl, "Db", lambda url: (_ for _ in ()).throw(AssertionError("a dry run must not open the database")))
    assert fl.main(["--dry-run", "--limit", "2"]) == 0
    monkeypatch.setattr(fl.nse_industry, "members", lambda: {})
    assert fl.main(["--dry-run"]) == 2


def test_paced_waits_before_every_call(monkeypatch):
    """Each call through `paced` sleeps first (the provider rate-limits back-to-back searches) and returns the wrapped call's answer."""
    slept = []
    monkeypatch.setattr(fl.time, "sleep", slept.append)
    assert fl.paced(lambda cap, opts: {"cap": cap, "opts": dict(opts)}, 0.5)("c", {"a": 1}) == {"cap": "c", "opts": {"a": 1}} and slept == [0.5]
    assert fl.PACE_SECONDS >= 3.0 and fl.paced.__defaults__ == (fl.PACE_SECONDS,)   # 1.5 s was still rate-limited


def test_rate_limit_is_retried_four_times_with_growing_pauses(monkeypatch):
    """HTTP 429 gets 1 try + 4 retries with pauses of 3, 6, 9 and 12 seconds before it raises."""
    pauses, tries = [], []
    monkeypatch.setattr(fl.time, "sleep", pauses.append)
    monkeypatch.setattr(fl.urllib.request, "urlopen", lambda r, timeout: tries.append(1) or (_ for _ in ()).throw(urllib.error.HTTPError("u", 429, "x", {}, None)))
    with pytest.raises(RuntimeError, match="HTTP 429"):
        fl.firecrawl_call("c", {}, key="K")
    assert len(tries) == 5 and pauses == [3, 6, 9, 12]


def test_no_new_company_starts_after_the_deadline():
    """Past the deadline the run stops before the next company, keeps what it already stored and says so in the summary."""
    ticks = iter([0, 100])   # the first company starts, the second is refused
    out = fl.run(MEMBERS, repo=FakeRepo(), call=FakeCall({"alpha chem": "A1", "gamma motors": "C1", "delta autos": "D1"}), limit=10, max_credits=1000, now=NOW, dry_run=False, deadline=50, clock=lambda: next(ticks))
    assert out["loaded"] == 1 and out["stopped_at_deadline"] is True and out["planned"] == 3


def test_retry_waits_as_long_as_the_provider_asks_and_reports_its_reason(monkeypatch):
    """A `Retry-After` header sets the pause (capped at 60 s; junk falls back to the growing pause) and the final error carries the provider's reason text, not the key."""
    pauses = []
    monkeypatch.setattr(fl.time, "sleep", pauses.append)
    heads = iter(["7", "999", "soon", "nan", "inf"])

    def refuse(request, timeout):
        """Always answer 429 with the next scripted Retry-After and a reason body."""
        h = next(heads)
        raise urllib.error.HTTPError("u", 429, "x", {"Retry-After": h} if h else {}, io.BytesIO(b"rate limit: 20 per minute SECRETKEY"))
    monkeypatch.setattr(fl.urllib.request, "urlopen", refuse)
    with pytest.raises(RuntimeError, match=r"HTTP 429: rate limit: 20 per minute \[key\]") as err:
        fl.firecrawl_call("c", {}, key="SECRETKEY")
    assert pauses == [7.0, 30.0, 9, 12] and "SECRETKEY" not in str(err.value)


def test_a_database_refusal_stops_the_run_before_more_credits_are_spent():
    """If the first insert is refused (for example by row-level security) the run stops after that one company instead of buying every later company's statements for nothing."""
    class Refusing(FakeRepo):
        """A repository whose insert always raises."""
        def execute(self, sql, row=None):
            """Refuse like row-level security does."""
            if row is not None:
                raise RuntimeError("new row violates row-level security policy")
    call = FakeCall({"alpha chem": "A1", "gamma motors": "C1", "delta autos": "D1"})
    out = fl.run(MEMBERS, repo=Refusing(), call=call, limit=10, max_credits=1000, now=NOW, dry_run=False)
    assert out["aborted_on_database_error"] is True and out["failed"] == 1 and out["loaded"] == 0 and out["credits"] == 20
    assert len([c for c in call.calls if c[0] == "equities/search"]) == 1   # later companies were never fetched


def test_database_abort_exits_nonzero_but_bad_data_in_one_company_does_not_stop_the_run(monkeypatch, capsys):
    """A refusal that repeats (no sqlstate, or 42501) ends the run with exit code 1; a data error (sqlstate class 22/23) fails only that company and the next one still loads."""
    class DataError(RuntimeError):
        """Stand-in for a psycopg data exception."""
        sqlstate = "22P02"

    class FailFirst(FakeRepo):
        """Raises `exc_type` on the first insert only."""
        exc_type = RuntimeError

        def execute(self, sql, row=None):
            """Fail once, then behave."""
            if row is not None and not getattr(self, "failed_once", False):
                self.failed_once = True
                raise self.exc_type("bad")
            super().execute(sql, row)
    ids = {"alpha chem": "A1", "gamma motors": "C1", "delta autos": "D1"}
    repo = FailFirst()
    repo.exc_type = DataError
    local = fl.run(MEMBERS, repo=repo, call=FakeCall(ids), limit=10, max_credits=1000, now=NOW, dry_run=False)
    assert local["failed"] == 1 and local["loaded"] == 2 and "aborted_on_database_error" not in local
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "K")
    monkeypatch.setattr(fl.nse_industry, "members", lambda: MEMBERS)
    monkeypatch.setattr(fl, "Db", lambda url: "REPO")
    monkeypatch.setattr(fl, "paced", lambda call: call)
    monkeypatch.setattr(fl, "run", lambda members, **kw: {"planned": 3, "failed": 1, "aborted_on_database_error": True})
    assert fl.main(["--limit", "3"]) == 1
    monkeypatch.setattr(fl, "run", lambda members, **kw: {"planned": 3, "failed": 1})
    assert fl.main(["--limit", "3"]) == 0


def test_an_empty_firecrawl_account_stops_the_run_and_fails_the_job(monkeypatch):
    """HTTP 402 raises OutOfCredits at once (no retry); `run` stops at that company instead of trying every later one, and the CLI exits 1."""
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    tries = []
    monkeypatch.setattr(fl.urllib.request, "urlopen", lambda r, timeout: tries.append(1) or (_ for _ in ()).throw(urllib.error.HTTPError("u", 402, "x", {}, io.BytesIO(b'{"code":"insufficient_credits"}'))))
    with pytest.raises(fl.OutOfCredits, match="HTTP 402") as err:
        fl.firecrawl_call("c", {}, key="K")
    assert len(tries) == 1 and isinstance(err.value, RuntimeError)

    class Broke(FakeCall):
        """Provider that reports no credits from the second call on."""
        def __call__(self, capability, options):
            """Answer the search, then run out of credits."""
            if self.calls:
                raise fl.OutOfCredits("HTTP 402")
            return super().__call__(capability, options)
    call = Broke({"alpha chem": "A1", "gamma motors": "C1", "delta autos": "D1"})
    out = fl.run(MEMBERS, repo=FakeRepo(), call=call, limit=10, max_credits=1000, now=NOW, dry_run=False)
    assert out["aborted_on_credits"] is True and out["failed"] == 1 and out["loaded"] == 0 and len(call.calls) == 1
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "K")
    monkeypatch.setattr(fl.nse_industry, "members", lambda: MEMBERS)
    monkeypatch.setattr(fl, "Db", lambda url: "REPO")
    monkeypatch.setattr(fl, "paced", lambda c: c)
    monkeypatch.setattr(fl, "run", lambda members, **kw: {"planned": 3, "failed": 1, "aborted_on_credits": True})
    assert fl.main(["--limit", "3"]) == 1


def test_a_real_run_sends_every_request_through_the_pacer(monkeypatch):
    """`main` in real mode hands `run` the paced call, never the raw one."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "K")
    monkeypatch.setattr(fl.nse_industry, "members", lambda: MEMBERS)
    monkeypatch.setattr(fl, "paced", lambda call: "PACED")
    monkeypatch.setattr(fl, "Db", lambda url: "REPO")
    seen = {}
    monkeypatch.setattr(fl, "run", lambda members, **kw: seen.update(kw) or {"planned": 0, "failed": 0})
    assert fl.main(["--limit", "1"]) == 0 and seen["call"] == "PACED" and seen["repo"] == "REPO"
    assert seen["deadline"] > fl.time.monotonic() + 7000   # the default 120-minute limit reaches `run`


def test_db_opens_a_connection_with_the_url_and_always_closes_it(monkeypatch):
    """`Db.connect()` connects with the given URL and a timeout, hands the connection out, and closes it even when the body raises."""
    import sys
    import types
    made = []

    class Conn:
        """Connection stand-in."""
        closed = False

        def close(self):
            """Mark closed."""
            self.closed = True

    def connect(url, connect_timeout):
        """Fake psycopg.connect."""
        made.append((url, connect_timeout, Conn()))
        return made[-1][2]
    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=connect))
    db = fl.Db("postgresql://example/db")
    with db.connect() as conn:
        assert conn is made[0][2] and not conn.closed
    assert conn.closed and made[0][:2] == ("postgresql://example/db", 10)
    with pytest.raises(ValueError), db.connect() as conn2:
        raise ValueError("boom")
    assert conn2.closed

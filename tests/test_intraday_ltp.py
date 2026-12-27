"""intraday_ltp: session window, strict parsing, per-batch isolation, idempotent slots, bounded storage (fake Upstox, fake database, invented numbers)."""
import json
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

import intraday_ltp as il

IST = il.IST
TUE_1000 = datetime(2026, 12, 22, 10, 7, 30, tzinfo=IST)   # Tuesday, inside the session
SLOT = datetime(2026, 12, 22, 4, 35, tzinfo=timezone.utc)   # 10:05 IST, the 5-minute slot of TUE_1000


def answer(*keys, price=100.5, **extra):
    """An Upstox LTP v3 answer: names are 'EXCH:SYMBOL', the real key is instrument_token."""
    return {"status": "success", "data": {k.replace("|", ":"): {"instrument_token": k, "last_price": price, "cp": 99.0, "volume": 1200, **extra} for k in keys}}


@pytest.mark.parametrize("when, expected", [
    (TUE_1000, (True, "ok")),
    (datetime(2026, 12, 22, 9, 15, tzinfo=IST), (True, "ok")),
    (datetime(2026, 12, 22, 15, 35, tzinfo=IST), (True, "ok")),
    (datetime(2026, 12, 22, 9, 14, 59, tzinfo=IST), (False, "outside 09:15-15:35 IST")),
    (datetime(2026, 12, 22, 15, 35, 1, tzinfo=IST), (False, "outside 09:15-15:35 IST")),
    (datetime(2026, 12, 19, 10, 0, tzinfo=IST), (False, "weekend")),
    (datetime(2026, 12, 20, 10, 0, tzinfo=IST), (False, "weekend")),
    (datetime(2026, 12, 25, 10, 0, tzinfo=IST), (False, "NSE holiday")),
    (datetime(2027, 1, 4, 10, 0, tzinfo=IST), (True, "ok")),
    (datetime(2027, 1, 26, 10, 0, tzinfo=IST), (False, "NSE holiday")),
    (datetime(2028, 1, 4, 10, 0, tzinfo=IST), (True, "calendar year not reviewed (not read as a holiday)")),
])
def test_in_window(when, expected):
    """Weekday session hours run; weekends, listed holidays and off-hours skip; an unreviewed year is never read as a holiday."""
    assert il.in_window(when) == expected


def test_parse_survives_huge_and_out_of_range_optional_fields():
    """A 10**400 integer, cp at the column limit and volume beyond bigint never abort the snapshot; the bigint maximum is kept exactly."""
    payload = {"data": {
        "NSE_EQ:A": {"instrument_token": "NSE_EQ|A", "last_price": 10**400, "cp": 5, "volume": 1},
        "NSE_EQ:B": {"instrument_token": "NSE_EQ|B", "last_price": 5, "cp": 10**400, "volume": 2**63 - 1},
        "NSE_EQ:C": {"instrument_token": "NSE_EQ|C", "last_price": 5, "cp": 1e7, "volume": 2**63},
        "NSE_EQ:D": {"instrument_token": "NSE_EQ|D", "last_price": 5, "cp": 99.5, "volume": 12.5}}}
    rows, dropped = il.parse(payload, ["NSE_EQ|A", "NSE_EQ|B", "NSE_EQ|C", "NSE_EQ|D"], SLOT)
    by = {r["instrument_key"]: r for r in rows}
    assert dropped == 1 and "NSE_EQ|A" not in by
    assert by["NSE_EQ|B"]["prev_close"] is None and by["NSE_EQ|B"]["volume"] == 2**63 - 1
    assert by["NSE_EQ|C"]["prev_close"] is None and by["NSE_EQ|C"]["volume"] is None
    assert by["NSE_EQ|D"]["prev_close"] == 99.5 and by["NSE_EQ|D"]["volume"] is None


def test_watch_list_picks_the_latest_scan_date_before_filtering_passes():
    """If the collector's newest scan has no Stage-2 passes the job is indices-only, never yesterday's stale candidates. A newer scan started in the app (25 Dec 2026, a holiday: it emptied the list) does not count."""
    import re
    import sqlite3

    import equity_stage2_collector as collector
    import scheduled_collector
    assert (il.STAGE1, il.STAGE2) == (scheduled_collector.SCHEDULED_STAGE1_VERSION, collector.STAGE2_SHADOW_VERSION)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE scanner_observations (instrument_key, stage2_pass, strategy_version, as_of_date)")
    ask = re.sub(r"quant_app\.", "", il.WATCH_SQL)
    db.executemany("INSERT INTO scanner_observations VALUES (?, ?, ?, ?)", [
        ("OLD", 1, il.STAGE2, "2026-12-23"), ("NOW", 1, il.STAGE2, "2026-12-24"), ("FAILED", 0, il.STAGE2, "2026-12-24"), ("APP", 0, "equity-scanner-v19.0:quick", "2026-12-25"), ("APP2", 1, "equity-scanner-v19.0:quick", "2026-12-24")])
    assert db.execute(ask).fetchall() == [("NOW",)]
    db.execute("INSERT INTO scanner_observations VALUES ('NONE', 0, ?, '2026-12-28')", (il.STAGE1,))          # nothing passed the first stage: the second stores no row at all
    assert db.execute(ask).fetchall() == []
    db.execute("INSERT INTO scanner_observations VALUES ('NEW', 1, ?, '2026-12-28')", (il.STAGE2,))
    assert db.execute(ask).fetchall() == [("NEW",)]


def test_workflow_does_not_cancel_a_running_snapshot():
    """A manual dry run must queue behind a scheduled snapshot, not cancel it."""
    text = (pathlib.Path(__file__).resolve().parents[1] / ".github/workflows/intraday-ltp.yml").read_text(encoding="utf-8")
    assert "cancel-in-progress: false" in text and "cancel-in-progress: true" not in text


@pytest.mark.parametrize("hour, minute, windows, expected", [
    (9, 30, [("09:15", "10:00"), ("11:30", "12:30")], (True, "ok")),
    (10, 5, [("09:15", "10:00"), ("11:30", "12:30")], (True, "ok")),      # end + 5 min grace
    (10, 6, [("09:15", "10:00"), ("11:30", "12:30")], (False, "outside special-session window")),
    (11, 0, [("09:15", "10:00"), ("11:30", "12:30")], (False, "outside special-session window")),
    (12, 0, [("09:15", "10:00"), ("11:30", "12:30")], (True, "ok")),
    (10, 0, None, (False, "outside special-session window")),              # a special day with no published window
])
def test_in_window_special_session_respects_its_windows(monkeypatch, hour, minute, windows, expected):
    """A limited-hours special day stores prices only inside its own windows; missing windows skip."""
    monkeypatch.setattr(il, "cash_session", lambda day: {"kind": "SPECIAL", "windows": windows})
    assert il.in_window(datetime(2026, 12, 22, hour, minute, tzinfo=IST)) == expected


def test_in_window_converts_utc_and_refuses_a_naive_clock():
    """The same instant in UTC gives the same verdict; a naive clock is a programming error."""
    assert il.in_window(TUE_1000.astimezone(timezone.utc))[0] is True
    with pytest.raises(ValueError):
        il.in_window(datetime(2026, 12, 22, 10, 0))


def test_bucket_floors_to_five_minutes_in_utc():
    """Two runs in the same 5 minutes write the same key, so a duplicate trigger inserts nothing new."""
    assert il.bucket(TUE_1000) == SLOT
    assert il.bucket(TUE_1000 + timedelta(seconds=120)) == SLOT
    assert il.bucket(TUE_1000 + timedelta(minutes=3)) == SLOT + timedelta(minutes=5)


def test_parse_keeps_good_items_and_nulls_bad_optional_fields():
    """Price, previous close and volume are read; a bad optional field becomes None without dropping the row."""
    payload = {"status": "success", "data": {
        "NSE_EQ:A": {"instrument_token": "NSE_EQ|A", "last_price": 10, "cp": "x", "volume": -5},
        "NSE_EQ:C": {"instrument_token": "NSE_EQ|C", "last_price": 3, "cp": 0, "volume": 0},
        "NSE_EQ:B": {"instrument_token": "NSE_EQ|B", "last_price": 20.5, "cp": 19, "volume": 7}}}
    rows, dropped = il.parse(payload, ["NSE_EQ|A", "NSE_EQ|B", "NSE_EQ|C"], SLOT)
    by = {r["instrument_key"]: r for r in rows}
    assert by["NSE_EQ|C"]["prev_close"] is None and by["NSE_EQ|C"]["volume"] == 0
    assert dropped == 0
    assert by["NSE_EQ|A"] == {"instrument_key": "NSE_EQ|A", "observed_at": SLOT, "last_price": 10.0, "prev_close": None, "volume": None}
    assert by["NSE_EQ|B"]["prev_close"] == 19.0 and by["NSE_EQ|B"]["volume"] == 7


@pytest.mark.parametrize("what, item", [
    ("price zero", {"instrument_token": "K", "last_price": 0}),
    ("price negative", {"instrument_token": "K", "last_price": -1}),
    ("price NaN", {"instrument_token": "K", "last_price": float("nan")}),
    ("price infinite", {"instrument_token": "K", "last_price": float("inf")}),
    ("price absurd", {"instrument_token": "K", "last_price": 1e9}),
    ("price a string", {"instrument_token": "K", "last_price": "100"}),
    ("price a bool", {"instrument_token": "K", "last_price": True}),
    ("price missing", {"instrument_token": "K"}),
    ("not asked for", {"instrument_token": "OTHER", "last_price": 5}),
    ("item not an object", 7),
])
def test_parse_drops_and_counts_one_bad_item(what, item):
    """A bad item is dropped and counted; a good neighbour in the same answer survives."""
    payload = {"status": "success", "data": {"bad": item, "NSE_EQ:G": {"instrument_token": "G", "last_price": 5}}}
    rows, dropped = il.parse(payload, ["K", "G"], SLOT)
    assert [r["instrument_key"] for r in rows] == ["G"] and dropped == 1, what


@pytest.mark.parametrize("payload", [[], None, "x", {"status": "error"}, {"status": "success"}, {"status": "success", "data": []}])
def test_parse_refuses_a_wrong_shape(payload):
    """A provider answer that is not a success object with a data object is an LtpError, never stored."""
    with pytest.raises(il.LtpError):
        il.parse(payload, ["K"], SLOT)


def keys(n):
    """n distinct instrument keys."""
    return [f"NSE_EQ|K{i}" for i in range(n)]


def test_collect_retries_once_on_429_then_reads_the_batch():
    """A rate-limit answer waits and tries again; the second answer is used."""
    calls, sleeps = [], []
    seq = iter([(429, None), (200, answer("NSE_EQ|K0"))])

    def get(chunk, token):
        calls.append((list(chunk), token))
        return next(seq)

    out = il.collect(keys(1), get=get, token="T", slot=SLOT, sleep=sleeps.append)
    assert len(calls) == 2 and sleeps == [3.0] and len(out["rows"]) == 1 and out["failed_batches"] == 0


@pytest.mark.parametrize("code", [None, 500, 503, 429])
def test_collect_gives_up_after_one_retry_and_names_the_code(code):
    """Two failures in a row leave the batch unread and say why, without a token or a price."""
    out = il.collect(keys(1), get=lambda c, t: (code, None), token="T", slot=SLOT, sleep=lambda s: None)
    assert out["rows"] == [] and out["failed_batches"] == 1 and out["codes"] == [f"HTTP_{code}" if code else "NETWORK"]


def test_collect_does_not_retry_a_client_error():
    """A 400 is final for that batch."""
    calls = []
    out = il.collect(keys(1), get=lambda c, t: calls.append(1) or (400, None), token="T", slot=SLOT, sleep=lambda s: None)
    assert len(calls) == 1 and out["codes"] == ["HTTP_400"]


@pytest.mark.parametrize("code", [401, 403])
def test_collect_stops_at_once_when_the_token_is_rejected(code):
    """The same token would fail every later batch, so the loop stops after the first."""
    calls = []
    out = il.collect(keys(il.BATCH + 5), get=lambda c, t: calls.append(1) or (code, None), token="T", slot=SLOT, sleep=lambda s: None)
    assert len(calls) == 1 and out["codes"] == ["AUTH_REJECTED"] and out["failed_batches"] == 1


def test_collect_isolates_a_bad_batch_from_the_others():
    """Batch one is unreadable; batch two is still read and kept."""
    ks = keys(il.BATCH + 2)
    seq = iter([(200, {"status": "error"}), (200, answer(*ks[il.BATCH:]))])
    out = il.collect(ks, get=lambda c, t: next(seq), token="T", slot=SLOT, sleep=lambda s: None)
    assert len(out["rows"]) == 2 and out["failed_batches"] == 1 and out["codes"][0].startswith("BAD_ANSWER")


class Repo:
    """Fake database: scanner watch list in, inserted and pruned rows out."""

    def __init__(self, watch=(), prune_error=False):
        self.watch, self.rows, self.pruned, self.prune_error, self.sql = list(watch), [], [], prune_error, []

    def connect(self):
        outer = self

        class Cur:
            rowcount = 1

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def execute(s, sql, params=None):
                """Record inserts and prunes; the prune can be made to fail."""
                outer.sql.append(sql)
                if sql == il.PRUNE_SQL:
                    if outer.prune_error:
                        raise RuntimeError("boom")
                    outer.pruned.append(params["cutoff"])
                elif sql == il.INSERT_SQL:
                    outer.rows.append(params)

            def fetchall(s):
                """The scanner watch list."""
                return [(k,) for k in outer.watch]

        class Conn:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def cursor(s):
                return Cur()

            def commit(s):
                pass

        return Conn()


def good_get(chunk, token):
    return 200, answer(*chunk)


def test_run_skips_without_any_call_outside_the_session():
    """A holiday or off-hours run reads nothing and writes nothing."""
    def boom(*a):
        raise AssertionError("must not call the provider")
    out = il.run(get=boom, repo=Repo(["NSE_EQ|X"]), token="T", now=datetime(2026, 12, 25, 10, 0, tzinfo=IST), dry_run=False)
    assert out["status"] == "SKIPPED" and out["reason"] == "NSE holiday" and out["rows_new"] == 0


def test_run_stores_indices_and_latest_stage2_symbols_once_and_prunes_old_rows():
    """Watch list = 6 indices + Stage-2 keys (de-duplicated, an index repeated in the list counts once); old rows are pruned by cutoff."""
    repo = Repo(["NSE_EQ|B", "NSE_EQ|A", "NSE_EQ|A", il.INDEX_KEYS[0]])
    out = il.run(get=good_get, repo=repo, token="T", now=TUE_1000, dry_run=False)
    stored = [r["instrument_key"] for r in repo.rows]
    assert out["status"] == "OK" and out["keys_asked"] == 8 and out["rows_new"] == 8 and len(stored) == len(set(stored)) == 8
    assert all(r["observed_at"] == SLOT for r in repo.rows) and set(il.INDEX_KEYS) <= set(stored)
    assert repo.pruned == [TUE_1000.astimezone(timezone.utc) - timedelta(days=il.RETENTION_DAYS)] and out["pruned"] == 1


def test_run_dry_run_reads_but_writes_and_prunes_nothing():
    """The dry run still reads the provider so a format change shows up, but touches no table."""
    repo = Repo(["NSE_EQ|A"])
    out = il.run(get=good_get, repo=repo, token="T", now=TUE_1000, dry_run=True)
    assert out["status"] == "OK" and out["rows_read"] == 7 and out["rows_new"] == 0 and repo.rows == [] and repo.pruned == []
    assert il.run(get=good_get, repo=None, token="T", now=TUE_1000, dry_run=True)["keys_asked"] == len(il.INDEX_KEYS)


def test_run_fails_when_nothing_is_usable_and_writes_nothing():
    """No usable row at all is FAILED (exit 1), never an empty success."""
    repo = Repo(["NSE_EQ|A"])
    assert il.run(get=lambda c, t: (500, None), repo=None, token="T", now=TUE_1000, dry_run=False, sleep=lambda s: None)["status"] == "FAILED"
    out = il.run(get=lambda c, t: (500, None), token="T", now=TUE_1000, dry_run=False, repo=repo, sleep=lambda s: None)
    assert out["status"] == "FAILED" and repo.rows == []


def test_run_keeps_the_good_batch_and_reports_partial():
    """One failed batch among good ones stores the good rows and is PARTIAL (exit 1, so the gap is visible)."""
    watch = [f"NSE_EQ|W{i:03d}" for i in range(il.BATCH)]
    state = {"n": 0}

    def get(chunk, token):
        """First batch good, later ones an error answer."""
        state["n"] += 1
        return (200, answer(*chunk)) if state["n"] == 1 else (200, {"status": "error"})

    repo = Repo(watch)
    out = il.run(get=get, repo=repo, token="T", now=TUE_1000, dry_run=False)
    assert out["status"] == "PARTIAL" and out["failed_batches"] == 1 and out["rows_new"] == il.BATCH and len(repo.rows) == il.BATCH


def test_run_survives_a_failed_prune():
    """The snapshot is already stored; a prune error is a note, not a failure."""
    repo = Repo(["NSE_EQ|A"], prune_error=True)
    out = il.run(get=good_get, repo=repo, token="T", now=TUE_1000, dry_run=False)
    assert out["status"] == "OK" and out["prune"] == "failed" and len(repo.rows) == 7


def test_run_cuts_a_runaway_watch_list():
    """A scanner table gone wrong cannot make the job send thousands of keys."""
    repo = Repo([f"NSE_EQ|W{i:04d}" for i in range(1000)])
    sent = []
    out = il.run(get=lambda c, t: sent.extend(c) or (200, answer(*c)), repo=repo, token="T", now=TUE_1000, dry_run=True)
    assert out["keys_asked"] == il.MAX_KEYS == len(sent)


def test_main_needs_a_token_and_maps_status_to_exit_codes(monkeypatch, capsys):
    """No token = 2; a database failure = 1 with no connection string printed; OK and SKIPPED = 0; FAILED and PARTIAL = 1."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://host/db")
    assert il.main([]) == 2
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "tok")
    monkeypatch.setattr(il.fl, "Db", lambda url: object())

    def broken(**kw):
        raise RuntimeError("could not connect, password secretpw rejected")
    monkeypatch.setattr(il, "run", broken)
    assert il.main([]) == 1
    assert "secretpw" not in capsys.readouterr().err
    for status, code in [("OK", 0), ("SKIPPED", 0), ("FAILED", 1), ("PARTIAL", 1)]:
        monkeypatch.setattr(il, "run", lambda status=status, **kw: {"status": status})
        assert il.main([]) == code
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"status": "PARTIAL"}


def test_main_dry_run_needs_only_the_token(monkeypatch):
    """The dry run works without DATABASE_URL (indices only)."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "tok")
    monkeypatch.setattr(il, "run", lambda **kw: {"status": "OK", "repo_is_none": kw["repo"] is None})
    assert il.main(["--dry-run"]) == 0


class Resp:
    """A requests-like response."""

    def __init__(self, code, body=None, bad_json=False):
        self.status_code, self.body, self.bad_json = code, body, bad_json

    def json(self):
        """The body, or the ValueError a non-JSON answer raises."""
        if self.bad_json:
            raise ValueError("not json")
        return self.body


def test_fetch_sends_the_token_only_in_the_header_to_the_fixed_url(monkeypatch):
    """One GET to the Upstox LTP URL; keys joined in the query, the token only in Authorization."""
    import requests
    seen = {}

    def fake_get(url, params, headers, timeout):
        seen.update(url=url, params=params, headers=headers)
        return Resp(200, {"status": "success", "data": {}})
    monkeypatch.setattr(requests, "get", fake_get)
    assert il.fetch(["A|1", "B|2"], "tok") == (200, {"status": "success", "data": {}})
    assert seen["url"] == il.LTP_URL and seen["params"] == {"instrument_key": "A|1,B|2"} and seen["headers"]["Authorization"] == "Bearer tok"
    assert "tok" not in json.dumps(seen["params"])


def test_fetch_turns_network_and_json_errors_into_plain_results(monkeypatch):
    """A network error is (None, None); a non-JSON body keeps its status and gives None."""
    import requests

    def down(*a, **kw):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(requests, "get", down)
    assert il.fetch(["A|1"], "tok") == (None, None)
    monkeypatch.setattr(requests, "get", lambda *a, **kw: Resp(502, bad_json=True))
    assert il.fetch(["A|1"], "tok") == (502, None)


def test_storage_rules_that_the_database_and_the_free_cap_depend_on():
    """Insert-only SQL; retention longer than the 6-day delete policy in sql/intraday_ltp_applied_2026-12-22.sql but short enough for the free-storage cap."""
    assert "DO NOTHING" in il.INSERT_SQL and "DO UPDATE" not in il.INSERT_SQL
    assert 6 < il.RETENTION_DAYS <= 10

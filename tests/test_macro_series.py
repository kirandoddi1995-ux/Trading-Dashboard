"""macro_series: strict FRED parsing, point-in-time dates, per-series isolation (fake network, fake database, invented numbers)."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

import macro_series as ms

TODAY = date(2026, 12, 18)
START = date(2026, 12, 4)
NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)


def csv(series, *rows, head=None):
    """A FRED API answer: {"observations": [{"date", "value"}...]}; `head` replaces the whole body; "." is FRED's missing value."""
    if head is not None:
        return head if isinstance(head, bytes) else head.encode()
    return json.dumps({"observations": [{"date": d, "value": v} for d, v in rows]}).encode()


def test_parse_keeps_values_skips_empty_days_and_sets_available_at_late():
    """An empty value is a missing day; available_at is the observation date plus the series' lag, never earlier."""
    early = datetime(2026, 12, 8, tzinfo=timezone.utc)
    rows = ms.parse(csv("DEXINUS", ("2026-12-07", "83.5"), ("2026-12-08", "."), ("2026-12-09", "83.6")), "DEXINUS", START, TODAY, observed_at=early)
    assert [(r["obs_date"], r["value"]) for r in rows] == [(date(2026, 12, 7), 83.5), (date(2026, 12, 9), 83.6)]
    assert rows[0]["available_at"] == datetime(2026, 12, 17, tzinfo=timezone.utc) and rows[0]["source"] == "fred/DEXINUS" and rows[0]["observed_at"] == early
    monthly = ms.parse(csv("INDIRLTLT01STM", ("2026-07-01", "6.78")), "INDIRLTLT01STM", date(2026, 6, 1), TODAY, observed_at=datetime(2026, 9, 1, tzinfo=timezone.utc))
    assert monthly[0]["available_at"] == datetime(2026, 10, 19, tzinfo=timezone.utc)


@pytest.mark.parametrize("what, raw, message", [
    ("a list instead of an object", b"[]", "no observations"),
    ("observations not a list", b'{"observations": 5}', "no observations"),
    ("empty file", b"", "unreadable"),
    ("an error answer", b'{"error_code": 400, "error_message": "Bad Request"}', "no observations"),
    ("bad date", csv("DEXINUS", ("07/12/2026", "83")), "date"),
    ("date before the window", csv("DEXINUS", ("2026-11-01", "83")), "outside"),
    ("date in the future", csv("DEXINUS", ("2026-12-19", "83")), "outside"),
    ("date twice", csv("DEXINUS", ("2026-12-07", "83"), ("2026-12-07", "84")), "twice"),
    ("date twice, first one blank", csv("DEXINUS", ("2026-12-07", ""), ("2026-12-07", "84")), "twice"),
    ("word instead of a number", csv("DEXINUS", ("2026-12-07", "n/a")), "value"),
    ("not finite", csv("DEXINUS", ("2026-12-07", "nan")), "cannot be real"),
    ("outside the real range", csv("DEXINUS", ("2026-12-07", "8300")), "cannot be real"),
    ("record without value", b'{"observations": [{"date": "2026-12-07"}]}', "lacks"),
    ("record not an object", b'{"observations": [5]}', "lacks"),
    ("not UTF-8", b"\xff\xfe\x00", "unreadable"),
])
def test_parse_refuses_a_file_that_cannot_be_real(what, raw, message):
    """Every way a file can be wrong is a MacroError naming it."""
    with pytest.raises(ms.MacroError, match=message):
        ms.parse(raw, "DEXINUS", START, TODAY, observed_at=NOW)


def test_unknown_series_is_refused():
    """Only the three checked series are read."""
    with pytest.raises(ms.MacroError, match="unknown"):
        ms.parse(csv("X"), "X", START, TODAY, observed_at=NOW)


class Repo:
    """Records inserted rows."""

    def __init__(self):
        self.rows = []

    def connect(self):
        outer = self

        class Cur:
            rowcount = 1

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def execute(s, sql, row):
                outer.rows.append(row)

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


def fake(table):
    return lambda url: table.get(url.split("series_id=")[1].split("&")[0], (404, b""))


GOOD = {"DEXINUS": (200, csv("DEXINUS", ("2026-12-15", "83.5"))), "DCOILBRENTEU": (200, csv("DCOILBRENTEU", ("2026-12-15", "83.3"))),
        "INDIRLTLT01STM": (200, csv("INDIRLTLT01STM", ("2026-07-01", "6.78"))), "DGS10": (200, csv("DGS10", ("2026-12-15", "4.1"))),
        "SP500": (200, csv("SP500", ("2026-12-15", "6900.5"))), "DTWEXBGS": (200, csv("DTWEXBGS", ("2026-12-15", "120.4")))}


def test_run_writes_every_series_and_a_dry_run_writes_nothing():
    """Six rows stored; the dry run offers them and stores none."""
    repo = Repo()
    out = ms.run(get=fake(GOOD), repo=repo, today=TODAY, now=NOW, dry_run=False, key="abc")
    assert out["rows_offered"] == 6 and out["rows_new"] == 6 and len(repo.rows) == 6 and set(out["status"].values()) == {"ok"}
    assert ms.run(get=fake(GOOD), repo=None, today=TODAY, now=NOW, dry_run=True, key="abc")["rows_new"] == 0


def test_one_bad_series_does_not_stop_the_others_and_the_error_comes_after_the_loop():
    """A damaged Brent file is not stored, USD/INR and the yield still are, and the run raises once at the end."""
    table = dict(GOOD, DCOILBRENTEU=(200, csv("DCOILBRENTEU", ("2026-12-15", "nan"))))
    repo = Repo()
    with pytest.raises(ms.MacroError, match="DCOILBRENTEU"):
        ms.run(get=fake(table), repo=repo, today=TODAY, now=NOW, dry_run=False, key="abc")
    assert sorted(r["series_id"] for r in repo.rows) == ["DEXINUS", "DGS10", "DTWEXBGS", "INDIRLTLT01STM", "SP500"]


def test_unreachable_and_missing_series_are_reported_not_hidden():
    """A 404 is 'missing', no answer is 'unavailable'; both are in the summary and the others still run."""
    table = dict(GOOD, DEXINUS=(404, b""), DCOILBRENTEU=(None, b""))
    out = ms.run(get=fake(table), repo=None, today=TODAY, now=NOW, dry_run=True, key="abc")
    assert out["status"] == {"usd_inr": "missing", "brent_usd": "unavailable", "india_10y_yield": "ok", "us_10y_yield": "ok", "sp500": "ok", "dollar_index_broad": "ok"}


def test_days_back_sets_the_window_and_fetch_only_accepts_fred_urls():
    """The start date in the URL follows --days-back; any other URL is refused before a network call."""
    seen = []
    ms.run(get=lambda url: seen.append(url) or (404, b""), repo=None, today=TODAY, now=NOW, dry_run=True, key="abc", days_back=30)
    assert [u.split("observation_start=")[1][:10] for u in seen] == ["2026-11-18", "2026-11-18", "2026-11-01", "2026-11-18", "2026-11-18", "2026-11-18"] and all(u.endswith("&api_key=abc") for u in seen) and len(seen) == 6
    with pytest.raises(ValueError):
        ms.fetch("https://example.com/x.csv")


def test_main_validates_its_arguments(monkeypatch):
    """A real run without DATABASE_URL, or a window out of range, exits 2 before any network call."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("FRED_API_KEY", "abc123")
    monkeypatch.setattr(ms, "fetch", lambda url: pytest.fail("network used"))
    assert ms.main([]) == 2 and ms.main(["--dry-run", "--days-back", "0"]) == 2 and ms.main(["--dry-run", "--days-back", "3661"]) == 2
    monkeypatch.setenv("FRED_API_KEY", "bad key&x=1")
    assert ms.main(["--dry-run"]) == 2


def test_without_a_key_nothing_is_read_and_the_run_says_so(monkeypatch, capsys):
    """A missing FRED_API_KEY skips the load loudly (annotation plus a JSON line) instead of failing or pretending."""
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    monkeypatch.setattr(ms, "fetch", lambda url: pytest.fail("network used"))
    assert ms.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "::warning::FRED_API_KEY" in out and '"skipped": "no FRED_API_KEY"' in out


@pytest.mark.parametrize("table, code", [(GOOD, 0), (dict(GOOD, DEXINUS=(404, b"")), 1), (dict(GOOD, DEXINUS=(None, b"")), 1),
                                         (dict(GOOD, DEXINUS=(200, csv("DEXINUS", ("2026-12-15", "nan")))), 1)])
def test_main_exit_code_is_zero_only_when_every_series_loaded(monkeypatch, table, code):
    """A dry run exits 0 only if all three series are ok; missing, unreachable or damaged series exit 1 so the failure is visible."""
    monkeypatch.setenv("FRED_API_KEY", "abc123")
    monkeypatch.setattr(ms, "fetch", fake(table))
    monkeypatch.setattr(ms, "datetime", type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: NOW)}))
    assert ms.main(["--dry-run"]) == code


def test_window_edges_blank_lines_and_exact_range_limits_are_accepted():
    """Both window days count, a stray blank line is not an error, and a value exactly at the range limit is real."""
    raw = csv("DEXINUS", ("2026-12-04", "10"), ("2026-12-18", "300"))
    assert [r["value"] for r in ms.parse(raw, "DEXINUS", START, TODAY, observed_at=NOW)] == [10.0, 300.0]


def test_a_reply_that_is_not_200_is_never_parsed_even_with_a_body():
    """A 500 page with text in it is 'unavailable', not data."""
    table = dict(GOOD, DEXINUS=(500, GOOD["DEXINUS"][1]))
    assert ms.run(get=fake(table), repo=None, today=TODAY, now=NOW, dry_run=True, key="abc")["status"]["usd_inr"] == "unavailable"


def test_fetch_refuses_a_url_with_extra_parameters_and_the_insert_never_overwrites():
    """Only the exact FRED shape is fetched, and a stored day is kept as first seen."""
    with pytest.raises(ValueError):
        ms.fetch("https://api.stlouisfed.org/fred/series/observations?series_id=A&x=1&observation_start=2026-01-01&file_type=json&api_key=abc")
    with pytest.raises(ValueError):
        ms.fetch("https://api.stlouisfed.org/fred/series/observations?series_id=A&observation_start=2026-01-01&file_type=json&api_key=a&x=1")
    assert "ON CONFLICT (series_id, obs_date) DO NOTHING" in ms.INSERT_SQL


def test_fetch_turns_http_errors_and_network_failures_into_a_status_and_logs_why(monkeypatch, caplog):
    """A refusal keeps its HTTP code; a dead network gives (None, b''); both say why in the log."""
    import urllib.error
    url = "https://api.stlouisfed.org/fred/series/observations?series_id=DEXINUS&observation_start=2026-12-01&file_type=json&api_key=SECRETKEY1"

    def refuse(request, timeout):
        raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)

    monkeypatch.setattr(ms.urllib.request, "urlopen", refuse)
    with caplog.at_level("WARNING", logger="macro_series"):
        assert ms.fetch(url) == (403, b"") and "FRED answered HTTP 403" in caplog.text and "SECRETKEY1" not in caplog.text

    def dead(request, timeout):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(ms.urllib.request, "urlopen", dead)
    with caplog.at_level("WARNING", logger="macro_series"):
        assert ms.fetch(url) == (None, b"") and "unreachable" in caplog.text and "SECRETKEY1" not in caplog.text


def test_a_body_with_a_stray_invalid_byte_is_refused_not_repaired():
    """Undecodable bytes are never dropped to make the file parse."""
    with pytest.raises(ms.MacroError, match="unreadable"):
        ms.parse(b'{"observations": []}\xff', "DEXINUS", START, TODAY, observed_at=NOW)


def test_a_revised_value_found_late_is_not_backdated():
    """A value first seen long after its date is available from when it was seen, never from the old lag date."""
    row = ms.parse(csv("DEXINUS", ("2026-12-01", "83.5")), "DEXINUS", START - timedelta(days=10), TODAY, observed_at=NOW)[0]
    assert row["available_at"] == NOW


def test_the_monthly_yield_window_starts_on_the_first_of_its_month():
    """FRED dates a monthly value the 1st, so the default 240-day window must not start mid-month and reject April 1."""
    table = dict(GOOD, INDIRLTLT01STM=(200, csv("INDIRLTLT01STM", ("2026-04-01", "6.9"), ("2026-07-01", "6.78"))))
    out = ms.run(get=fake(table), repo=None, today=TODAY, now=NOW, dry_run=True, key="abc")
    assert out["status"]["india_10y_yield"] == "ok" and out["rows_offered"] == 7

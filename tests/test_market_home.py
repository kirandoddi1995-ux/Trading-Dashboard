import math

import pandas as pd
import pytest

import market_home as mh


def _payload():
    """Payload."""
    return {"data": {"NSE_INDEX:Nifty 50": {"last_price": 25000.0, "cp": 24900.0, "instrument_token": "NSE_INDEX|Nifty 50"},
                     "NSE_INDEX:Nifty Bank": {"last_price": float("nan"), "cp": 1.0},
                     "BSE_INDEX:SENSEX": {"last_price": 82000.0},
                     "NSE_INDEX:India VIX": {"last_price": 0.0, "cp": 14.0}}}


def test_parse_ltp_handles_good_bad_and_missing():
    """Test parse ltp handles good bad and missing."""
    out = mh.parse_ltp(_payload())
    assert out["NIFTY 50"] == {"last": 25000.0, "prev_close": 24900.0, "change_pct": 0.4}
    assert out["BANKNIFTY"] == {"unavailable": "no usable price"}            # NaN price
    assert out["SENSEX"]["change_pct"] is None and out["SENSEX"]["last"] == 82000.0   # no previous close
    assert out["India VIX"] == {"unavailable": "no usable price"}            # zero price


@pytest.mark.parametrize("payload", [None, [], {}, {"data": None}, {"data": []}, {"data": {"x": 1}}])
def test_parse_ltp_never_raises_on_junk(payload):
    """Test parse ltp never raises on junk."""
    assert all("unavailable" in v for v in mh.parse_ltp(payload).values())


class _Resp:
    """Resp."""
    def __init__(self, status=200, body=None, bad_json=False):
        """Init."""
        self.status_code, self._body, self._bad = status, body, bad_json

    def json(self):
        """Json."""
        if self._bad:
            raise ValueError("bad")
        return self._body


class _Session:
    """Session."""
    def __init__(self, resp=None, exc=None):
        """Init."""
        self.resp, self.exc, self.calls = resp, exc, []

    def get(self, url, **kw):
        """Get."""
        self.calls.append((url, kw))
        if self.exc:
            raise self.exc
        return self.resp


def test_fetch_ok_sends_token_only_in_header():
    """Test fetch ok sends token only in header."""
    s = _Session(_Resp(200, _payload()))
    out = mh.fetch_index_strip("SECRET", session=s, now=100.0)
    assert out["quotes"]["NIFTY 50"]["last"] == 25000.0 and out["read_at"] == 100.0
    url, kw = s.calls[0]
    assert "SECRET" not in url and "SECRET" not in str(kw["params"]) and kw["headers"]["Authorization"] == "Bearer SECRET"
    assert kw["allow_redirects"] is False


@pytest.mark.parametrize("session,code", [
    (_Session(_Resp(401)), "AUTH_REQUIRED"), (_Session(_Resp(403)), "AUTH_REQUIRED"), (_Session(_Resp(500)), "HTTP_500"),
    (_Session(_Resp(200, bad_json=True)), "BAD_JSON"), (_Session(exc=TimeoutError("SECRET url")), "TimeoutError")])
def test_fetch_failures_are_coded_and_leak_nothing(session, code):
    """Test fetch failures are coded and leak nothing."""
    out = mh.fetch_index_strip("SECRET", session=session, now=1.0)
    assert out == {"read_at": 1.0, "error": code}


@pytest.mark.parametrize("token", ["", "   ", None, 5])
def test_fetch_without_token_makes_no_request(token):
    """Test fetch without token makes no request."""
    s = _Session(_Resp(200, _payload()))
    assert mh.fetch_index_strip(token, session=s, now=1.0)["error"] == "NO_TOKEN" and not s.calls


def test_is_stale():
    """Test is stale."""
    assert not mh.is_stale(100.0, now=130.0) and mh.is_stale(100.0, now=130.1)
    assert mh.is_stale(None) and mh.is_stale("x")
    assert mh.is_stale(float("nan"), now=1.0) and mh.is_stale(float("inf"), now=1.0) and mh.is_stale(True, now=1.0)


def _row(sym="A", score=50.0, entry=100.0, stop=95.0, target=110.0):
    """Row."""
    return {"trading_symbol": sym, "score": score, "entry": entry, "stop": stop, "target": target}


def test_clean_candidates_levels_and_flags():
    """Test clean candidates levels and flags."""
    rows = [_row("OK"), _row("WIDE", stop=60.0, target=150.0), _row("BADORDER", stop=105.0), _row("EQ", target=100.0),
            _row("NAN", entry=float("nan")), _row("NEG", stop=-1.0), _row("", "x"), _row("STR", entry="100"),
            {"trading_symbol": "MISSING"}, _row("BOOL", entry=True)]
    kept, dropped = mh.clean_candidates(rows)
    assert [r["symbol"] for r in kept] == ["OK", "WIDE"] and dropped == 8
    ok, wide = kept
    assert ok["risk_pct"] == 5.0 and ok["reward_risk"] == 2.0 and ok["note"] == ""
    assert wide["risk_pct"] == 40.0 and wide["note"] == "wide stop"
    assert mh.clean_candidates([]) == ([], 0)


def test_clean_candidates_zero_risk_and_zero_stop_are_dropped():
    """Stop equal to entry (zero risk, would divide by zero) and a stop of exactly zero are dropped, not shown."""
    kept, dropped = mh.clean_candidates([_row("ZR", stop=100.0), _row("Z0", stop=0.0), _row("OK")])
    assert [r["symbol"] for r in kept] == ["OK"] and dropped == 2


def test_parse_ltp_rejects_bool_price_and_nonpositive_previous_close():
    """A True price is not a price; a zero or negative previous close gives no change figure but keeps the price."""
    out = mh.parse_ltp({"data": {"NSE_INDEX:Nifty 50": {"last_price": True, "cp": 1.0}, "NSE_INDEX:Nifty Bank": {"last_price": 5.0, "cp": 0.0},
                                 "BSE_INDEX:SENSEX": {"last_price": 5.0, "cp": -3.0}}})
    assert out["NIFTY 50"] == {"unavailable": "no usable price"}
    assert out["BANKNIFTY"] == {"last": 5.0, "prev_close": None, "change_pct": None} and out["SENSEX"]["prev_close"] is None


def test_candidate_sql_takes_only_passing_rows_of_the_latest_date():
    """The SQL keeps stage2_pass rows (not their negation) of the newest as_of_date only."""
    sql = " ".join(mh.CANDIDATE_SQL.split())
    assert "scan_run_id' IS NOT DISTINCT FROM %s::text AND stage2_pass" in sql and "NOT stage2_pass" not in sql and "ORDER BY score DESC" in sql
    assert "as_of_date = %s" in sql and "ORDER BY observed_at DESC LIMIT 1" in " ".join(mh.LATEST_RUN_SQL.split())


def test_clean_candidates_nonfinite_score_becomes_none():
    """Test clean candidates nonfinite score becomes none."""
    kept, _ = mh.clean_candidates([_row(score=float("inf"))])
    assert kept[0]["score"] is None


def test_top_n_orders_and_limits():
    """Test top n orders and limits."""
    rows = [{"symbol": "B", "score": 10, "reward_risk": 3.0}, {"symbol": "A", "score": 10, "reward_risk": 1.0},
            {"symbol": "C", "score": None, "reward_risk": 9.0}, {"symbol": "D", "score": 70, "reward_risk": 2.0}]
    assert [r["symbol"] for r in mh.top_n(rows, 3)] == ["D", "A", "B"]       # ties by symbol, None last
    assert [r["symbol"] for r in mh.top_n(rows, 2, by="reward_risk")] == ["C", "B"]
    nan_first = [{"symbol": "N", "score": float("nan")}, {"symbol": "I", "score": float("inf")}, {"symbol": "R", "score": 1.0}]
    assert [r["symbol"] for r in mh.top_n(nan_first, 3)] == ["R", "I", "N"]   # non-finite scores go last, in symbol order
    assert mh.top_n(rows, 0) == [] and mh.top_n(rows, -3) == [] and len(mh.top_n(rows, 99)) == 4
    with pytest.raises(ValueError):
        mh.top_n(rows, 1, by="x")
    assert rows[0] == {"symbol": "B", "score": 10, "reward_risk": 3.0}       # input not mutated


class _Cur:
    """A cursor serving fixed rows under fixed column names."""

    def __init__(self, names, rows):
        """Keep the column names and rows."""
        self.description = [(n,) for n in names]
        self.rows = rows

    def fetchall(self):
        """The rows."""
        return self.rows


class _Conn:
    """A connection that answers the latest-run query and the candidate query, recording every statement."""

    def __init__(self, latest, rows):
        """Keep the latest-run row(s) and the candidate rows."""
        self.latest, self.rows, self.sql = latest, rows, []

    def __enter__(self):
        """Context entry."""
        return self

    def __exit__(self, *a):
        """Context exit."""
        return False

    def execute(self, sql, params=None):
        """Record the statement; serve the right rows for it."""
        self.sql.append((sql, params))
        if sql == mh.LATEST_RUN_SQL:
            return _Cur(("as_of_date", "run"), self.latest)
        return _Cur(("trading_symbol", "score", "entry", "stop", "target"), self.rows)


class _Repo:
    """A repository stand-in."""

    def __init__(self, rows, latest=(("2026-12-21", "run-1"),)):
        """Keep the rows and the latest-run answer."""
        self.conn, self.checked = _Conn(list(latest), rows), False

    def ensure_schema(self):
        """Record the schema check."""
        self.checked = True

    def connect(self):
        """The connection."""
        return self.conn


def test_read_candidates_read_only_latest_run_and_date():
    """Read-only transaction first; the run named by the newest observation, not the whole date, selects the rows; bad levels are dropped and counted."""
    repo = _Repo([("A", 60.0, 100.0, 95.0, 110.0), ("B", 50.0, 100.0, 120.0, 130.0)])
    rows, dropped, date = mh.read_candidates(repo)
    assert repo.checked and repo.conn.sql[0][0] == "SET TRANSACTION READ ONLY"
    assert repo.conn.sql[1] == (mh.LATEST_RUN_SQL, (mh.STAGE2_VERSION,))
    assert repo.conn.sql[2] == (mh.CANDIDATE_SQL, (mh.STAGE2_VERSION, "2026-12-21", "run-1"))
    assert [r["symbol"] for r in rows] == ["A"] and dropped == 1 and date == "2026-12-21"


def test_read_candidates_keeps_the_date_when_nothing_passed():
    """A latest run with no passing rows still returns its date; no stored run at all returns None."""
    assert mh.read_candidates(_Repo([])) == ([], 0, "2026-12-21")
    assert mh.read_candidates(_Repo([], latest=())) == ([], 0, None)


def test_candidate_sql_selects_no_outcome_columns():
    """Test candidate sql selects no outcome columns."""
    for banned in ("outcome", "gross_return", "net_return", "excess_return", "prediction_targets"):
        assert banned not in mh.CANDIDATE_SQL and banned not in mh.LATEST_RUN_SQL


def test_quality_filter_requires_every_rule_and_rejects_gaps():
    """Test quality filter requires every rule and rejects gaps."""
    base = {"roce": 20.0, "debt_to_equity": 0.2, "revenue_growth": 5.0, "profit_growth": 8.0, "cash_conversion_cfo_to_profit": 1.2}
    table = pd.DataFrame({"PASS": base, "LOWROCE": {**base, "roce": 14.99}, "DEBT": {**base, "debt_to_equity": 0.51},
                          "EDGE": {**base, "roce": 15.0, "debt_to_equity": 0.5, "cash_conversion_cfo_to_profit": 1.0},
                          "FLAT": {**base, "revenue_growth": 0.0}, "GAP": {**base, "profit_growth": None},
                          "NAN": {**base, "roce": float("nan")}, "INF": {**base, "roce": math.inf}, "NOCASH": {**base, "cash_conversion_cfo_to_profit": 0.99}}).T
    assert sorted(mh.quality_filter(table).index) == ["EDGE", "PASS"]


def test_quality_filter_missing_column_and_empty():
    """Test quality filter missing column and empty."""
    assert len(mh.quality_filter(pd.DataFrame({"roce": [20.0]}))) == 0
    assert len(mh.quality_filter(pd.DataFrame())) == 0 and len(mh.quality_filter(None)) == 0


def test_huge_integer_price_is_unavailable_not_a_crash():
    """A JSON integer too large for a float must not raise: that index shows no price and the others still parse."""
    out = mh.parse_ltp({"data": {"NSE_INDEX:Nifty 50": {"last_price": 10 ** 400, "cp": 1.0}, "NSE_INDEX:Nifty Bank": {"last_price": 5.0}}})
    assert out["NIFTY 50"] == {"unavailable": "no usable price"} and out["BANKNIFTY"]["last"] == 5.0
    assert mh.clean_candidates([_row(entry=10 ** 400)]) == ([], 1)


def test_scores_are_rounded_only_after_selection():
    """Two scores that round to the same value keep their true order for selection; rounding is for display only."""
    kept, _ = mh.clean_candidates([_row("A", score=70.03), _row("Z", score=70.04)])
    assert [r["symbol"] for r in mh.top_n(kept, 1)] == ["Z"]
    shown = mh.rounded(mh.top_n(kept, 2))
    assert [r["score"] for r in shown] == [70.0, 70.0] and kept[0]["score"] == 70.03
    assert mh.rounded([{"symbol": "N", "score": None}])[0]["score"] is None


class _Clock:
    """A settable monotonic clock."""

    def __init__(self):
        """Start at 100 seconds."""
        self.t = 100.0

    def __call__(self):
        """The time."""
        return self.t


def test_strip_cache_enforces_a_minimum_gap_and_renews_on_a_new_token(monkeypatch):
    """Reads inside the gap return the kept value (errors too); the gap is 4 s in session and 300 s outside; a new token reads at once."""
    calls = []
    monkeypatch.setattr(mh, "fetch_index_strip", lambda token: calls.append(token) or {"read_at": float(len(calls)), "error": "X"})
    clock = _Clock()
    cache = mh.StripCache(clock)
    assert cache.get("T", in_session=True)["read_at"] == 1.0
    clock.t = 103.99
    assert cache.get("T", in_session=True)["read_at"] == 1.0 and len(calls) == 1          # 3.99 s: kept, even though it is an error
    clock.t = 104.0
    assert cache.get("T", in_session=True)["read_at"] == 2.0 and len(calls) == 2           # 4.0 s: a fresh read
    clock.t = 150.0
    assert cache.get("T", in_session=False)["read_at"] == 2.0 and len(calls) == 2          # outside the session the gap is 300 s
    clock.t = 404.0
    assert cache.get("T", in_session=False)["read_at"] == 3.0
    assert cache.get("T2", in_session=False)["read_at"] == 4.0 and calls[-1] == "T2"       # renewed token: no wait
    assert "T2" not in repr(vars(cache))                                                    # the token itself is never kept


def test_rounding_keeps_one_decimal():
    """A score of 70.06 displays as 70.1, not 70."""
    assert mh.rounded([{"symbol": "A", "score": 70.06}])[0]["score"] == 70.1


def test_strip_gap_counts_from_the_end_of_the_read(monkeypatch):
    """A slow read (3 s) does not use up the gap: the next caller 2 s after it ends still gets the kept value."""
    clock = _Clock()
    calls = []

    def slow(token):
        """A read that takes 3 seconds."""
        clock.t += 3.0
        calls.append(1)
        return {"read_at": 1.0, "quotes": {}}
    monkeypatch.setattr(mh, "fetch_index_strip", slow)
    cache = mh.StripCache(clock)
    cache.get("T", in_session=True)
    clock.t += 2.0
    cache.get("T", in_session=True)
    assert len(calls) == 1


def test_the_strip_reads_any_named_keys():
    """Asked for one stock by name: one request for that key only, answered under that name."""
    s = _Session(_Resp(200, {"data": {"NSE_EQ:AAA": {"last_price": 105.0, "cp": 100.0, "instrument_token": "NSE_EQ|INE1"}}}))
    out = mh.fetch_index_strip("T", session=s, now=1.0, keys={"AAA": "NSE_EQ|INE1"})
    assert out["quotes"] == {"AAA": {"last": 105.0, "prev_close": 100.0, "change_pct": 5.0}} and s.calls[0][1]["params"] == {"instrument_key": "NSE_EQ|INE1"}


def test_a_candidate_keeps_its_key_and_a_missing_one_is_blank():
    """The instrument key travels with the row; None becomes an empty string."""
    kept, _ = mh.clean_candidates([{**_row("A"), "instrument_key": "NSE_EQ|INE1"}, {**_row("B"), "instrument_key": None}, _row("C")])
    assert [r["key"] for r in kept] == ["NSE_EQ|INE1", "", ""]

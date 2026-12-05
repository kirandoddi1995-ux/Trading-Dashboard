"""daily_candles.py: guarded copies of the app's daily-candle fetch (see its docstring).

Drift guard: each copied definition must match its original (code, docstrings aside) wherever the
original exists; app.py exists on every branch, the Stage-2 modules only on main. Behaviour tests
below run everywhere, so the copy is tested on the `release` branch too.
"""
from __future__ import annotations

import ast
import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest

import daily_candles as dc

ROOT = Path(__file__).resolve().parents[1]
ORIGINALS = {
    "app.py": ("normalize_market_timestamp_series", "_history_to_dataframe"),
    # the collector's fetch parses with the engine's copy: pinned directly, not only through the engine's parity
    "equity_stage2_engine.py": ("normalize_market_timestamp_series", "_history_to_dataframe"),
    "equity_stage2_collector.py": ("UPSTOX_API", "NIFTY_KEY", "HistoryUnavailable", "fetch_daily_candles"),
    "stage2_rule_replay.py": ("daily_index",),
}


def _definitions(path: Path) -> dict[str, str]:
    """Top-level function/class/constant name -> AST dump without docstrings."""
    found: dict[str, str] = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
            found[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = ast.dump(node)
    return found


@pytest.mark.parametrize("original", sorted(ORIGINALS))
def test_each_copy_matches_its_original(original):
    """A change to either side fails here until both match again."""
    path = ROOT / original
    if not path.exists():
        pytest.skip(f"{original} is not on this branch")
    mine, theirs = _definitions(ROOT / "daily_candles.py"), _definitions(path)
    for name in ORIGINALS[original]:
        assert name in theirs, f"{name} is no longer defined in {original}"
        assert mine[name] == theirs[name], f"daily_candles.{name} differs from {original}"


def test_constants_hold_their_values_where_the_collector_is_absent():
    """On `release` the parity test above cannot pin these; the page's NIFTY calendar reads this key."""
    assert (dc.UPSTOX_API, dc.NIFTY_KEY) == ("https://api.upstox.com", "NSE_INDEX|Nifty 50")


def test_the_copies_are_all_the_module_defines():
    """Nothing un-guarded hides in the module (LOGGER is the copied normalizer's logger)."""
    copied = {name for names in ORIGINALS.values() for name in names}
    assert set(_definitions(ROOT / "daily_candles.py")) == copied | {"LOGGER"}


def test_imports_nothing_from_the_repo():
    """The point of the module: it loads on a branch without the Stage-2 modules."""
    roots = set()
    for node in ast.walk(ast.parse((ROOT / "daily_candles.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            roots.add((node.module or "").split(".")[0])
    assert roots - set(sys.stdlib_module_names) == {"numpy", "pandas"}


class _Response:
    def __init__(self, status: int, payload=None, bad_json: bool = False):
        self.status_code, self._payload, self._bad = status, payload, bad_json

    def json(self):
        """The body, or a parse failure."""
        if self._bad:
            raise ValueError("not json")
        return self._payload


class _Client:
    def __init__(self, response: _Response):
        self.response, self.calls = response, []

    def get(self, url, headers, timeout):
        """Record the request; answer with the fixed response."""
        self.calls.append((url, headers, timeout))
        return self.response


CANDLES = [["2027-01-05T00:00:00+05:30", 10, 11, 9, 10.5, 100, 0],
           ["2027-01-04T00:00:00+05:30", 9, 10, 8, 9.5, 50, 0]]


def test_fetch_requests_the_app_url_and_parses_oldest_first():
    """Request range is at least 30 days; bars come back naive and sorted."""
    client = _Client(_Response(200, {"status": "success", "data": {"candles": CANDLES}}))
    frame = dc.fetch_daily_candles(client, "tok", "NSE_EQ|A B", 5, today=dt.date(2027, 1, 6))
    url, headers, timeout = client.calls[0]
    assert url == ("https://api.upstox.com/v3/historical-candle/NSE_EQ%7CA%20B/days/1/2027-01-06/2026-12-07")
    assert headers == {"Accept": "application/json", "Authorization": "Bearer tok"} and timeout == (5, 25)
    assert list(frame.index) == [pd.Timestamp("2027-01-04"), pd.Timestamp("2027-01-05")]
    assert list(frame.columns) == ["Open", "High", "Low", "Close", "Volume", "OI"]
    assert dc.fetch_daily_candles(client, "tok", "K", 400, today=dt.date(2027, 1, 6)) is not None
    assert client.calls[1][0].endswith("/2027-01-06/2025-12-02")


@pytest.mark.parametrize(("response", "error", "text"), [
    (_Response(401), PermissionError, "rejected"),
    (_Response(403), PermissionError, "rejected"),
    (_Response(500), dc.HistoryUnavailable, "HTTP 500"),
    (_Response(404), dc.HistoryUnavailable, "HTTP 404"),
    (_Response(204, {"data": {"candles": []}}), dc.HistoryUnavailable, "HTTP 204"),
    (_Response(200, bad_json=True), dc.HistoryUnavailable, "non-JSON"),
    (_Response(200, ["x"]), dc.HistoryUnavailable, "error body"),
    (_Response(200, {"status": "error"}), dc.HistoryUnavailable, "error body"),
    (_Response(200, {"status": "success", "data": []}), dc.HistoryUnavailable, "no candle list"),
    (_Response(200, {"data": {"candles": "x"}}), dc.HistoryUnavailable, "no candle list"),
])
def test_fetch_failures_raise_instead_of_an_empty_frame(response, error, text):
    """A rejected token, an HTTP error or an odd 200 body is a failure, never 'no bars'."""
    with pytest.raises(error, match=text):
        dc.fetch_daily_candles(_Client(response), "t", "K", 40, today=dt.date(2027, 1, 6))


def test_fetch_keeps_a_well_formed_empty_answer_and_drops_bad_bars():
    """No candles = empty frame; a bar with high below its close is dropped (the app's check)."""
    empty = dc.fetch_daily_candles(_Client(_Response(200, {"data": {"candles": []}})), "t", "K", 40,
                                   today=dt.date(2027, 1, 6))
    assert empty.empty and list(empty.columns) == ["Open", "High", "Low", "Close", "Volume", "OI"]
    bad = [["2027-01-05T00:00:00+05:30", 10, 10, 9, 10.5, 100], CANDLES[1], ["short"]]
    frame = dc.fetch_daily_candles(_Client(_Response(200, {"data": {"candles": bad}})), "t", "K", 40,
                                   today=dt.date(2027, 1, 6))
    assert list(frame.index) == [pd.Timestamp("2027-01-04")] and frame["OI"].tolist() == [0]
    naive = dc.fetch_daily_candles(_Client(_Response(200, {"data": {"candles": [["2027-01-04", 9, 10, 8, 9.5, 5]]}})),
                                   "t", "K", 40, today=dt.date(2027, 1, 6))
    assert list(naive.index) == [pd.Timestamp("2027-01-04")] and naive["OI"].isna().all()


def test_daily_index_converts_aware_stamps_to_ist_dates_and_keeps_the_last_duplicate():
    """18:45 UTC is the next IST day; one row per day, oldest first."""
    index = pd.DatetimeIndex(["2027-01-05 18:45", "2027-01-04 03:00", "2027-01-04 05:00"], tz="UTC")
    out = dc.daily_index(pd.DataFrame({"Close": [3.0, 1.0, 2.0]}, index=index))
    assert list(out.index) == [pd.Timestamp("2027-01-04"), pd.Timestamp("2027-01-06")]
    assert out["Close"].tolist() == [2.0, 3.0]
    naive = dc.daily_index(pd.DataFrame({"Close": [1.0]}, index=pd.DatetimeIndex(["2027-01-04 15:30"])))
    assert list(naive.index) == [pd.Timestamp("2027-01-04")]


def test_daily_index_keeps_the_last_received_row_of_a_day_whatever_the_input_order():
    """Two stamps per day, days shuffled (60 days: numpy's default sort would reorder equal days): the row
    received last for each day is kept."""
    import numpy as np
    days = np.random.default_rng(7).permutation(60)
    stamps, closes = [], []
    for d in days:
        base = pd.Timestamp("2027-01-01") + pd.Timedelta(days=int(d))
        stamps += [base + pd.Timedelta(hours=3), base + pd.Timedelta(hours=9)]
        closes += [1.0, 2.0]
    out = dc.daily_index(pd.DataFrame({"Close": closes}, index=pd.DatetimeIndex(stamps)))
    assert len(out) == 60 and out.index.is_monotonic_increasing and (out["Close"] == 2.0).all()

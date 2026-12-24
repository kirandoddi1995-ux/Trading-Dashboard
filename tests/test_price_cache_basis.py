"""The main app's price cache after a bonus or a split: prices of two bases never stand side by side."""
import datetime as dt
import sqlite3
from types import SimpleNamespace

import pandas as pd
import pytest

from tests.test_history_freshness import functions

KEY, NOW = "NSE_EQ|TEST", dt.datetime(2026, 10, 7, 8, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
SESSIONS = pd.bdate_range("2026-04-01", "2026-10-06")


class Clock(dt.datetime):
    """A fixed morning."""

    @classmethod
    def now(cls, zone=None):
        """That morning."""
        return NOW.astimezone(zone) if zone else NOW.replace(tzinfo=None)


class FixedPandas:
    """pandas, whose clock shows that morning."""

    def __getattr__(self, name):
        """Everything else is pandas itself."""
        return getattr(pd, name)

    @staticmethod
    def Timestamp(value):
        """A time stamp."""
        return pd.Timestamp(value)


FixedPandas.Timestamp.now = lambda: pd.Timestamp(NOW.replace(tzinfo=None))


def bars(days, scale=1.0, last=None):
    """Flat prices of 100 at that scale; `last` replaces the newest close."""
    close = pd.Series(100.0 * scale, index=days)
    if last is not None:
        close.iloc[-1] = last
    return pd.DataFrame({name: close for name in ("Open", "High", "Low", "Close")} | {"Volume": 1000.0, "OI": 0.0})


@pytest.fixture
def cache(tmp_path):
    """(the app's cache functions, the database's path)."""
    path = tmp_path / "cache.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE candles(instrument_key TEXT, dt TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, oi REAL, PRIMARY KEY(instrument_key,dt))")
        conn.execute("CREATE TABLE sync_meta(instrument_key TEXT PRIMARY KEY, last_sync_date TEXT)")
    scope = functions("_expected_latest_completed_session_date", "_previous_weekday", "_stored_on_old_basis", "_serialize_history", "_read_cached_history", "_cache_last_sync_date", "get_cached_history",
                      datetime=SimpleNamespace(datetime=Clock, timedelta=dt.timedelta, time=dt.time), _cache_connect=lambda name: sqlite3.connect(name),
                      normalize_market_timestamp_series=lambda s: s, pd=FixedPandas())
    return scope, path


def refresh(cache, provider, days=170):
    """(the history the app gets, how many days it asked the provider for each time)."""
    scope, path = cache
    asked = []

    def fetch(_key, _token, days):
        """The provider's bars of that many days."""
        asked.append(days)
        return provider[provider.index >= pd.Timestamp(NOW.date()) - pd.Timedelta(days=days)]
    return scope["get_cached_history"](KEY, "SYNTHETIC", days=days, fetch_fn=fetch, db_path=path), asked


def test_a_bonus_reads_the_whole_history_again(cache):
    """One for one: the provider halves every old price. A short refresh alone would leave a false crash of a half."""
    scope, path = cache
    scope["_serialize_history"](KEY, bars(SESSIONS[:-1]), path)
    scope["_serialize_history"]("NSE_EQ|OTHER", bars(SESSIONS[:-1]), path)
    got, asked = refresh(cache, bars(SESSIONS, scale=0.5))
    assert asked == [7, 170] and set(got["Close"]) == {50.0} and got.index[-1] == SESSIONS[-1] and len(got) > 100
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*), min(close) FROM candles WHERE instrument_key = 'NSE_EQ|OTHER'").fetchone() == (len(SESSIONS) - 1, 100.0)


def test_an_ordinary_day_keeps_the_short_refresh(cache):
    """The same basis: one small request and every older bar kept, also when the newest stored bar was still running."""
    scope, path = cache
    scope["_serialize_history"](KEY, bars(SESSIONS[:-1], last=70.0), path)
    got, asked = refresh(cache, bars(SESSIONS))
    assert asked == [7] and set(got["Close"]) == {100.0} and len(got) > 100


def test_one_corrected_price_is_no_new_basis(cache):
    """Most of the common days must differ by more than 1%."""
    scope, path = cache
    scope["_serialize_history"](KEY, bars(SESSIONS), path)
    fixed = bars(SESSIONS[-5:])
    fixed.iloc[1, :4] = 97.0
    scope["_serialize_history"](KEY, fixed, path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM candles").fetchone()[0] == len(SESSIONS)


def test_when_the_whole_history_cannot_be_read_the_old_basis_is_still_gone(cache):
    """A short history is shown short; the next call asks for the rest."""
    scope, path = cache
    scope["_serialize_history"](KEY, bars(SESSIONS[:-1]), path)
    halved = bars(SESSIONS, scale=0.5)
    answers = [halved.iloc[-5:], halved.iloc[:0]]
    got = scope["get_cached_history"](KEY, "SYNTHETIC", days=170, fetch_fn=lambda *_a, **_k: answers.pop(0), db_path=path)
    assert set(got["Close"]) == {50.0} and len(got) == 5
    got, asked = refresh(cache, halved)
    assert asked == [170] and len(got) > 100


def test_a_bar_that_was_still_running_does_not_count(cache):
    """The newest stored close can be an unfinished session's: alone it says nothing about the basis."""
    scope, path = cache
    scope["_serialize_history"](KEY, bars(SESSIONS, last=70.0), path)
    scope["_serialize_history"](KEY, bars(SESSIONS[-1:]), path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*), min(close) FROM candles").fetchone() == (len(SESSIONS), 100.0)

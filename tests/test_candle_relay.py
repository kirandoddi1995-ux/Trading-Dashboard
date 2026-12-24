"""The second way to a candle after a 429 (invented answers, no network, no database)."""
import re
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import candle_relay as relay

URL = "https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINE263A01024/days/1/2026-12-24/2026-12-10"
ROOT = Path(__file__).resolve().parents[1]


def reader(monkeypatch, first, row=(200, '{"data": 1}')):
    """(client, what the database was asked) with the provider answering `first` and the database `row` (an exception is raised)."""
    asked, opened, checked = [], [], []

    @contextmanager
    def connect():
        """One connection whose only statement is noted."""
        opened.append(1)
        def execute(sql, args=()):
            """The relay's row, or its failure."""
            if sql.startswith("SET LOCAL statement_timeout"):
                return None
            asked.append((sql, args))
            if isinstance(row, Exception):
                raise row
            return SimpleNamespace(fetchone=lambda: row)
        yield SimpleNamespace(execute=execute)
    monkeypatch.setattr(requests, "get", lambda url, **kw: SimpleNamespace(status_code=first, text="first"))
    client = relay.Candles(SimpleNamespace(connect=connect, ensure_schema=lambda: checked.append(1)))
    client.opened, client.checked = opened, checked
    return client, asked


def test_a_429_is_read_through_the_database_without_the_token(monkeypatch):
    """The path alone goes to the database; its 200 is the answer."""
    client, asked = reader(monkeypatch, 429)
    answer = client.get(URL, headers={"Authorization": "Bearer secret"}, timeout=5)
    assert answer.status_code == 200 and answer.json() == {"data": 1}
    assert [a[1] for a in asked] == [("NSE_EQ%7CINE263A01024/days/1/2026-12-24/2026-12-10",)] and "secret" not in str(asked) and client.checked == [1]


@pytest.mark.parametrize("first", [200, 401, 403, 500])
def test_no_other_answer_is_repeated(monkeypatch, first):
    """A good answer, a rejected token and a provider fault stay as they are."""
    client, asked = reader(monkeypatch, first)
    assert client.get(URL).status_code == first and asked == []


def test_only_the_candle_address_is_relayed(monkeypatch):
    """A 429 of another endpoint is not sent to the database."""
    client, asked = reader(monkeypatch, 429)
    assert client.get("https://api.upstox.com/v2/user/profile").status_code == 429 and asked == client.opened == []


@pytest.mark.parametrize("row", [(429, "x"), (500, ""), (None, None), None, RuntimeError("function does not exist")])
def test_a_relay_that_cannot_help_leaves_the_first_answer(monkeypatch, row):
    """Refused there too, empty, missing function: still the 429, so the page says why."""
    client, asked = reader(monkeypatch, 429, row)
    assert client.get(URL).status_code == 429 and len(asked) == 1


def test_a_body_that_is_not_json_is_an_error_like_the_providers(monkeypatch):
    """The readers catch ValueError and say the body is not JSON."""
    client, _ = reader(monkeypatch, 429, (200, "<html>"))
    with pytest.raises(ValueError):
        client.get(URL).json()


def test_without_a_database_the_plain_client_is_used():
    """No URL: requests itself."""
    relay.client.cache_clear()
    assert relay.client("") is requests


@pytest.mark.parametrize("path, allowed", [
    ("NSE_EQ%7CINE263A01024/days/1/2026-12-24/2026-12-10", True), ("NSE_EQ%7CINE263A01024/minutes/1/2026-12-24/2026-12-24", True), ("intraday/NSE_EQ%7CINE263A01024/minutes/1", True), ("NSE_INDEX%7CNifty%2050/days/1/2026-12-24/2022-11-15", True),
    ("NSE_INDEX%7CNifty%2050/minutes/1/2026-12-24/2026-12-24", False), ("intraday/NSE_INDEX%7CNifty%2050/minutes/1", False), ("../../v2/user/profile", False), ("NSE_EQ%7CINE263A01024/days/1/2026-12-24/2026-12-10?x=1", False), ("NSE_EQ%7CINE263A01024/days/1/2026-12-24/2026-12-10/..", False)])
def test_the_databases_own_pattern_lets_only_candles_through(path, allowed):
    """The pattern in the SQL file: stocks' days and minutes, indexes' days; no index minutes, no other address."""
    pattern = re.search(r"p_path !~ '(.+?)' THEN", (ROOT / "sql/candle_relay.sql").read_text(encoding="utf-8")).group(1)
    assert bool(re.search(pattern, path)) is allowed

"""The list of moves on invented quotes: parts, what is on file and since when, the usual day, order and count, sectors, and the page in and out of the session."""
import datetime as dt
import math

import pandas as pd
import pytest

import intraday_view as iv
import movers as mv
import stock_ranges
from tests.test_market_home_page import run_page

DAY = dt.date(2026, 12, 28)
BEFORE = dt.date(2026, 12, 24)


def quote(last, change, *, day=DAY, volume=1000):
    """A full quote whose price moved by `change` rupees since the last close."""
    at = dt.datetime.combine(day, dt.time(11, 0), iv.IST)
    return {"last_trade_time": str(int(at.timestamp() * 1000)), "last_price": last, "average_price": last, "volume": volume, "net_change": change, "ohlc": {"open": last, "high": last, "low": last}}


def test_the_quotes_are_asked_in_parts():
    """Two requests for 501 stocks, the first time kept; one failed part fails all."""
    asked = []

    def fetch(part):
        """Count the stocks."""
        asked.append(len(part))
        return {"read_at": float(len(asked)), "quotes": dict.fromkeys(part, {})}
    out = mv.quotes(fetch, {f"S{n:03}": "k" for n in range(501)})
    assert asked == [500, 1] and out["read_at"] == 1.0 and len(out["quotes"]) == 501
    assert mv.quotes(lambda part: {"read_at": 1.0, "error": "DOWN"} if len(part) == 1 else fetch(part), {f"S{n:03}": "k" for n in range(501)}) == {"read_at": 1.0, "error": "DOWN"}


def test_only_what_came_after_the_last_close_is_on_file():
    """A filing before 15:30 of the last session was known at its close; each saying once; dates of today only."""
    filed = [{"symbol": "AAA", "trade_date": DAY, "detail": {"at": "08:00", "what": "won an order"}}, {"symbol": "AAA", "trade_date": BEFORE, "detail": {"at": "18:00", "what": "won an order"}},
             {"symbol": "BBB", "trade_date": BEFORE, "detail": {"at": "11:00", "what": "auditor left"}}, {"symbol": "CCC", "trade_date": BEFORE, "detail": {"at": "15:30", "what": "a new plant"}}, {"symbol": "DDD", "trade_date": DAY, "detail": None}]
    dates = {"ex_date": {"AAA": [["2026-12-28", "Bonus 1:1"], ["2026-12-30", "Dividend"]], "EEE": [["2026-12-30", "Dividend"]]}, "results_date": {"CCC": ["2026-12-28"], "EEE": ["2027-01-10"]}}
    assert mv.on_file(filed, dates, BEFORE, DAY) == {"AAA": "ex-date today: Bonus 1:1; won an order", "CCC": "results today; a new plant"}
    assert mv.on_file([], {}, BEFORE, DAY) == {}


def test_beyond_its_usual_day():
    """The edges of the tested one-day range; no range, no word."""
    low, high = stock_ranges.LEARNT[1][1:]
    assert [mv.beyond(x, 0.02) for x in ((math.exp(high * 0.02) - 1) * 100 + 0.01, (math.exp(high * 0.02) - 1) * 100 - 0.01, (math.exp(low * 0.02) - 1) * 100 - 0.01)] == ["yes", "no", "yes"]
    assert mv.beyond(5.0, None) == mv.beyond(5.0, 0.0) == ""


def test_the_table_the_words_and_the_sectors():
    """The biggest rise first; a stock that has not traded is counted; the middle stock of a sector of at least five."""
    found = {"AAA": quote(110.0, 10.0), "BBB": quote(95.0, -5.0), "CCC": quote(100.0, 0.0), "OLD": quote(100.0, 1.0, day=BEFORE)}
    rows, left_out = mv.table(found, ["AAA", "BBB", "CCC", "OLD", "NONE"], {}, {"AAA": 0.01}, {"BBB": "auditor left"}, DAY)
    assert rows["stock"].tolist() == ["AAA", "CCC", "BBB"] and left_out == {"not traded": 1, "no quote": 1} and rows["change %"].tolist() == pytest.approx([10.0, 0.0, -5.0])
    assert rows["beyond its usual day"].tolist() == ["yes", "", ""] and rows["on file since the last close"].tolist() == ["", "", "auditor left"]
    assert mv.words(rows) == "**1** of 3 stocks are up, **1** are down. The middle stock has moved +0.00% since the last close."
    many = pd.DataFrame({"stock": list("abcdef"), "change %": [1.0, 2.0, 3.0, 4.0, 5.0, 9.0]})
    assert mv.sectors(many, dict.fromkeys("abcde", "Metals") | {"f": "Power"}).to_dict() == {"Metals (5)": 3.0}


def moves_page(monkeypatch, *, fetch, at=dt.datetime(2026, 12, 28, 11, 5, tzinfo=iv.IST), **kw):
    """The page at a fixed moment with invented members and quotes."""
    import page_stocks

    class Clock(dt.datetime):
        """A clock that stands still."""
        @classmethod
        def now(cls, tz=None):
            """The fixed moment."""
            return at if tz else at.replace(tzinfo=None)
    monkeypatch.setattr(dt, "datetime", Clock)
    monkeypatch.setattr(page_stocks, "members", lambda url: {s: {"isin": f"INE{s}", "industry": "Metals", "name": s} for s in ("AAA", "BBB", "CCC", "DDD", "EEE")})
    monkeypatch.setattr(iv, "fetch", fetch)
    return run_page(monkeypatch, token="T", moves=True, **kw)


def test_the_page_shows_rises_falls_and_what_is_on_file(monkeypatch):
    """Rises and falls apart, the filing beside its stock, a missing price counted; without filings the prices stay and it is said."""
    found = {"AAA": quote(110.0, 10.0), "BBB": quote(95.0, -5.0), "CCC": quote(101.0, 1.0), "DDD": quote(99.0, -1.0)}

    def fetch(token, keys, **kw):
        """The invented quotes."""
        return {"read_at": dt.datetime(2026, 12, 28, 11, 5, tzinfo=iv.IST).timestamp(), "quotes": {s: found[s] for s in keys if s in found}}
    filed = {mv.FILED_SQL: (("symbol", "trade_date", "detail"), [("BBB", DAY, {"at": "09:00", "what": "auditor left"})])}
    out = moves_page(monkeypatch, fetch=fetch, extra=filed)
    tab = out.tabs[0]
    assert not out.exception and tab.label == "What moves now" and "**2** of 4 stocks are up, **2** are down" in tab.markdown[0].value and "Read at 11:05 IST." in tab.markdown[0].value
    assert tab.dataframe[0].value["stock"].tolist() == ["AAA", "CCC"] and tab.dataframe[1].value["stock"].tolist() == ["BBB", "DDD"] and tab.dataframe[1].value["on file since the last close"].tolist() == ["auditor left", ""]
    assert any("Left out: no quote 1." in c.value for c in tab.caption)
    out = moves_page(monkeypatch, fetch=fetch, extra={mv.FILED_SQL: OSError("secret")})
    assert not out.exception and any("only prices are shown" in w.value and "secret" not in w.value for w in out.tabs[0].warning) and out.tabs[0].dataframe[0].value["stock"].tolist() == ["AAA", "CCC"]


def test_the_page_without_trades_or_prices(monkeypatch):
    """Before the open, on a closed day and with a failed read: words."""
    def none(token, keys, **kw):
        """No quote."""
        return {"read_at": 1.0, "quotes": {}}
    def old(token, keys, **kw):
        """Quotes of the last session."""
        return {"read_at": 1.0, "quotes": {s: quote(5.0, 1.0, day=BEFORE) for s in keys}}
    assert any("No usable price came back (no quote: 5)" in w.value for w in moves_page(monkeypatch, fetch=none).tabs[0].warning)
    assert any("fills from 9:15" in i.value for i in moves_page(monkeypatch, fetch=old).tabs[0].info)
    assert any("fills from 9:15" in i.value for i in moves_page(monkeypatch, fetch=none, at=dt.datetime(2026, 12, 28, 9, 5, tzinfo=iv.IST)).tabs[0].info)
    assert any("closed today" in i.value for i in moves_page(monkeypatch, fetch=none, at=dt.datetime(2026, 12, 27, 11, 0, tzinfo=iv.IST)).tabs[0].info)
    assert any("could not be read (DOWN)" in e.value for e in moves_page(monkeypatch, fetch=lambda *a, **kw: {"read_at": 1.0, "error": "DOWN"}).tabs[0].error)

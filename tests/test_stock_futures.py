"""The stock futures on invented contracts: which are listed, the margin and the bad day by hand, what fits, what is said when something cannot be read, and the page."""
import datetime as dt
import math

import pandas as pd
import pytest

import stock_futures as sf
import stock_ranges

TODAY = dt.date(2026, 12, 28)
NOW = dt.datetime(2026, 12, 28, 11, 0, tzinfo=sf.IST)
RATES = {"scan": {"AAA": [14.0, 10.0, 100.0], "BBB": [20.0, 10.0, 1000.0]}, "elm": {"AAA": [3.5, 5.25], "BBB": [3.5, 5.25]}, "scan_day": dt.date(2026, 12, 24)}


def master():
    """Two stocks with two months, one of them expired once, an index, a line without a lot."""
    line = lambda s, day, lot, key="NSE_EQ|INE1": {"underlying_symbol": s, "underlying_key": key, "expiry": pd.Timestamp(day) + pd.Timedelta(hours=18, minutes=29), "lot_size": lot, "instrument_key": f"NSE_FO|{s}{day}"}
    return pd.DataFrame([line("BBB", "2026-12-29", 100), line("AAA", "2026-12-29", 1000), line("AAA", "2027-01-25", 1100), line("BBB", "2027-01-25", 100), line("AAA", "2026-11-24", 900), line("NIFTY", "2027-01-25", 65, "NSE_INDEX|Nifty 50"), line("CCC", "2027-01-25", None), line("DDD", "2027-01-25", 50)])


def test_only_living_stock_contracts_are_listed():
    """No index, no expired one, none without a lot; a list without its columns gives nothing."""
    rows = sf.contracts(master(), TODAY)
    assert rows[["symbol", "expiry", "lot"]].values.tolist() == [["AAA", dt.date(2026, 12, 29), 1000], ["BBB", dt.date(2026, 12, 29), 100], ["AAA", dt.date(2027, 1, 25), 1100], ["BBB", dt.date(2027, 1, 25), 100], ["DDD", dt.date(2027, 1, 25), 50]]
    assert sf.contracts(pd.DataFrame(), TODAY).empty and sf.contracts(master().drop(columns="underlying_key"), TODAY).empty


def test_every_index_with_a_future_is_offered():
    """The known three keep their names, a new index of the list comes by itself, a stock never; without a list the three stay."""
    listed = pd.DataFrame({"underlying_symbol": ["NIFTY", "MIDCPNIFTY", "MIDCPNIFTY", "AAA", "GONE"], "underlying_key": ["NSE_INDEX|Nifty 50", "NSE_INDEX|Mid", "NSE_INDEX|Mid", "NSE_EQ|INE1", "NSE_INDEX|Gone"], "expiry": [pd.Timestamp("2027-01-25")] * 4 + [pd.Timestamp("2026-11-24")]})
    assert sf.indices(listed, TODAY) == {"NIFTY 50": ("NSE_INDEX|Nifty 50", "NIFTY"), "BANKNIFTY": ("NSE_INDEX|Nifty Bank", "BANKNIFTY"), "FINNIFTY": ("NSE_INDEX|Nifty Fin Service", "FINNIFTY"), "MIDCPNIFTY": ("NSE_INDEX|Mid", "MIDCPNIFTY")}
    assert list(sf.indices(pd.DataFrame(), TODAY)) == ["NIFTY 50", "BANKNIFTY", "FINNIFTY"]


def test_a_contract_about_to_be_settled_is_not_the_first_choice():
    """One day before the expiry the next month comes first; four days before, the near one."""
    days = [dt.date(2026, 12, 29), dt.date(2027, 1, 25)]
    assert sf.first_month(days, TODAY) == 1 and sf.first_month(days, dt.date(2026, 12, 25)) == 0 and sf.first_month(days[:1], TODAY) == 0


def test_the_margin_and_the_bad_day_by_hand():
    """1,000 shares at 102: 14% of the price and 3.5% of the last close of 100; the low end of the one-day range."""
    assert sf.margin("AAA", 1000, 102.0, RATES) == pytest.approx(14_280 + 3_500) and sf.margin("ZZZ", 1000, 102.0, RATES) is None and sf.margin("AAA", 1000, 102.0, {}) is None
    assert sf.bad_day(1000, 102.0, 0.01) == pytest.approx(102_000 * (1 - math.exp(-0.01 * 1.4873))) and stock_ranges.LEARNT[1][1] == -1.4873 and sf.bad_day(1000, 102.0, None) is None


def test_one_lot_against_the_two_limits():
    """The margin first, then the bad day; what is not known never fits."""
    assert [sf.fits(*x) for x in ((None, 1.0, 5e4, 500.0), (6e4, 1.0, 5e4, 500.0), (4e4, None, 5e4, 500.0), (4e4, 6000.0, 5e4, 500.0), (4e4, 400.0, 5e4, 500.0), (4e4, 400.0, 5e4, 0.0))] == [
        "margin not known", "margin is more than my money", "margin fits, a bad day is not known", "margin fits, a bad day is 12 times my limit", "fits both limits", "margin fits, no loss limit is set"]


def test_the_table():
    """The smallest margin first, blanks for a stock without a price or a margin, the ban named or left open."""
    rows = sf.contracts(master(), TODAY)
    rows = rows[rows["expiry"] == dt.date(2027, 1, 25)]
    out = sf.table(rows, {"AAA": 100.0, "BBB": 1000.0}, RATES, {"AAA": 0.01}, {"BBB"}, 20_000.0, 1700.0)
    assert out["stock"].tolist() == ["AAA", "BBB", "DDD"] and out["margin needed, ₹"].tolist()[:2] == pytest.approx([19_250.0, 23_500.0]) and out["one lot is worth, ₹"][0] == 110_000.0
    assert out["with my money"].tolist() == ["fits both limits", "margin is more than my money", "no price"] and out["F&O ban"].tolist() == ["no", "banned", "no"] and pd.isna(out["a bad day costs, ₹"][1])
    assert sf.table(rows, {}, RATES, {}, None, 1.0, 1.0)["F&O ban"].tolist() == [""] * 3


def test_a_missing_ban_file_is_not_an_empty_ban_list(monkeypatch):
    """No file of the week, or only one of an earlier session on a trading day: a failure, so the column stays blank. A file without names: nobody is banned. On a Sunday the last file is the newest there can be."""
    import fo_positioning
    before = dt.date(2026, 12, 24)
    answers = iter([[{"trade_date": None, "symbol": None}], [{"trade_date": before, "symbol": None}], [{"trade_date": before, "symbol": "OLD"}], [{"trade_date": TODAY, "symbol": None}], [{"trade_date": TODAY, "symbol": "AAA"}]])
    monkeypatch.setattr(fo_positioning, "_read", lambda repo, asked: {"r": next(answers)})
    sf.st.cache_data.clear()
    for _ in range(2):
        with pytest.raises(LookupError):
            sf._read("banned", TODAY.isoformat(), None)
    assert sf._read("banned", "2026-12-27", None) == {"OLD"}
    assert sf._read("banned", TODAY.isoformat(), None) == set()
    sf.st.cache_data.clear()
    assert sf._read("banned", TODAY.isoformat(), None) == {"AAA"}


def quote(price, day=TODAY):
    """A quote of a contract last traded on `day`."""
    return {"last_price": price, "last_trade_time": str(int(dt.datetime.combine(day, dt.time(10), sf.IST).timestamp() * 1000))}


def page(monkeypatch, *, quotes=None, stored=None, scanning=False, capital=50_000.0, listed=None):
    """The part of the page alone; `stored`: {name: value or exception}."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    stored = {"rates": RATES, "sizes": {"AAA": 0.01, "BBB": 0.02}, "banned": set()} | (stored or {})

    def read(name, day, repo):
        """A stored part, or its failure."""
        if isinstance(stored[name], Exception):
            raise stored[name]
        return stored[name]
    monkeypatch.setattr(sf, "_read", read)
    monkeypatch.setattr(sf.guard, "blocked", lambda now: scanning)
    monkeypatch.setattr(sf.live, "fetch", lambda token, keys: quotes or {"read_at": NOW.timestamp(), "quotes": {"AAA": quote(100.0), "BBB": quote(1000.0), "DDD": {"last_price": 0}}})
    monkeypatch.setattr(sf, "MASTER", master() if listed is None else listed, raising=False)
    monkeypatch.setattr(sf, "MONEY", capital, raising=False)

    def script():
        """What app.py does."""
        import datetime
        import stock_futures
        stock_futures.show(stock_futures.MASTER, "T", None, datetime.datetime(2026, 12, 28, 11, 0, tzinfo=stock_futures.IST), stock_futures.MONEY, 1.0)
    return AppTest.from_function(script, default_timeout=30).run()


def test_the_page_says_what_the_money_can_do(monkeypatch):
    """The next month first; how many margins can be paid; the near month with its warning; the filter; too little money names the smallest margin."""
    out = page(monkeypatch)
    assert not out.exception and out.radio[0].value == dt.date(2027, 1, 25) and "margin of **2 of 3** stocks can be paid" in out.markdown[0].value and "limit of ₹500 a trade" in out.markdown[0].value and not out.warning
    assert out.dataframe[0].value["stock"].tolist() == ["AAA", "BBB", "DDD"] and out.caption[-1].value.startswith("Prices read at 11:00") and "of 24 Dec" in out.caption[-1].value
    out.toggle[0].set_value(True).run()
    assert out.dataframe[0].value["stock"].tolist() == ["AAA", "BBB"]
    out.radio[0].set_value(dt.date(2026, 12, 29)).run()
    assert not out.exception and "about to expire" in out.warning[0].value and len(out.dataframe[0].value) == 2
    poor = page(monkeypatch, capital=1_000.0)
    assert "**0 of 3**" in poor.markdown[0].value and "smallest margin is AAA with ₹19,250" in poor.markdown[0].value


def test_what_cannot_be_read_is_said(monkeypatch):
    """Prices, margins, moves or the ban list missing; a scan; no list at all: words, never a wrong figure, never an exception."""
    out = page(monkeypatch, quotes={"read_at": 0.0, "error": "DOWN"})
    assert not out.exception and not out.markdown and "could not be read (DOWN)" in out.caption[-1].value and set(out.dataframe[0].value["with my money"]) == {"no price"}
    out = page(monkeypatch, stored={"rates": OSError("secret"), "banned": OSError("secret"), "sizes": OSError("secret")})
    assert not out.exception and not out.markdown and "the margins, the usual daily moves, the ban list" in out.caption[-1].value and "secret" not in out.caption[-1].value and "margin not known" in set(out.dataframe[0].value["with my money"])
    out = page(monkeypatch, stored={"rates": {"scan": {}, "elm": {}}})          # a file that names none of these stocks
    assert not out.exception and not out.markdown and "nan" not in " ".join(c.value for c in out.caption)
    odd = page(monkeypatch, quotes={"read_at": NOW.timestamp(), "quotes": {"AAA": quote(True), "BBB": quote(1000.0), "DDD": quote(float("inf"))}}, stored={"sizes": {"AAA": 0.01}})
    assert "Of these 3 stocks: 2 without a price, 1 without a usual daily move." in odd.caption[-1].value and odd.dataframe[0].value["with my money"].tolist().count("no price") == 2
    old = {"AAA": quote(100.0, dt.date(2026, 12, 24)), "BBB": quote(1000.0)}
    assert "1 prices are of an earlier day" in page(monkeypatch, quotes={"read_at": NOW.timestamp(), "quotes": old}).caption[-1].value
    assert "All prices are of an earlier day" in page(monkeypatch, quotes={"read_at": NOW.timestamp(), "quotes": {"AAA": {"last_price": 5.0}}}).caption[-1].value
    assert "their share of prices" in page(monkeypatch, scanning=True).caption[-1].value
    assert "could not be read just now" in page(monkeypatch, listed=pd.DataFrame()).warning[0].value


def test_the_page_offers_stocks_first():
    """app.py asks for stocks or an index and hands over the owner's money."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert 'st.radio("Futures on", ["Stocks", "Index"], horizontal=True, key="fut_kind") == "Stocks":' in text and "stock_futures.show(get_futures_instruments(), access_token, DURABLE_REPOSITORY, datetime.datetime.now(IST), investment_capital, max_risk_pct, practise=lambda choices: practise_box(choices, \"fut\"))" in text

"""Commodity lots on invented prices: names, what a rupee is worth, old prices, order, and what is said."""
import datetime as dt

import pandas as pd
import pytest

import commodity_lots as cl

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOW = dt.datetime(2026, 12, 28, 11, 0, tzinfo=IST)


def quote(last, days=0):
    """A quote last traded so many days ago."""
    return {"last_price": last, "last_trade_time": str(int((NOW - dt.timedelta(days=days)).timestamp() * 1000))}


def contracts():
    """The page's ordered list, two months of gold."""
    names = ["GOLD FUT 05 FEB 27", "GOLD FUT 05 APR 27", "GOLDPETAL FUT 29 JAN 27", "SILVER100 FUT 31 DEC 26", "SILVER FUT 05 MAR 27", "KAPAS FUT 30 APR 27", "OLDONE FUT 30 APR 27"]
    return pd.DataFrame({"tradingsymbol": names, "instrument_key": [f"MCX_FO|{n}" for n in range(len(names))]})


def test_names_and_what_a_rupee_is_worth():
    """SILVER100 is not SILVER; an unknown one stays unknown; no name stands in both lists."""
    assert [cl.a_rupee(s) for s in ("SILVER100 FUT 31 DEC 26", "SILVER FUT 05 MAR 27", "SILVERMIC26DECFUT", "GOLD FUT X", "GOLDPETAL FUT X", "KAPAS FUT X")] == [10, 30, 1, 100, 1, None]
    assert not set(cl.A_RUPEE) & set(cl.FROM_LISTS)


def test_an_old_or_broken_price_is_none():
    """Five days are allowed for holidays."""
    assert cl.price(quote(5.0, 4), NOW) == 5.0 and cl.price(quote(5.0, 6), NOW) is None
    assert [cl.price(q, NOW) for q in ({}, quote(0), quote(float("nan")), {"last_price": 5})] == [None] * 4


def test_the_table_by_hand():
    """The nearest contract of each, the smallest lot first; what trades without a known lot is named, what does not trade is not."""
    first = cl.nearest(contracts())
    assert first["tradingsymbol"].tolist()[:2] == ["GOLD FUT 05 FEB 27", "GOLDPETAL FUT 29 JAN 27"]
    quotes = {"GOLD FUT 05 FEB 27": quote(120_000.0), "GOLDPETAL FUT 29 JAN 27": quote(12_000.0), "SILVER100 FUT 31 DEC 26": quote(1_400.0), "KAPAS FUT 30 APR 27": quote(1.0), "OLDONE FUT 30 APR 27": quote(1.0, 30)}
    rows, unknown = cl.table(first, quotes, NOW, 130.0)
    assert rows["commodity"].tolist() == ["GOLDPETAL", "SILVER100", "GOLD"] and rows["one lot is worth, ₹"].tolist() == [12_000.0, 14_000.0, 12_000_000.0] and rows["a move of 1%, ₹"].tolist() == pytest.approx([120, 140, 120_000])
    assert rows["with my limit"].tolist() == ["1% is within my limit", "1% is a little over my limit", "1% is 923 times my limit"] and unknown == ["KAPAS"]
    assert cl.table(first, quotes, NOW, 0.0)[0]["with my limit"].tolist() == [""] * 3


@pytest.mark.parametrize("answer,words", [({"error": "DOWN"}, "could not be read (DOWN)"), ({"quotes": {}}, "No commodity has a price"), ({"quotes": {"GOLDPETAL FUT 29 JAN 27": quote(12_000.0), "KAPAS FUT 30 APR 27": quote(1.0)}}, "not known here: KAPAS")])
def test_what_the_page_says(monkeypatch, answer, words):
    """A failed read, nothing traded, and the caption."""
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(cl, "GIVEN", (contracts(), answer), raising=False)

    def script():
        """What app.py does."""
        import datetime
        import streamlit
        import commodity_lots as part
        part.show(streamlit, part.GIVEN[0], lambda keys: part.GIVEN[1], datetime.datetime(2026, 12, 28, 11, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30))), 500.0)
    out = AppTest.from_function(script, default_timeout=30).run()
    assert not out.exception and any(words in e.value for e in [*out.warning, *out.info, *out.caption])

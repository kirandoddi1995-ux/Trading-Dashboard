"""One lot of an option on an invented chain: what is paid, where it comes out even, what fits, what is said without a seller or a lot, and the page's words."""

import pandas as pd
import pytest

import option_lots as ol
import trade_cost


def leg(ask, qty=100, ltp=9.0):
    """One side of a strike."""
    return {"market_data": {"ask_price": ask, "ask_qty": qty, "ltp": ltp}}


def chain():
    """Strikes 90 to 110; the call at 105 has no seller, the put at 95 no price."""
    return [{"strike_price": 110, "call_options": leg(1.0), "put_options": leg(11.0)}, {"strike_price": 100, "call_options": leg(4.0), "put_options": leg(3.0)}, {"strike_price": 90, "call_options": leg(12.0), "put_options": leg(0.5)},
            {"strike_price": 105, "call_options": leg(2.0, qty=0), "put_options": leg(6.0)}, {"strike_price": 95, "call_options": leg(7.0), "put_options": None}, {"strike_price": None}]


def test_the_table_by_hand():
    """100 shares at 4 and the charges of a round trip; even at the strike plus both; a strike without a seller has no price, not its last one."""
    out = ol.table(chain(), "call_options", 100.0, 100, 1000.0, 500.0).set_index("strike")
    fees = trade_cost.per_unit(ol.OPTION, "long", 4.0, 4.0, 100, 0.0)
    assert list(out.index) == [90.0, 95.0, 100.0, 105.0, 110.0] and out.loc[100.0, "one lot costs, ₹"] == pytest.approx(400 + 100 * fees) and out.loc[100.0, "comes out even at"] == pytest.approx(104 + fees) and out.loc[100.0, "must move, %"] == pytest.approx(4 + fees)
    assert pd.isna(out.loc[105.0, "price a share"]) and out.loc[105.0, "with my money"] == "no seller now" and out.loc[90.0, "with my money"] == "more than my money"
    puts = ol.table(chain(), "put_options", 100.0, 100, 1000.0, 500.0).set_index("strike")
    assert puts.loc[100.0, "comes out even at"] == pytest.approx(97 - trade_cost.per_unit(ol.OPTION, "long", 3.0, 3.0, 100, 0.0)) and puts.loc[95.0, "with my money"] == "no seller now"
    assert ol.table([], "call_options", 100.0, 100, 1.0, 1.0).empty


def test_without_a_lot_there_is_no_sum():
    """Prices a share stay; the page never guesses how many shares."""
    out = ol.table(chain(), "call_options", 100.0, None, 1000.0, 500.0).set_index("strike")
    assert out.loc[100.0, "price a share"] == 4.0 and pd.isna(out.loc[100.0, "one lot costs, ₹"]) and out.loc[100.0, "with my money"] == "shares in a lot not known" and out.loc[100.0, "comes out even at"] == 104.0


def test_only_the_strikes_around_the_price():
    """Six each side, fewer at the end of the chain."""
    many = [{"strike_price": s} for s in range(100, 200)]
    assert [r["strike_price"] for r in ol.near(many, 150.2)] == list(range(144, 157)) and [r["strike_price"] for r in ol.near(many, 1.0)] == list(range(100, 107))


def test_the_words_against_my_money():
    """The whole price can be lost, so it is what is compared."""
    assert [ol.words(*x) for x in ((600.0, 500.0, 50.0), (50.0, 500.0, 50.0), (60.0, 500.0, 50.0), (150.0, 500.0, 50.0), (60.0, 500.0, 0.0))] == ["more than my money", "within my limit", "a little over my limit", "can lose 3 times my limit", "no loss limit is set"]


def test_the_move_that_is_paid_for():
    """Call and put at the nearest strike: 7 on 100; unknown when one has no seller."""
    assert ol.expected(chain(), 100.0) == pytest.approx(7.0) and ol.expected(chain(), 105.0) is None and ol.expected([], 100.0) is None


def shown(monkeypatch, rows, price=100.0, lot=100, shares=True):
    """The part alone."""
    from streamlit.testing.v1 import AppTest
    for name, value in {"CHAIN": rows, "PRICE": price, "LOT": lot, "SHARES": shares}.items():
        monkeypatch.setattr(ol, name, value, raising=False)

    def script():
        """What app.py does."""
        import datetime
        import streamlit
        import option_lots as part
        part.show(streamlit, part.CHAIN, "AAA", part.PRICE, part.LOT, "2026-12-29", datetime.date(2026, 12, 28), 50_000.0, 1.0, part.SHARES)
    return AppTest.from_function(script, default_timeout=30).run()


def test_the_page_part(monkeypatch):
    """The end, the move paid for, how many fit; puts after a click; shares only for stocks; words when nobody sells."""
    out = shown(monkeypatch, chain())
    assert not out.exception and "end **tomorrow**" in out.markdown[1].value and "about **7.0%** either way" in out.markdown[1].value and "your limit of ₹500 a trade" in out.markdown[1].value and "real shares" in out.caption[0].value
    out.radio[0].set_value("Puts: gain when it falls").run()
    assert out.dataframe[0].value["price a share"].tolist()[0] == 0.5
    assert "real shares" not in shown(monkeypatch, chain(), shares=False).caption[0].value
    assert "has a seller now" in shown(monkeypatch, [{"strike_price": 100, "call_options": leg(0)}]).info[0].value
    bare = shown(monkeypatch, chain(), lot=None)
    assert "without the charges" in bare.caption[0].value and "with the charges in" in out.caption[0].value
    assert not bare.exception and "one lot is" not in bare.markdown[1].value and "limit of" not in bare.markdown[1].value


def test_the_page_calls_it_with_live_prices_only():
    """app.py: only with a live chain and a live price of what is behind it."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert "if using_live_chain and not using_stale_price:\n        import option_lots\n" in text

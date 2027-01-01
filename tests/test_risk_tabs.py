"""The newer tabs of the Risk calculators on invented prices: what they say, what they refuse, and that figures of another portfolio are never shown."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import hedge_prices
import risk_more as more
import risk_tabs
from tests.test_risk_view import run_page, two_symbols

TODAY = dt.datetime.now(more.IST).date()
FAR = TODAY + dt.timedelta(days=30)


def history(seed, n=620, volume=1_000_000.0, beta=0.0, market=None):
    """Invented daily bars, partly moving with `market`."""
    day = pd.Timestamp(TODAY) - pd.offsets.BDay(0 if TODAY.weekday() < 5 else 1)
    moves = np.random.default_rng(seed).normal(0.0003, 0.01, n) + (beta * market if market is not None else 0.0)
    close = 100 * np.cumprod(1 + moves)
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": volume}, index=pd.bdate_range(end=day, periods=n))


@pytest.fixture
def book(monkeypatch):
    """The page with two chosen stocks and NIFTY's puts, all invented; returns a runner and the bars asked for."""
    nifty = history(5)
    nifty["Close"] *= 250
    market = nifty["Close"].pct_change().fillna(0).to_numpy()

    def go(amount=100_000.0, volume=1_000_000.0, listed=None, asked=True, now=None, press=True):
        """Choose, type the amounts, press."""
        from daily_candles import NIFTY_KEY
        spot = float(nifty["Close"].iloc[-1])
        strikes = {round(spot * k): (f"P{k}", 65) for k in (1.0, 0.97, 0.95, 0.9)}

        def read(*a):
            """The contracts, or a failure."""
            if isinstance(listed, Exception):
                raise listed
            return {"puts": {FAR: strikes}}
        monkeypatch.setattr(hedge_prices, "read", read)
        monkeypatch.setattr(hedge_prices, "prices", lambda token, wanted, at: {k: (100.0, asked) for k in wanted})
        monkeypatch.setattr(risk_tabs, "_last_prices", lambda keys, token: {"NIFTY": now or spot} if now != 0 else {})
        out = run_page(monkeypatch, loader=lambda k: nifty if k == NIFTY_KEY else history(sum(map(ord, k)) % 97, volume=volume, beta=1.0, market=market))
        a, b = two_symbols()
        out.multiselect(key="book_picks").set_value([a, b]).run()
        for s in (a, b):
            out.number_input(key=f"value_{s}").set_value(amount)
        if press:
            next(x for x in out.button if x.label.startswith("Read daily closes")).click().run()
        return out
    return go


def texts(*parts):
    """All words of these elements."""
    return " ".join(x.value for part in parts for x in part)


def test_the_portfolio_shows_the_model_the_check_and_the_time_to_sell(book):
    """Three new parts under the figures; ₹1 lakh of a stock that trades crores sells at once; the hedge says that a lot is far too large."""
    out = book()
    assert not out.exception and not out.error
    values = {m.label: m.value for m in out.metric}
    assert values["Expected move tomorrow, up or down"].endswith("%") and "VaR 95 / 99 for tomorrow" in values
    checked = next(d.value for d in out.dataframe if "so the figure was" in d.value.columns)
    assert len(checked) == 4 and (checked["days"] == 619 - 250).all()
    sold = next(d.value for d in out.dataframe if "on a quiet day" in d.value.columns)
    assert len(sold) == 2 and "minute" in sold["on a normal day"].iloc[0]
    assert "Too small for a hedge" in texts(out.warning) and "hold ₹100,000 less" in texts(out.warning)
    assert any("cost of 1 lot ₹" in d.value.columns for d in out.dataframe) and not any("with futures sold ₹" in d.value.columns for d in out.dataframe)


def test_a_large_book_gets_whole_lots_and_a_table(book):
    """₹1 crore each: futures and puts beside the shares, and a thin stock is named as slow to sell."""
    out = book(amount=10_000_000.0, volume=100_000.0)
    assert not out.exception and "Futures: sell" in texts(out.success)
    table = next(d.value for d in out.dataframe if "with futures sold ₹" in d.value.columns)
    assert abs(table["with futures sold ₹"].iloc[0]) < abs(table["shares alone ₹"].iloc[0]) and "with puts ₹" in table
    assert "More than one day to sell" in texts(out.warning)


def test_other_amounts_or_stocks_take_the_old_figures_away(book):
    """After a change of an amount nothing of the earlier portfolio is shown until the button is pressed again; another field leaves it."""
    out = book()
    out.number_input(key="mc_horizon").set_value(30).run()
    assert any(m.label == "Volatility (annual)" for m in out.metric) and any("next 30 sessions" in s.value for s in out.subheader)
    out.number_input(key=f"value_{two_symbols()[0]}").set_value(55_000.0).run()
    assert not out.exception and not any(m.label == "Volatility (annual)" for m in out.metric) and "First choose your shares" in texts(out.info)


def test_the_hedge_uses_niftys_price_now_or_says_that_it_is_a_close(book):
    """A price of this moment changes the lot's worth; without one the close and its day are named; each put says whose price it is."""
    out = book(now=20_000.0, asked=False)
    assert not out.exception and "65 x 20,000.00" in texts(out.markdown) and "Counted from NIFTY's last price" in texts(out.caption)
    assert set(next(d.value for d in out.dataframe if "that is" in d.value.columns)["that is"]) == {"the last trade"}
    assert "Counted from NIFTY's close of" in texts(book(now=0).caption)


def test_the_future_is_the_months_last_expiry_whatever_put_is_chosen():
    """Weeklies are skipped, and a month about to end."""
    days = [dt.date(2027, 1, d) for d in (5, 12, 19, 25)] + [dt.date(2027, 2, 2), dt.date(2027, 2, 23)]
    assert risk_tabs.future_month(days, dt.date(2027, 1, 1)) == dt.date(2027, 1, 25) and risk_tabs.future_month(days, dt.date(2027, 1, 22)) == dt.date(2027, 2, 23) and risk_tabs.future_month(days[:1], dt.date(2027, 1, 4)) == days[0]


def test_impossible_figures_do_not_break_the_page(monkeypatch):
    """Always winning twenty times half the money, a thousand times: said as a slip, and every later tab is still drawn."""
    out = run_page(monkeypatch, loader=lambda k: history(1))
    for key, value in (("luck_win", 99.0), ("luck_reward", 20.0), ("luck_risk", 50.0), ("luck_trades", 1000)):
        out.number_input(key=key).set_value(value)
    out.run()
    assert not out.exception and "over 10,000%" in [m.value for m in out.metric] and len(out.tabs) == 10 and any(n.key == "luck_tried" for n in out.number_input)


def test_contracts_that_cannot_be_read_are_said(book):
    """Only the kind of the failure; the portfolio itself stays."""
    out = book(listed=RuntimeError("secret"))
    assert not out.exception and "NIFTY or its contracts could not be read (RuntimeError)" in texts(out.warning) and "secret" not in texts(out.warning, out.info, out.error) and any(m.label == "Volatility (annual)" for m in out.metric)


def test_losing_streaks_and_the_size_from_a_record(monkeypatch):
    """The usual figures; a method that loses is called one; under thirty trades no size, above it one; more won than ended is refused."""
    out = run_page(monkeypatch, loader=lambda k: history(1))
    assert not out.exception and "6 losses in a row" in texts(out.markdown) and "Under 30 the win rate is mostly luck" in texts(out.info)
    out.number_input(key="luck_win").set_value(20.0).run()
    assert "No size makes that good" in texts(out.error)
    out.number_input(key="luck_win").set_value(50.0)
    out.number_input(key="luck_ended").set_value(60)
    out.number_input(key="luck_won").set_value(33).run()
    assert not out.exception and "of the money per trade" in texts(out.success) and "Kelly" in texts(out.caption)
    out.number_input(key="luck_won").set_value(20).run()
    assert "**Nothing.** 20 of 60 won" in texts(out.warning)
    out.number_input(key="luck_won").set_value(61).run()
    assert "More won than ended" in texts(out.error)


def test_the_held_shares_are_taken_from_my_positions(monkeypatch):
    """At the price paid; a symbol the page does not know is named; no position is said; a failure shows only its kind."""
    import equity_positions
    a = two_symbols()[0]
    answers = [[{"ticker": a, "entry_price": 100, "quantity": 7}, {"ticker": "NOSUCH", "entry_price": 1, "quantity": 1}], [], RuntimeError("secret")]

    def held(self, owner):
        """The next answer."""
        found = answers.pop(0)
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr("production_repository.ProductionRepository", lambda *a, **k: None)
    monkeypatch.setattr(equity_positions.PositionRepository, "list_open", held)
    monkeypatch.setattr(equity_positions, "owner_of", lambda key: "me")
    out = run_page(monkeypatch, loader=lambda k: history(1))
    out.button(key="book_mine").click().run()
    assert not out.exception and out.multiselect(key="book_picks").value == [a] and out.number_input(key=f"value_{a}").value == 700.0 and "Left out: NOSUCH" in texts(out.info)
    out.button(key="book_mine").click().run()
    assert "No position is recorded" in texts(out.info)
    out.button(key="book_mine").click().run()
    assert "could not be read (RuntimeError)" in texts(out.info) and "secret" not in texts(out.info)


@pytest.fixture
def options(monkeypatch):
    """The tab of all options alone."""
    from streamlit.testing.v1 import AppTest

    def go(trades=(), market=None, live=None, press=True):
        """Run it, and take the practice trades."""
        import streamlit as st
        st.cache_data.clear()
        market = {"NIFTY": {"spot": 25_000.0, "iv": 12.0, "day": TODAY}} if market is None else market
        monkeypatch.setattr(risk_tabs, "_market", lambda repo, today: market)
        monkeypatch.setattr(risk_tabs.guard, "blocked", lambda at: False)          # the clock of the day of the test must not decide
        monkeypatch.setattr(risk_tabs.live, "fetch", lambda token, keys: {"error": "OFF"} if live is None else {"quotes": {n: {"last_price": live} for n in keys}})
        monkeypatch.setattr(risk_tabs, "TRADES", list(trades), raising=False)

        def page():
            """The page under test."""
            import datetime as dt
            import risk_more
            import risk_tabs
            risk_tabs.all_options(object(), "id", "T", dt.datetime.now(risk_more.IST), 50_000.0, {}, lambda: risk_tabs.TRADES)
        out = AppTest.from_function(page, default_timeout=30).run()
        return out.button(key="book_take").click().run() if press and out.button else out
    return go


def practice(kind="option", **more_):
    """One open practice trade."""
    return {"kind": kind, "behind_key": "NSE_INDEX|Nifty 50", "is_call": True, "bought_first": True, "strike": 25_000, "entry": 300.0, "units": 65, "expiry": FAR, "left_at": None, **more_}


def test_the_practice_trades_are_taken_and_added_up(options):
    """A bought call: the premium is the most to lose; an ended one, a share and an unknown underlying stay out. A sold future: without limit."""
    out = options([practice(), practice(left_at=TODAY), practice("share"), practice(behind_key="NSE_EQ|gone")])
    assert not out.exception and "₹19,500" in texts(out.markdown) and "At the close of" in texts(out.caption) and len(out.metric) == 4
    assert "stored close is used for NIFTY" in texts(out.caption)
    sold = options([practice("future", bought_first=False, strike=None, entry=25_100.0)], live=25_050.0)
    assert not sold.exception and "without limit" in texts(sold.markdown) and "of your ₹50,000" in texts(sold.error) and "At the close of" not in texts(sold.caption)


def test_positions_are_added_with_ordinary_fields(options):
    """A put, then a sold future under it; without a strike nothing is added and it is said."""
    out = options(press=False)
    add = lambda: next(b for b in out.button if b.label == "Add it").click().run()
    out = add()
    assert "Type the strike" in texts(out.error) and "Nothing is in the table yet" in texts(out.info)
    out.selectbox(key="book_what").set_value("Put (PE)")
    out.number_input(key="book_strike").set_value(24_500.0)
    out.number_input(key="book_units").set_value(65)
    out = add()
    assert "choose the expiry day" in texts(out.error)
    out.date_input(key="book_expiry").set_value(FAR)
    out = add()
    assert "Type the premium" in texts(out.error) and "Nothing is in the table yet" in texts(out.info)
    out.number_input(key="book_paid").set_value(200.0)
    out = add()
    assert not out.exception and "₹13,000" in texts(out.markdown) and len(out.metric) == 4
    out.selectbox(key="book_what").set_value("Future")
    out.radio(key="book_side").set_value("sold")
    out.number_input(key="book_strike").set_value(25_100.0)
    out = add()
    assert not out.exception and not any("Not worked out" in e.value for e in out.error) and "without limit" in texts(out.markdown) and len(out.session_state["book_rows"]) == 2


def test_a_half_typed_row_names_what_is_missing(options):
    """In the table's own words, without an error; a future needs no premium."""
    row = dict.fromkeys(risk_tabs.EMPTY, None) | {"underlying": "NIFTY", "strike": 25_000.0}
    assert risk_tabs.unfilled(row) == ["what", "bought or sold", "paid or got", "units", "expiry"]
    assert risk_tabs.unfilled(row | {"what": "Future", "I have": "sold", "units": 65.0, "expiry": pd.Timestamp(FAR)}) == []
    out = options([practice(entry=float("nan"))])
    assert not out.exception and not out.error and "row 1: paid or got" in texts(out.info) and not out.metric


def test_nothing_typed_nothing_stored_and_nothing_taken(options):
    """Each says what is missing."""
    assert "Nothing is in the table yet" in texts(options(press=False).info) and "No practice future or option is open" in texts(options([practice("share")]).info) and "No F&O close" in texts(options(market={}).info)


class Answer:
    """One HTTP answer."""
    status_code = 200

    def __init__(self, body):
        """Keep the body."""
        self.body = body

    def json(self):
        """The body."""
        return self.body


def test_the_contracts_are_read_with_their_lot():
    """Only living puts with a lot; the strikes nearest to 0, 3, 5 and 10% below; an unusable answer raises."""
    rows = [{"instrument_type": "PE", "expiry": FAR.isoformat(), "strike_price": k, "instrument_key": f"P{k}", "lot_size": 65} for k in range(22_000, 26_050, 50)]
    rows += [{"instrument_type": "CE", "expiry": FAR.isoformat(), "strike_price": 1, "instrument_key": "C", "lot_size": 65}, {"instrument_type": "PE", "expiry": "2020-01-01", "strike_price": 1, "instrument_key": "old", "lot_size": 65}, {"instrument_type": "PE"}]
    asked = []

    class Session:
        """Gives the prepared answer."""
        def get(self, url, **how):
            """Keep what was asked."""
            asked.append((url, how["params"]))
            return Answer({"data": rows})
    found = hedge_prices.contracts("T", TODAY, session=Session())["puts"]
    assert list(found) == [FAR] and found[FAR][24_000.0] == ("P24000", 65) and asked == [(hedge_prices.URL, {"instrument_key": "NSE_INDEX|Nifty 50"})]
    assert hedge_prices.near(found[FAR], 25_010.0) == [25_000.0, 24_250.0, 23_750.0, 22_500.0]
    for bad in ([], [{"instrument_type": "PE"}]):
        rows[:] = bad
        with pytest.raises(LookupError):
            hedge_prices.contracts("T", TODAY, session=Session())


def test_the_price_of_a_put_is_the_lowest_sellers_while_the_market_is_open(monkeypatch):
    """In the session the best ask, otherwise the last price; a strike without any is missing; a failed read raises."""
    quotes = {"24000.0": {"last_price": 90.0, "depth": {"sell": [{"price": 96.0, "quantity": 65}, {"price": 95.0, "quantity": 65}, {"price": 0, "quantity": 0}]}}, "23000.0": {"last_price": 40.0}, "22000.0": {}}
    monkeypatch.setattr(hedge_prices.live, "fetch", lambda token, keys: {"quotes": quotes})
    now, wanted = dt.datetime.now(more.IST), {24_000.0: "a", 23_000.0: "b", 22_000.0: "c"}
    monkeypatch.setattr(hedge_prices.live, "trading_now", lambda q, at: True)
    assert hedge_prices.prices("T", wanted, now) == {24_000.0: (95.0, True), 23_000.0: (40.0, False)}
    monkeypatch.setattr(hedge_prices.live, "trading_now", lambda q, at: False)
    assert hedge_prices.prices("T", wanted, now)[24_000.0] == (90.0, False)
    monkeypatch.setattr(hedge_prices.live, "fetch", lambda token, keys: {"error": "HTTP_500"})
    with pytest.raises(LookupError):
        hedge_prices.prices("T", wanted, now)


def test_rupees():
    """A loss without an end has words."""
    assert risk_tabs.rupees(None) == "no limit" and risk_tabs.rupees(-1234.4) == "-₹1,234" and risk_tabs.rupees(-0.2) == "₹0"

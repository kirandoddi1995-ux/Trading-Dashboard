"""The cost of one trade: each charge by hand for one lakh rupees, the price steps, and a size that agrees with its own cost."""
import pytest

import momentum_paper as paper
import risk_view as rv
import trade_cost as tc

DELIVERY, SAME_DAY, FUTURES, OPTION = tc.KINDS


@pytest.mark.parametrize("kind,parts", [
    (DELIVERY, {"tax (STT)": 200.0, "stamp duty": 15.0, "exchange and SEBI": 6.34, "broker": 40.0, "GST": 8.34, "demat charge": 20.0, "slippage": 20.0, "all": 309.68}),
    (SAME_DAY, {"tax (STT)": 25.0, "stamp duty": 3.0, "exchange and SEBI": 6.34, "broker": 40.0, "GST": 8.34, "demat charge": 0.0, "slippage": 20.0, "all": 102.68}),
    (FUTURES, {"tax (STT)": 50.0, "stamp duty": 2.0, "exchange and SEBI": 3.86, "broker": 40.0, "GST": 7.89, "demat charge": 0.0, "slippage": 20.0, "all": 123.75}),
    (OPTION, {"tax (STT)": 150.0, "stamp duty": 3.0, "exchange and SEBI": 71.26, "broker": 40.0, "GST": 20.03, "demat charge": 0.0, "slippage": 100.0, "all": 384.29})])
def test_one_lakh_in_and_out(kind, parts):
    """1,000 at 100 rupees, no slippage given: one price step a side is taken all the same."""
    assert {k: round(v, 2) for k, v in tc.round_trip(kind, 100.0, 100.0, 1000, 0.0).items()} == parts


def test_delivery_is_what_the_paper_portfolio_pays():
    """The same rates as `momentum_paper`, bought at 100 and sold at 110."""
    orders = paper.order_cost(100_000, "BUY", brokerage=20, slippage=0.0005) + paper.order_cost(110_000, "SELL", brokerage=20, slippage=0.0005, dp_charge=20)
    assert tc.round_trip(DELIVERY, 100.0, 110.0, 1000, 0.05)["all"] == pytest.approx(orders, abs=0.02)


def test_the_price_steps():
    """The exchange's table at its edges; options have their own."""
    assert [tc.step(p) for p in (249.99, 250, 1000, 1000.05, 5000, 10_000, 20_000, 20_001)] == [0.01, 0.05, 0.05, 0.10, 0.10, 0.50, 1.0, 5.0] and tc.step(5000, option=True) == 0.05


def test_what_can_be_chosen():
    """No delivery and no bought option for a short; one's own figure always last."""
    assert tc.kinds("long") == [*tc.KINDS, tc.OWN] and tc.kinds("short") == [SAME_DAY, FUTURES, tc.OWN]


@pytest.mark.parametrize("bad", [("Barter", 1, 1, 1, 0), (DELIVERY, 0, 1, 1, 0), (DELIVERY, 1, 1, 0, 0), (DELIVERY, 1, 1, 1, -1), (DELIVERY, 1, 1, 1, float("nan"))])
def test_no_cost_for_nonsense(bad):
    """An unknown kind, no price, no shares, a slippage that is none."""
    with pytest.raises(ValueError):
        tc.round_trip(*bad)


@pytest.mark.parametrize("direction,stop,kind,lot", [("long", 95.0, DELIVERY, 1), ("short", 105.0, SAME_DAY, 1), ("long", 98.0, FUTURES, 75), ("long", 60.0, OPTION, 50)])
def test_the_size_agrees_with_its_own_cost(direction, stop, kind, lot):
    """What is lost at the stop, all charges included, stays inside the budget; it is fewer shares than without costs, and hardly fewer than possible."""
    size = lambda cost: rv.size_trade(1_000_000, 1.0, 100.0, 100.0, stop, 2.0, direction, cost, 0.0, lot)
    found, cost = tc.sized(size, kind, direction, 100.0, stop, lot, 0.05)
    lost = lambda qty: abs(100.0 - stop) * qty * lot + tc.per_unit(kind, direction, 100.0, stop, qty * lot, 0.05) * qty * lot
    assert 0 < found["qty"] < size(0.0)["qty"] and lost(found["qty"]) <= 10_000 + 1e-6 and lost(found["qty"] * 1.01 + 1) > 10_000
    assert cost == pytest.approx(tc.per_unit(kind, direction, 100.0, stop, found["qty"] * lot, 0.05))


@pytest.mark.parametrize("kind,direction,entry,units,slip", [(DELIVERY, "long", 100.0, 100, 5.0), (SAME_DAY, "short", 1001.0, 3, 0.5), (OPTION, "long", 2.0, 50, 1.0), (FUTURES, "short", 25_000.0, 75, 10.0), (DELIVERY, "long", 0.5, 1, 0.0)])
def test_at_the_break_even_price_nothing_is_won_or_lost(kind, direction, entry, units, slip):
    """The gain at that price is the cost at that price."""
    move = tc.break_even(kind, direction, entry, units, slip)
    assert move == pytest.approx(tc.per_unit(kind, direction, entry, entry + move if direction == "long" else entry - move, units, slip), rel=1e-6)


def test_a_short_that_can_never_pay():
    """One share at two rupees: the fees are more than the price can fall."""
    assert tc.break_even(SAME_DAY, "short", 2.0, 1, 0.05) is None


def test_a_budget_the_fees_eat_buys_nothing():
    """10 rupees at risk do not even pay the broker."""
    found, _ = tc.sized(lambda cost: rv.size_trade(1000, 1.0, 100.0, 100.0, 95.0, cost_buffer=cost), DELIVERY, "long", 100.0, 95.0, 1, 0.05)
    assert found["qty"] == 0


def book(buy=((99.0, 100), (98.0, 100)), sell=((101.0, 100), (103.0, 100))):
    """An order book as the provider sends it, with an empty level."""
    return {side: [{"price": p, "quantity": q, "orders": 1} for p, q in (*levels, (0.0, 0))] for side, levels in (("buy", buy), ("sell", sell))}


def test_the_order_book_by_hand():
    """100 shares pay the best prices: 1% from the middle. 150 pay 101.67 and get 98.67: 1.5%. 400 find only half of themselves. The order of the levels does not matter."""
    assert tc.book_cost(book(), 100) == pytest.approx({"middle": 100.0, "spread_pct": 2.0, "slippage_pct": 1.0, "seen": 1.0})
    assert tc.book_cost(book(), 150)["slippage_pct"] == pytest.approx(1.5) and tc.book_cost(book(), 400)["seen"] == 0.5
    assert tc.book_cost(book(buy=((98.0, 100), (99.0, 100))), 100) == tc.book_cost(book(), 100)


@pytest.mark.parametrize("bad,units", [(book(sell=()), 1), (book(buy=()), 1), (book(), 0), ({}, 1), ({"buy": None, "sell": []}, 1), (book(buy=((102.0, 5),)), 1), ({"buy": [{"price": "x", "quantity": 1}], "sell": []}, 1)])
def test_no_figure_from_half_a_book(bad, units):
    """One side empty (a stock at its limit), no book, prices that cross."""
    with pytest.raises(ValueError):
        tc.book_cost(bad, units)


def test_income_tax_by_hand():
    """1,000 made before 100 of costs, 60 of them STT: a share's gain may not take the STT off, a business income may. A loss pays nothing."""
    parts = {"all": 100.0, "tax (STT)": 60.0}
    assert tc.tax_rate(DELIVERY) == pytest.approx(20.8) and tc.tax_rate(SAME_DAY) == tc.tax_rate(OPTION) == pytest.approx(31.2)
    assert tc.tax_on(DELIVERY, 1000.0, parts, 20.0) == pytest.approx(192.0) and tc.tax_on(SAME_DAY, 1000.0, parts, 30.0) == pytest.approx(270.0) and tc.tax_on(DELIVERY, 30.0, parts, 20.0) == 0.0
    with pytest.raises(ValueError):
        tc.tax_on(DELIVERY, 1.0, parts, 101.0)

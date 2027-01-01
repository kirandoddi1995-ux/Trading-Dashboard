"""PREREG41's program on invented prices: a second plain program, the future cut off, a hidden gain, and no gain out of nothing."""
import numpy as np
import pandas as pd
import pytest

import index_dip as dip


def market(seed, after_low=0.0, n=3000):
    """A rising market without a pattern, or with a gain on the day after a close near the day's low."""
    rng = np.random.default_rng(seed)
    moves, close, rows, low_close = rng.normal(0.0005, 0.011, n), 1000.0, [], False
    for move in moves:
        opens = close * np.exp(0.3 * move)
        ends = opens * np.exp(0.7 * move + (after_low if low_close else 0.0))
        high, low = max(opens, ends) * np.exp(abs(rng.normal(0, 0.003))), min(opens, ends) * np.exp(-abs(rng.normal(0, 0.003)))
        rows.append((opens, high, low, ends))
        close, low_close = ends, ends - low < 0.2 * (high - low)
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=pd.bdate_range("2006-01-02", periods=n))


def plainly(bars):
    """The rule once more, written as a person would follow it."""
    close, strength, out, held, wait = bars["Close"].tolist(), dip.rsi(bars["Close"]).tolist(), [], None, False
    for t in range(199, len(close) - 1):
        above = close[t] > sum(close[t - 4:t + 1]) / 5
        if held is not None:
            stopped = close[t] <= 0.92 * bars["Open"].iloc[held]
            if stopped or above or t - held + 1 >= 10:
                out.append([held, t + 1])
                held, wait = None, stopped and not above
            continue
        wait = wait and not above
        span, deep = bars["High"].iloc[t] - bars["Low"].iloc[t], close[t] - bars["Low"].iloc[t]
        if not wait and close[t] > sum(close[t - 199:t + 1]) / 200 and (strength[t] < 10 or close[t] < close[t - 1] < close[t - 2] < close[t - 3] or deep < 0.2 * span):
            held = t + 1
    return out


def test_a_second_program_finds_the_same_trades_and_the_future_changes_none():
    """Over a hundred trades, one by one; trades that had ended when the prices stop are the same with and without what came later."""
    bars = market(1)
    found = dip.trades(bars, bars)
    assert len(found) > 100 and found[["in", "out"]].to_numpy().tolist() == plainly(bars)
    early = dip.trades(bars.iloc[:2000], bars.iloc[:2000])
    assert found[["in", "out"]].iloc[:len(early)].equals(early[["in", "out"]])


def test_a_hidden_gain_is_found_and_nothing_is_made_out_of_nothing():
    """A gain of 0.6% hidden on the day after a low close is shown; the same market without it is not."""
    plain, hidden = market(2), market(2, 0.006)
    assert dip.look(plain, plain)["verdict"] == "NOT SHOWN"
    found = dip.look(hidden, hidden)
    assert found["chance of luck"] <= 0.01 and found["verdict"] == "SHOWN" and found["after cost %"] > 0


def test_a_wrong_opening_price_is_replaced_by_the_close():
    """An opening 5% off: that day's close is the price; all other days keep their opening."""
    index = market(3, n=300)
    fund = index / 100
    fund.iloc[100, fund.columns.get_loc("Open")] *= 1.05
    price, wrong = dip.fills(index, fund)
    assert wrong == 1 and price.iloc[100] == fund["Close"].iloc[100] and price.iloc[101] == fund["Open"].iloc[101]


def test_a_stop_ends_the_trade_and_waits_for_a_close_above_the_mean():
    """A crash of 10% a day after the purchase: one stopped trade, and no new one on the way down."""
    bars = market(4, n=400)
    begun = int(dip.trades(bars, bars)["in"].iloc[0])
    fallen = bars.copy()
    for step in range(4):
        fallen.iloc[begun + step] = bars.iloc[begun - 1]["Close"] * np.array([0.9, 0.9, 0.8, 0.8]) * 0.9 ** step
    found = dip.trades(fallen.iloc[:begun + 4], fallen.iloc[:begun + 4])
    assert found["stopped"].tolist() == [True] and found["in"].tolist() == [begun]


def test_rsi_by_hand():
    """Two sessions, Wilder: after +1, -0.5, -0.3, +0.7."""
    assert dip.rsi(pd.Series([10.0, 11.0, 10.5, 10.2, 10.9])).iloc[2:].tolist() == pytest.approx([66.67, 47.62, 77.55], abs=0.01)


def test_days_before_the_index_begins_give_no_trade():
    """A fund older than the index's prices: nothing is bought before the index has its 200 sessions."""
    fund = market(5, n=900)
    found = dip.trades(fund.iloc[300:], fund)
    assert len(found) and found["in"].min() >= 500


def test_no_trade_is_an_answer_and_a_short_history_has_random_days():
    """A flat market gives an empty table and NOT SHOWN. 210 rising days that close near their low: trades of one session, and random days to hold them against."""
    flat = pd.DataFrame(100.0, index=pd.bdate_range("2006-01-02", periods=300), columns=["Open", "High", "Low", "Close"])
    assert dip.trades(flat, flat).empty and dip.look(flat, flat) == {"trades": 0, "verdict": "NOT SHOWN"}
    close = pd.Series(np.arange(100.0, 310.0), index=pd.bdate_range("2006-01-02", periods=210))
    rising = pd.DataFrame({"Open": close, "High": close + 10, "Low": close - 1, "Close": close})
    found = dip.trades(rising, rising)
    assert len(found) == 5 and np.isfinite(dip.chance(rising, rising, found, 50)).all()

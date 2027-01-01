"""careful_model.py inside the live run: synthetic prices only, no network."""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd
import pytest

import careful_model as cm
import live_paper as lp
import paper_models as pm

DAY = dt.date(2027, 1, 5)


def _bars(seed, swing=0.0012, minutes=375):
    """A made-up day of one stock."""
    rng = np.random.default_rng(seed)
    close = 1000.0 * np.exp(np.cumsum(rng.normal(0, swing, minutes)))
    opened = np.concatenate([[1000.0], close[:-1]])
    wick = np.abs(rng.normal(0, 0.0005, (2, minutes))) * 1000
    return {m: (float(opened[m]), float(max(opened[m], close[m]) + wick[0, m]), float(min(opened[m], close[m]) - wick[1, m]), float(close[m]), 100.0 + m) for m in range(minutes)}


def _quote(price, spread=0.0, quantity=1e9):
    """Quote stand-in."""
    return {"last_price": price, "depth": {"buy": [{"price": price - spread, "quantity": quantity}], "sell": [{"price": price + spread, "quantity": quantity}]}}


def _desk(stocks, stored=None, usual=0.03):
    """An account over stocks of four industries."""
    return cm.Desk(DAY, dict.fromkeys(stocks, usual), dict.fromkeys(stocks, 1000.0), {s: f"I{i % 4}" for i, s in enumerate(stocks)}, stored)


def _play(days, desk, start=1, end=lp.OUT + 1, quotes=None):
    """Minute by minute at the opening prices."""
    for now in range(start, end):
        seen = {s: {m: b[m] for m in range(now)} for s, b in days.items()} if now % 5 == 0 else {s: {m: b[m] for m in range(max(0, now - 200), now)} for s, b in days.items()}
        desk.minute(now, seen, quotes(now) if quotes else {s: _quote(b[now][0]) for s, b in days.items()})
    return desk


@pytest.fixture(scope="module")
def played():
    """40 stocks through a day."""
    days = {f"S{i}": _bars(i) for i in range(40)}
    return days, _play(days, _desk(days))


def test_trades_are_made_and_every_guard_holds(played):
    """Size, slots, stop, day's end and money at risk."""
    _, desk = played
    assert desk.trades and not desk.is_open() and not desk.count["errors"]
    for t in desk.trades:
        assert t["entry"] * t["shares"] <= cm.CAPITAL * cm.PART * 1.001 and t["chance"] >= cm.CHANCE
        assert abs(t["entry"] - t["stop"]) * t["shares"] <= cm.CAPITAL * cm.RISK
        assert t["in"] < t["out"] <= lp.OUT and t["in"] <= (cm.UNTIL + 1) * 5 + 1
    for now in range(lp.OUT):
        assert sum(t["in"] <= now < t["out"] for t in desk.trades) <= cm.SLOTS
    assert len({t["s"] for t in desk.trades}) == len(desk.trades)
    assert desk.lost() == pytest.approx(sum(t["pct"] * t["entry"] * t["shares"] for t in desk.trades) / 100 / cm.CAPITAL)


def test_a_run_that_takes_over_ends_with_the_same_trades(played):
    """What is stored is enough to go on."""
    days, whole = played
    first = _play(days, _desk(days), end=112)
    second = _desk(days, json.loads(first._row()))
    second.orders = []
    assert first.orders == []
    _play(days, second, start=112)
    assert second.trades == whole.trades and second.count == whole.count


def test_after_the_days_loss_nothing_is_entered():
    """The day's limit counts finished trades only."""
    desk = _desk(["A"])
    done = {"s": "X", "side": 1, "in": 40, "entry": 100.0, "shares": 2500, "stop": 98.0, "out": 50, "exit": 97.0, "why": "stop", "pct": -3.1}
    for trades, made in (([done], 0), ([done | {"pct": -2.9}], 1)):
        desk.trades, desk.orders = [dict(t) for t in trades], [(60, "A", 1, 0.01)]
        desk._begin(60, {"A": _quote(1000.0)})
        assert len(desk.trades) == 1 + made


def test_an_order_whose_minute_is_over_is_dropped_and_a_dear_one_refused():
    """No late trade, and none whose cost is large against the stock's moves."""
    desk = _desk(["A"])
    desk.orders = [(60, "A", 1, 0.01)]
    desk._begin(61, {"A": _quote(1000.0)})
    assert desk.trades == [] and desk.orders == [] and desk.count["no price"] == 1
    desk.orders = [(62, "A", 1, 0.01)]
    desk._begin(62, {"A": _quote(1000.0, spread=4.0)})
    assert desk.trades == [] and desk.count["cost too large"] == 1


def test_a_trade_is_written_in_its_own_minute():
    """Made or left: unsaved until it is stored; a database that is away leaves it so."""
    class Away:
        """Takes what it is given."""
        def connect(self):
            """Itself."""
            return self
        cursor = connect
        __enter__ = connect

        def __exit__(self, *gone):
            """Nothing."""

        def execute(self, *asked):
            """Nothing."""
        commit = execute
    desk = _desk(["A"])
    assert not desk.unsaved()
    desk.trades = [{"s": "A", "side": 1, "in": 60, "entry": 1000.0, "shares": 100, "stop": 990.0}]
    assert desk.unsaved() and not desk.store(_Broken()) and desk.unsaved() and desk.store(Away()) and not desk.unsaved()
    desk.trades[0]["out"] = 70
    assert desk.unsaved()


def test_a_stop_nobody_takes_is_tried_again():
    """The trade stays open until somebody is there."""
    desk = _desk(["A"])
    desk.trades = [{"s": "A", "side": 1, "in": 60, "entry": 1000.0, "shares": 100, "stop": 990.0}]
    bars = {"A": {60: (1000.0, 1000.0, 985.0, 986.0, 5.0)}}
    desk._leave(61, bars, {"A": {"last_price": 986.0, "depth": {"buy": [], "sell": []}}})
    assert desk.is_open()
    desk._leave(62, bars, {"A": _quote(980.0)})
    assert desk.trades[0]["exit"] == 980.0 and desk.trades[0]["why"] == "stop"


def test_the_confirmation():
    """Break, next candle, both sides; without the next candle there is none."""
    def k(closes, highs=None):
        c = np.asarray(closes, dtype=float)
        o = np.r_[100.0, c[:-1]]
        h = np.maximum(o, c) + 0.1
        return {"O": o, "H": h, "L": np.minimum(o, c) - 0.1, "C": c, "V": c}
    calm = [100.0] * 8
    up = k([*calm, 101.0, 102.0, *[102.0] * 61])
    assert cm.confirmed(up) == (9, 1) and cm.confirmed(up, bar=False) == (8, 1)
    assert cm.confirmed(k([*calm, 99.0, 98.0, *[98.0] * 61])) == (9, -1)
    assert cm.confirmed(k([*calm, 101.0, 101.05, *[101.0] * 61])) is None
    assert cm.confirmed(k([100.0] * 45 + [101.0, 102.0] + [102.0] * 24)) is None          # after 13:00


def test_the_chance_of_earning_back_the_cost():
    """Against drawn paths, and at the ends."""
    rng = np.random.default_rng(1)
    paths = np.cumsum(rng.normal(0, 0.03 / cm.SWING / math.sqrt(375 * 20), (4000, 200 * 20)), axis=1)
    up, down = np.argmax(paths >= 0.002, axis=1), np.argmax(paths <= -0.01, axis=1)
    hit = (paths.max(axis=1) >= 0.002) & ((paths.min(axis=1) > -0.01) | (up < down))
    assert cm.earns_back(0.002, 0.01, 0.03, 200) == pytest.approx(hit.mean(), abs=0.025)
    assert cm.earns_back(0.002, 0.01, 0.03, 10**6) == pytest.approx(0.01 / 0.012, abs=0.03)
    assert cm.earns_back(0.0, 0.01, 0.03, 10) == 1.0 and cm.earns_back(0.002, 0.01, 0.03, 0) == 0.0
    assert cm.earns_back(0.002, 0.01, 0.01, 200) < cm.earns_back(0.002, 0.01, 0.03, 200)


def test_the_sector():
    """The others decide, not the stock itself; three are needed."""
    sectors = dict.fromkeys("ABCD", "x") | dict.fromkeys("EFGHI", "y")
    moves = {"A": -0.05, "B": 0.01, "C": 0.02, "D": 0.03, **dict.fromkeys("EFGHI", 0.0)}
    assert cm.with_sector("A", 1, moves, sectors) and not cm.with_sector("A", -1, moves, sectors)
    assert not cm.with_sector("A", 1, {s: m for s, m in moves.items() if s != "B"}, sectors)
    assert not cm.with_sector("Z", 1, moves, sectors)


def test_the_usual_day_uses_only_sessions_before_today():
    """Fewer than 15, or bars of another shape: unknown, and nothing is raised."""
    index = pd.bdate_range(end=pd.Timestamp(DAY), periods=21)
    bars = pd.DataFrame({"Open": 100.0, "High": 102.0, "Low": 99.0, "Close": 100.0, "Volume": 1.0}, index=index)
    bars.iloc[-1, 1] = 500.0
    assert cm.usual_day(bars, DAY) == pytest.approx(0.03)
    assert cm.usual_day(bars.iloc[-10:], DAY) is None and cm.usual_day(pd.DataFrame(), DAY) is None


class _Broken:
    """A database that is away."""
    def connect(self):
        """Fails."""
        raise OSError("secret address")


def test_nothing_it_does_can_stop_the_live_run(caplog):
    """Errors are counted and kept from the log's words; the 13 models' trades are the same with and without it."""
    desk = _desk(["A"])
    desk.minute(40, None, None)
    assert desk.store(_Broken()) is False and desk.close(_Broken(), dt.datetime.now(dt.UTC), True) == "NOT STORED"
    assert desk.count["errors"] and "secret" not in caplog.text


def test_the_run_asks_the_desk_and_waits_for_its_open_trades(monkeypatch):
    """With the desk the thirteen models trade as without it."""
    monkeypatch.setattr(lp, "LONGEST", dt.timedelta(days=1))          # one run for the whole day
    days = {f"S{i}": _bars(i) for i in range(8)}

    def go(desk):
        """The day with this desk: the trades, and the minute it ended."""
        now = [dt.datetime(2026, 12, 31, 9, 15, tzinfo=lp.iv.IST)]
        session = lp.Session(now[0].date(), {s: s for s in days}, dict.fromkeys(days, (995.0, 1002.0, 990.0)))
        minute = lambda: lp.minute_of(now[0])
        lp.run(session, minutes=lambda before: {s: {before - 1: b[before - 1]} for s, b in days.items()}, books=lambda: {"quotes": {s: _quote(b[minute()][0]) for s, b in days.items()}},
               catch_up=lambda _: None, save=lambda _: None, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + dt.timedelta(seconds=s)), desk=desk)
        return session.trades, minute()

    class Slow:
        """Has something open until 15:12."""
        asked: list[int] = []

        def minute(self, now, bars, quotes):
            """Remember."""
            self.asked.append(now)

        def unsaved(self):
            """Never."""
            return False

        def is_open(self):
            """Until 15:12."""
            return self.asked[-1] < lp.OUT + 2
    alone, ended = go(None)
    beside, later = go(Slow())
    assert {m: [(t["s"], t["in"], t["out"], t["exit"]) for t in ts] for m, ts in alone.items()} == {m: [(t["s"], t["in"], t["out"], t["exit"]) for t in ts] for m, ts in beside.items()}
    assert (ended, later) == (lp.OUT, lp.OUT + 2) and Slow.asked[0] == 1
    assert cm.MODEL not in pm.MODELS and not any(cm.MODEL in v for v in lp.variants())


def test_the_table_for_the_page():
    """Open and finished trades; the sum is of the account; nothing stored is no error."""
    import live_paper_view as view
    done = {"s": "X", "side": 1, "in": 40, "entry": 100.0, "shares": 2500, "stop": 98.0, "out": 50, "exit": 97.0, "why": "stop", "pct": -3.1}
    live = {"s": "A", "side": -1, "in": 60, "entry": 1000.0, "shares": 100, "stop": 1010.0}
    rows, needed, made = view.careful([{"trades": [done, live], "count": {}}], {"A": _quote(990.0)})
    assert rows["stock"].tolist() == ["A", "X"] and needed == ["A"] and made == pytest.approx(-0.775) and 0 < rows["result %"].iloc[0] < 1 and rows["left"].tolist() == ["open", "10:05, stop"]
    assert view.careful([{"trades": [live]}], {})[0]["result %"].isna().all() and view.careful(None, {})[0].empty and view.careful([], {})[1:] == ([], 0.0)

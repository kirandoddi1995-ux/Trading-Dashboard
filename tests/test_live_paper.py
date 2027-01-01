"""live_paper.py: synthetic prices only, no network."""
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pytest

import live_paper as lp
import paper_models as pm

DAY = dt.date(2026, 12, 29)
IST = lp.iv.IST


def _bars(seed, minutes=375):
    """A made-up day of one stock."""
    rng = np.random.default_rng(seed)
    close = 1000.0 * np.exp(np.cumsum(rng.normal(0, 0.0012, minutes)))
    opened = np.concatenate([[1000.0], close[:-1]])
    wick = np.abs(rng.normal(0, 0.0005, (2, minutes))) * 1000
    return {m: (float(opened[m]), float(max(opened[m], close[m]) + wick[0, m]), float(min(opened[m], close[m]) - wick[1, m]), float(close[m]), 100.0 + m) for m in range(minutes)}


def _quote(price, spread=0.0, quantity=1e9):
    """Quote stand-in."""
    return {"last_price": price, "depth": {"buy": [{"price": price - spread, "quantity": quantity}], "sell": [{"price": price + spread, "quantity": quantity}]}}


def _play(days, yesterday, *, spread=0.0, start=1, end=lp.OUT + 1, session=None):
    """The same steps as `run`, minute by minute, at each minute's opening price."""
    session = session or lp.Session(DAY, {s: s for s in days}, yesterday)
    for now in range(start, end):
        session.learn({s: {now - 1: b[now - 1]} for s, b in days.items()}, now)
        quotes = {s: _quote(b[now][0], spread) for s, b in days.items()}
        session.begin(now, quotes)
        session.leave(now, quotes)
        session.look(now)
    return session


def test_the_live_signals_are_those_of_the_models_after_the_close():
    """Same stock, model, side, minute and price of entry as `paper_models.day_trades` on the finished day; nothing later decides an entry."""
    days = {f"S{i}": _bars(i) for i in range(12)}
    yesterday = {s: (990.0 + i, 1003.0, 985.0) for i, s in enumerate(days)}
    session = _play(days, yesterday)
    live = {(m, t["s"]): (t["side"], t["in"], round(t["entry"], 2)) for m, ts in session.trades.items() for t in ts}
    after = {}
    for s, b in days.items():
        for m, t in pm.day_trades(lp.day_so_far(b, pm.MINUTES), yesterday[s], s, DAY).items():
            after[(m, s)] = (t["side"], t["in"], round(t["entry"], 2))
    assert live == after and len(live) > 60
    assert session.open_at_the_end() == 0 and all(t["out"] >= t["in"] for ts in session.trades.values() for t in ts)
    assert session.count["candles"] == pm.UNTIL - pm.FROM + 1 and session.count["usable"] == 12 * session.count["candles"]


def test_a_run_that_takes_over_goes_on_with_the_open_trades_and_opens_none_twice():
    """A run that takes over goes on with the open trades and opens none twice."""
    days = {f"S{i}": _bars(i) for i in range(6)}
    yesterday = {s: (995.0, 1002.0, 990.0) for s in days}
    whole = _play(days, yesterday)
    first = _play(days, yesterday, end=152)
    stored = json.loads(json.dumps({**first.trades, lp.DAY: [dict(first.count)]}))
    second = lp.Session(DAY, {s: s for s in days}, yesterday, stored)
    for s, b in days.items():
        second.bars[s] = {m: b[m] for m in range(151)}
    second = _play(days, yesterday, start=152, session=second)
    keys = lambda x: sorted((m, t["s"], t["in"], t["out"], t["why"]) for m, ts in x.trades.items() for t in ts)
    assert keys(second) == keys(whole) and second.count["candles"] == whole.count["candles"]


def test_an_old_signal_is_missed_not_traded_late():
    """A start in the middle of the day trades nothing whose candle closed before it."""
    days = {f"S{i}": _bars(i) for i in range(6)}
    late = lp.Session(DAY, {s: s for s in days}, {})
    for s, b in days.items():
        late.bars[s] = {m: b[m] for m in range(200)}
    _play(days, {}, start=201, session=late)
    assert all(t["in"] >= 206 for ts in late.trades.values() for t in ts) and any(late.trades.values())
    waiting = lp.Session(DAY, {"A": "A"}, {})
    waiting.orders = [{"model": "coin", "s": "A", "side": 1, "risk": 0.01, "for": 100}]
    assert waiting.begin(102, {"A": _quote(100.0)}) == set() and not waiting.trades["coin"] and waiting.count["no_fill"] == 1 and not waiting.orders


def test_a_purchase_pays_the_sellers_price_and_walks_through_the_book():
    """A purchase pays the sellers price and walks through the book."""
    quote = {"depth": {"sell": [{"price": 101.0, "quantity": 10}, {"price": 100.0, "quantity": 10}, {"price": 0, "quantity": 0}], "buy": [{"price": 99.0, "quantity": 5}]}}
    assert lp.fill(quote, 10, True) == 100.0 and lp.fill(quote, 20, True) == 100.5 and lp.fill(quote, 40, True) == pytest.approx(100.75)
    assert lp.fill(quote, 5, False) == 99.0
    assert lp.fill({"depth": {"sell": [], "buy": []}}, 5, True) is None and lp.fill(None, 5, True) is None and lp.fill({}, 5, True) is None and lp.fill(quote, 0, True) is None


def _one(side=1, **more):
    """One stand-in."""
    session = lp.Session(DAY, {"A": "A"}, {})
    session.trades["hammer"] = [{"s": "A", "side": side, "in": 40, "entry": 100.0, "shares": 100, "stop": 100 - side, "target": 100 + 2 * side, "with": True, **more}]
    return session, session.trades["hammer"][0]


def test_a_stop_leaves_at_the_book_of_that_minute_and_a_target_only_when_passed():
    """A stop leaves at the book of that minute and a target only when passed."""
    session, trade = _one()
    session.bars["A"] = {40: (100, 101, 98.9, 99.5, 1)}
    session.leave(41, {"A": _quote(98.0, 0.5)})
    assert (trade["exit"], trade["why"], trade["out"]) == (97.5, "stop", 41)          # the price a buyer gives now, not the stop
    session, trade = _one()
    session.bars["A"] = {40: (100, 102.0, 99.5, 101, 1)}
    assert session.leave(41, {"A": _quote(101.0)}) == set() and "out" not in trade          # touched, not passed
    session.bars["A"][41] = (101, 102.1, 101, 102, 1)
    session.leave(42, {"A": _quote(101.0)})
    assert (trade["exit"], trade["why"]) == (102.0, "target")
    session, trade = _one(side=-1)
    session.bars["A"] = {40: (100, 101.0, 97.0, 99.5, 1)}
    session.leave(41, {"A": _quote(100.0, 0.25)})
    assert (trade["exit"], trade["why"]) == (100.25, "stop")          # both in one minute: the stop


def test_after_a_gap_the_minutes_count_in_their_order():
    """The target passed first and the stop later is the target, and the other way round, for a purchase and a sale."""
    up, down, flat = (100, 102.5, 100, 102, 1), (100, 100, 98, 99, 1), (100, 100.5, 99.5, 100, 1)
    for side, first, then, why in ((1, up, down, "target"), (1, down, up, "stop"), (-1, up, down, "stop"), (-1, (100, 100, 97, 98, 1), up, "target")):
        session, trade = _one(side=side)
        session.bars["A"] = {39: down, 45: then, 41: flat, 43: first}
        session.leave(46, {"A": _quote(100.0)})
        assert trade["why"] == why and trade["exit"] == (trade["target"] if why == "target" else 100.0)
    assert lp.first_hit(trade, {}) is None and lp.first_hit(trade, {lp.OUT: up}) is None


def test_without_a_buyer_the_trade_waits_and_at_1510_everything_is_left():
    """Without a buyer the trade waits and at 1510 everything is left."""
    session, trade = _one()
    session.bars["A"] = {40: (100, 101, 98, 99.5, 1)}
    session.leave(41, {})
    assert "out" not in trade
    session.leave(42, {"A": _quote(98.5)})
    assert trade["out"] == 42 and "last" not in trade and session.open_at_the_end() == 1
    session.leave(lp.OUT, {"A": _quote(103.0)})
    assert trade["last"] == 103.0 and trade["exit"] == 98.5 and session.open_at_the_end() == 0
    session, trade = _one()
    session.leave(lp.OUT, {"A": _quote(100.5)})
    assert (trade["why"], trade["exit"], trade["last"]) == ("15:10", 100.5, 100.5)


def test_the_result_is_after_all_charges_and_mirrors_for_a_sale():
    """The result is after all charges and mirrors for a sale."""
    trade = {"entry": 100.0, "shares": 2000, "side": 1}
    flat = lp.result(trade, 100.0)
    turnover = 400_000.0
    exchange = turnover * (lp.fees.EXCHANGE + lp.fees.SEBI)
    by_hand = 200_000 * 0.00025 + 200_000 * 0.00003 + exchange + 40 + 0.18 * (exchange + 40)
    assert flat == pytest.approx(-by_hand / 200_000 * 100) and -0.08 < flat < -0.05
    assert lp.result({**trade, "side": -1}, 100.0) == pytest.approx(flat) and lp.result(trade, 101.0) > 0.9 > lp.result({**trade, "side": -1}, 101.0)


def test_one_candle_of_the_provider_is_checked():
    """One candle of the provider is checked."""
    at = int(dt.datetime(2026, 12, 29, 9, 45, tzinfo=IST).timestamp() * 1000)
    raw = {"ts": at, "open": 10, "high": 12, "low": 9, "close": 11, "volume": 5}
    assert lp.one_bar(raw, DAY) == (30, (10.0, 12.0, 9.0, 11.0, 5.0))
    for bad in (None, {}, raw | {"high": 10.5}, raw | {"low": 0}, raw | {"close": "x"}, raw | {"close": math.nan}, raw | {"volume": -1}, raw | {"ts": at - 86_400_000}, raw | {"ts": at - 3_600_000}):
        assert lp.one_bar(bad, DAY) is None


def test_the_request_asks_for_minutes_and_keeps_only_finished_ones():
    """The request asks for minutes and keeps only finished ones."""
    at = int(dt.datetime(2026, 12, 29, 9, 45, tzinfo=IST).timestamp() * 1000)
    bar = {"open": 10, "high": 12, "low": 9, "close": 11, "volume": 5}
    asked = {}

    class Web:
        """Web stand-in."""
        status = 200

        @classmethod
        def get(cls, url, *, headers, params, timeout, allow_redirects):
            asked.update(params, url=url)
            data = {"NSE_EQ:A": {"instrument_token": "k1", "prev_ohlc": bar | {"ts": at}, "live_ohlc": bar | {"ts": at + 60_000}}, "NSE_EQ:B": {"instrument_token": "k2", "prev_ohlc": bar | {"ts": at - 60_000}, "live_ohlc": bar | {"ts": at}}, "x": 3}
            return type("R", (), {"status_code": cls.status, "json": lambda self: {"data": data}})()
    got = lp.last_minutes("t", {"A": "k1", "B": "k2", "C": "k3"}, DAY, 31, session=Web)
    assert {s: sorted(b) for s, b in got.items()} == {"A": [30], "B": [29, 30]} and asked["interval"] == "I1" and asked["instrument_key"] == "k1,k2,k3" and asked["url"] == lp.MINUTE_URL
    Web.status = 500
    with pytest.raises(OSError):
        lp.last_minutes("t", {"A": "k1"}, DAY, 31, session=Web)
    Web.status = 401
    with pytest.raises(PermissionError):
        lp.last_minutes("t", {"A": "k1"}, DAY, 31, session=Web)


def test_the_account_that_changes_itself_uses_finished_days_only_and_moves_to_what_worked():
    """The account that changes itself uses finished days only and moves to what worked."""
    names = lp.variants()
    assert len(names) == len(set(names)) == 52 and not any(n.startswith("coin") for n in names)
    start = lp.weights([])
    assert start["cash"] == pytest.approx(1 / 53) and sum(start.values()) == pytest.approx(1)
    bad = dict.fromkeys(names, -0.3)
    after = lp.weights([bad | {names[0]: 0.4}] * 60)
    assert after[names[0]] > 0.99 and after["cash"] < 0.01
    assert lp.weights([bad] * 60)["cash"] > 0.95          # all lose: the money rests
    unread = lp.weights([bad | {"coin|stop|all": 9.0, names[1]: None}])
    assert unread[names[1]] == unread["cash"] > unread[names[2]] and "coin|stop|all" not in unread
    assert lp.learner({"a": 0.5, "cash": 0.5}, {"a": 1.0}) == 0.5 and lp.learner({"a": 1.0}, {"a": None}) == 0.0


def test_the_market_is_described_hour_by_hour():
    """Sixty stocks rise 1% until 12:15 and give half back, twenty fall: the middle, the counts and the range; without enough stocks nothing is said."""
    rising = {m: (100.0, 101.0, 100.0, 100.0 + min(m + 1, 180) / 180 - max(0, m - 179) / 350, 1.0) for m in range(lp.OUT + 9)}
    falling = {m: (200.0, 200.0, 198.0, 199.0, 1.0) for m in range(lp.OUT)}
    late = {m: (5.0, 5.0, 5.0, 9.0, 1.0) for m in range(3, 20)}          # its open is not known
    found = lp.market({**{f"U{i}": rising for i in range(60)}, **{f"D{i}": falling for i in range(20)}, "X": late})
    assert [x[0] for x in found["at"]] == list(lp.MARKS) and all(x[2:] == [60, 80] for x in found["at"])
    assert found["at"][0][1] == pytest.approx(0.333, abs=0.001) and found["at"][2][1] == pytest.approx(1.0) and found["at"][-1][1] == pytest.approx(0.5, abs=0.001) and found["range"] == pytest.approx(1.0)
    assert lp.market({"U": rising}) == {"at": [], "range": None} == lp.market({})
    short = {f"U{i}": {m: b for m, b in rising.items() if m < 130} for i in range(60)}
    assert [x[0] for x in lp.market(short)["at"]] == [60, 120] and lp.market(short)["range"] is None


def test_the_days_rows():
    """The days rows."""
    trade = {"s": "A", "side": 1, "in": 40, "entry": 100.0, "shares": 2000, "stop": 99, "target": 102, "out": 50, "exit": 102.0, "why": "target", "last": 99.0}
    rows = {r["v"]: r for r in lp.day_rows({"hammer": [trade | {"with": i < 2} for i in range(5)], "engulfing": [{k: v for k, v in trade.items() if k != "last"} | {"with": True}]})}
    assert len(rows) == 56 and rows["hammer|stop|all"]["won"] == 5 and rows["hammer|hold|all"]["result"] < -1 < 1.9 < rows["hammer|stop|all"]["result"]
    assert rows["hammer|stop|with"] == {"v": "hammer|stop|with", "trades": 2, "won": 2, "result": None} and rows["engulfing|stop|all"]["trades"] == 0


class _Repo:
    """What the module asks of a database."""

    def __init__(self, days=()):
        self.days, self.wrote = list(days), []

    def connect(self):
        return self

    cursor = connect

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def commit(self):
        self.wrote.append("commit")

    def execute(self, sql, values=()):
        """Execute stand-in."""
        self.wrote.append((sql, values))
        self.rowcount = 1
        return self

    def fetchall(self):
        """Fetchall stand-in."""
        return self.days


def test_only_a_whole_day_after_the_trial_counts():
    """Only a whole day after the trial counts."""
    good = {"candles": 58, "usable": 58 * 9}
    stuck = {"s": "A", "side": 1, "in": 40, "entry": 100.0, "shares": 10, "stop": 99.0, "target": 102.0, "with": True}
    for others, counts in ((98, False), (99, True)):          # one trade nobody took at the end: at most 1%
        repo = _Repo()
        session = lp.Session(DAY, {}, {}, {lp.DAY: [good], "hammer": [stuck] + [stuck | {"s": f"B{i}", "out": 50, "exit": 99.0, "why": "stop", "last": 99.0} for i in range(others)]})
        lp.close_day(repo, session, dt.datetime(2026, 12, 29, 15, 15, tzinfo=IST), 10)
        stats = json.loads(next(w[1] for w in repo.wrote if w != "commit" and w[0] == lp.rl.INSERT_SQL)[4])[0]
        assert stats["counts"] is counts and stats["left_open"] == 1 and stats["trades"] == others + 1
    for day, count, counts in ((DAY, good, True), (dt.date(2026, 12, 28), good, False), (DAY, {"candles": 30, "usable": 300}, False), (DAY, {"candles": 58, "usable": 58 * 5}, False)):
        repo = _Repo([(dt.date(2026, 12, 28), [{"v": lp.variants()[0], "result": 50.0}], [{"counts": True}]), (dt.date(2026, 12, 29), [{"v": lp.variants()[0], "result": 50.0}], [{"counts": False}])])
        session = lp.Session(day, {}, {}, {lp.DAY: [count]})
        assert lp.close_day(repo, session, dt.datetime(2026, 12, 29, 15, 11, tzinfo=IST), 10) == "STORED"
        values = next(v for q, v in (w for w in repo.wrote if w != "commit") if q == lp.rl.INSERT_SQL)
        assert repo.wrote.count("commit") == 1 and [w[1][1] for w in repo.wrote if w != "commit" and w[0] == lp.KEEP_SQL] == [*pm.MODELS, lp.DAY]          # all in one step
        stats = json.loads(values[4])[0]
        assert values[:3] == ("models", lp.VERSION, day) and stats["counts"] is counts and len(json.loads(values[3])) == 56
        assert stats["market"] == {"at": [], "range": None}
        assert stats["weights"]["cash"] == pytest.approx(1 / 53, abs=1e-4)          # neither the trial day nor a day that did not count taught it anything


def _clocked(start):
    """A clock that only sleeping moves."""
    now = [start]

    def sleep(seconds):
        """Move it on; never longer than a minute."""
        assert 0 < seconds <= 65.01
        now[0] += dt.timedelta(seconds=seconds)
    return (lambda: now[0]), sleep


def test_the_run_ends_after_the_last_trade_is_left_and_writes_as_it_goes():
    """The run ends after the last trade is left and writes as it goes."""
    days = {f"S{i}": _bars(i) for i in range(4)}
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 44, 30, tzinfo=IST))
    session, saved = lp.Session(DAY, {s: s for s in days}, {}), []
    for s, b in days.items():
        session.bars[s] = {m: b[m] for m in range(29)}
    done = lp.run(session, minutes=lambda before: {s: {before - 1: b[before - 1]} for s, b in days.items()}, books=lambda: {"quotes": {s: _quote(b[lp.minute_of(clock())][0]) for s, b in days.items()}},
                  catch_up=lambda _: pytest.fail("nothing was missed"), save=lambda models: saved.append(set(models)), clock=clock, sleep=sleep)
    assert done is True and clock().time().replace(microsecond=0) == dt.time(15, 10, 5) and set().union(*saved) == {m for m, ts in session.trades.items() if ts}
    assert session.count["minutes"] == lp.OUT - 29 and session.count["fresh"] == 4 * (lp.OUT - 29)


def test_unread_minutes_are_read_again_and_a_provider_that_stays_away_ends_the_run():
    """Unread minutes are read again and a provider that stays away ends the run."""
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 40, tzinfo=IST))
    asked, again = [0], []

    def minutes(_):
        """Three of four minutes fail."""
        asked[0] += 1
        if asked[0] % 4:
            raise OSError("HTTP_500")
        return {}
    session = lp.Session(DAY, {"A": "A"}, {})
    assert lp.run(session, minutes=minutes, books=lambda: {"quotes": {}}, catch_up=lambda stocks: again.append((clock(), stocks)), save=lambda _: None, clock=clock, sleep=sleep) is True
    assert again and all(b[0] - a[0] >= lp.AGAIN and a[1] == ["A"] for a, b in zip(again, again[1:], strict=False)) and session.count["unread"] > 100
    for answer, text in (({"error": "HTTP_500"}, "minutes one after"), ({"error": "AUTH_REQUIRED"}, "rejected")):
        clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 20, tzinfo=IST))
        with pytest.raises(lp.NoTrading, match=text):
            lp.run(lp.Session(DAY, {}, {}), minutes=lambda _: {}, books=lambda a=answer: a, catch_up=lambda _: None, save=lambda _: None, clock=clock, sleep=sleep)


def test_a_stock_without_its_opening_minute_is_read_again_before_the_first_signal():
    """29 December: the run began at 9:05, no request failed, and 49 stocks without the first minute were left out all day."""
    days = {f"S{i}": _bars(i) for i in range(4)}
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 5, 50, tzinfo=IST))
    session, again = lp.Session(DAY, {s: s for s in days}, {}), []

    def catch_up(stocks):
        """The provider's own history has every minute."""
        again.append((lp.minute_of(clock()), sorted(stocks)))
        for s in stocks:
            session.bars[s] |= {m: b for m, b in days[s].items() if m < lp.minute_of(clock())}
    lost = {("S1", 0), ("S2", 100), ("S2", 101), ("S3", 200), ("S3", 201), ("S3", 202)}
    assert lp.run(session, minutes=lambda before: {s: {before - 1: b[before - 1]} for s, b in days.items() if (s, before - 1) not in lost}, books=lambda: {"quotes": {s: _quote(b[lp.minute_of(clock())][0]) for s, b in days.items()}},
                  catch_up=catch_up, save=lambda _: None, clock=clock, sleep=sleep) is False          # at 14:41 it makes room for the next run; every signal is seen by then
    assert again == [(5, ["S1"]), (203, ["S3"])]          # two lost minutes are allowed
    assert session.count["candles"] == 58 and session.count["usable"] == 4 * 58 and session.count["read again"] == 2


def test_a_slow_repair_never_costs_a_minute_and_a_failing_stock_waits():
    """After an outage 60 stocks miss everything and each request takes 9 seconds: some are read every minute, none twice in AGAIN, and every candle is looked at."""
    b = _bars(1)
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 30, 0, tzinfo=IST))
    session, asked = lp.Session(DAY, {f"S{i}": "k" for i in range(60)}, {}), []

    def catch_up(stocks):
        """Slow; S0 is never answered."""
        asked.append((clock(), stocks[0]))
        sleep(9)
        if stocks[0] != "S0":
            session.bars[stocks[0]] |= {m: x for m, x in b.items() if m < lp.minute_of(clock())}
    lp.run(session, minutes=lambda before: {s: {before - 1: b[before - 1]} for s in session.bars}, books=lambda: {"quotes": {}}, catch_up=catch_up, save=lambda _: None, clock=clock, sleep=sleep)
    assert session.count["candles"] == 58 and session.count["minutes"] == lp.LONGEST // dt.timedelta(minutes=1) and {s for _, s in asked} == set(session.bars)
    bad = [at for at, s in asked if s == "S0"]
    assert len(bad) > 10 and all(y - x >= lp.AGAIN for x, y in zip(bad, bad[1:], strict=False)) and len(asked) == 59 + len(bad)


def test_a_used_up_run_makes_room_and_failed_writing_is_tried_again():
    """A used up run makes room and failed writing is tried again."""
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 5, tzinfo=IST))
    begun, tries = clock(), []

    def save(models):
        """Fails the first time."""
        tries.append(set(models))
        if len(tries) == 1:
            raise RuntimeError("postgres://secret")
    session = lp.Session(DAY, {"A": "A"}, {}, {"hammer": [{"s": "A", "side": 1, "in": 1, "entry": 100.0, "shares": 10, "stop": 99.0, "target": 102.0, "with": True}]})
    bar = (100.0, 103.0, 99.5, 101.0, 5.0)
    assert lp.run(session, minutes=lambda before: {"A": {before - 1: bar}}, books=lambda: {"quotes": {"A": _quote(101.0)}}, catch_up=lambda _: None, save=save, clock=clock, sleep=sleep) is False
    assert lp.LONGEST <= clock() - begun < lp.LONGEST + dt.timedelta(minutes=2) and "hammer" in tries[0] and "hammer" in tries[1] and session.count["unsaved"] == 1


def test_a_trade_that_could_not_be_written_is_tried_again_before_the_run_makes_room():
    """The last minute's trade fails to be written: the run stays for one more, and for LAST_TRIES at most."""
    for heals in (True, False):
        clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 5, tzinfo=IST))
        begun, kept = clock(), []

        def save(models, clock=clock, begun=begun, kept=kept, heals=heals):
            """Fails in the last minutes of the run."""
            if clock() - begun > lp.LONGEST - dt.timedelta(minutes=2) and not (heals and clock() - begun >= lp.LONGEST):
                raise OSError("no")
            kept.append(set(models))
        session = lp.Session(DAY, {"A": "A"}, {}, {"hammer": [{"s": "A", "side": 1, "in": 1, "entry": 100.0, "shares": 10, "stop": 99.0, "target": 102.0, "with": True}]})
        last = lp.minute_of(begun + lp.LONGEST) - 1
        bars = lambda before, last=last: {"A": {before - 1: (100.0, 103.0 if before >= last else 101.0, 99.5, 101.0, 5.0)}}
        assert lp.run(session, minutes=bars, books=lambda: {"quotes": {"A": _quote(101.0)}}, catch_up=lambda _: None, save=save, clock=clock, sleep=sleep) is False
        assert any("hammer" in k for k in kept) is heals and clock() - begun <= lp.LONGEST + lp.LAST_TRIES + dt.timedelta(minutes=2)


def test_the_end_is_written_before_the_day_is_stored():
    """Writing fails at 15:10: the run tries again and only then says that it is over; when it never works it ends at 15:15, and `close_day` writes the trades with the day or fails."""
    for fails, end in ((2, dt.time(15, 12)), (999, dt.time(15, 15))):
        clock, sleep = _clocked(dt.datetime(2026, 12, 29, 15, 8, 30, tzinfo=IST))
        kept, tries = [], [0]

        def save(models, kept=kept, tries=tries, fails=fails, clock=clock):
            """Fails so many times from 15:10 on."""
            if clock().time() >= dt.time(15, 10):
                tries[0] += 1
                if tries[0] <= fails:
                    raise OSError("no")
            kept.append(set(models))
        session = lp.Session(DAY, {"A": "A"}, {}, {"hammer": [{"s": "A", "side": 1, "in": 40, "entry": 100.0, "shares": 10, "stop": 90.0, "target": 130.0, "with": True}]})
        assert lp.run(session, minutes=lambda _: {}, books=lambda: {"quotes": {"A": _quote(101.0)}}, catch_up=lambda _: None, save=save, clock=clock, sleep=sleep) is True
        assert clock().time().replace(second=0, microsecond=0) == end and any("hammer" in k for k in kept) is (fails == 2) and session.trades["hammer"][0]["why"] == "15:10"


def test_an_answer_that_takes_too_long_fills_nothing():
    """An order for 10:00 whose prices arrive at 10:01 is dropped."""
    clock, sleep = _clocked(dt.datetime(2026, 12, 29, 9, 59, 30, tzinfo=IST))

    def books():
        """The first answer takes a minute, then the run is broken off."""
        if clock().minute != 0:
            raise PermissionError("stop")
        sleep(56)
        return {"quotes": {"A": _quote(101.0)}}
    session = lp.Session(DAY, {"A": "A"}, {})
    session.orders = [{"model": "hammer", "s": "A", "side": 1, "risk": 0.01, "for": 45}]
    with pytest.raises(lp.NoTrading):
        lp.run(session, minutes=lambda _: {}, books=books, catch_up=lambda _: None, save=lambda _: None, clock=clock, sleep=sleep)
    assert not session.trades["hammer"] and session.count["no_fill"] == 1


def test_the_calendar_decides():
    """The calendar decides."""
    assert lp.open_today(dt.datetime(2026, 12, 29, 9, 5, tzinfo=IST)) and lp.open_today(dt.datetime(2026, 12, 29, 15, 11, tzinfo=IST)) and not lp.open_today(dt.datetime(2026, 12, 29, 15, 12, tzinfo=IST)) and not lp.open_today(dt.datetime(2026, 12, 27, 11, 0, tzinfo=IST))
    with pytest.raises(lp.NoTrading):
        lp.open_today(dt.datetime(2030, 1, 2, 11, 0, tzinfo=IST))


def test_it_cannot_order_and_says_nothing_of_a_trade_in_the_public_log(monkeypatch, caplog):
    """It cannot order and says nothing of a trade in the public log."""
    text = Path(lp.__file__).read_text(encoding="utf-8")
    assert "/order" not in text and ".post(" not in text and ".put(" not in text
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert lp.main([]) == 2
    sql = (Path(lp.__file__).parent / "sql/live_paper.sql").read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in sql and "GRANT SELECT,INSERT,UPDATE ON quant_app.live_paper TO quant_app_runtime" in sql and "DELETE" not in sql


def test_the_whole_run_reads_the_day_so_far_goes_on_and_stores_the_day(monkeypatch, caplog):
    """`main` with everything outside replaced: a stock that cannot be read is left out, the open trades are taken over, the end is stored, and no price or name is logged."""
    import fundamental_load as fl
    import pandas as pd
    opened = {"s": "AAA", "side": 1, "in": 40, "entry": 100.0, "shares": 10, "stop": 99.0, "target": 102.0, "with": True}

    class Db(_Repo):
        """Answers the two questions asked at the start."""
        stored = False

        def execute(self, sql, values=()):
            """The open trades for LIVE_SQL, no counted day."""
            super().execute(sql, values)
            self.days = [("hammer", [dict(opened)]), (lp.DAY, [{"candles": 20}])] if sql == lp.LIVE_SQL else []
            return self

        def fetchone(self):
            """Whether the day is stored already."""
            return (1,) if self.stored else None
    db, seen = Db(), {}
    bars = pd.DataFrame([[100.0, 101.0, 99.5, 100.5, 7.0]] * 3, columns=["Open", "High", "Low", "Close", "Volume"], index=pd.to_datetime(["2026-12-29 09:15", "2026-12-29 09:16", "2026-12-29 09:17"]))

    def minutes(_client, _token, key, _day, *, now):
        """Two stocks, one of which always fails."""
        if key == "k2":
            raise OSError("no")
        return bars

    def run(session, **how):
        """Instead of the day: use what the run is given once."""
        seen.update(session=session)
        how["save"]({"hammer"})
        assert how["clock"]().tzinfo is not None
        return seen.get("over", True)
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(fl, "Db", lambda url: db)
    monkeypatch.setattr(lp.past, "stock_keys", lambda repo, day: {"AAA": "k1", "BBB": "k2"})
    monkeypatch.setattr(lp, "fetch_daily_candles", lambda *a, **k: pd.DataFrame())
    monkeypatch.setattr(lp.orb, "fetch_minutes", minutes)
    monkeypatch.setattr(lp, "open_today", lambda now: True)
    monkeypatch.setattr(lp, "minute_of", lambda at: 30)
    monkeypatch.setattr(lp, "run", run)
    monkeypatch.setattr(lp.time, "sleep", lambda s: None)
    caplog.set_level("INFO")
    assert lp.main([]) == 0
    session = seen["session"]
    assert session.bars == {"AAA": {m: (100.0, 101.0, 99.5, 100.5, 7.0) for m in range(3)}, "BBB": {}} and session.trades["hammer"] == [opened] and session.count["candles"] == 20 and session.yesterday["AAA"] is pm.UNKNOWN
    asked = [w[0] for w in db.wrote if w != "commit"]
    assert lp.rl.INSERT_SQL in asked and asked.count(lp.KEEP_SQL) == 2 + len(pm.MODELS) + 1 + 1 + 3 and [w[1][1] for w in db.wrote if w[0] == lp.KEEP_SQL][:4] == ["hammer", lp.DAY, "careful", lp.day_minutes.MODEL] and "STORED" in caplog.text
    db.wrote, seen["over"] = [], False
    assert lp.main([]) == 0 and "making room" in caplog.text and lp.rl.INSERT_SQL not in [w[0] for w in db.wrote]
    Db.stored = True
    assert lp.main([]) == 0 and "stored already" in caplog.text
    Db.stored = False
    monkeypatch.setattr(lp, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("postgres://secret")))
    assert lp.main([]) == 1
    monkeypatch.setattr(lp.orb, "fetch_minutes", lambda *a, **k: (_ for _ in ()).throw(PermissionError("t")))
    assert lp.main([]) == 1
    monkeypatch.setattr(lp, "open_today", lambda now: False)
    assert lp.main([]) == 0
    assert "secret" not in caplog.text and "AAA" not in caplog.text and "100.5" not in caplog.text

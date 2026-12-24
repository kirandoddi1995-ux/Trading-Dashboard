"""PREREG8 on invented prices: signals by hand, buys and sales mirrored, nothing looks ahead, exits worst case first, the looks follow the registered words."""
import datetime as dt
import json
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import alert_rule_study as past
import paper_models as pm

DAY = dt.date(2026, 12, 28)
NAN = float("nan")


def day(changes=None, base=100.0, wide=0.1):
    """356 usable minutes: every five-minute candle opens and closes at `base` and reaches `wide` to both sides. `changes` {candle: (open, high, low, close)}."""
    rows = []
    for k in range(pm.CANDLES + 1):
        o, h, l, c = (changes or {}).get(k, (base, base + wide, base - wide, base))
        rows += [(o, max(o, c), min(o, c), o), (o, h, min(o, c), o), (o, max(o, c), l, o), (o, max(o, c), min(o, c), c), (c, c, c, c)]
    frame = pd.DataFrame(rows[:pm.MINUTES], columns=["Open", "High", "Low", "Close"], index=pd.date_range(f"{DAY} 09:15", periods=pm.MINUTES, freq="min"))
    return frame.assign(Volume=1000.0)


def random_day(seed, step=0.08):
    """A noisy day."""
    rng = np.random.default_rng(seed)
    close = 100 + np.cumsum(rng.normal(0, step, pm.MINUTES))
    opened = np.concatenate([[100.0], close[:-1]])
    return pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) + rng.uniform(0, step, pm.MINUTES), "Low": np.minimum(opened, close) - rng.uniform(0, step, pm.MINUTES), "Close": close, "Volume": rng.uniform(500, 1500, pm.MINUTES)},
                        index=pd.date_range(f"{DAY} 09:15", periods=pm.MINUTES, freq="min"))


def known(before=NAN, high=NAN, low=NAN):
    """What is known of yesterday."""
    return before, high, low


def first(changes, before=NAN, **kw):
    """The rules' first signals of a built day; `before` is yesterday's last price or (last, high, low)."""
    out = pm.signals(pm.candles(day(changes, **kw)), before if isinstance(before, tuple) else known(before), 1)
    out.pop("coin")
    return out


def test_five_minute_candles_and_vwap():
    """The third candle's four prices come through; VWAP is the running one-minute average price."""
    bars = random_day(3)
    k = pm.candles(bars)
    assert len(k["C"]) == 71 and k["O"][2] == bars["Open"].iloc[10] and k["C"][2] == bars["Close"].iloc[14] and k["H"][2] == bars["High"].iloc[10:15].max() and k["L"][2] == bars["Low"].iloc[10:15].min()
    typical = (bars["High"] + bars["Low"] + bars["Close"]) / 3
    assert k["V"][2] == pytest.approx(np.average(typical[:15], weights=bars["Volume"][:15]))


def turn(changes):
    """The changes mirrored around 100."""
    return {k: (200 - o, 200 - l, 200 - h, 200 - c) for k, (o, h, l, c) in changes.items()}


def turned_day(before):
    """Yesterday mirrored: its high becomes its low."""
    return tuple(200 - x for x in (before[0], before[2], before[1])) if isinstance(before, tuple) else 200 - before


FLAT = {k: (100, 100.1, 99.9, 100) for k in range(80)}
FALL = {8: (100, 100.05, 99.9, 99.95), 9: (99.95, 99.96, 99.85, 99.9), 10: (99.9, 99.91, 99.75, 99.8)}


@pytest.mark.parametrize("rule, changes, before, at", [
    ("range_break", {10: (100, 100.3, 100, 100.2)}, NAN, 10),
    ("failed_break", {9: (100, 100, 99.7, 99.8), 11: (99.8, 100, 99.8, 99.95), 10: (99.8, 99.85, 99.7, 99.8)}, NAN, 11),
    ("failed_break", {3: (100, 100, 99.7, 99.8)}, NAN, 5),
    ("vwap_pullback", {**{k: (100.05, 100.09, 100.05, 100.08) for k in range(5, 12)}, 12: (100.08, 100.09, 99.95, 100.08)}, NAN, 12),
    ("stretch_back", {20: (100, 100, 97.9, 97.9)}, NAN, 20),
    ("gap_go", {5: (100, 100.1, 99.9, 100.05)}, 98.9, 5),
    ("gap_fade", {5: (100, 100.1, 99.9, 100.05)}, 101.5, 5),
    ("day_trap", {10: (100, 100, 99.4, 99.6)}, known(100, 101, 99.5), 10), ("day_trap", {10: (100, 100, 99.4, 99.45), 11: (99.5, 99.6, 99.5, 99.6)}, known(100, 101, 99.5), 11), ("day_trap", {10: (100, 100, 99.4, 99.45), 11: (99.5, 99.5, 99.5, 99.5), 12: (99.5, 99.6, 99.5, 99.6)}, known(100, 101, 99.5), 12),
    ("day_trap", {10: (100, 100, 99.4, 99.45), 11: (99.45, 99.5, 99.4, 99.48), 12: (99.48, 99.6, 99.48, 99.6)}, known(100, 101, 99.5), 12),
    ("morning_trend", {11: (100, 101.1, 100, 101.0)}, NAN, 11),
    ("engulfing", {**FALL, 11: (99.79, 99.95, 99.78, 99.92)}, NAN, 11),
    ("hammer", {**FALL, 11: (99.8, 99.82, 99.6, 99.81)}, NAN, 11),
    ("inside_break", {10: (100, 100.08, 99.95, 100), 11: (100, 100.3, 100, 100.2)}, NAN, 11),
    ("three_in_a_row", {8: (100, 100.05, 100, 100.02), 9: (100.02, 100.06, 100.02, 100.04), 10: (100.04, 100.08, 100.04, 100.06)}, NAN, 10),
    ("big_candle", {10: (100, 100.5, 100, 100.45)}, NAN, 10)])
def test_every_rule_buys_where_it_says_and_sells_in_the_mirror(rule, changes, before, at):
    """One built day a rule; the same day mirrored around 100 sells at the same candle."""
    assert first(changes, before)[rule] == (at, 1)
    assert first(turn(changes), turned_day(before))[rule] == (at, -1)


@pytest.mark.parametrize("rule, changes, before", [
    ("range_break", {4: (100, 100.3, 100, 100.2), 5: (100.2, 100.3, 100.2, 100.25)}, NAN), ("engulfing", {**FALL, 11: (99.85, 99.95, 99.78, 99.92)}, NAN), ("engulfing", {**FALL, 10: (99.7, 99.91, 99.7, 99.8), 11: (99.79, 99.95, 99.78, 99.92)}, NAN),
    ("hammer", {**FALL, 11: (99.8, 99.82, 99.6, 99.72)}, NAN), ("inside_break", {10: (100, 100.08, 99.85, 100), 11: (100, 100.3, 100, 100.2)}, NAN), ("three_in_a_row", {8: (100, 100.05, 100, 100.04), 9: (100, 100.06, 100, 100.02), 10: (100.02, 100.08, 100.02, 100.06)}, NAN),
    ("range_break", {10: (100, 100.3, 100, 100.1)}, NAN), ("range_break", {4: (100, 100.3, 100, 100.2)}, NAN), ("range_break", {63: (100, 100.3, 100, 100.2)}, NAN), ("failed_break", {9: (100, 100, 99.7, 99.8), 10: (99.8, 99.85, 99.7, 99.8), 11: (99.8, 99.9, 99.8, 99.85)}, NAN),
    ("stretch_back", {20: (100, 100, 98.1, 98.1)}, NAN), ("gap_go", {5: (100, 100.1, 99.9, 100.05)}, 99.1), ("gap_go", {5: (100, 100.1, 99.9, 100.05)}, NAN), ("gap_go", {6: (100, 100.1, 99.9, 100.05)}, 99.0), ("gap_fade", {5: (100, 100.1, 99.9, 100.05)}, 100.9),
    ("day_trap", {10: (100, 100, 99.5, 99.6)}, known(100, 101, 99.5)), ("day_trap", {10: (100, 100, 99.4, 99.5)}, known(100, 101, 99.5)), ("day_trap", {0: (99.4, 100, 99.4, 100), 10: (100, 100, 99.3, 99.6)}, known(100, 101, 99.5)), ("day_trap", {10: (100, 100, 99.4, 99.6)}, NAN),
    ("day_trap", {3: (100, 100, 99.4, 99.45), 4: (99.45, 99.6, 99.6, 99.6), 5: (99.6, 99.7, 99.6, 99.6), 6: (99.6, 99.7, 99.6, 99.6)}, (100, 101, 99.7)),
    ("morning_trend", {12: (100, 101.1, 100, 101.0)}, NAN), ("morning_trend", {11: (100, 101.1, 100, 100.9)}, NAN), ("engulfing", {**FALL, 11: (99.79, 99.95, 99.78, 99.89)}, NAN), ("engulfing", {**FALL, 9: (99.95, 100.0, 99.85, 99.97), 11: (99.79, 99.95, 99.78, 99.92)}, NAN),
    ("hammer", {**FALL, 11: (99.8, 99.95, 99.6, 99.81)}, NAN), ("hammer", {11: (99.8, 99.82, 99.6, 99.81)}, NAN), ("inside_break", {10: (100, 100.08, 99.95, 100), 11: (100, 100.3, 100, 100.1)}, NAN), ("inside_break", {10: (100, 100.12, 99.95, 100), 11: (100, 100.3, 100, 100.2)}, NAN),
    ("three_in_a_row", {8: (100, 100.05, 100, 100.02), 9: (100.02, 100.06, 100.02, 100.04)}, NAN), ("big_candle", {10: (100, 100.45, 100, 100.45)}, NAN), ("big_candle", {10: (100, 100.6, 100, 100.45)}, NAN), ("vwap_pullback", {**{k: (100.05, 100.09, 100.05, 100.08) for k in range(7, 12)}, 12: (100.08, 100.09, 99.95, 100.08)}, NAN)])
def test_a_near_miss_is_no_signal(rule, changes, before):
    """Exactly at the line, one candle too early or late, a missing part: the rule stays silent, for a buy and for the mirrored sale."""
    assert first(changes, before).get(rule, (None, 0))[0] not in changes
    assert first(turn(changes), turned_day(before)).get(rule, (None, 0))[0] not in changes


def test_a_candle_that_says_buy_and_sell_says_nothing():
    """Closes above the range at candle 3 and below it at 4: at 5 and 6 both failed breaks speak, so neither counts; at 7 only the one from below is left."""
    assert first({3: (100, 100.2, 100, 100.2), 4: (100, 100, 99.8, 99.8)})["failed_break"] == (7, 1)


def test_nothing_after_the_entry_minute_changes_a_signal_or_what_happened_before():
    """Two hundred noisy days: with the future replaced after the exit of a trade, model by model, the same trade comes out; with it replaced after the entry, the same entry and side."""
    other = random_day(999, 0.5)
    checked = 0
    for seed in range(40):
        bars = random_day(seed)
        found = pm.day_trades(bars, (99.0, 100.4, 99.7), "X", DAY)
        for model, t in found.items():
            for cut, same in ((t["in"], ("side", "in", "entry")), (t["out"], ("side", "in", "entry", "out", "exit", "why", "pct"))):
                changed = bars.copy()
                changed.iloc[cut + 1:] = other.iloc[cut + 1:]
                again = pm.day_trades(changed, (99.0, 100.4, 99.7), "X", DAY)[model]
                assert all(again[x] == t[x] for x in same)
                checked += 1
    assert checked > 600


def built(changes, at=20, side=1):
    """The trade of a signal at candle 20 on a flat day (range 0.2, so risk 0.4% by the floor): in at the open of minute 106, 100; stop 99.6, target 100.8. `changes` {minute: (open, high, low, close)}."""
    bars = day()
    for m, row in changes.items():
        bars.iloc[m, :4] = row
    return pm.trade(bars, pm.candles(bars), at, side)


@pytest.mark.parametrize("changes, side, out, price, why", [
    ({}, 1, 355, 100, "15:10"), ({120: (100, 100, 99.6, 100)}, 1, 120, 99.6, "stop"), ({120: (100, 100.8, 100, 100)}, 1, 120, 100.8, "target"), ({120: (100, 101, 99, 100)}, 1, 120, 99.6, "stop"),
    ({120: (99, 99, 98.9, 99)}, 1, 120, 99, "stop"), ({120: (101, 101, 101, 101)}, 1, 120, 101, "target"), ({120: (101, 101, 99, 101)}, 1, 120, 101, "target"), ({106: (100, 100.8, 100, 100)}, 1, 106, 100.8, "target"), ({105: (100, 101, 99, 100)}, 1, 355, 100, "15:10"),
    ({355: (100.5, 102, 98, 100)}, 1, 355, 100.5, "15:10"), ({120: (100, 100.4, 100, 100)}, -1, 120, 100.4, "stop"), ({120: (100, 100, 99.2, 100)}, -1, 120, 99.2, "target")])
def test_the_trade_by_hand(changes, side, out, price, why):
    """Stop, target, both in a minute, opens past them, the entry minute itself, the minute before it, the 15:10 open; and a sale."""
    t = built(changes, side=side)
    assert (t["in"], t["entry"], t["out"], t["why"]) == (106, 100, out, why) and t["exit"] == pytest.approx(price) and t["pct"] == pytest.approx((price / 100 - 1) * 100 * side)


def test_the_risk_follows_the_days_candles_between_its_limits():
    """Mean range 0.6: risk 0.9%; mean range 4: the 1.5% limit. A later wide candle does not count."""
    for wide, risk in ((0.3, 0.9), (2.0, 1.5)):
        bars = day({30: (100, 150, 50, 100)}, wide=wide)
        bars.iloc[106:] = bars.iloc[105]
        bars.iloc[120, 2] = 100 - risk
        t = pm.trade(bars, pm.candles(day(wide=wide)), 20, 1)
        assert t["why"] == "stop" and t["exit"] == pytest.approx(100 - risk)


def test_the_coin_is_fixed_by_day_and_name_and_fair():
    """Same day and name: same coin. Over many names both sides and the whole window come up."""
    k = pm.candles(day())
    coins = [pm.signals(k, pm.UNKNOWN, pm._seed(DAY, n))["coin"] for n in range(3000)]
    assert coins[0] == pm.signals(k, pm.UNKNOWN, pm._seed(DAY, 0))["coin"] and {c for c, _ in coins} == set(range(5, 63)) and abs(np.mean([s for _, s in coins])) < 0.06


def test_the_gap_needs_a_session_that_reached_the_afternoon_and_no_unread_month():
    """The day after opens 1% above. The session before: complete (with six minutes missing, so without trades itself): a gap. Stopping at 9:54, or an unread month between: no gap."""
    c = day({5: (100, 100.1, 99.9, 100.05)})
    later = c.set_axis(c.index + pd.Timedelta(days=1))
    holes = day(base=98.0).drop(day().index[30:36])
    for parts, gap in (([pd.concat([holes, later])], True), ([holes, later], True), ([holes, pd.DataFrame(), later], True), ([holes.iloc[:40], later], False), ([holes, None, later], False), ([later], False)):
        out = [found for _, found in pm.stock_days(parts, "X")]
        assert ("gap_go" in out[-1]) is gap and (len(out) == 1 or out[0] is None)


def days_of(values):
    """{day: value}."""
    return {dt.date(2024, 1, 1) + dt.timedelta(days=i): float(v) for i, v in enumerate(values)}


def test_the_look_asks_both_questions(monkeypatch):
    """A candidate pays and beats the coin; one that loses less than the coin does not pay; one like the coin beats nothing; 119 days give a count."""
    monkeypatch.setattr(pm.rl, "DRAWS", 400)
    rng = np.random.default_rng(1)
    noise = lambda mean, n=200: days_of(mean + rng.normal(0, 0.05, n))          # noqa: E731
    out = pm.look({"coin": noise(-0.2), "hammer": noise(0.1), "engulfing": noise(-0.1), "gap_go": noise(-0.2), "big_candle": noise(0.5, 119)})
    assert [out[m]["status"] for m in ("hammer", "engulfing", "gap_go", "big_candle", "coin", "stretch_back")] == ["CANDIDATE", "NOT SHOWN", "NOT SHOWN", "TOO FEW DAYS", "CONTROL", "TOO FEW DAYS"]
    assert (out["engulfing"]["pays"], out["engulfing"]["beats_coin"], out["gap_go"]["beats_coin"]) == (False, True, False) and "mean" not in out["big_candle"] and out["hammer"]["over_coin"] == pytest.approx(0.3, abs=0.02)


def test_the_study_reads_every_month_and_refuses_too_many_gaps(monkeypatch):
    """Six stocks, one day each: five trades make a day's result; with a tenth of the months unread there is no verdict."""
    monkeypatch.setattr(pm.rl, "DRAWS", 50)
    out = pm.study({f"S{i}": str(i) for i in range(6)}, lambda key, a, b: random_day(int(key)) if a.month == 12 else pd.DataFrame(), dt.date(2026, 11, 1), dt.date(2026, 12, 31))
    assert (out["months"], out["unread"], out["days"], out["stocks"]) == (12, 0, 6, 6) and out["described"]["coin"]["trades"] == 6 and out["look"]["coin"] == {"status": "TOO FEW DAYS", "days": 1}
    out = pm.study({f"S{i}": str(i) for i in range(5)}, lambda key, a, b: None if key == "0" else pd.DataFrame(), dt.date(2026, 12, 1), dt.date(2026, 12, 31))
    assert out["status"] == "NO VERDICT" and "look" not in out


def test_a_days_result_needs_five_trades_and_is_after_cost():
    """Four trades: none. Five of +1%: 0.8%."""
    assert pm.daily_mean([{"pct": 1.0}] * 4) is None and pm.daily_mean([{"pct": 1.0}] * 5) == pytest.approx(0.8)


def test_the_account_takes_the_first_five_signals():
    """Seven trades: the five earliest, 2,00,000 each in whole shares, rupees after cost."""
    t = {f"S{i}": {"side": 1, "in": 40 + i, "out": 355, "entry": 1500.0, "exit": 1515.0, "why": "15:10", "pct": 1.0} for i in range(7)}
    out = pm.account(t, DAY)
    assert [r["stock"] for r in out] == ["S0", "S1", "S2", "S3", "S4"] and out[0] == {"stock": "S0", "side": "buy", "in_at": "09:55", "in": 1500.0, "out_at": "15:10", "out": 1515.0, "why": "15:10", "shares": 133, "rupees": 1596}


class Repo:
    """Keeps what is inserted; the same day twice is kept once."""

    def __init__(self):
        """Empty."""
        self.rows = {}

    @contextmanager
    def connect(self):
        """One connection with one cursor."""
        repo = self

        class Cursor:
            """Notes the insert."""

            rowcount = 0

            def __enter__(self):
                """Itself."""
                return self

            def __exit__(self, *args):
                """Nothing to close."""

            def execute(self, sql, args):
                """ON CONFLICT DO NOTHING."""
                self.rowcount = int(args[:3] not in repo.rows)
                repo.rows.setdefault(args[:3], args[3:])
        yield SimpleNamespace(cursor=Cursor, commit=lambda: None)


def test_the_day_is_stored_once_and_only_when_nearly_complete():
    """Twenty stocks with one failed read: stored, one entry a model, no NaN. Again: already stored. Two failed: refused. No minutes at all: no session."""
    keys = {f"S{i}": str(i) for i in range(20)}
    now, closes = dt.datetime(2026, 12, 28, 16, 20), lambda key: (100.0, 101.0, 99.0)

    def read(bad):
        """Minutes of one stock; the first `bad` fail."""
        def minutes(key):
            """One stock."""
            if int(key) < bad:
                raise ConnectionError("down")
            return random_day(int(key))
        return minutes
    repo = Repo()
    assert pm.run_day(repo, keys, read(1), closes, DAY, now) == "STORED" and pm.run_day(repo, keys, read(1), closes, DAY, now) == "ALREADY STORED"
    members, universe, _ = repo.rows["models", pm.VERSION, DAY]
    rows = json.loads(members, parse_constant=lambda x: pytest.fail(x))
    assert [r["model"] for r in rows] == list(pm.MODELS) and json.loads(universe) == [19, 20] and rows[-1]["trades"] == 19 and len(rows[-1]["account"]) == 5 and len(members) < 12000
    with pytest.raises(RuntimeError, match="too few stocks"):
        pm.run_day(Repo(), keys, read(2), closes, DAY, now)
    with pytest.raises(RuntimeError, match="yesterday's prices"):
        pm.run_day(Repo(), keys, read(0), lambda key: pm.UNKNOWN if key == "3" else closes(key) if key != "4" else 1 / 0, DAY, now)
    assert pm.run_day(Repo(), keys, read(0), lambda key: 1 / 0 if key == "4" else closes(key), DAY, now) == "STORED"
    for minutes, yesterday in ((lambda key: (_ for _ in ()).throw(PermissionError("x")), closes), (read(0), lambda key: (_ for _ in ()).throw(PermissionError("x")))):
        with pytest.raises(PermissionError):
            pm.run_day(Repo(), keys, minutes, yesterday, DAY, now)
    empty = Repo()
    assert pm.run_day(empty, keys, lambda key: pd.DataFrame(), closes, DAY, now) == "NO SESSION" and not empty.rows


def test_a_failed_read_is_asked_again_but_not_a_rejected_token():
    """Two failures, then the bars; three failures raise; a rejected token raises at once."""
    answers, waits = [], []

    def read():
        """The next answer."""
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    answers += [ConnectionError(), ConnectionError(), "bars"]
    assert pm.asked(read, sleep=waits.append) == "bars" and waits == [past.PAUSE, past.WAIT, past.WAIT]
    answers += [ConnectionError()] * 3
    with pytest.raises(ConnectionError):
        pm.asked(read, sleep=waits.append)
    answers += [PermissionError(), "never"]
    with pytest.raises(PermissionError):
        pm.asked(read, sleep=waits.append)
    assert answers == ["never"]


def test_yesterday_is_the_newest_daily_bar_before_today():
    """Today's own bar is passed over; a bar older than ten days, or none, is no yesterday."""
    def daily(*days):
        """Daily bars on these days, the close being the day of the month."""
        return pd.DataFrame({"Open": 1.0, "High": 200.0, "Low": 1.0, "Close": [float(d.day) for d in days], "Volume": 1}, index=pd.DatetimeIndex(days))
    fri, mon = pd.Timestamp("2026-12-24"), pd.Timestamp(DAY)
    assert pm.last_session(daily(fri, mon), DAY) == (24.0, 200.0, 1.0) == pm.last_session(daily(fri), DAY)
    assert pm.last_session(daily(mon), DAY) is pm.UNKNOWN and pm.last_session(daily(pd.Timestamp("2026-12-10")), DAY) is pm.UNKNOWN and pm.last_session(pd.DataFrame(), DAY) is pm.UNKNOWN


def test_yesterdays_high_and_low_need_the_whole_session():
    """Yesterday 97.9 to 98.1. The day opens at 100 and dips to 98: below yesterday's high only from above, so no sale; a day at 98 that dips to 97.8 and closes at 98 is a trap, unless yesterday began at 9:30."""
    c = day({10: (98, 98, 97.8, 98)}, base=98.0)
    later, before = c.set_axis(c.index + pd.Timedelta(days=1)), day(base=98.0)
    assert list(pm.stock_days([before, later], "X"))[1][1]["day_trap"]["side"] == 1
    assert "day_trap" not in list(pm.stock_days([before.iloc[15:], later], "X"))[1][1]


def test_the_registered_numbers_are_in_the_rules_file():
    """The code's limits are the words of PREREG8."""
    from pathlib import Path
    words = (Path(pm.__file__).parent / "PREREG8_PAPER_MODELS_2026-12-24.md").read_text(encoding="utf-8")
    assert all(f"| {name} |" in words for name in pm.RULES) and all(x in words for x in ("seed 20261224", "at least 0.4% and at most 1.5%", "1.5 times the mean range", "Under 120 such days", "125 stored days", "2.5 times the mean range", "2,00,000 each"))
    assert (pm.SEED, pm.RISK_MIN, pm.RISK_MAX, pm.RISK, pm.MIN_DAYS, pm.LOOK, pm.BIG, pm.CAPITAL / pm.SLOTS, pm.COST_PCT, past.CONFIRM[1]) == (20261224, 0.004, 0.015, 1.5, 120, 125, 2.5, 200000, 0.2, dt.date(2026, 12, 23))


def test_the_daily_job_starts_after_the_exchange_files_and_waits_for_the_close(monkeypatch, capsys):
    """The workflow follows the other's exact name, only on main, and defaults to the day; before 15:30, and when the day is stored, nothing is read."""
    from pathlib import Path
    folder = Path(pm.__file__).parent / ".github/workflows"
    text, other = ((folder / n).read_text(encoding="utf-8") for n in ("paper-models.yml", "exchange-daily.yml"))
    assert f'workflows: ["{other.splitlines()[0].removeprefix("name: ")}"]' in text and "refs/heads/main" in text and "inputs.mode || 'day'" in text and "collector_storage_preflight.py --check" in text and "schedule:\n" not in text
    import fundamental_load
    monkeypatch.setenv("DATABASE_URL", "x"), monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(past, "stock_keys", lambda repo, today: {"A": "a"})
    monkeypatch.setattr(pm, "run_day", lambda *a: pytest.fail("read"))
    asked = []

    class Db:
        """A database whose day is stored."""

        def __init__(self, url):
            """Nothing."""

        @contextmanager
        def connect(self):
            """One connection."""
            yield SimpleNamespace(execute=lambda sql, args: asked.append(args) or SimpleNamespace(fetchone=lambda: (1,)))
    monkeypatch.setattr(fundamental_load, "Db", Db)

    def at(hour):
        """The clock at this hour on a Monday."""
        class Clock(dt.datetime):
            """Fixed."""

            @classmethod
            def now(cls, tz=None):
                """The hour."""
                return cls(2026, 12, 28, hour, 0, tzinfo=tz)
        monkeypatch.setattr(pm.dt, "datetime", Clock)
    at(7)
    assert pm.main([]) == 0 and asked == []
    at(19)
    assert pm.main([]) == 0 and asked == [(pm.LANE, pm.VERSION, DAY)]
    Db.connect = contextmanager(lambda self: iter([SimpleNamespace(execute=lambda sql, args: SimpleNamespace(fetchone=lambda: None))]))
    monkeypatch.setattr(pm, "asked", lambda read: read())
    monkeypatch.setattr(pm.orb, "fetch_minutes", lambda client, token, key, today, *, now: (token, key, today))
    monkeypatch.setattr(pm, "fetch_daily_candles", lambda client, token, key, days, *, today: pd.DataFrame({"High": 101.0, "Low": 99.0, "Close": 100.0}, index=pd.DatetimeIndex(["2026-12-24"])))
    ran = []
    monkeypatch.setattr(pm, "run_day", lambda repo, keys, minutes, yesterday, today, now: ran.append((minutes("a"), yesterday("a"), today)) or "STORED")
    assert pm.main([]) == 0 and ran == [(("t", "a", DAY), (100.0, 101.0, 99.0), DAY)]
    capsys.readouterr()
    monkeypatch.setattr(pm, "study", lambda keys, read, first, last: {"look": {}, "period": f"{first} {last}"})
    assert pm.main(["--study"]) == 0 and "2024-01-01 2025-12-31" in capsys.readouterr().out and pm.main(["--confirm"]) == 0 and "2026-01-01 2026-12-23" in capsys.readouterr().out
    monkeypatch.delenv("DATABASE_URL")
    assert pm.main([]) == 2

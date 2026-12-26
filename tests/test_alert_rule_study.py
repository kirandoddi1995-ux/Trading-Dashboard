"""PREREG7 on invented prices: the study's events are the live rule's, the result uses only later prices, the look follows the registered words."""
import datetime as dt
from collections import defaultdict
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import alert_rule_study as study
import intraday_view as iv
import shortlist_alerts as sa

DAY = "2025-03-04"


def bars(close, volume=None, day=DAY):
    """One-minute bars from 9:15 with these closes; open = the close before, high and low 0.05 beyond."""
    close = np.asarray(close, dtype=float)
    opened = np.concatenate([close[:1], close[:-1]])
    return pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) + 0.05, "Low": np.minimum(opened, close) - 0.05, "Close": close,
                         "Volume": np.full(len(close), 1000.0) if volume is None else np.asarray(volume, dtype=float)}, index=pd.date_range(f"{day} 09:15", periods=len(close), freq="min"))


def random_day(seed):
    """A noisy day whose volume comes in bursts."""
    rng = np.random.default_rng(seed)
    return bars(100 + np.cumsum(rng.normal(0, 0.05, study.MINUTES)), rng.lognormal(7, 1.2, study.MINUTES))


def test_the_events_are_those_of_the_live_rule():
    """Eighty random days, both directions, both lines: the first event of condition X2 is the first one `shortlist_alerts.step` gives between 9:31 and 14:30."""
    seen = 0
    for seed in range(80):
        day = study.day_table(random_day(seed))
        close = day["Close"].to_numpy()
        volume = day["Volume"].to_numpy()
        vwap = np.cumsum((day["High"] + day["Low"] + day["Close"]).to_numpy() / 3 * volume) / np.cumsum(volume)
        for side in (1, -1):
            edge = float(day["High"][:15].max() if side > 0 else day["Low"][:15].min())
            live = sa.Stock("S", side, (), edge)
            told = {}
            for e in sa.replay(live, day):
                if e["at"].time() <= dt.time(14, 30):
                    told.setdefault(e["line"], int((e["at"].replace(tzinfo=None) - day.index[0]).total_seconds() // 60) - 1)
            pace, _ = study.ratios(volume, None)
            heavy = np.nan_to_num(pace, nan=-1.0) >= sa.RUSH
            for line, level in (("vwap", vwap), ("range", edge)):
                found = study.first_event((close - level) * side > 0, heavy)
                assert found == told.get(line), (seed, side, line)
                seen += found is not None
    assert seen > 40 and study.CONDITIONS["X2"] == sa.RUSH and (study.FROM + 1, study.UNTIL + 1, study.EXIT) == (16, 315, 345)          # closes known 9:31 and 14:30, the 15:00 bar


def test_the_range_is_the_first_fifteen_minutes_only():
    """A spike in the minute from 9:30 does not widen it."""
    close = np.full(study.MINUTES, 100.0)
    close[15], close[50:] = 105.0, 102.0
    assert "range" in {line for name, line, side, _ in study.day_events(study.day_table(bars(close)), None) if name == "ANY" and side > 0}


def test_the_first_event_waits_for_a_second_close_and_five_minutes_at_most():
    """A cross at bar 20: any volume 21, heavy from bar 25 still counts, from 26 not until a new cross; nothing before 9:31 or after 14:30."""
    past = np.zeros(study.MINUTES, dtype=bool)
    past[20:60] = past[62:] = True
    always = np.ones(study.MINUTES, dtype=bool)

    def late(i):
        """Heavy from bar i on."""
        return np.arange(study.MINUTES) >= i
    assert [study.first_event(past, m) for m in (always, late(25), late(26), late(67), late(68))] == [21, 25, 63, 67, None]
    early = np.zeros(study.MINUTES, dtype=bool)
    early[12:] = True
    assert study.first_event(early, always) == study.FROM and study.first_event(np.arange(study.MINUTES) >= 9, always) is None
    end = np.arange(study.MINUTES) >= study.UNTIL - 1
    assert study.first_event(end, always) == study.UNTIL and study.first_event(np.arange(study.MINUTES) >= study.UNTIL, always) is None and study.first_event(np.ones(study.MINUTES, dtype=bool), always) is None


def test_the_volume_ratios():
    """1000 a minute, then 3000 for five minutes: three times the day's rate; twice a norm of 7500 shares in five minutes. Unknown in the first five minutes and without a norm."""
    volume = np.full(study.MINUTES, 1000.0)
    volume[100:105] = 3000.0
    pace, clock = study.ratios(volume, np.full(study.MINUTES, 7500.0))
    assert pace[104] == pytest.approx(3.0) and clock[104] == pytest.approx(2.0) and np.isnan(pace[4]) and np.isnan(clock[4]) and pace[5] == pytest.approx(1.0)
    assert np.isnan(study.ratios(volume, None)[1]).all() and np.isnan(study.ratios(volume, np.zeros(study.MINUTES))[1]).all()


def test_the_return_runs_from_two_minutes_after_the_event_to_three_oclock():
    """Falling, then above VWAP from bar 100: known at bar 101, entered at the open of bar 104. A price that only changes later moves the result, one before the entry does not."""
    close = np.concatenate([np.linspace(101, 99, 100), np.full(study.MINUTES - 100, 101.0)])
    close[study.EXIT - 1:] = 103.02
    events = {(n, line, s): r for n, line, s, r in study.day_events(study.day_table(bars(close)), None)}
    assert events["ANY", "vwap", 1] == pytest.approx(2.0) and ("X2", "vwap", 1) not in events and ("CLOCK1.5", "vwap", 1) not in events
    close[103] = 100.0          # the close of bar 103 is the open of bar 104
    assert {(n, line, s): r for n, line, s, r in study.day_events(study.day_table(bars(close)), None)}["ANY", "vwap", 1] == pytest.approx(3.02)
    down = {(n, line, s): r for n, line, s, r in study.day_events(study.day_table(bars(200 - close)), None)}
    assert down["ANY", "vwap", -1] == pytest.approx(3.02)


def test_a_day_with_holes():
    """Five missing minutes are filled with the last close and no volume, six leave the day out; so does a missing first minute."""
    whole = bars(np.linspace(100, 101, 375))
    day = study.day_table(whole.drop(whole.index[50:55]))
    assert len(day) == study.MINUTES and (day["Volume"].iloc[50:55] == 0).all() and (day["Open"].iloc[50:55] == whole["Close"].iloc[49]).all()
    assert study.day_table(whole.drop(whole.index[50:56])) is None and study.day_table(whole.iloc[1:]) is None and study.day_table(whole.iloc[:340]) is None


def test_the_clock_norm_uses_earlier_days_only():
    """Sixteen equal days, then one with a five-fold rush at the cross: only that one has a CLOCK event; the first fifteen have no norm at all."""
    close = np.concatenate([np.linspace(101, 99, 100), np.full(study.MINUTES - 100, 101.0)])
    rush = np.full(study.MINUTES, 1000.0)
    rush[100:106] = 5000.0
    days = pd.bdate_range("2025-01-01", periods=17)
    table = pd.concat([bars(close, rush if i in (3, 16) else None, day=f"{d:%Y-%m-%d}") for i, d in enumerate(days)])
    events = defaultdict(lambda: defaultdict(list))
    assert study.stock_events(table, events) == {"days": 17, "left_out": 0}
    assert list(events["CLOCK1.5", "vwap"]) == [(days[16].date(), 1)] and len(events["X2", "vwap"]) == 2 and len(events["ANY", "vwap"]) == 17


def test_todays_volume_is_not_part_of_its_own_norm():
    """1.52 times the norm counts; with today inside the norm it would be under 1.5."""
    close = np.concatenate([np.linspace(101, 99, 100), np.full(study.MINUTES - 100, 101.0)])
    rush = np.full(study.MINUTES, 1000.0)
    rush[97:103] = 1520.0
    table = pd.concat([bars(close, rush if i == 16 else None, day=f"{d:%Y-%m-%d}") for i, d in enumerate(pd.bdate_range("2025-01-01", periods=17))])
    events = defaultdict(lambda: defaultdict(list))
    study.stock_events(table, events)
    assert len(events["CLOCK1.5", "vwap"]) == 1


def made(edge, n=300, seed=1):
    """`n` days with ten events a side for every condition: noise around 0.05, and `edge` % on top for X2 alone."""
    rng = np.random.default_rng(seed)
    events = defaultdict(lambda: defaultdict(list))
    for d in pd.bdate_range("2024-01-01", periods=n):
        for side in (1, -1):
            common = 0.05 + rng.normal(0, 0.1, 10)
            for name in study.CONDITIONS:
                events[name, "vwap"][d.date(), side] += list(common[:5] + (edge if name == "X2" else 0) + rng.normal(0, 0.01, 5))
                events[name, "range"][d.date(), side] += list(common[5:] + (edge if name == "X2" else 0) + rng.normal(0, 0.01, 5))
    return events


@pytest.mark.parametrize("edge, volume, money", [(0.0, "NOT SHOWN", "NOT SHOWN"), (0.1, "HELPS", "NOT SHOWN"), (0.4, "HELPS", "PAYS"), (-0.1, "HURTS", "NOT SHOWN")])
def test_the_verdict_words(edge, volume, money):
    """A planted edge is found with its sign, and pays only above the cost; the others stay as they are."""
    look = study.verdict(made(edge))
    assert (look["X2"]["volume"], look["X2"]["money"]) == (volume, money) and look["X2"]["more than ANY"] == pytest.approx(edge, abs=0.01) and look["X2"]["after cost"] == pytest.approx(look["X2"]["mean"] - 0.2)
    assert look["X3"]["volume"] == "NOT SHOWN" and "volume" not in look["ANY"] and look["X2"]["days"] == 300 and look["X2"]["events"] == 6000 and look["X2"]["vwap alone"] is not None


def test_too_few_days_or_events_give_no_verdict():
    """249 days: a count alone. A side with four events is no result."""
    assert study.verdict(made(0.4, n=249))["X2"] == {"status": "TOO FEW DAYS", "days": 249} and "volume" in study.verdict(made(0.4, n=250))["X2"]
    events = defaultdict(lambda: defaultdict(list))
    events["ANY", "vwap"][dt.date(2025, 1, 1), 1] = [1.0] * 5
    events["ANY", "range"][dt.date(2025, 1, 1), -1] = [3.0] * 4
    assert study.daily(events, "ANY") == {}
    events["ANY", "vwap"][dt.date(2025, 1, 1), -1] = [-2.0]
    assert study.daily(events, "ANY") == {dt.date(2025, 1, 1): pytest.approx((1.0 + 2.0) / 2)}


def test_the_months_cover_the_period_once():
    """Two years are 24 requests; the last month may be cut."""
    found = list(study.months(study.FIRST, study.LAST))
    assert len(found) == 24 and found[0] == (dt.date(2024, 1, 1), dt.date(2024, 1, 31)) and found[1][1] == dt.date(2024, 2, 29) and found[-1] == (dt.date(2025, 12, 1), dt.date(2025, 12, 31))
    assert list(study.months(*study.CONFIRM))[-1] == (dt.date(2026, 12, 1), dt.date(2026, 12, 23)) and study.CONFIRM[0] > study.LAST


def test_a_month_is_asked_again_and_a_rejected_token_ends_it():
    """429, a broken answer, then candles; five failures are None; an empty month is an empty table; the address names the whole month."""
    asked, slept = [], []

    def server(*answers):
        """Answers in this order."""
        left = list(answers)

        def get(url, **kw):
            """The next one."""
            asked.append(url)
            code, body = left.pop(0)
            return SimpleNamespace(status_code=code, json=lambda: body)
        return get
    good = {"data": {"candles": [["2025-03-04T09:15:00+05:30", 1, 2, 0.5, 1.5, 10, 0]]}}
    span = (dt.date(2025, 3, 1), dt.date(2025, 3, 31))
    found = study.fetch("T", "NSE_EQ|INE1", *span, get=server((429, {}), (200, {}), (200, good)), sleep=slept.append)
    assert len(found) == 1 and found["Close"].iloc[0] == 1.5 and asked[0].endswith("NSE_EQ%7CINE1/minutes/1/2025-03-31/2025-03-01") and slept == [1.0, 30.0, 1.0, 30.0, 1.0]
    asked.clear()
    assert study.fetch("T", "K", *span, get=server(*[(500, {})] * 9), sleep=slept.append) is None and len(asked) == 5
    assert study.fetch("T", "K", *span, get=server((200, {"data": {"candles": []}})), sleep=slept.append).empty
    with pytest.raises(PermissionError):
        study.fetch("T", "K", *span, get=server((401, {})), sleep=slept.append)


def test_missing_months_forbid_a_verdict():
    """One unread month in fifty is borne, more are not."""
    keys = {f"S{i}": f"K{i}" for i in range(50)}
    for bad, status in ((1, None), (2, "NO VERDICT")):
        out = study.study(keys, lambda key, a, b, bad=bad: None if int(key[1:]) < bad else bars(np.linspace(100, 101, 375)), dt.date(2025, 3, 1), dt.date(2025, 3, 31))
        assert out.get("status") == status and ("look" in out) is (status is None) and out["unread"] == bad and out["stocks"] == 50 - bad


def test_the_command_needs_its_settings_and_never_prints_a_drivers_words(monkeypatch, caplog):
    """No settings: 2. A failing database: 1 and only the kind of error."""
    import fundamental_load as fl
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert study.main([]) == 2
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")

    def down(self):
        """No database."""
        raise OSError("postgres://secret")
    monkeypatch.setattr(fl.Db, "connect", down)
    assert study.main([]) == 1 and "secret" not in caplog.text and iv.STOCKS_SQL

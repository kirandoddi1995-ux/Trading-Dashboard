"""PREREG10 on invented prices and news: what is quiet, what is left out, nothing after 9:45 decides, the look follows the registered words, the later years stay closed."""
import datetime as dt
import json
from collections import defaultdict

import numpy as np
import pandas as pd
import pytest

import exchange_daily as ed
import paper_models as pm
import quiet_gap as qg

KEYS = {"AAA": "NSE_EQ|INE000A01010", "BBB": "NSE_EQ|INE000B01010"}
DAYS = [d.date() for d in pd.bdate_range("2022-03-01", periods=25)]
LAST_DAY = DAYS[-1]                                    # Monday 4 April 2022; the session before it is Friday 1 April
OLD = [dt.datetime(2022, 4, 1, 12, 0)]                 # an announcement in the month, too early to be news


def session(day, base=100.0, volume=1000.0, climb=0.0):
    """356 minutes around `base`; `climb` lifts the price from the third candle on."""
    close = np.full(pm.MINUTES, base)
    close[10:] += climb
    opened = np.concatenate([[base], close[:-1]])
    return pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) + 0.1, "Low": np.minimum(opened, close) - 0.1, "Close": close, "Volume": volume}, index=pd.date_range(f"{day} 09:15", periods=pm.MINUTES, freq="min"))


def history(last_day=None, days=DAYS):
    """Quiet sessions at 100, then `last_day` (default: opens 2% lower, stands above its open at 9:45)."""
    return [pd.concat([session(d) for d in days[:-1]]), session(days[-1], 98.0, climb=0.3) if last_day is None else last_day]


def gaps(parts=None, times=OLD, actions=None):
    """(the gaps found, the counts)."""
    count = defaultdict(int)
    return list(qg.stock_gaps(history() if parts is None else parts, "AAA", times, actions or {}, count)), dict(count)


def test_a_gap_without_news_and_with_few_traders_is_quiet_and_is_prereg8s_own_trade():
    """One gap in 25 days: a buy, the same trade and the same coin that PREREG8 makes."""
    found, count = gaps()
    (when, group, fade, coin), = found
    own = list(pm.stock_days(history(), "AAA"))[-1][1]
    assert when == LAST_DAY and group == "quiet" and fade == own["gap_fade"] and coin == own["coin"] and fade["side"] == 1 and count == {"days": 25, "gaps": 1}


@pytest.mark.parametrize("at, news", [((2022, 4, 1, 15, 29, 59), False), ((2022, 4, 1, 15, 30), True), ((2022, 4, 3, 11, 0), True), ((2022, 4, 4, 9, 45), True), ((2022, 4, 4, 9, 45, 1), False)])
def test_news_counts_from_the_last_close_to_the_signal(at, news):
    """From 15:30 on Friday over the weekend to 9:45 on Monday, both ends included. The volume says the other half."""
    times = sorted([*OLD, dt.datetime(*at)])
    for volume, few in ((1000.0, "few"), (1199.0, "few"), (1200.0, "many")):
        found, _ = gaps(history(session(LAST_DAY, 98.0, volume, 0.3)), times)
        want = f"{'news' if news else 'no news'}, {few} traders"
        assert found[0][1] == ("quiet" if want == "no news, few traders" else want)


def test_only_the_first_fifteen_minutes_volume_counts():
    """Heavy trading from 9:30 on changes nothing; in the minute before, it does."""
    for minute, group in ((15, "quiet"), (14, "no news, many traders")):
        busy = session(LAST_DAY, 98.0, climb=0.3)
        busy.iloc[minute, 4] = 9e6
        assert gaps(history(busy))[0][0][1] == group


def test_what_cannot_be_judged_is_left_out_and_counted():
    """An ex-date since the last session, a gap over 20%, a split among the sessions of the usual volume, too few sessions, a month without any announcement."""
    monday, sunday, friday, second, first = LAST_DAY, dt.date(2022, 4, 3), DAYS[-2], DAYS[-20], DAYS[-21]
    for actions, why in (({monday: False}, "ex_date"), ({sunday: False}, "ex_date"), ({friday: True}, "no_norm"), ({second: True}, "no_norm")):
        assert gaps(actions=actions) == ([], {"days": 25, "gaps": 1, why: 1})
    for actions in ({friday: False}, {first: True}, {dt.date(2022, 4, 5): True}):
        assert len(gaps(actions=actions)[0]) == 1
    assert gaps(history(session(LAST_DAY, 79.9, climb=0.3)))[1]["over_20"] == 1 and len(gaps(history(session(LAST_DAY, 80.0, climb=0.3)))[0]) == 1
    assert gaps(history(days=DAYS[-15:]))[1]["no_norm"] == 1 and len(gaps(history(days=DAYS[-16:]))[0]) == 1
    assert gaps(times=[dt.datetime(2022, 3, 31, 9, 0)])[1]["news_unknown"] == 1


def test_an_unread_month_or_day_before_hides_the_gap():
    """Without yesterday there is no gap; a day with missing minutes is counted and its volume is not used."""
    old, new = history()
    assert gaps([old, None, new]) == ([], {"days": 25})
    short = pd.concat([old, session(DAYS[-1]).iloc[:100]])
    assert gaps([short])[1] == {"days": 24, "left_out": 1}


def test_nothing_after_the_signal_changes_the_group():
    """Another afternoon: the same gap, the same group."""
    other = session(LAST_DAY, 98.0, climb=0.3)
    other.iloc[40:, :4] *= 1.05
    other.iloc[40:, 4] *= 50
    assert [g[:2] for g in gaps(history(other))[0]] == [g[:2] for g in gaps()[0]]


def nse(records, seen=None):
    """NSE's door: the same records for every question."""
    def get(url):
        """One answer."""
        if seen is not None:
            seen.append(url)
        return 200, json.dumps(records).encode()
    return get


def said(symbol, *stamps, isin="INE000Z01010"):
    """One announcement."""
    return {"symbol": symbol, "sm_isin": isin, "an_dt": stamps[0], "exchdisstime": stamps[1] if len(stamps) > 1 else None}


def test_news_is_read_by_the_week_and_found_by_name_or_share_code():
    """Ten days early, no day twice and none missing. A renamed company is found by its share code; both stamps are kept; others' news is not."""
    seen = []
    news = qg.read_news(nse([said("AAA", "28-Feb-2022 21:15:07", "28-Feb-2022 21:15:09"), said("OLDNAME", "01-Mar-2022 08:00:00", isin="INE000B01010"), said("ZZZ", "01-Mar-2022 08:00:00")], seen), KEYS, dt.date(2022, 3, 1), dt.date(2022, 3, 10))
    assert news == {"AAA": [dt.datetime(2022, 2, 28, 21, 15, 7), dt.datetime(2022, 2, 28, 21, 15, 9)], "BBB": [dt.datetime(2022, 3, 1, 8, 0)]}
    assert [u.split("?")[1] for u in seen] == [f"index=equities&from_date={a}&to_date={b}" for a, b in (("19-02-2022", "25-02-2022"), ("26-02-2022", "04-03-2022"), ("05-03-2022", "10-03-2022"))]


def test_a_silent_week_or_unreadable_times_end_the_run():
    """No answer, an empty list, or over 1% of the records without a time."""
    for get in (lambda url: (503, b""), nse([])):
        with pytest.raises(RuntimeError, match="no answer"):
            qg.read_news(get, KEYS, FIRST_WEEK, FIRST_WEEK)
    good = [said("AAA", "28-Feb-2022 21:15:07")] * 99
    assert qg.read_news(nse([*good, said("AAA", "-")]), KEYS, FIRST_WEEK, FIRST_WEEK)["AAA"]
    with pytest.raises(RuntimeError, match="readable time"):
        qg.read_news(nse([*good, said("AAA", "-"), said("AAA", None)]), KEYS, FIRST_WEEK, FIRST_WEEK)


FIRST_WEEK = dt.date(2022, 3, 1)


def test_ex_dates_and_which_of_them_change_the_shares():
    """Two actions on one day: one that changes the shares is enough. Preference shares and dividends do not. An unknown date format ends the run."""
    rows = [{"symbol": "AAA", "isin": "x", "exDate": d, "subject": w} for d, w in (("04-Apr-2022", "Bonus 1:1"), ("04-Apr-2022", "Dividend - Rs 5 Per Share"), ("05-Apr-2022", "Dividend - Rs 5 Per Share"), ("06-Apr-2022", "Scheme Of Arrangement - Bonus Ncrps 4:1"), ("-", "Bonus 1:1"))]
    rows += [{"symbol": "NEW", "isin": "INE000B01010", "exDate": "07-Apr-2022", "subject": w} for w in ("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share",)]
    assert qg.read_actions(nse(rows), KEYS, FIRST_WEEK, FIRST_WEEK) == {"AAA": {dt.date(2022, 4, 4): True, dt.date(2022, 4, 5): False, dt.date(2022, 4, 6): False}, "BBB": {dt.date(2022, 4, 7): True}}
    with pytest.raises(ed.FactError):
        qg.read_actions(nse([rows[0] | {"exDate": "2022/04/04"}]), KEYS, FIRST_WEEK, FIRST_WEEK)


def pairs(n, fade, coin, noise=0.05, each=1):
    """{day: `each` pairs} of n days."""
    rng = np.random.default_rng(1)
    return {dt.date(2022, 1, 1) + dt.timedelta(days=i): [({"pct": fade + e}, {"pct": coin}) for e in rng.normal(0, noise, each)] for i in range(n)}


def test_the_look_asks_both_questions_after_cost():
    """Under 120 days only a count. 0.30% before cost pays; 0.19% does not; what the coin earns too is no candidate; an empty day is no day."""
    assert qg.look(pairs(119, 0.3, 0.0) | {dt.date(2025, 1, 1): []}) == {"status": "TOO FEW DAYS", "days": 119}
    good, poor, luck = (qg.look(pairs(120, f, c)) for f, c in ((0.3, 0.0), (0.19, 0.0), (0.3, 0.3)))
    assert good["status"] == "CANDIDATE" and good["mean"] == pytest.approx(0.1, abs=0.02) and good["over_coin"] == pytest.approx(0.3, abs=0.02)
    assert (poor["status"], poor["pays"], poor["beats_coin"]) == ("NOT SHOWN", False, True) and (luck["status"], luck["pays"], luck["beats_coin"]) == ("NOT SHOWN", True, False)


def test_a_day_weighs_one_however_many_trades():
    """Thirty bad trades on one day and one good trade on each of 199 others."""
    many = pairs(200, 1.0, 0.0, noise=0.0)
    many[dt.date(2022, 1, 1)] = [({"pct": -9.0}, {"pct": 0.0})] * 30
    assert qg.look(many)["mean"] == pytest.approx((199 * 1.0 - 9.0) / 200 - 0.2)


def test_the_study_joins_news_prices_and_ex_dates_and_refuses_too_many_unread_months(monkeypatch):
    """Two months, two stocks: AAA quiet, BBB with news. One unread month of four is too many."""
    march, april = history()
    asked = []

    def read(key, a, b):
        """March or April of any stock."""
        asked.append((key, a))
        return april if a.month == 4 else march
    news = {"AAA": OLD, "BBB": [dt.datetime(2022, 4, 3, 10, 0)]}
    monkeypatch.setattr(qg, "MIN_DAYS", 1)
    april = pd.concat([march.loc["2022-04-01"], april])
    march = march.loc[:"2022-03-31"]
    out = qg.study(KEYS, read, news, {"BBB": {}}, dt.date(2022, 3, 1), dt.date(2022, 4, 30))
    assert out["look"]["days"] == 1 and out["stocks"] == 2 and out["months"] == len(asked) == 4 and out["gaps"] == 2
    assert {g: d["trades"] for g, d in out["described"].items()} == {"quiet": 1, "no news, many traders": 0, "news, few traders": 1, "news, many traders": 0}
    loud = qg.study(KEYS, read, news, {"AAA": {LAST_DAY: False}}, dt.date(2022, 3, 1), dt.date(2022, 4, 30))
    assert loud["ex_date"] == 1 and loud["look"] == {"status": "TOO FEW DAYS", "days": 0}          # only the gap on news is left: it is not looked at
    broken = qg.study(KEYS, lambda key, a, b: None if (key, a.month) == (KEYS["BBB"], 3) else read(key, a, b), news, {}, dt.date(2022, 3, 1), dt.date(2022, 4, 30))
    assert broken["status"] == "NO VERDICT" and "look" not in broken and "described" not in broken


def test_the_later_years_stay_closed_without_a_candidate(monkeypatch, tmp_path, capsys):
    """No look file, or one that says NOT SHOWN: nothing is read. With a CANDIDATE the period is 2026."""
    import exchange_probe as ep
    import fundamental_load as fl
    import nse_fundamental_load as nse_load
    periods = []
    monkeypatch.setenv("DATABASE_URL", "x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "y")
    monkeypatch.setattr(qg, "LOOK_FILE", tmp_path / "look.json")
    monkeypatch.setattr(fl, "Db", lambda url: None)
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(nse_load, "make_get", lambda opener: None)
    monkeypatch.setattr(qg.past, "stock_keys", lambda repo, today: KEYS)
    monkeypatch.setattr(qg, "read_news", lambda get, keys, a, b: periods.append((a, b)) or {})
    monkeypatch.setattr(qg, "read_actions", lambda get, keys, a, b: {})
    monkeypatch.setattr(qg, "study", lambda keys, read, news, actions, a, b: {"look": {"status": "NOT SHOWN"}})
    assert qg.main(["--confirm"]) == 2
    qg.LOOK_FILE.write_text(json.dumps({"look": {"status": "NOT SHOWN"}}))
    assert qg.main(["--confirm"]) == 2 and periods == []
    assert qg.main([]) == 0 and json.loads(capsys.readouterr().out) == {"look": {"status": "NOT SHOWN"}}
    qg.LOOK_FILE.write_text(json.dumps({"look": {"status": "CANDIDATE"}}))
    assert qg.main(["--confirm"]) == 0 and periods == [(dt.date(2022, 1, 1), dt.date(2023, 12, 31)), (dt.date(2026, 1, 1), dt.date(2026, 12, 23))]
    monkeypatch.setattr(qg, "study", lambda *a: {"status": "NO VERDICT"})
    assert qg.main([]) == 1


def test_a_failure_says_what_but_never_an_address(monkeypatch, caplog):
    """Our own words are logged; a driver's are not."""
    import fundamental_load as fl
    monkeypatch.setenv("DATABASE_URL", "x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "y")
    for error, shown in ((RuntimeError("no answer"), True), (OSError("secret-host"), False)):
        def fail(url, error=error):
            """The database is away."""
            raise error
        monkeypatch.setattr(fl, "Db", fail)
        assert qg.main([]) == 1 and (str(error) in caplog.text) is shown
    monkeypatch.delenv("DATABASE_URL")
    assert qg.main([]) == 2


def test_the_registered_numbers_are_in_the_rules_file():
    """The words and the program agree."""
    from pathlib import Path
    text = " ".join((Path(qg.__file__).parent / "PREREG10_QUIET_GAP_2026-12-25.md").read_text(encoding="utf-8").split())
    for words in ("1 January 2022 to 31 December 2023", "1 January to 23 December 2026", "less than 1.2 times its mean over the stock's 20 sessions before (at least 15 of them known)", "from 15:30 of its last session to 9:45", "volume of 9:15 to 9:30",
                  "a gap over 20%", "Under 120 such days", "blocks 5, 21 and 63 days, 10,000 draws, seed 20261225", "Cost 0.20%", "over 2% of the stock-months"):
        assert words in text, words
    assert (qg.FIRST, qg.LAST, qg.CONFIRM) == (dt.date(2022, 1, 1), dt.date(2023, 12, 31), (dt.date(2026, 1, 1), dt.date(2026, 12, 23)))
    assert (qg.FEW, qg.NORM_DAYS, qg.NORM_MIN, qg.MAX_GAP, qg.MIN_DAYS, qg.SEED, pm.BLOCKS, pm.COST_PCT, qg.rl.DRAWS, qg.past.MAX_UNREAD, pm.GAP) == (1.2, 20, 15, 0.20, 120, 20261225, (5, 21, 63), 0.20, 10_000, 0.02, 0.01)

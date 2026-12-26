"""PREREG12 on invented prices: the exchange's files, the month's stocks, the ranks, what a month made by hand, no look ahead, the cost, a planted signal and pure noise."""
import datetime as dt
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import month_model as mm
import ranked_lists as rl
import results_hold as rh
from tests.test_results_hold import zipped

OPEN_ON = (dt.date(2024, 1, 20),)
RULES = Path(mm.__file__).with_name("PREREG12_MONTH_MODEL_2026-12-25.md")


def door(url, holidays=(), names=1000):
    """The exchange: `names` shares, one fund, one bond; half of all stock delivered."""
    found = re.search(r"(\d{2}[A-Z]{3}\d{4})bhav|_0_0_0_(\d{8})_F|_(\d{8})\.", url)
    day = dt.datetime.strptime(*((found[1].title(), "%d%b%Y") if found[1] else (found[2], "%Y%m%d") if found[2] else (found[3], "%d%m%Y"))).date()
    if day in holidays or (day.weekday() > 4 and day not in OPEN_ON):
        return 404, b""
    shares = [f"AAA{i:04d}" for i in range(names)]
    if "MTO" in url:
        return 200, "\n".join(["Security Wise Delivery Position", "10,MTO,1,2,3", *(f"20,{i},{s},{k},200,{q},50" for i, s in enumerate(shares) for k, q in (("EQ", 100), ("BE", 7)))]).encode()
    new = found[2] is not None
    if "/fo" in url:
        return 200, zipped([{"A": 1}])
    head = ("TckrSymb", "SctySrs", "ISIN", "OpnPric", "ClsPric", "TtlTrfVal", "TtlTradgVol") if new else ("SYMBOL", "SERIES", "ISIN", "OPEN", "CLOSE", "TOTTRDVAL", "TOTTRDQTY")
    return 200, zipped([dict(zip(head, (s, "EQ", f"INE{i:06d}011", 100, 101, 5e7, 4e5))) for i, s in enumerate(shares)] + [dict(zip(head, ("GOLDFUND", "EQ", "INF000000001", 5, 5, 1, 1))), dict(zip(head, (shares[0], "N1", "INE999999999", 5, 5, 1, 1)))])


@pytest.mark.parametrize("day", [dt.date(2012, 6, 12), dt.date(2021, 6, 10), dt.date(2024, 9, 10)])
def test_a_day_of_each_layout(day):
    """Old and new price files with their delivery: shares only, no fund and no bond, half delivered."""
    rows = mm.day_rows(door, day)
    assert len(rows) == 1000 and list(rows.iloc[0])[1:] == ["AAA0000", "INE000000011", 100.0, 101.0, 5e7, 4e5, 0.5] and rows["share"].eq(0.5).all()


def test_a_saturday_with_trading_counts(tmp_path):
    """20 January 2024 was a session; the Sunday after it was not, and no futures file is asked for to know that."""
    assert mm.day_rows(lambda u: door(u, names=13), dt.date(2024, 1, 20)) is None          # a handful of stocks on a weekend is no session
    asked = []
    mm.collect(lambda u: asked.append(u) or door(u), tmp_path, dt.date(2024, 1, 19), dt.date(2024, 1, 22))
    assert sorted(d.day for d in pd.read_parquet(tmp_path / "2024Q1.parquet")["day"].unique()) == [19, 20, 22] and not any("/fo" in u for u in asked)


def test_holiday_broken_and_short_files():
    """A holiday is none only when both files are missing; a short file ends the run; a day without a delivery file stays, with blanks."""
    day = dt.date(2012, 6, 12)
    assert mm.day_rows(lambda u: door(u, holidays=[day]), day) is None
    with pytest.raises(RuntimeError, match="no holiday"):
        mm.day_rows(lambda u: (404, b"") if "/cm" in u else door(u), day)
    with pytest.raises(RuntimeError, match="only 11"):
        mm.day_rows(lambda u: door(u, names=10), day)
    for answer in ((None, b""), (200, b"<html>\n.header {\n}</html>")):
        assert mm.day_rows(lambda u, a=answer: a if "MTO" in u else door(u), day)["share"].isna().all()


def test_collect_goes_on_where_it_stopped(tmp_path, monkeypatch):
    """A quarter that is there is not asked for again; one that broke off leaves no quarter file."""
    asked = []

    def broken(url):
        """Fails in July."""
        asked.append(url)
        return (503, b"") if "JUL2012" in url else door(url)
    with pytest.raises(RuntimeError):
        mm.collect(broken, tmp_path, dt.date(2012, 6, 28), dt.date(2012, 7, 3))
    assert [p.name for p in tmp_path.glob("*.parquet")] == ["2012Q2.parquet"]
    with pytest.raises(RuntimeError, match="2012Q3: 6 days without a delivery file"):
        mm.collect(lambda u: (404, b"") if "MTO" in u else door(u), tmp_path, dt.date(2012, 7, 2), dt.date(2012, 7, 9))
    asked.clear()
    mm.collect(lambda u: asked.append(u) or door(u), tmp_path, dt.date(2012, 6, 28), dt.date(2012, 7, 3))
    assert asked and not any("JUN2012" in u for u in asked)
    monkeypatch.setattr(mm, "PRICES", (dt.date(2012, 6, 28), dt.date(2012, 7, 3)))
    companies, t = mm.tables(tmp_path)
    assert t["close"].shape == (4, 1000) and t["close"].notna().all().all() and t["share"].eq(0.5).all().all() and companies.find({"symbol": "AAA0003"}) in t["close"].columns and not companies.reused
    kept = tmp_path / "2012Q2.parquet"
    pd.read_parquet(kept).drop(columns="shares").to_parquet(kept)          # a file from before the column
    mixed = mm.tables(tmp_path)[1]["shares"]
    later = tmp_path / "2012Q3.parquet"
    pd.read_parquet(later).drop(columns="shares").to_parquet(later)
    assert t["shares"].eq(4e5).all().all() and mixed.isna().iloc[0].all() and mixed.iloc[-1].eq(4e5).all() and mm.tables(tmp_path)[1]["shares"].isna().all().all()
    monkeypatch.setattr(mm, "PRICES", (dt.date(2011, 6, 28), dt.date(2013, 7, 3)))
    with pytest.raises(RuntimeError, match="only 4 sessions in 2012"):
        mm.tables(tmp_path)


def test_who_is_who():
    """A new symbol, a new share code, a symbol taken over the day its owner is renamed, one taken over years later: never one company for two, and the past stays as it was."""
    c = mm.Companies()
    a, b = c.day("2020-01-01", [("A", "c1"), ("B", "c2")])
    assert c.day("2020-01-02", [("A2", "c1"), ("B", "c3")]) == [a, b]                          # renamed; new code after a split
    assert c.day("2020-01-03", [("A2", "c1"), ("A", "c4"), ("B", "c3")]) == [a, "c4", b]       # another company takes the old symbol
    assert c.day("2020-01-04", [("B2", "c5"), ("B", "c5b"), ("A", "c4")]) == ["c5", b, "c4"]
    for n in range(5, 67):
        c.day(f"2020-01-{n:02d}", [("A", "c4")])
    assert c.day("2020-01-67", [("B", "c9"), ("A", "c4")]) == ["c9", "c4"]                   # nobody traded as B for 62 sessions
    old = mm.Companies()
    assert old.day("2020-01-01", [("P", "p1")]) == old.day("2020-01-02", [("P", "p2")]) == ["p1"]
    assert old.day("2020-01-03", [("PX", "p1"), ("P", "p2")]) == ["p1 from 2020-01-03", "p1"] == old.day("2020-01-04", [("PX", "p1"), ("P", "p2")])          # both codes trade: the older one leaves
    assert c.find({"symbol": "A", "day": "2020-01-02"}) == a == c.find({"symbol": "A", "exDate": "02-Jan-2020"}) and c.find({"symbol": "A", "exDate": "03-Jan-2020"}) == "c4"          # whose the symbol was that day
    assert old.find({"isin": "p1", "day": "2020-01-02"}) == "p1" and old.find({"isin": "p1", "day": "2020-01-03"}) == "p1 from 2020-01-03" and old.find({"isin": "p2", "day": "2019-12-01"}) == "p1"
    assert c.reused == {"A": "2020-01-03", "B": "2020-01-67"} and c.find({"isin": "c1", "symbol": "A"}) == a and c.find({"isin": "?", "symbol": "A", "day": "2020-01-04"}) == "c4" and c.find({"symbol": "Z"}) is None


def market(seed=1, stocks=80, edge=0.0, start="2011-09-12", end="2025-03-07"):
    """Invented prices. `edge`: a fixed daily gain for the first half of the stocks, less for the others."""
    days, rng = pd.bdate_range(start, end), np.random.default_rng(seed)
    names = [f"S{i:03d}" for i in range(stocks)]
    drift = np.where(np.arange(stocks) < stocks / 2, edge, -edge)
    close = pd.DataFrame(100.0 * np.exp(np.cumsum(rng.normal(drift, 0.02, (len(days), stocks)), axis=0)), index=days, columns=names)
    opens = close.shift().fillna(100.0) * np.exp(rng.normal(0, 0.005, close.shape))
    value = pd.DataFrame(rng.lognormal(18, 0.5, close.shape), index=days, columns=names)
    return {"open": opens, "close": close, "value": value, "shares": value / close, "share": pd.DataFrame(rng.uniform(0.2, 0.8, close.shape), index=days, columns=names)}


def shrink(monkeypatch):
    """A market of 80 stocks: the best 60 each month, 8 held, kept to 16."""
    monkeypatch.setattr(mm, "MANY", 60)
    held = mm.held
    monkeypatch.setattr(mm, "held", lambda score, best=8, keep=16: held(score, min(best, 8), min(keep, 16)))


@pytest.fixture
def small(monkeypatch):
    """The small market."""
    shrink(monkeypatch)


def ready(t):
    """(returns, the month's stocks) of a market without ex-dates."""
    step = rh.returns(t["close"], {})
    return step, mm.members(t["close"], t["value"], mm.rankings(t["close"].index))


def test_the_months_stocks():
    """The last session of each month but the open one; no stock before a year of prices, none that hardly trades, none that did not trade that day; the most traded first."""
    t = market(stocks=6, end="2013-03-08")
    t["value"] = t["value"] * 0 + np.arange(1, 7) * 1e7
    t["value"]["S005"] = 9e6
    days = mm.rankings(t["close"].index)
    assert days[-1] == pd.Timestamp("2013-02-28") and days[0] == pd.Timestamp("2011-09-30")
    t["close"].loc[days[-1], "S004"] = np.nan
    t["close"].loc["2012-12-01":"2012-12-31", "S003"] = np.nan
    inside = mm.members(t["close"], t["value"], days)
    assert not inside.loc[:"2012-08-15"].any().any() and list(inside.columns[inside.loc["2012-10-31"]]) == ["S000", "S001", "S002", "S003", "S004"]
    assert list(inside.columns[inside.iloc[-1]]) == ["S000", "S001", "S002"]


def test_ranks():
    """Even steps around 0, blanks in the middle, each month for itself."""
    out = mm.ranked(pd.DataFrame([[3.0, 1.0, np.nan, 2.0], [np.nan] * 4]))
    assert np.allclose(out, [[1 / 3, -1 / 3, 0, 0], [0, 0, 0, 0]])


def test_a_month_by_hand():
    """From the first open of a month to the first open of the next, an ex-date worked in, a halted stock at its last price."""
    days = pd.bdate_range("2020-01-30", "2020-03-31")
    close = pd.DataFrame({"A": np.linspace(100, 143, len(days)), "B": 50.0, "C": 10.0}, index=days)
    opens = close - 1.0
    close.loc["2020-02-10":, "B"] = 25.0
    opens.loc["2020-02-10":, "B"] = 24.0
    close.loc["2020-02-12":, "C"] = np.nan
    step = rh.returns(close, {"B": [{"ex_date": dt.date(2020, 2, 10), "purpose": "Bonus 1:1", "observed_at": 0}]})
    inside = pd.DataFrame(True, index=mm.rankings(days), columns=close.columns)
    after = mm.month_returns(step, opens, close, inside)
    assert list(after.index) == [pd.Timestamp("2020-01-31")]
    a = opens.loc["2020-03-02", "A"] / opens.loc["2020-02-03", "A"] - 1
    assert after.iloc[0].tolist() == pytest.approx([a, 2 * 24 / 49 - 1, 10 / 9 - 1])


def test_an_unreadable_ex_date_counts_as_the_average_day():
    """A demerger's fall is no loss: that day the stock does what the others do."""
    days = pd.bdate_range("2020-01-30", "2020-03-31")
    close = pd.DataFrame({"A": 100.0, "B": 100.0, "C": 100.0}, index=days)
    close.loc["2020-02-10":, "A"] = 60.0
    close.loc["2020-02-10":, ["B", "C"]] = 110.0
    step = rh.returns(close, {"A": [{"ex_date": dt.date(2020, 2, 10), "purpose": "Demerger", "observed_at": 0}]})
    after = mm.month_returns(step, close, close, pd.DataFrame(True, index=mm.rankings(days), columns=close.columns))
    assert after.iloc[0].tolist() == pytest.approx([0.1, 0.1, 0.1])


@pytest.mark.parametrize("action", ["2020-02-03", "2020-03-02"])
def test_an_unreadable_ex_date_on_the_day_of_buying_or_selling(action):
    """Bought at that open: what came after it counts. Sold at that open: what the stock did later that day changes nothing."""
    days = pd.bdate_range("2020-01-30", "2020-03-31")
    close = pd.DataFrame(100.0, index=days, columns=list("ABC"))
    opens = close.copy()
    close.loc[action:, "A"], opens.loc[action:, "A"] = 55.0, 55.0
    opens.loc[action, "A"] = 50.0
    step = rh.returns(close, {"A": [{"ex_date": dt.date.fromisoformat(action), "purpose": "Demerger", "observed_at": 0}]})
    after = mm.month_returns(step, opens, close, pd.DataFrame(True, index=mm.rankings(days), columns=close.columns))
    assert after.iloc[0].tolist() == pytest.approx([0.1 if action == "2020-02-03" else 0.0, 0.0, 0.0])


def test_the_look_wants_all_its_months(small):
    """A last quarter that was never read must not be judged as if it were there."""
    t = market(end="2024-12-31")
    step, inside = ready(t)
    with pytest.raises(RuntimeError, match="107 months to judge, not 110"):
        mm.study(step, t, inside)


def test_the_future_changes_no_ranking(small):
    """Everything after a ranking day is replaced: the scores and weights up to that day stay the same to the last digit."""
    t = market(edge=0.0005, end="2017-03-07")
    step, inside = ready(t)
    score, weights = mm.scores(mm.signals(step, t["value"], t["share"], inside), mm.month_returns(step, t["open"], t["close"], inside), inside)
    cut = inside.index[-4]
    other = market(seed=9, end="2017-03-07")
    changed = {k: x.loc[:cut].reindex(x.index).fillna(other[k]) for k, x in t.items()}
    step2, inside2 = ready(changed)
    score2, weights2 = mm.scores(mm.signals(step2, changed["value"], changed["share"], inside2), mm.month_returns(step2, changed["open"], changed["close"], inside2), inside2)
    assert score.loc[:cut].notna().any().any()
    pd.testing.assert_frame_equal(score.loc[:cut], score2.loc[:cut])
    pd.testing.assert_frame_equal(weights.loc[:cut], weights2.loc[:cut])
    assert not weights.iloc[-1].equals(weights2.iloc[-1])


def test_it_learns_from_36_months_at_least(small):
    """The first ranking has 36 months behind it that are sold."""
    t = market(end="2017-03-07")
    step, inside = ready(t)
    score, _ = mm.scores(mm.signals(step, t["value"], t["share"], inside), mm.month_returns(step, t["open"], t["close"], inside), inside)
    ranked = inside.index[inside.any(axis=1)]
    assert score.index[score.notna().any(axis=1)][0] == ranked[37]


def test_held_stocks_stay_while_they_are_good():
    """Two held, kept to place 3: a stock at place 3 stays, one at 4 or out of the list goes."""
    score = pd.DataFrame([[4, 3, 2, 1], [2, 1, 4, 3], [np.nan, 1, 3, 2]], columns=list("ABCD"), dtype=float)
    hold = mm.held(score, 2, 3)
    assert [list(hold.columns[r]) for r in hold.to_numpy()] == [["A", "B"], ["A", "C"], ["C", "D"]]
    assert set(mm.choose(score.iloc[1], pd.Index(["A", "GONE"]), 2, 3)) == {"A", "C"}          # a stock held before that is not even listed now goes


def test_the_cost_is_on_what_is_traded():
    """Bought once, half changed with the drift counted, sold at the end."""
    hold = pd.DataFrame([[True, True, False], [True, False, True]], columns=list("ABC"))
    after = pd.DataFrame([[0.2, 0.0, 0.1], [0.0, 0.5, 0.1]], columns=list("ABC"))
    m = mm.monthly(hold, after, after.notna())
    drift = 0.6 / 1.1
    assert m["traded"].tolist() == pytest.approx([1.0, abs(0.5 - drift) + (1 - drift) + 0.5 + 1.0]) and m["mine"].tolist() == pytest.approx([0.1, 0.05]) and m["average"].tolist() == pytest.approx([0.1, 0.2])
    assert mm.result(m).iloc[0] == pytest.approx(-0.25)


def test_a_planted_signal_is_found_and_noise_is_not(small):
    """Half the stocks rise by a little each day: CANDIDATE, and the model beats the average by far. Without it: NOT SHOWN."""
    found = {}
    for name, edge in (("signal", 0.0008), ("noise", 0.0)):
        t = market(edge=edge)
        step, inside = ready(t)
        found[name] = mm.study(step, t, inside)
    assert found["signal"]["look"]["status"] == "CANDIDATE" and found["signal"]["look"]["months"] == 110 and found["signal"]["described"]["order"] > 0.05
    assert found["noise"]["look"]["status"] == "NOT SHOWN" and abs(found["noise"]["described"]["order"]) < 0.03
    assert set(found["noise"]["described"]["years"]) == {str(y) for y in range(2016, 2026)} and found["noise"]["described"]["model"]["average_a_year"] == pytest.approx(found["signal"]["described"]["year_strength"]["average_a_year"], abs=8)
    json.dumps(found)


def test_sorting():
    """A perfect score, its mirror image, and stocks outside the month left out."""
    day, names = pd.DatetimeIndex(["2016-01-29", "2016-02-29"]), [f"S{i}" for i in range(20)]
    after = pd.DataFrame([np.arange(20) / 100] * 2, index=day, columns=names)
    inside = after.notna()
    assert mm.sorting(after * 3, after, inside, day) | {"order_steady": 0} == pytest.approx({"order": 1.0, "order_steady": 0, "order_months": 100.0, "best_less_worst_tenth": 18.0})
    assert mm.sorting(-after, after, inside, day) | {"order_steady": 0} == pytest.approx({"order": -1.0, "order_steady": 0, "order_months": 0.0, "best_less_worst_tenth": -18.0})
    mixed = after.copy()
    mixed.iloc[1] = mixed.iloc[1].to_numpy()[[1, 0, *range(2, 20)]]
    order = np.array([1.0, 1 - 12 / 7980])
    assert mm.sorting(mixed, after, inside, day)["order_steady"] == pytest.approx(order.mean() / order.std(ddof=1))
    assert mm.sorting(after.clip(lower=0.05, upper=0.15), after, inside, day)["best_less_worst_tenth"] == pytest.approx(18.0)          # many equal scores at both ends still give two tenths
    inside.iloc[:, 10:] = False
    assert mm.sorting(after, after, inside, day)["best_less_worst_tenth"] == pytest.approx(9.0)


def test_large_and_small_stocks_apart(monkeypatch):
    """Each held stock against its own group: the large ones 5% better than theirs, the others 1% worse than theirs."""
    monkeypatch.setattr(mm, "LARGE", 2)
    days = pd.bdate_range("2020-01-01", periods=130)
    value = pd.DataFrame([[9.0, 8.0, 2.0, 1.0, 99.0]] * 130, index=days, columns=list("ABCDX"))
    at = days[-1:]
    after = pd.DataFrame([[0.10, 0.0, 0.01, 0.03, 5.0]], index=at, columns=list("ABCDX"))
    inside = pd.DataFrame([[True] * 4 + [False]], index=at, columns=list("ABCDX"))
    hold = pd.DataFrame([[True, False, True, False, False]], index=at, columns=list("ABCDX"))
    assert mm.big_and_small(hold, after, inside, value) == pytest.approx({"large": 5.0, "others": -1.0})


def test_bad_months():
    """The three worst months of the average stock, worst first, with the lead after cost."""
    days = pd.date_range("2020-01-31", periods=5, freq="ME")
    months = pd.DataFrame({"mine": [0.0, -0.1, 0.02, -0.3, 0.1], "average": [0.01, -0.12, -0.01, -0.2, 0.2], "traded": 0.4}, index=days)
    assert mm.bad_months(months) == [["2020-04-30", -20.0, -10.1], ["2020-02-29", -12.0, 1.9], ["2020-03-31", -1.0, 2.9]]


def test_the_check_shows_no_result(small):
    """Counts of the data, nothing the model or the average stock made."""
    t = market(end="2017-03-07")
    step, inside = ready(t)
    out = mm.check(step, t, inside, {"X": "2015-01-01"}, {"S000": [{"ex_date": dt.date(2015, 1, 5), "purpose": "Bonus strange", "observed_at": 0}]})
    assert not {"look", "described", "after_cost"} & set(out) and out["unread_purposes"] == [("Bonus strange", 1)] and out["stocks"]["2014"] == 60 and out["symbols_reused"] == {"X": "2015-01-01"} and set(out["in_the_middle"]) == set(mm.SIGNS)
    json.dumps(out)


def test_both_halves_and_the_interval_decide():
    """A mean above 0 is not enough: the interval's lower end and both halves must be above 0."""
    days = pd.date_range("2015-12-31", periods=110, freq="ME")
    good = pd.Series(np.tile([1.0, 0.5], 55), index=days)
    assert mm.look(good)["status"] == "CANDIDATE" and mm.look(good - 1.0)["status"] == "NOT SHOWN"
    assert mm.look(good.where(days >= mm.HALF, -0.1))["status"] == "NOT SHOWN"


def test_the_interval_keeps_its_old_points():
    """The other studies' interval is unchanged; the new one is narrower."""
    x = np.random.default_rng(3).normal(0, 1, 100)
    old, new = rl.interval(x, (3,), 5), rl.interval(x, (3,), 5, (2.5, 97.5))
    assert old == rl.interval(x, (3,), 5, (0.5, 99.5)) and old[0] < new[0] < new[1] < old[1]


def test_the_rules_say_what_the_code_does():
    """Every number of the rules file is the code's."""
    words = RULES.read_text(encoding="utf-8")
    for text in (f"{mm.MANY} stocks", f"best {mm.BEST}", f"among the best {mm.KEEP}", f"penalty {mm.PENALTY}", f"{mm.SIDE_COST:.2%} a side", f"at least {mm.LEARN} months", f"seed {mm.SEED}", "blocks 3, 6 and 12", "2.5% to 97.5%", "12 September 2011", "7 March 2025", *(f"`{n}`" for n in mm.SIGNS)):
        assert text in words, text


def test_an_ex_date_missing_from_the_list(monkeypatch, tmp_path):
    """Tide Water Oil, 16 March 2016: to a quarter of its price without a listed event. That day it does what the average stock does, no loss of 75%."""
    days = pd.bdate_range("2016-02-29", "2016-04-29")
    close = pd.DataFrame(100.0, index=days, columns=["INE484C01014", "B", "C"])
    close.loc["2016-03-16":, "INE484C01014"] = 25.0
    companies = mm.Companies()
    companies.day("2016-02-29", [("TIDEWATER", "INE484C01014"), ("B", "B"), ("C", "C")])
    monkeypatch.setattr(rh, "_ask", lambda *a: [])
    monkeypatch.setattr(mm, "tables", lambda folder, period: (companies, {"open": close, "close": close, "value": close * 1e7}))
    _, _, step, _, actions = mm.ready(None, tmp_path)
    assert list(actions) == ["INE484C01014"] and np.isnan(step.loc["2016-03-16", "INE484C01014"]) and step.isna().sum().sum() == 3 + 1
    after = mm.month_returns(step, close, close, pd.DataFrame(True, index=mm.rankings(days), columns=close.columns))
    assert after.to_numpy() == pytest.approx(0.0)


def test_the_command_line(monkeypatch, tmp_path, capsys):
    """--study prints one line of JSON; a fault ends it with 1."""
    import exchange_probe as ep
    t = market(stocks=8, end="2013-03-08")
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(mm.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(rh, "_ask", lambda *a: [])
    monkeypatch.setattr(mm, "tables", lambda folder, period: (mm.Companies(), t))
    monkeypatch.setattr(mm, "study", lambda step, t, inside: {"rows": len(step)})
    assert mm.main(["--study", "--folder", str(tmp_path)]) == 0 and json.loads(capsys.readouterr().out) == {"rows": len(t["close"])}
    assert mm.main(["--check"]) == 0 and "stocks" in json.loads(capsys.readouterr().out)
    monkeypatch.setattr(mm, "collect", lambda *a: (_ for _ in ()).throw(RuntimeError("no file")))
    assert mm.main(["--collect"]) == 1

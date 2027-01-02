"""PREREG46, stocks that fell before their results: the days by hand, nothing known too early, what came of them, and what is kept."""
import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

import ranked_lists as rl
import results_rebound as rr
from tests.test_top_three import NAMES, market, sessions

NOW = dt.datetime(2027, 4, 1, 2, tzinfo=dt.timezone.utc)
FRI, MON, TUE, WED = (dt.date(2027, 1, d) for d in (8, 11, 12, 13))


def cut(f, n):
    """The frames up to the session `n`."""
    return {k: v.iloc[:n + 1] for k, v in f.items()}


def case(s="S01", day=None, **more):
    """A stored case."""
    return {"s": s, "on": "2027-03-01", "z": -1.5, "w": 0.02, "p": 100.0, "side": 1} | more


def test_whose_results_belong_to_which_session():
    """A Saturday's meeting belongs to Monday; the nearest of two dates counts; yesterday's and next week's do not."""
    meetings = {"FRI": ["2027-01-08"], "SAT": ["2027-01-09", "2027-04-10"], "MON": ["2027-01-11"], "TUE": ["2027-01-12"], "NONE": []}
    assert rr.soon(meetings, FRI, MON) == {"SAT": "2027-01-09", "MON": "2027-01-11"}
    assert rr.soon(meetings, MON, TUE) == {"TUE": "2027-01-12"} and rr.soon(meetings, TUE, WED) == {}


def test_the_move_before_the_results_by_hand():
    """The lead of three sessions in the usual swing of the sixty before them; the three themselves are not in it."""
    f = market()
    step = f["C"] / f["C"].shift() - 1
    own = step.sub(step.mean(axis=1), axis=0)
    t = rr.moves(f)
    usual = own["S05"].iloc[-63:-3].std()
    assert t.at["S05", "z"] == pytest.approx(own["S05"].iloc[-3:].sum() / usual / 3 ** 0.5) and t.at["S05", "w"] == pytest.approx(usual * 3 ** 0.5) and t.at["S05", "p"] == f["C"]["S05"].iloc[-1]
    f["C"].iloc[-2:, 5] *= 0.9          # a fall of a tenth two sessions ago
    fell = rr.moves(f)
    assert fell.at["S05", "z"] < -4 and fell.at["S05", "w"] == pytest.approx(usual * 3 ** 0.5, rel=0.02)


def test_who_has_no_whole_past():
    """A split among the three, a day without trade, too few days before them: no case."""
    f = market()
    f["C"].iloc[:-2, 7] *= 2
    f["V"].iloc[-1, 8] = np.nan
    f["C"].iloc[-40:-30, 9] = np.nan
    assert {"S07", "S08", "S09"}.isdisjoint(rr.moves(f).index) and len(rr.moves(f)) == 37


def test_the_sides_and_the_least_trade():
    """Fell, rose, neither; only those with results on the day and enough trade."""
    f = market()
    f["C"].iloc[-1, 1] *= 0.9
    f["C"].iloc[-1, 2] *= 1.1
    f["V"].iloc[:, 4] = 1e4
    found = rr.cases(f, {s: ["2027-04-02"] for s in ("S01", "S02", "S03", "S04", "ELSEWHERE")} | {"S05": ["2027-04-05"]}, dt.date(2027, 4, 1), dt.date(2027, 4, 2))
    assert [c["s"] for c in found] == ["S01", "S03", "S02"] and [c["side"] for c in found if c["s"] != "S03"] == [1, -1] and found[0]["on"] == "2027-04-02" and found[0]["z"] < -rr.EDGE


@pytest.mark.parametrize(("z", "side"), [(-0.84, 1), (-0.83, 0), (0.83, 0), (0.84, -1)])
def test_the_limit_itself_counts(monkeypatch, z, side):
    """0.84 usual swings are a fall, 0.83 are none."""
    monkeypatch.setattr(rr, "moves", lambda f: pd.DataFrame({"z": [z], "w": [0.02], "trade": [1e9], "p": [1.0]}, index=["A"]))
    assert rr.cases({}, {"A": ["2027-01-11"]}, FRI, MON)[0]["side"] == side


def test_nothing_later_is_known():
    """Another future changes no case."""
    f = market()
    other = {k: v.copy() for k, v in f.items()}
    for v in other.values():
        v.iloc[300:] *= 3
    due = {s: ["2027-03-05"] for s in NAMES}
    assert rr.cases(cut(f, 299), due, dt.date(2027, 3, 4), dt.date(2027, 3, 5)) == rr.cases(cut(other, 299), due, dt.date(2027, 3, 4), dt.date(2027, 3, 5)) != []


def test_what_came_of_a_case_by_hand():
    """From the next opening price to the third close, less the average; a split inside leaves it without a figure; two days are not enough."""
    f = market()
    day = f["C"].index[300].date()
    came = rr.outcome(f, day)
    made = 100 * (f["C"].iloc[303] / f["O"].iloc[301] - 1)
    assert came.at["S05", "made"] == pytest.approx(made["S05"]) and came.at["S05", "lead"] == pytest.approx(made["S05"] - made.mean())
    assert rr.outcome(cut(f, 302), day) is None and rr.outcome(cut(f, 303), day) is not None and rr.outcome(f, dt.date(2027, 3, 7)) is None
    f["C"].iloc[:302, 5] *= 2
    f["O"].iloc[:302, 5] *= 2
    assert np.isnan(rr.outcome(f, day).at["S05", "lead"]) and np.isfinite(rr.outcome(f, day).at["S06", "lead"])


def test_each_day_is_told_once_and_a_vanished_stock_stays():
    """What is told is not told again; a stock that is gone ends without a figure."""
    f = market()
    days = sessions(f)
    stored = [(days[300], [case(), case("GONE")], {"over": [], "done": []}), (days[301], [], {"over": [], "done": []})]
    over, done = rr.ended(f, stored)
    assert over == [days[300].isoformat()] and [d["s"] for d in done] == ["S01", "GONE"] and done[0]["lead"] is not None and done[1]["lead"] is None and done[1]["entry"] is None and done[0]["day"] == over[0]
    assert rr.ended(f, [*stored, (days[304], [], {"over": over, "done": done})]) == ([], [])


class Conn:
    """A database that answers and keeps."""

    def __init__(self, calendar=None, stored=()):
        """What it holds."""
        self.calendar, self.stored, self.kept, self.asked, self.rowcount = calendar, list(stored), [], [], 1

    def connect(self):
        """Itself."""
        return self

    cursor = __enter__ = connect

    def __exit__(self, *_):
        """Nothing to close."""
        return False

    def commit(self):
        """Kept."""

    def execute(self, sql, params=None):
        """A question or a row."""
        self.asked.append((sql, params))
        if sql == rr.INSERT_SQL:
            assert json.loads(params[3])          # ranked_lists_members_check: never without a member
            self.kept.append(params)
        return self

    def fetchall(self):
        """The stored days."""
        return self.stored

    def fetchone(self):
        """The newest calendar."""
        return None if self.calendar is None else (dt.date(2027, 4, 1), json.dumps(self.calendar))


def test_what_is_stored_and_what_is_refused():
    """In time once; late, before its first day, with too few stocks or an old calendar nothing; a count alone writes nothing and names nobody."""
    f, ahead = market(), (dt.date(2027, 4, 1), dt.date(2027, 4, 2))
    days = sessions(f)
    base = Conn({"S01": ["2027-04-02"], "S02": ["2027-04-05"]}, [(days[310], [case("S03")], [{"over": [], "done": []}])])
    go = lambda b=base, early=True, least=30, f=f, **k: rr.store(b, f, lambda: early, NOW, least, sessions(f), ahead, **k)          # noqa: E731
    assert go() == "STORED"
    lane, version, day, members, book, at = base.kept[0]
    book = json.loads(book)[0]
    assert (lane, version, day, at) == ("models", "prereg46-v1", dt.date(2027, 3, 31), NOW) and [c["s"] for c in json.loads(members)] == ["S01"] and book["over"] == [days[310].isoformat()] and book["done"][0]["s"] == "S03" and book["results"] == "2027-04-02"
    assert next(p for q, p in base.asked if q == rr.CALENDAR_SQL) == (dt.date(2027, 3, 31), dt.date(2027, 4, 1))
    quiet = Conn({"S01": ["2027-04-05"]})
    assert go(quiet) == "STORED" and json.loads(quiet.kept[0][3]) == [{}] and json.loads(quiet.kept[0][4])[0]["over"] == []
    base.rowcount = 0
    assert go() == "ALREADY STORED" and go(early=False) == "TOO LATE" and len(base.kept) == 2
    said = go(early=False, dry=True)
    assert said.startswith("1 cases (") and "S01" not in said and len(base.kept) == 2
    with pytest.raises(RuntimeError, match="41 needed"):
        go(least=41)
    with pytest.raises(RuntimeError, match="no results calendar"):
        go(Conn())
    with pytest.raises(RuntimeError, match="only 0 stocks"):
        rr.store(base, {k: v.drop(v.index[-2]) for k, v in f.items()}, lambda: True, NOW, 30, days, ahead)
    assert go(f=market(end="2026-12-31")) == "NOT ITS TIME"


def test_the_last_cases_end_in_july(monkeypatch):
    """After the last day: ends only, and nothing once all are over."""
    f = market()
    days = sessions(f)
    monkeypatch.setattr(rr, "END", days[311])
    base = Conn(None, [(days[311], [case()], [{"over": [], "done": []}])])
    go = lambda n: rr.store(base, cut(f, n), lambda: True, NOW, 30, days[:n + 1], (days[n + 1], days[n + 2]))          # noqa: E731
    assert go(313) == "NOT ITS TIME" and go(314) == "STORED" and json.loads(base.kept[0][3]) == [{}] and json.loads(base.kept[0][4])[0]["over"] == [days[311].isoformat()]
    base.stored.append((days[314], json.loads(base.kept[0][3]), json.loads(base.kept[0][4])))
    assert rr.rows(base)[1][1] == []
    assert go(315) == "NOT ITS TIME"


def books(n=30, each=12, back=3.0, seed=1):
    """`n` days with `each` cases; the fallen ones come back by `back` %."""
    rng = np.random.default_rng(seed)
    out = []
    for d in range(n):
        z = rng.normal(0, 1.2, each)
        lead = -z * back + rng.normal(0, 4, each)
        day = (dt.date(2027, 1, 4) + dt.timedelta(days=d)).isoformat()
        out.append({"over": [day], "done": [{"day": day, "s": str(i), "z": float(z[i]), "w": 0.05, "side": 1 if z[i] <= -0.84 else -1 if z[i] >= 0.84 else 0, "lead": float(lead[i])} for i in range(each)] + [{"day": day, "s": "x", "z": -2.0, "w": 0.05, "side": 1, "lead": None}]})
    return out


def test_the_verdict_waits_and_follows_the_rules():
    """Before the last day a count; then passed, not shown or too few."""
    good = books()
    fell = sum(c["side"] == 1 and c["lead"] is not None for b in good for c in b["done"])
    assert rr.verdict(good, rr.END - dt.timedelta(days=1), rl.interval) == {"cases": 360, "fell": fell, "days": 30, "order": "COUNTING", "calls": "COUNTING"}
    said = rr.verdict(good, rr.END, rl.interval)
    assert said["order"] == said["calls"] == "PASSED" and said["fell"] == fell >= rr.CALLS
    nothing, wrong = rr.verdict(books(back=0.0), rr.END, rl.interval), rr.verdict(books(back=-3.0), rr.END, rl.interval)
    assert nothing["order"] == nothing["calls"] == wrong["order"] == wrong["calls"] == "NOT SHOWN"
    few = rr.verdict(books(n=24, each=15), rr.END, rl.interval)
    assert few["order"] == few["calls"] == "TOO FEW" == rr.verdict(books(n=30, each=9), rr.END, rl.interval)["order"]
    assert rr.verdict([], rr.END, rl.interval)["calls"] == "TOO FEW"


def test_every_case_counts_the_same():
    """A day with three cases weighs three times a day with one."""
    line = rr._days([("a", 1.0), ("a", 1.0), ("a", 4.0), ("b", 10.0)])
    assert len(line) == 2 and line.mean() == pytest.approx(4.0)

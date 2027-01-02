"""PREREG45, the day's up to three stocks: each reason by hand on invented days, nothing known too early, the weights against another way to work them out, the calls, their end, and what is kept."""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd
import pytest

import ranked_lists as rl
import top_three as three

NAMES = [f"S{i:02}" for i in range(40)]


def market(sessions=320, seed=3, names=NAMES, end="2027-03-31"):
    """Opening, closing prices and volume of calm stocks up to `end`."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=end, periods=sessions)
    drift = np.where(np.array(names) == "S01", 0.004, np.where(np.array(names) == "S02", -0.004, 0.0))          # one strong, one weak
    close = pd.DataFrame(200.0 * np.exp(np.cumsum(rng.normal(drift, 0.012, (sessions, len(names))), axis=0)), index=days, columns=names)
    opens = close.shift().fillna(200.0) * np.exp(rng.normal(0, 0.003, close.shape))
    return {"O": opens, "C": close, "V": pd.DataFrame(1e6 * np.exp(rng.normal(0, 0.1, close.shape)), index=days, columns=names)}


def nothing(f):
    """No company fact at all but the usual delivery."""
    days = [d.date() for d in f["C"].index[-30:]]
    return {"owners": [], "notices": [], "deals": [], "meetings": [], "profits": [], "delivery": [(d, s, 50.0 + (n % 3)) for n, d in enumerate(days) for s in f["C"].columns]}


def sessions(f):
    """The days of the frames."""
    return [d.date() for d in f["C"].index]


def test_each_reason_by_hand():
    """Owners, profit, news by its age, deals and delivery."""
    f = market()
    day = f["C"].index[-1].date()
    ago = lambda n: day - dt.timedelta(days=n)          # noqa: E731
    found = nothing(f) | {
        "owners": [("S01", 500), ("S02", -3), ("S03", 0), ("ELSEWHERE", 9)],
        "notices": [("S04", "won an order", ago(6)), ("S05", "won an order", ago(7)), ("S06", "adds capacity", ago(1)), ("S07", "the auditor resigned", ago(13)), ("S08", "credit rating changed (up or down: read it)", ago(1))],
        "deals": [("S09", 1e9), ("S10", -3e5), ("S11", None)],
        "profits": [("S12", "consolidated", dt.date(2026, 12, 31), 30.0, ago(5)), ("S12", "consolidated", dt.date(2025, 12, 31), 10.0, ago(400)), ("S12", "standalone", dt.date(2026, 12, 31), 1.0, ago(5)), ("S12", "standalone", dt.date(2025, 12, 31), 9.0, ago(400)),
                    ("S13", "standalone", dt.date(2026, 12, 31), -10.0, ago(60)), ("S13", "standalone", dt.date(2025, 12, 31), 10.0, ago(400)), ("S14", "standalone", dt.date(2026, 12, 31), 5.0, ago(61)), ("S14", "standalone", dt.date(2025, 12, 31), 1.0, ago(400)),
                    ("S15", "standalone", dt.date(2026, 12, 31), 5.0, day + dt.timedelta(days=2)), ("S15", "standalone", dt.date(2025, 12, 31), 1.0, ago(400)), ("S16", "standalone", dt.date(2026, 12, 31), 5.0, ago(5)), ("S16", "consolidated", dt.date(2025, 12, 31), 1.0, ago(400))]}
    found["delivery"] = [(d, s, 99.0 if s == "S17" and d == day else v) for d, s, v in found["delivery"]]
    found["profits"] += [("S18", "standalone", dt.date(2026, 12, 31), 3.0, day + dt.timedelta(days=1)), ("S18", "standalone", dt.date(2025, 12, 31), 1.0, ago(400))]
    t = three.reasons(f, found, day + dt.timedelta(days=1))
    assert len(t) == 40 and list(t["owners_buy"][t["owners_buy"] != 0].index) == ["S01"] and list(t["owners_sell"][t["owners_sell"] != 0].index) == ["S02"]
    assert t["profit"][t["profit"] != 0].to_dict() == {"S12": 0.5, "S13": -1.0, "S18": 0.5}
    assert list(t.index[t["order"] == 1]) == ["S04"] and list(t.index[t["grows"] == 1]) == ["S06"] and list(t.index[t["trouble"] == 1]) == ["S07"]
    assert t.at["S09", "big_buyers"] == 1.0 and -0.4 < t.at["S10", "big_buyers"] < -0.2 and t.at["S11", "big_buyers"] == 0
    step = f["C"].iloc[-1] / f["C"].iloc[-2] - 1
    assert t.at["S17", "delivery"] == np.sign(step["S17"] - step.mean()) and (t["delivery"].drop("S17").abs() < 0.5).all()
    year = (f["C"].iloc[-21] / f["C"].iloc[-253]).rank(pct=True) * 2 - 1
    assert np.allclose(t["strength"], year) and np.allclose(t["trade"], (f["C"] * f["V"]).iloc[-60:].median())


def test_a_jump_needs_size_and_volume_and_belongs_to_results_or_not():
    """Large on heavy volume counts; without volume, or a split, nothing; a meeting on the day or the session before makes it a results jump."""
    f = market()
    days = f["C"].index
    for s, times, busy in (("S01", 1.08, 5), ("S02", 0.92, 5), ("S03", 1.08, 1), ("S04", 0.5, 5), ("S05", 1.08, 5)):
        f["C"].loc[days[-1], s] = f["C"].loc[days[-2], s] * times
        f["V"].loc[days[-1], s] = 1e6 * busy
    at = [d.date() for d in days]
    told = [d.isoformat() for d in at]
    found = nothing(f) | {"meetings": [(at[-3], json.dumps({"S05": [told[-1]], "S02": [told[-2]]})), (at[-1], {"S01": [told[-1]], "S05": [told[-3]]})]}          # S05's meeting was moved
    t = three.reasons(f, found, at[-1])
    assert three.met(found["meetings"], [at[-4]]) == set()
    assert t.at["S01", "results_jump"] == 1 and t.at["S02", "results_jump"] == -1 and t.at["S05", "jump"] == 1 and t.at["S05", "results_jump"] == 0 and t.at["S01", "jump"] == 0
    assert not t.loc[["S03"], ["jump", "results_jump"]].to_numpy().any() and ("S04" not in t.index or not t.loc["S04", ["jump", "results_jump"]].any())


def test_nothing_later_is_known():
    """Days added after the session change neither its reasons nor the weights."""
    f = market()
    cut = {k: v.iloc[:-6] for k, v in f.items()}
    other = {k: v.copy() for k, v in f.items()}
    other["C"].iloc[-6:] *= 3
    a, b = (three.reasons({k: v.iloc[:-6] for k, v in x.items()}, nothing(cut), sessions(cut)[-1]) for x in (f, other))
    pd.testing.assert_frame_equal(a, b)
    day = f["C"].index[-6].date()
    assert three.outcome({k: v.iloc[:-1] for k, v in f.items()}, day, NAMES) is None and three.outcome(f, day, NAMES) is not None and three.outcome(f, dt.date(2026, 1, 1), NAMES) is None


def test_the_outcome_is_from_the_next_opening_to_the_fifth_close():
    """By hand, with a split, a stock that did not trade and one that is gone."""
    f = market()
    f["C"].iloc[-3:, 1] /= 2
    f["O"].iloc[-3:, 1] /= 2
    f["C"].iloc[-1, 2] = np.nan
    got = three.outcome(f, f["C"].index[-6].date(), [*NAMES, "GONE"])
    made = f["C"].iloc[-1] / f["O"].iloc[-5] - 1
    assert got.loc[["S01", "S02", "GONE"]].isna().all().all() and np.isclose(got.at["S05", "made"], made["S05"]) and np.isclose(got.at["S05", "lead"], made["S05"] - made.drop(["S01", "S02"]).mean())


def test_the_weights_are_those_of_a_line_with_a_belief():
    """The same as a plain least squares with the belief as extra rows; without days the belief itself; a planted reason is found and a wild outcome is cut."""
    assert three.learn([]).to_dict() == pytest.approx({n: w for n, (w, _, _) in three.REASONS.items()})
    rng, names, days = np.random.default_rng(1), list(three.REASONS), []
    for _ in range(30):
        x = rng.choice([0.0, 1.0], (300, len(names)), p=[0.8, 0.2])
        y = rng.normal(0, 1, 300) + 0.3 * x[:, names.index("order")]
        y[0] = 50.0
        members = [{"s": str(i), "w": 0.04, "f": {n: v for n, v in zip(names, row) if v}} for i, row in enumerate(x)]
        days.append((members, pd.DataFrame({"lead": y * 0.04}, index=[str(i) for i in range(300)])))
    got = three.learn(days)
    x = np.vstack([[[m["f"].get(n, 0) for n in names] for m in members] for members, _ in days])
    y = np.concatenate([(d["lead"] / 0.04).clip(-3, 3) for _, d in days])
    start = np.array([w for w, _, _ in three.REASONS.values()])
    other = np.linalg.lstsq(np.vstack([x / 15 ** 0.5, np.eye(len(names)) / 0.05]), np.r_[y / 15 ** 0.5, start / 0.05], rcond=None)[0]
    assert np.allclose(got, other) and got.idxmax() == "order" and 0.05 < got["order"] < 0.3


def test_the_calls():
    """Strong enough, two reasons that agree, one of them no price, enough trade, not running already, three at most, both ways."""
    w = three.learn([])
    t = pd.DataFrame(0.0, index=list("ABCDEFGH"), columns=[*three.REASONS, "swing", "trade"])
    t["trade"], t["swing"] = 1e9, 0.04
    t.loc["A", ["owners_buy", "strength"]] = 1, 0.9
    t.loc["B", ["trouble", "profit"]] = 1, -1
    t.loc["C", ["owners_buy", "strength"]] = 1, 0.5          # too weak
    t.loc["D", ["jump", "delivery", "strength"]] = 1          # prices alone
    t.loc["E", "trouble"] = 1          # a single reason
    t.loc["F", ["owners_buy", "profit"]] = 1
    t.loc["G", ["owners_buy", "profit", "order"]] = 1, 1, 0.9
    t.loc["H", ["owners_buy", "profit", "grows", "order"]] = 1
    t.loc["H", "trade"] = 4e7
    calls = three.choose(t, w, set())
    assert [(c["s"], c["side"]) for c in calls] == [("B", -1), ("G", 1), ("F", 1)] and calls[0]["why"] == [["trouble", -0.03, 1.0], ["profit", -0.02, -1.0]] and calls[1]["chance"] == 52.0
    assert [c["s"] for c in three.choose(t, w, {"B", "G"})] == ["F", "A"]


def days_of(f, first, last):
    """Rows stored on each morning from session `first` to `last`, each made with what was there then."""
    stored = []
    for n in range(first, last):
        then = {k: v.iloc[:n + 1] for k, v in f.items()}
        found = nothing(then) | {"owners": [("S01", 1)], "notices": [("S01", "won an order", then["C"].index[-1].date()), ("S01", "adds capacity", then["C"].index[-1].date()), ("S02", "the auditor resigned", then["C"].index[-1].date())], "deals": [("S02", -1e9)]}
        members, book = three.make(then, found, stored, {"S01": (1.0, 2.0)}, sessions(then), sessions(then)[-1])
        stored.append((then["C"].index[-1].date(), json.loads(json.dumps(members)), json.loads(json.dumps(book))))
    return stored


def test_a_week_of_mornings():
    """A call is not repeated while it runs, ends once with its figures, and the weights move only when days are over; a stopped stock is closed without a figure."""
    f = market()
    stored = days_of(f, 300, 312)
    calls = [[c["s"] for c in book["calls"]] for _, _, book in stored]
    assert "S02" in calls[0] and "S02" not in sum(calls[1:5], []) and "S02" in calls[5]
    assert [b["learned"] for _, _, b in stored] == [0] * 5 + list(range(1, 8)) and stored[4][2]["weights"] == stored[0][2]["weights"] != stored[6][2]["weights"]
    done = [d for _, _, b in stored for d in b["done"]]
    first = next(d for d in done if d["s"] == "S02")
    assert first["day"] == stored[0][0].isoformat() and first["entry"] == round(f["O"]["S02"].iloc[301], 2) and first["exit"] == round(f["C"]["S02"].iloc[305], 2) and len({(d["day"], d["s"]) for d in done}) == len(done)
    assert [o[0] for _, _, b in stored for o in b["order"]] == [d.isoformat() for d, _, _ in stored[:7]]
    up = next(c for _, _, b in stored for c in b["calls"] if c["s"] == "S01")
    assert up["side"] == 1 and (up["low"], up["high"]) == (1.0, 2.0) and all("low" not in c for c in stored[0][2]["calls"] if c["s"] != "S01")
    f["C"].loc[f["C"].index[303:], "S02"] = np.nan
    gone = three.ended({k: v.iloc[:306] for k, v in f.items()}, stored[:1])[1]
    assert next(d for d in gone if d["s"] == "S02") == {"day": stored[0][0].isoformat(), "s": "S02", "side": -1, "entry": None, "exit": None, "made": None, "lead": None}


def test_the_rank_correlation_is_told():
    """A score that orders the leads perfectly gives 1."""
    f = market()
    day = f["C"].index[-6].date()
    came = three.outcome(f, day, NAMES)
    members = [{"s": s, "f": {}, "w": 0.04, "m": float(came.at[s, "lead"])} for s in NAMES]
    assert three.ended(f, [(day, members, {"calls": [], "order": []})])[2] == [[day.isoformat(), 1.0, 40]]


class Conn:
    """A database that answers and keeps."""

    def __init__(self, found, stored=()):
        """What it holds."""
        self.found, self.stored, self.kept, self.rowcount = found, list(stored), [], 1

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
        self.rows = self.stored if sql == three.ROWS_SQL else next((self.found[n] for n, q in three.SQL.items() if q == sql), [])
        if sql == three.INSERT_SQL:
            assert json.loads(params[3])          # ranked_lists_members_check: never without a member
            self.kept.append(params)
        return self

    def fetchall(self):
        """The rows."""
        return self.rows


def test_what_is_stored_and_what_is_refused():
    """In time once; late, outside its months, with too few stocks or without a kind of facts nothing; a count alone writes nothing."""
    f = market()
    found = nothing(f) | {"owners": [("S01", 1)], "notices": [("S01", w, f["C"].index[-1].date()) for w in ("won an order", "adds capacity")], "meetings": [(f["C"].index[-1].date(), {})], "profits": [("S01", "standalone", dt.date(2026, 12, 31), 2.0, dt.date(2027, 3, 1)), ("S01", "standalone", dt.date(2025, 12, 31), 1.0, dt.date(2026, 3, 1))]}
    now, base = dt.datetime(2027, 4, 1, 2, tzinfo=dt.timezone.utc), Conn(found)
    assert three.store(base, f, {}, lambda: True, now, 30, sessions(f)) == "STORED"
    lane, version, day, members, book, _ = base.kept[0]
    assert (lane, version, day) == ("models", "prereg45-v1", dt.date(2027, 3, 31)) and len(json.loads(members)) == 40 and json.loads(book)[0]["calls"][0]["s"] == "S01"
    base.rowcount = 0
    assert three.store(base, f, {}, lambda: True, now, 30, sessions(f)) == "ALREADY STORED" and three.store(base, f, {}, lambda: False, now, 30, sessions(f)) == "TOO LATE" and len(base.kept) == 2
    said = three.store(base, f, {}, lambda: False, now, 30, sessions(f), dry=True)
    assert "40 stocks, 1 calls" in said and "S01" not in said and len(base.kept) == 2
    with pytest.raises(RuntimeError, match="41 needed"):
        three.store(base, f, {}, lambda: True, now, 41, sessions(f))
    with pytest.raises(RuntimeError, match="of the day itself"):
        three.store(Conn(found | {"delivery": found["delivery"][:-40]}), f, {}, lambda: True, now, 30, sessions(f))
    for kind in three.NEEDED:
        with pytest.raises(RuntimeError, match=f"no {kind} stored"):
            three.store(Conn(found | {kind: []}), f, {}, lambda: True, now, 30, sessions(f))
    assert three.store(base, market(end="2026-12-31"), {}, lambda: True, now, 30, sessions(market(end="2026-12-31"))) == three.store(base, market(end="2027-07-01"), {}, lambda: True, now, 30, sessions(market(end="2027-07-01"))) == "NOT ITS TIME"


def test_a_year_with_a_jump_and_a_day_without_trade():
    """A split in the year leaves the strength out; a stock without volume today is no candidate."""
    f = market()
    f["C"].iloc[:-100, 7] *= 2
    f["V"].iloc[-1, 8] = np.nan
    t = three.reasons(f, nothing(f), sessions(f)[-1])
    assert t.at["S07", "strength"] == 0 and "S08" not in t.index and (t["strength"].drop("S07") != 0).sum() > 30


def test_a_session_the_provider_left_out_shifts_nothing():
    """The calendar counts the five sessions: the call still runs, and its end is the same day."""
    f = market()
    stored = days_of(f, 300, 301)
    days = sessions(f)
    short = {k: v.drop(v.index[303]) for k, v in f.items()}
    at = lambda n, x: {k: v[v.index <= f["C"].index[n]] for k, v in x.items()}          # noqa: E731
    found = nothing(at(305, f))
    assert three.make(at(304, short), nothing(at(304, f)), stored, {}, days[:305], days[304])[1]["done"] == []
    book = three.make(at(305, short), found, stored, {}, days[:306], days[305])[1]
    assert book["done"] and book["done"][0]["day"] == days[300].isoformat() and book["done"][0]["exit"] is None
    alone = three.make(at(305, f), found, stored, {}, days[:306], days[305])[1]["done"][0]
    assert alone["exit"] == round(f["C"][alone["s"]].iloc[305], 2)


def test_the_last_calls_end_in_july(monkeypatch):
    """After the last day: ends only, no calls, and nothing once all are over; the verdict reads June alone."""
    f = market()
    days = sessions(f)
    stored = days_of(f, 308, 312)
    monkeypatch.setattr(three, "END", days[311])
    cut = lambda n: {k: v.iloc[:n + 1] for k, v in f.items()}          # noqa: E731
    base, now = Conn({}, [(d, m, [b]) for d, m, b in stored]), dt.datetime(2027, 4, 1, 2, tzinfo=dt.timezone.utc)
    assert three.store(base, cut(312), {}, lambda: True, now, 30, days[:313]) == "NOT ITS TIME"
    assert three.store(base, cut(313), {}, lambda: True, now, 30, days[:314]) == "STORED"
    members, book = json.loads(base.kept[0][3]), json.loads(base.kept[0][4])[0]
    assert members == [{}] and book["calls"] == [] and {d["day"] for d in book["done"]} == {days[308].isoformat()} and book["weights"] == stored[-1][2]["weights"]
    base.stored.append((days[313], members, [book]))
    assert three.rows(base)[-1][1] == []
    assert three.store(base, cut(316), {}, lambda: True, now, 30, days[:317]) == "STORED" and [o[0] for o in json.loads(base.kept[1][4])[0]["order"]] == [d.isoformat() for d in days[309:312]]


def test_the_verdict_waits_for_the_end():
    """Before the last day a count; then by the rules: enough days and calls, and a low end above 0."""
    day = lambda n: (dt.date(2027, 1, 1) + dt.timedelta(days=n)).isoformat()          # noqa: E731
    rng = np.random.default_rng(2)
    good = [{"order": [[day(n), 0.05 + 0.02 * rng.normal(), 500]], "done": [{"day": day(n), "s": s, "side": -1, "lead": -2.0 + rng.normal()} for s in "AB"] + [{"day": day(n), "s": "C", "side": 1, "lead": None}]} for n in range(70)]
    assert three.verdict(good, dt.date(2027, 6, 29), rl.interval) == {"days": 70, "judged": 140, "order": "COUNTING", "calls": "COUNTING"}
    assert three.verdict(good, three.END, rl.interval) == {"days": 70, "judged": 140, "order": "PASSED", "calls": "PASSED"}
    flat = [b | {"order": [[day(0), None, 2]], "done": [d | {"lead": d["lead"] and d["lead"] + 2.0} for d in b["done"]]} for b in good]
    assert three.verdict(flat, three.END, rl.interval) == {"days": 0, "judged": 140, "order": "NOT SHOWN", "calls": "NOT SHOWN"}
    assert three.verdict(good[:25], three.END, rl.interval)["calls"] == "NOT SHOWN" and math.isclose(three.chance(0), 50) and three.chance(-0.1) > 50


def test_the_rules_and_the_program_say_the_same():
    """Every start, number and date of the rules stands in the program."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "PREREG45_TOP_THREE_2027-01-02.md").read_text(encoding="utf-8")
    for name, (start, _, _) in three.REASONS.items():
        row = next(line for line in text.splitlines() if line.startswith(f"| {name} |"))
        assert float(row.rsplit("|", 2)[1]) == start
    for words in ("a spread of 0.05", "15 cases count as one", "cut at 3", "at least 0.03 either way", "at least Rs 5 crore", "less 0.5%", "blocks 5, 10, 21", "seed 20270145", "30 June 2027"):
        assert words in text

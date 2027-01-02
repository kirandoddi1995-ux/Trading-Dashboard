"""The two descriptions of 2 January 2027 on invented prices: breakouts counted a second time by hand, nothing read ahead, the days that stay closed, what is stored; and the starting months."""
import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

import breakouts as bo
import fixed_mix
import look_back as lb
import range_live
import small_money as sm
from tests.test_small_money import made, market, world


def frames(sessions=200, names=12, seed=5):
    """(open, high, close) of wandering stocks."""
    rng, days = np.random.default_rng(seed), pd.bdate_range("2026-06-01", periods=sessions)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, .02, (sessions, names)), axis=0)), index=days, columns=[f"S{i:02d}" for i in range(names)])
    opens = close.shift().fillna(100.0) * (1 + rng.normal(0, .004, close.shape))
    return opens, np.maximum(opens, close) * 1.003, close


def by_hand(o, h, c):
    """The same counts with loops."""
    out, new = {}, {}
    for s in c:
        new[s] = [t >= 63 and c[s].iloc[t] > max(h[s].iloc[t - 63:t]) for t in range(len(c))]
    for d in range(5, len(c)):
        t, row = d - 5, [0, 0, 0, 0]
        for s in c:
            if t >= 64:
                good = c[s].iloc[d] / o[s].iloc[t + 1] - 1 > .005
                fresh = new[s][t] and not any(new[s][t - 20:t])
                row = [row[0] + fresh, row[1] + (fresh and good), row[2] + 1, row[3] + good]
        out[c.index[d]] = row
    return out


def test_the_counts_agree_with_a_count_by_hand():
    """Every session's four counts, and the day of the breakouts beside them."""
    o, h, c = frames()
    found, hand = bo.counts(o, h, c), by_hand(o, h, c)
    assert found["n"].sum() > 15 and 0 < found["won"].sum() < found["n"].sum()
    for day, row in found.iterrows():
        assert [row[k] for k in bo.COUNTS] == hand[day], day
    assert (found["signal"] == pd.Series(c.index, index=c.index).shift(5)[found.index]).all()


def test_a_day_knows_nothing_after_itself_and_a_split_or_a_gap_takes_the_stock_out():
    """Cutting the future off changes nothing; a halved price is out from the first judgement it touches until its 63 days are over."""
    o, h, c = frames()
    whole, short = bo.counts(o, h, c), bo.counts(o[:150], h[:150], c[:150])
    pd.testing.assert_frame_equal(whole.loc[short.index].drop(columns="signal"), short.drop(columns="signal"))
    for x in (o, h, c):
        x.iloc[120:, 0] /= 2          # a split that was not put right
    split = bo.counts(o, h, c)
    lost = (whole["all"] - split["all"])
    assert lost.iloc[:120 - 5].eq(0).all() and lost.loc[c.index[120]:c.index[120 + 5 + 63]].eq(1).all() and lost.loc[c.index[120 + 5 + 64]:].eq(0).all()
    o, h, c = frames()
    c.iloc[130, 1] = np.nan
    assert bo.counts(o, h, c).loc[c.index[131], "all"] == 11
    inside = c.notna()
    inside.iloc[:, 2:] = False
    assert bo.counts(*frames(), inside)["all"].max() == 2


def test_pooled_needs_enough_and_weighs_the_average_stock_by_the_breakouts():
    """40 breakouts: 16 worked; the average stock counts 30 times with 80% and 10 times with 20%."""
    rows = [{"n": 30, "won": 15, "all": 100, "all_won": 80}, {"n": 10, "won": 1, "all": 100, "all_won": 20}, {"n": 0, "won": 0, "all": 100, "all_won": 99}]
    got = bo.pooled(rows)
    assert got == {"n": 40, "sessions": 3, "worked": 40.0, "average": pytest.approx(65.0)}
    assert bo.pooled(rows[1:])["worked"] is None and bo.pooled([])["n"] == 0
    found = bo.usual(pd.DataFrame(rows[:1] * 25))
    assert found["windows"] == 6 and found["worked"] == [50.0] * 3 and found["lead"] == [-30.0] * 3 and found["behind"] == 100.0 and found["breakouts"] == 750


def live(stocks=12, sessions=200):
    """Daily bars as the provider gives them, with a time and a zone, on the days the exchange opens."""
    o, h, c = (x[[not range_live.setups.closed_day(d.date()) for d in x.index]] for x in frames(sessions, stocks))
    at = c.index.tz_localize("Asia/Kolkata")
    return {s: pd.DataFrame({"Open": o[s], "High": h[s], "Low": c[s] * .99, "Close": c[s], "Volume": 1000.0}).set_axis(at) for s in c}


class Repo:
    """Keeps what is stored, each key once."""

    def __init__(self):
        self.kept, self.rowcount, self.commits = {}, 0, 0

    def connect(self):
        return self

    cursor = connect

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def commit(self):
        self.commits += 1

    def execute(self, sql, row):
        """Insert, unless the key is there."""
        assert "DO NOTHING" in sql
        self.rowcount = int(row[:3] not in self.kept)
        self.kept.setdefault(row[:3], row[3:])


def test_the_morning_job_stores_only_the_open_days_once():
    """Nothing bought before 1 December 2026, no day twice, no day with a third of the stocks missing; and it is read back newest first."""
    bars, repo, now = live(), Repo(), dt.datetime(2027, 3, 6, tzinfo=dt.timezone.utc)
    assert range_live.store_breakouts(repo, bars, now) == len(repo.kept) > 20 and range_live.store_breakouts(repo, bars, now) == 0 and repo.commits == 2
    days = sorted(k[2] for k in repo.kept)
    sessions = [d.date() for d in next(iter(bars.values())).index]
    assert days[0] == sessions[sessions.index(bo.BEGIN) + 5] and days[-1] == sessions[-1] and {k[:2] for k in repo.kept} == {("models", "breakouts-v1")}
    rows = [(day, json.loads(repo.kept["models", "breakouts-v1", day][0])) for day in reversed(days)]

    class Conn:
        """Answers the page's question."""

        def execute(self, sql, asked):
            """The newest rows."""
            assert "ORDER BY list_date DESC" in sql and asked == ("models", "breakouts-v1", 40)
            self.fetchall = lambda: rows[:40]
            return self
    got = bo.read(Conn())
    assert got[0][0] == days[-1] and set(got[0][1]) == set(bo.COUNTS) and bo.pooled([x for _, x in got])["n"] > 0
    hole = {s: b.drop(b.index[170]) for s, b in bars.items()}          # one whole session is missing at the provider
    other = Repo()
    range_live.store_breakouts(other, hole, now)
    assert {k[2] for k in other.kept} == {d for d in days if d < sessions[170]} and all(other.kept[k] == repo.kept[k] for k in other.kept)
    thin = {s: b if i < 8 else b.iloc[:-1] for i, (s, b) in enumerate(bars.items())}          # the last session of a third of the stocks is not there yet
    assert sessions[-1] not in bo.days(thin, sessions) and sessions[-2] in bo.days(thin, sessions)


def test_every_start_has_its_whole_length_and_the_fund_the_same_days(monkeypatch):
    """No start near the end is counted short; the fund begins and ends with the stocks."""
    monkeypatch.setattr(sm, "YIELD", 0.0)
    step, t = market(700, 40)
    prices, ranks = made(step, t)
    bars = pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=prices.days)
    monkeypatch.setattr(lb, "MONTHS", (3, 12))
    asked, play = [], sm.play
    monkeypatch.setattr(sm, "play", lambda *a, **k: asked.append((k["first"], k["end"], play(*a, **k))) or asked[-1][2])
    found = lb.stocks(prices, ranks, bars)
    assert set(found) == set(sm.BROKERS)
    three, year = found["Upstox"]["3"], found["Upstox"]["12"]
    assert three["stocks"]["starts"] == three["fund"]["starts"] > year["stocks"]["starts"] > 3 and three["fund"]["lost %"] == 100.0          # a fund that stands still loses its fees
    for first, end, got in asked:
        assert end <= prices.days[-1] and got["from"] == str(prices.days[prices.days.get_loc(first) + 1].date()) and got["end"] > 0
    with pytest.raises(RuntimeError, match="no price on the last day"):
        lb.stocks(prices, ranks, bars.drop(asked[0][1] if asked[0][1] in bars.index else prices.days[prices.days.searchsorted(asked[0][1], side="right") - 1]))
    assert len(asked) == 2 * (three["stocks"]["starts"] + year["stocks"]["starts"])


def test_the_mixes_and_the_words(monkeypatch):
    """Falling shares, rising gold: the mix loses least; and the words for four invented starts."""
    monkeypatch.setattr(lb, "MONTHS", (3, 12))
    days = pd.bdate_range("2007-03-19", "2009-12-31")
    grow = np.exp(np.arange(len(days)) * .0004)
    p = pd.DataFrame({"shares": grow[::-1], "gold": grow, "safe": grow}, index=days)
    found = lb.mixes(p)
    assert found["shares alone"]["12"]["lost %"] == 100.0 and found["mix"]["12"]["middle %"] > found["without gold"]["12"]["middle %"] - 1e-9 > found["shares alone"]["12"]["middle %"]
    assert found["mix"]["3"]["starts"] == 30 and found["mix"]["12"]["starts"] == 21
    one = lb.told([0.9, 1.0, 1.3, 1.1], [1.0, 1.0, 1.0, 1.2])
    assert one == {"starts": 4, "lost": 1, "lost %": 25.0, "worst %": -10.0, "middle %": 5.0, "best %": 30.0, "behind the fund %": 50.0}
    assert fixed_mix.COST > 0


def test_the_whole_run_from_a_folder(tmp_path, monkeypatch, capsys, caplog):
    """A folder as `--read` leaves it: both descriptions come out as one line, breakouts only of members since 2014; a broken folder says only its kind."""
    names = world(tmp_path)
    bars = pd.read_parquet(tmp_path / "bars.parquet")
    bars.assign(High=bars[["Open", "Close"]].max(axis=1) * 1.002).to_parquet(tmp_path / "bars.parquet")
    with pytest.raises(RuntimeError, match="too few"):          # 45 stocks give no window of 30 breakouts
        lb.usual_breakouts(tmp_path, sm.inputs(tmp_path)[3])
    monkeypatch.setattr(bo, "ENOUGH", 2)
    found = lb.usual_breakouts(tmp_path, sm.inputs(tmp_path)[3])
    assert found["breakouts"] > 300 and found["windows"] + found["without enough"] > 2600 and found["worked"] == sorted(found["worked"]) and len(names) == 45
    monkeypatch.setattr(lb, "MONTHS", (12,))
    monkeypatch.setattr(lb, "usual_breakouts", lambda *a: found)
    monkeypatch.setattr(sm, "play", lambda prices, ranks, broker, *, first, end: {"end": 55_000.0, "from": str(prices.days[prices.days.get_loc(first) + 1].date())})
    assert lb.main(["--folder", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["breakouts"] == found and out["starts"]["Upstox"]["12"]["stocks"]["middle %"] == 10.0 and out["starts"]["Upstox"]["12"]["fund"]["lost %"] == 100.0
    assert lb.main(["--folder", str(tmp_path / "none")]) == 1 and "broke off: FileNotFoundError" in caplog.text

"""The live ranges on invented prices: the same as in the look, stored once, and counted by today's own prices."""
import datetime as dt
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import range_live as live
import ranked_lists as rl
import stock_ranges as sr


def closes(stocks=30, sessions=300, seed=5):
    """Daily closes of invented stocks to Thursday 24 December 2026."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end="2026-12-24", periods=sessions)
    return pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 1, (sessions, stocks)) * np.linspace(0.005, 0.03, stocks), axis=0)), index=days, columns=[f"S{i:02d}" for i in range(stocks)])


def bars(close):
    """The provider's daily bars for these closes; a blank close is a day without a bar."""
    return {s: pd.DataFrame({"Open": c, "Close": c, "Volume": 1000.0}) for s in close if len(c := close[s].dropna())}


class Repo:
    """The table of lists in memory."""

    def __init__(self):
        """Nothing stored."""
        self.rows, self.rowcount = {}, 0

    @contextmanager
    def connect(self):
        """One connection."""
        yield self

    cursor = connect

    def commit(self):
        """Nothing to do."""

    def execute(self, sql, params):
        """The statements of the module and the page."""
        if sql == rl.INSERT_SQL:
            _, _, day, members, universe, _ = params
            self.rowcount = int(day not in self.rows)
            self.rows.setdefault(day, (json.loads(members), json.loads(universe)))
            return self
        assert params[:2] == ("models", "prereg17-live-v1")
        newest = max(self.rows, default=None)
        if sql == sr.RIGHT_SQL:
            return SimpleNamespace(fetchall=lambda: [(u,) for _, u in self.rows.values()])
        if sql == sr.ONE_SQL:
            return SimpleNamespace(fetchall=lambda: [(newest, m) for m in (self.rows[newest][0] if newest else []) if m["s"] == params[2]])
        return SimpleNamespace(fetchone=lambda: (self.rows[params[2]][0],) if params[2] in self.rows else None)


MORNING = lambda: dt.datetime(2026, 12, 25, 7, 45, tzinfo=rl.ed.IST)


def test_the_same_sizes_as_in_the_look():
    """The live figure of the last evening is the study's figure with the same weights."""
    import range_model as rm
    move = np.log(closes()).diff()
    x = rm.inputs(move, move.notna())[-1]
    live_sizes = sr.sizes(move)
    for h, (w, _, _) in sr.LEARNT.items():
        assert live_sizes[h].to_numpy() == pytest.approx(rm.expected(x, np.array(w)))
    assert (sr.OWN, sr.MARKET, sr.LEAST, tuple(sr.LEARNT)) == (rm.OWN, rm.MARKET, rm.LEAST, rm.HORIZONS)


def test_a_stock_without_a_year_has_no_range():
    """One listed lately, one that never moves, one with a day that cannot be read: left out, and the others stay as they are but for the market."""
    move = np.log(closes()).diff()
    move.iloc[:150, 0] = np.nan
    move.iloc[:, 1] = 0.0
    move.iloc[-100, 2] = np.nan
    assert set(move.columns) - set(sr.sizes(move).index) == {"S00", "S01", "S02"} and sr.sizes(move.iloc[-200:]).empty


def test_ends_and_counts():
    """100 rupees and an expected move of 1%: 98.52 to 101.63. A move on the edge is right, a blank one is not counted."""
    low, high = sr.ends(100.0, dict.fromkeys(sr.LEARNT, 0.01))[1]
    assert (round(low, 2), round(high, 2)) == (98.52, 101.63)
    move = pd.Series([0.0, sr.LEARNT[1][1] * 0.01, 0.05, np.nan])
    assert sr.inside(move, pd.Series([0.01] * 4), 1) == (2, 3) and sr.right([[500, [4, 5], [0, 0], [1, 2]], [500, [3, 5], [1, 1], [0, 0]]]) == {1: (7, 10, 2), 5: (1, 1, 1), 20: (1, 2, 1)}


def test_a_morning_is_stored_once_and_judges_the_ones_before():
    """Every session of a month stored: about 8 of 10 one-session ranges right. A split between the forecast and today changes nothing. A second run stores nothing."""
    close, repo = closes(), Repo()
    for n in range(25, 0, -1):
        part = close.iloc[:-n]
        after = part.index[-1] + pd.offsets.BDay(1)
        assert live.run(repo, bars(part), 30, lambda a=after: dt.datetime.combine(a.date(), dt.time(7, 45), tzinfo=rl.ed.IST)) == "STORED"
    whole = {s: b.assign(Open=b["Open"] / 2, Close=b["Close"] / 2) if s == "S05" else b for s, b in bars(close).items()}          # the provider's adjusted history after a split
    assert live.run(repo, whole, 30, MORNING) == "STORED" and live.run(repo, whole, 30, MORNING) == "ALREADY STORED"
    members, universe = repo.rows[dt.date(2026, 12, 24)]
    assert len(members) == 30 and universe[0] == 30 and [k for _, k in universe[1:]] == [30, 30, 30]
    found = sr.so_far(repo)
    assert found[1][1] == 25 * 30 and 0.7 < found[1][0] / found[1][1] < 0.9 and found[20][1:] == (6 * 30, 6)
    shown = sr.one(repo, "S05")
    assert shown["day"] == dt.date(2026, 12, 24) and shown["ends"][1][0] < shown["price"] < shown["ends"][1][1] and sr.one(repo, "NONE") is None and sr.one(Repo(), "S05") is None


def test_a_day_without_a_trade_is_no_move():
    """A stock that did not trade one day keeps its range, with the whole move on the day after."""
    close, repo = closes(), Repo()
    close.iloc[-10, 3] = np.nan
    assert live.run(repo, bars(close), 30, MORNING) == "STORED" and "S03" in {m["s"] for m in repo.rows[dt.date(2026, 12, 24)][0]}


def test_what_stores_nothing():
    """Nine o'clock, too few stocks, too few with a year of prices."""
    close, repo = closes(), Repo()
    at = lambda day, hour: lambda: dt.datetime(2026, 12, day, hour, 0, tzinfo=rl.ed.IST)
    assert live.run(repo, bars(close), 30, at(28, 9)) == live.run(repo, bars(close), 30, at(29, 7)) == "TOO LATE"
    assert live.in_time(dt.date(2026, 12, 24), at(28, 8)()) and live.in_time(dt.date(2026, 12, 27), at(28, 8)()) and not live.in_time(dt.date(2026, 12, 28), at(29, 9)())          # Christmas, a Friday, costs no day
    with pytest.raises(RuntimeError, match="only 30 of 40"):
        live.run(repo, bars(close), 40, MORNING)
    close.iloc[:200, :10] = np.nan
    with pytest.raises(RuntimeError, match="20 of 30 stocks have a year"):
        live.run(repo, bars(close), 30, MORNING)
    assert repo.rows == {}


def test_the_same_bars_give_the_days_lists():
    """Five days are stored once; a run on the next morning adds one; too few stocks store nothing."""
    close, repo = closes(), Repo()
    full = {s: b.assign(High=b["Close"] * 1.01, Low=b["Close"] * 0.99) for s, b in bars(close).items()}
    assert live.store_lists(repo, {s: b.iloc[:-1] for s, b in full.items()}, 30, MORNING()) == 5 and live.store_lists(repo, full, 30, MORNING()) == 1
    assert max(repo.rows) == dt.date(2026, 12, 24) and all(u == [30] and m for m, u in repo.rows.values())
    with pytest.raises(RuntimeError, match="only 30 of 40"):
        live.store_lists(repo, full, 40, MORNING())


def test_the_daily_figures_are_stored_once_and_cover_the_fo_stocks():
    """One row for the last session; a second run changes nothing; too few stocks store nothing; an F&O stock outside the 500 is read too, an index not."""
    full, repo = {s: b.assign(High=b["Close"] * 1.01, Low=b["Close"] * 0.99) for s, b in bars(closes()).items()}, Repo()
    assert live.store_facts(repo, full, 30, MORNING()) == 30 and live.store_facts(repo, full, 30, MORNING()) == 30 and list(repo.rows) == [dt.date(2026, 12, 24)]
    assert repo.rows[dt.date(2026, 12, 24)][0][0]["s"] == "S00" and repo.rows[dt.date(2026, 12, 24)][1] == [30]
    with pytest.raises(RuntimeError, match="only 30 of 40"):
        live.store_facts(repo, full, 40, MORNING())
    repo.execute = lambda sql, params=(): SimpleNamespace(fetchall=lambda: [("S00",), ("NEW",), ("NIFTY",)])
    assert live.more_keys(repo, {"S00": "k"}, {"S00": "INE0", "NEW": "INE1"}) == {"NEW": "NSE_EQ|INE1"}


def test_only_the_figures_at_any_hour(monkeypatch):
    """`--facts` stores lists and figures and never a range, also when the session has begun; without it a late run reads nothing."""
    import fundamental_load
    import momentum_paper
    done = []
    monkeypatch.setenv("DATABASE_URL", "postgres://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(fundamental_load, "Db", lambda url: "repo")
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda *a, **k: "load")
    monkeypatch.setattr(live, "in_time", lambda day, now: False)
    monkeypatch.setattr(live.rg, "read_all", lambda keys, load: {})
    monkeypatch.setattr(live, "more_keys", lambda *a: {})
    for name in ("run", "store_lists", "store_facts", "store_breakouts"):
        monkeypatch.setattr(live, name, lambda *a, name=name: done.append(name))
    assert live.main() == 0 and done == []
    monkeypatch.setattr(live.setups, "in_scan_window", lambda at: False)
    assert live.main(["--facts"]) == 0 and done == ["store_lists", "store_facts", "store_breakouts"]
    moments = []
    monkeypatch.setattr(live.setups, "in_scan_window", lambda at: moments.append(at) or len(moments) == 3)          # a scan that begins while it would still read
    assert live.main(["--facts"]) == 1 and len(done) == 3 and moments[2] - moments[0] == dt.timedelta(minutes=live.TAKES)


def test_the_three_come_after_the_ranges_and_cost_nothing_else(monkeypatch):
    """A morning: ranges, the three, then the rest, even when the three or the results break off (the run is red then); `--three` counts only."""
    import fundamental_load
    import momentum_paper
    done = []
    monkeypatch.setenv("DATABASE_URL", "postgres://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(fundamental_load, "Db", lambda url: "repo")
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda *a, **k: "load")
    monkeypatch.setattr(live, "in_time", lambda day, now: True)
    monkeypatch.setattr(live.setups, "in_scan_window", lambda at: False)
    monkeypatch.setattr(live.rg, "read_all", lambda keys, load: {})
    monkeypatch.setattr(live, "more_keys", lambda *a: {})
    for name in ("run", "store_lists", "store_facts", "store_breakouts"):
        monkeypatch.setattr(live, name, lambda *a, name=name: done.append(name))
    for name in ("three", "rebound"):
        monkeypatch.setattr(live, "store_" + name, lambda *a, dry=False, name=name: done.append((name, dry)) or "STORED")
    assert live.main() == 0 and done == ["run", ("three", False), ("rebound", False), "store_lists", "store_facts", "store_breakouts"]
    done.clear()
    assert live.main(["--three"]) == 0 and done == [("three", True), ("rebound", True)]
    for broken, left in (("store_three", ("rebound", False)), ("store_rebound", ("three", False))):
        done.clear()
        with monkeypatch.context() as m:
            m.setattr(live, broken, lambda *a, **k: [][0])
            assert live.main() == 1 and done == ["run", left, "store_lists", "store_facts", "store_breakouts"]


def test_the_results_get_the_next_two_sessions(monkeypatch):
    """The two sessions after the last one, in order, and the same clock and smallest number as the three."""
    seen = {}
    monkeypatch.setattr(live.results_rebound, "store", lambda repo, f, in_time, now, least, days, ahead, dry: seen.update(days=days, ahead=ahead, early=in_time(), least=least, dry=dry) or "STORED")
    close = closes()
    day = close.index[-1].date()
    assert live.store_rebound(None, bars(close), 30, lambda: dt.datetime.combine(day, dt.time(20), tzinfo=live.rl.ed.IST)) == "STORED"
    first = live.ml.next_session(day)
    assert seen["ahead"] == (first, live.ml.next_session(first)) and day < first < seen["ahead"][1] and seen["days"][-1] == day and (seen["early"], seen["least"], seen["dry"]) == (True, 25, False)


def test_the_three_get_the_week_s_range(monkeypatch):
    """The five-session ends of the stored ranges, the last session's clock and the smallest number of stocks."""
    seen = {}
    monkeypatch.setattr(live.top_three, "store", lambda repo, f, week, in_time, now, least, days, dry: seen.update(days=days, week=week, day=f["C"].index[-1], early=in_time(), least=least, dry=dry) or "STORED")
    close = closes()
    gap = close.index[-4]
    close = close.drop(gap)
    now = dt.datetime.combine(close.index[-1].date(), dt.time(20), tzinfo=live.rl.ed.IST)
    assert live.store_three(None, bars(close), 30, lambda: now) == "STORED" and seen["early"] is True and seen["least"] == 25 and gap.date() in seen["days"] and seen["days"][-1] == close.index[-1].date() and seen["dry"] is False
    name = close.columns[0]
    size = live.expected(live.rg.frames(bars(close))["C"]).loc[name].to_dict()
    assert seen["week"][name] == sr.ends(float(close[name].iloc[-1]), size)[5]


def test_the_command_and_its_job(monkeypatch):
    """Without secrets it says so; the morning job runs it last; the rules name what is live."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert live.main() == 2
    here = Path(live.__file__).parent
    assert "python range_live.py || a=$?" in (here / ".github/workflows/paper-models.yml").read_text(encoding="utf-8")
    assert "facts) python range_live.py --facts ;;" in (here / ".github/workflows/paper-models.yml").read_text(encoding="utf-8")
    assert "## Live" in (here / "PREREG17_RANGE_FORECAST_2026-12-26.md").read_text(encoding="utf-8")

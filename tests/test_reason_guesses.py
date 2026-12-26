"""PREREG9 on invented prices: no look-ahead, mirror sides, each reason by hand, the result by hand, a planted pattern found and noise not, one stored row a day."""
import datetime as dt
import json
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import reason_guesses as rg

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NAMES = [f"S{i:03d}" for i in range(80)]
INDUSTRY = {s: f"I{i % 8}" for i, s in enumerate(NAMES)}


def market(sessions=330, seed=1, move=None, end="2026-12-24", spread=0.0):
    """{stock: daily bars} of a random market; `move` changes the array of returns before prices are made from it."""
    days = pd.bdate_range(end=end, periods=sessions)
    r = np.random.default_rng(seed).normal(0, 0.01, (sessions, len(NAMES)))
    if move:
        move(r)
    close = 100 * np.cumprod(1 + r, axis=0)
    volume = 1000 * np.random.default_rng(seed + 1).lognormal(0, spread, r.shape)
    return {s: pd.DataFrame({"Open": np.r_[100.0, close[:-1, i]], "Close": close[:, i], "Volume": volume[:, i]}, index=days) for i, s in enumerate(NAMES)}


def said(bars, **more):
    """The guesses of these bars."""
    return rg.guesses(rg.frames(bars), INDUSTRY, **more)


def test_a_guess_knows_nothing_of_the_sessions_after_it():
    """The market cut 7 sessions earlier gives the same guesses on every session it still has."""
    bars = market(seed=3, spread=0.6)
    whole, cut = said(bars), said({s: b.iloc[:-7] for s, b in bars.items()})
    for name, table in cut.items():
        pd.testing.assert_frame_equal(table, whole[name].iloc[:-7], check_freq=False)
        assert table.to_numpy().any(), name


def test_up_and_down_are_mirror_images():
    """Every return turned round: the reasons built on one move swap their sides."""
    up, down = said(market(seed=5)), said(market(seed=5, move=lambda r: np.negative(r, out=r)))
    for name in ("news", "noise"):
        assert up[name].to_numpy().any() and (up[name] == -down[name]).all().all()


def day_of(size, heavy=1.0):
    """The guesses of a last session on which S000's own move is about `size` usual sizes on `heavy` times the usual volume."""
    bars = market(seed=7)
    for s in NAMES:
        b = bars[s]
        b.loc[b.index[-1], "Close"] = b["Close"].iloc[-2] * (1 + (0.01 * size if s == "S000" else 0))
    bars["S000"].loc[bars["S000"].index[-1], "Volume"] = 1000 * heavy
    return {name: int(t["S000"].iloc[-1]) for name, t in said(bars).items()}


@pytest.mark.parametrize("size, heavy, news, money, noise", [(4, 1, 1, 0, -1), (-4, 1, -1, 0, 1), (4, 3, 1, 1, 0), (4, 2.05, 1, 1, 0), (-1.5, 3, 0, -1, 0), (1.5, 1, 0, 0, 0), (-2.5, 1.5, 0, 0, 0), (0.5, 5, 0, 0, 0)])
def test_news_money_and_noise_by_hand(size, heavy, news, money, noise):
    """A large move is news; one on twice the volume is money; one on usual volume should come back."""
    got = day_of(size, heavy)
    assert (got["news"], got["money"], got["noise"]) == (news, money, noise)


def test_sector_and_trend_by_hand():
    """Industry 3 rises for five sessions, 5 falls: both sides named whole, two industries a side. The stock that rose all year is trend UP, and its last month does not count."""
    def move(r):
        """Industries over the last five sessions, one stock over the year, another only lately."""
        r[-5:, 3::8] += 0.03
        r[-5:, 5::8] -= 0.03
        r[-250:-25, 0] += 0.004
        r[-15:, 1] += 0.05
    got = said(market(seed=9, move=move))
    last = got["sector"].iloc[-1]
    assert (last[NAMES[3::8]] == 1).all() and (last[NAMES[5::8]] == -1).all() and (last == 1).sum() == (last == -1).sum() == 20
    trend = got["trend"].iloc[-1]
    assert trend["S000"] == 1 and trend["S001"] == said(market(seed=9))["trend"].iloc[-1]["S001"] and (trend == 1).sum() == (trend == -1).sum() == 16


def test_together_needs_two_more_votes_than_against():
    """The sum of the five price reasons, two or more in one direction."""
    got = said(market(seed=11, spread=0.6))
    votes = sum(got[n] for n in ("sector", "news", "money", "noise", "trend"))
    assert (got["together"] == np.sign(votes).where(votes.abs() >= 2, 0)).all().all() and got["together"].to_numpy().any()


def test_results_delivery_and_futures_need_their_data():
    """Without the data the reason is absent. With it: results on the day named, delivery at 1.5 times its mean, open interest up 5%."""
    bars = market(seed=13)
    f = rg.frames(bars)
    size, last = rg.moves(f)["size"], f["C"].index[-1]
    assert not {"results", "delivery", "futures"} & set(rg.guesses(f, INDUSTRY))
    told = pd.DataFrame(False, index=f["C"].index, columns=NAMES)
    told.loc[last] = True
    share = pd.DataFrame(40.0, index=f["C"].index, columns=NAMES)
    share.loc[last, NAMES[:40]] = 60.0
    share.loc[last, NAMES[40:]] = 59.0
    built = pd.DataFrame(0.049, index=f["C"].index, columns=NAMES)
    built.loc[last, NAMES[:40]] = 0.05
    got = rg.guesses(f, INDUSTRY, announced=told, delivery=share, interest=built)
    x = size.loc[last]
    assert (got["results"].loc[last] == np.sign(x).where(x.abs() >= 1, 0)).all() and not got["results"].iloc[:-1].to_numpy().any()
    assert (got["delivery"].loc[last][:40] == np.sign(x).where(x.abs() >= 0.5, 0)[:40]).all() and not got["delivery"].loc[last][40:].any()
    assert (got["futures"].loc[last][:40] == np.sign(x)[:40]).all() and not got["futures"].loc[last][40:].any()


def test_the_result_is_open_to_close_against_the_average():
    """In at the next open, out at the close five sessions after the guess: +10% against an average of +10/80 %."""
    bars = market(seed=15)
    for s in NAMES:
        b = bars[s]
        b[["Open", "Close"]] *= 100.0 / b["Close"].iloc[-7]
        b.iloc[-6:, b.columns.get_loc("Close")] = 100.0
        b.iloc[-5:, b.columns.get_loc("Open")] = 100.0
    bars["S000"].iloc[-1, 1] = 110.0
    bars["S000"].iloc[-2, 1] = 105.0
    more = rg.outcome(rg.frames(bars), 5)
    assert more.iloc[-6]["S000"] == pytest.approx(10 - 10 / 80) and more.iloc[-6]["S001"] == pytest.approx(-10 / 80) and more.iloc[-5:].isna().all().all()
    up = pd.DataFrame(0, index=more.index, columns=NAMES)
    up.iloc[-6, 0], up.iloc[-6, 1] = 1, -1
    assert rg.scored(up, more).iloc[-6].dropna().tolist() == pytest.approx([10 - 10 / 80, 10 / 80])


def test_a_split_nobody_adjusted_is_no_news_and_no_result():
    """Half the price from one day to the next: no guess for the sixty sessions after, no result over it; the others keep theirs."""
    bars = market(seed=17)
    bars["S000"].iloc[-30:, :2] /= 2
    got, f = said(bars), rg.frames(bars)
    assert not any(t["S000"].iloc[-30:].any() for t in got.values()) and not got["trend"]["S000"].iloc[-5:].any()
    older = market(seed=17)
    older["S000"].iloc[-100:, :2] /= 2
    assert not said(older)["trend"]["S000"].iloc[-1:].any() and rg._grown(rg.moves(rg.frames(older))["step"], 231)["S000"].iloc[-22:].isna().all()
    more = rg.outcome(f, 5)["S000"]
    assert more.iloc[-35:-30].isna().all() and np.isfinite(more.iloc[-40]) and rg.outcome(f, 5)["S001"].iloc[-35:-30].notna().all()


def test_a_planted_pattern_is_found_and_noise_is_not():
    """Stocks that go on for five sessions after a 3-size move: news is RIGHT or better. Without the plant no reason is."""
    def move(r):
        """A jump is followed by 0.4% a day in its direction."""
        for t in range(70, len(r) - 6, 6):
            for i in range((t // 6) % 4, len(NAMES), 4):
                side = 1 if (i + t) % 2 else -1
                r[t, i] = 0.05 * side
                r[t + 1:t + 6, i] += 0.004 * side
    whole = (dt.date(2000, 1, 1), dt.date(2030, 1, 1))
    plain, planted = market(1200, seed=19), market(1200, seed=19, move=move)
    old, rg.rl.DRAWS = rg.rl.DRAWS, 400
    try:
        none = rg.look(rg.frames(plain), said(plain), [*rg.JUDGED, "coin"], *whole)
        found = rg.look(rg.frames(planted), said(planted), ["news"], *whole)["news"]
    finally:
        rg.rl.DRAWS = old
    assert found["status"] == "PAYS" and 1.4 < found["mean"] < 2.2 and found["right_5"] > 0.6 and found["after_cost"] == pytest.approx(found["mean"] - 0.4)
    assert {r["status"] for r in none.values()} <= {"NOT SHOWN", "TOO FEW DAYS"} and none["coin"]["days"] > 1000 and 0.48 < none["coin"]["right_5"] < 0.52


@pytest.mark.parametrize("shift, status", [(0.6, "PAYS"), (0.2, "RIGHT"), (0.0, "NOT SHOWN"), (-0.3, "WRONG WAY")])
def test_the_verdict_words(monkeypatch, shift, status):
    """Above the cost, above nothing, unclear, below nothing; too few days or guesses give no verdict."""
    monkeypatch.setattr(rg.rl, "DRAWS", 300)
    x = np.tile([0.1, -0.1], 100)[:, None] + shift + np.zeros((200, 6))
    table = pd.DataFrame(x, index=pd.bdate_range("2024-01-01", periods=200))
    assert rg.judge(table, 5)["status"] == status
    assert rg.judge(table.iloc[:119], 5)["status"] == rg.judge(table.iloc[:, :4], 5)["status"] == "TOO FEW DAYS"


def test_the_forward_verdict_comes_once_on_the_first_125_counted_days(monkeypatch):
    """Trial days and days with too few guesses do not count, 124 days give only the count, later days change nothing."""
    monkeypatch.setattr(rg.rl, "DRAWS", 300)
    first = rg.START - dt.timedelta(days=3)

    def day(i, mean=1.0, guesses=6):
        """A stored day with the score of the guesses of day i; results had two."""
        when = first + dt.timedelta(days=i)
        return when, [{"reason": "news", "up": [], "down": []}, {"scored": str(when), "of": {"news": {"guesses": guesses, "right": 4, "mean": mean + (i % 2) / 10}, "results": {"guesses": 2, "right": 1, "mean": 0.1 * (-1) ** i}, "money": {"guesses": 0, "right": 0, "mean": None}}}]
    days = [day(i, 9.0) for i in range(3)] + [day(3, guesses=4)] + [day(i) for i in range(4, 128)]
    got = rg.forward(days)
    assert got["news"] == {"status": "COUNTING", "days": 124, "guesses": 744, "right": 496} and got["results"]["days"] == 125 and got["results"]["status"] == "NOT SHOWN" and got["money"] == {"status": "COUNTING", "days": 0, "guesses": 0, "right": 0}
    full = rg.forward([*days, day(128)])
    assert full["news"]["status"] == "PAYS" and full["news"]["mean"] == pytest.approx(1.05, abs=0.01) and full["news"] == rg.forward([*reversed([*days, day(128)]), day(129, -50.0)])["news"]


def test_the_session_that_reacts_to_results():
    """Before 15:00 the same day, after it the next session, over a weekend too; before the first or after the last session nothing."""
    sessions = pd.bdate_range("2026-12-21", "2026-12-24")
    at = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m, tzinfo=IST).astimezone(dt.timezone.utc)  # noqa: E731
    got = rg.reacting({"A": [at(22, 14, 59)], "B": [at(22, 15)], "C": [at(19, 11)], "D": [at(24, 18)], "E": [at(1, 9)]}, sessions)
    assert {s: [str(d.date()) for d in got.index[got[s]]] for s in got} == {"A": ["2026-12-22"], "B": ["2026-12-23"], "C": [], "D": [], "E": []}


def test_the_exchange_rows_become_tables():
    """The delivered share as stored; open interest against the session before, blank when the expiry changed."""
    days = [dt.date(2026, 11, d) for d in (20, 23, 24)]
    chain = [(d, "A", None, {"future_oi": oi, "future_expiry": e}) for d, oi, e in zip(days, (100.0, 110.0, 50.0), ("n", "n", "d"))] + [(days[0], "B", None, {"future_oi": None})]
    delivered = [(d, "A", 40 + i, None) for i, d in enumerate(days)] + [(days[0], "B", None, None)]
    share, interest = rg.exchange_frames(delivered, chain, pd.DatetimeIndex(days))
    gap = rg.exchange_frames(delivered, chain[:1] + [(days[2], "A", None, {"future_oi": 110.0, "future_expiry": "n"})], pd.DatetimeIndex(days))[1]
    assert gap["A"].isna().all()          # Monday's file is missing: Tuesday has no session before it
    assert share["A"].tolist() == [40, 41, 42] and interest["A"].iloc[1] == pytest.approx(0.1) and interest["A"].isna().tolist() == [True, False, True] and list(interest) == ["A"]


class Repo:
    """Remembers what is stored; answers the four statements."""

    def __init__(self, facts=()):
        """Empty."""
        self.rows, self.facts, self.rowcount = {}, dict(facts), 0

    @contextmanager
    def connect(self):
        """Itself."""
        yield self

    cursor = connect

    def commit(self):
        """Fine."""

    def execute(self, sql, args):
        """Insert once a day, else answer."""
        if sql.startswith("INSERT"):
            self.rowcount = int(args[2] not in self.rows)
            self.rows.setdefault(args[2], (json.loads(args[3]), json.loads(args[4])))
            self.found = []
        elif "exchange_daily_facts" in sql:
            self.found = self.facts.get(args[0], [])
        else:
            assert args == ("models", "prereg9-v1")
            self.found = [(d, m) for d, (m, _) in sorted(self.rows.items())]
        return self

    def fetchall(self):
        """The answer."""
        return self.found


def run(repo, bars, at, wanted=80):
    """One run at this time."""
    return rg.run_day(repo, bars, wanted, INDUSTRY, {}, lambda: at)


def test_each_session_is_stored_once_and_scored_five_sessions_later():
    """Seven mornings: guesses each day, on the sixth the score of the first, equal to the score worked out apart, on the seventh only the second's; a second run stores nothing."""
    bars, repo = market(seed=21), Repo()
    days = bars["S000"].index[-7:]
    for d in days:
        cut = {s: b[b.index <= d] for s, b in bars.items()}
        assert run(repo, cut, dt.datetime.combine(d.date(), dt.time(20), tzinfo=IST)) == "STORED"
    assert run(repo, bars, dt.datetime.combine(days[-1].date(), dt.time(21), tzinfo=IST)) == "ALREADY STORED" and len(repo.rows) == 7
    first, last = repo.rows[days[0].date()][0], repo.rows[days[5].date()][0]
    assert [r["scored"] for r in repo.rows[days[6].date()][0] if "scored" in r] == [str(days[1].date())]
    assert [r["reason"] for r in first] == ["sector", "news", "money", "noise", "trend", "together", "results", "coin"] and first[-1]["up"] + first[-1]["down"] == 80
    assert not any("scored" in r for d in days[:5] for r in repo.rows[d.date()][0])
    score = next(r for r in last if "scored" in r)
    whole = rg.scored(said(bars)["trend"], rg.outcome(rg.frames(bars), 5)).loc[days[0]].dropna()
    assert score["scored"] == str(days[0].date()) and score["of"]["trend"] == {"guesses": 32, "right": int((whole > 0).sum()), "mean": round(float(whole.mean()), 4)} and "coin" not in score["of"]
    assert repo.rows[days[-1].date()][1] == [80, 80]


def test_a_late_or_half_read_run_stores_nothing():
    """Thursday's list at 09:00 on Friday is too late; 75 of 80 stocks are too few; 76 are enough."""
    bars, repo = market(seed=23), Repo()
    late, early = dt.datetime(2026, 12, 25, 9, 0, tzinfo=IST), dt.datetime(2026, 12, 25, 8, 59, tzinfo=IST)
    assert run(repo, bars, late) == "TOO LATE" and not repo.rows
    with pytest.raises(RuntimeError, match="only 75 of 80"):
        run(repo, dict(list(bars.items())[:75]), early)
    assert not repo.rows and run(repo, dict(list(bars.items())[:76]), early) == "STORED"


def test_the_exchange_reasons_join_when_their_file_is_there():
    """Delivery and open interest of the last session: both reasons are stored; without that session's file they are absent."""
    bars = market(seed=25)
    days = [d.date() for d in bars["S000"].index[-25:]]
    facts = {"delivery": [(d, s, 40.0 if d != days[-1] else 80.0, None) for d in days for s in NAMES], "fo_chain": [(d, s, None, {"future_oi": 100.0 if d != days[-1] else 120.0, "future_expiry": "n"}) for d in days for s in NAMES]}
    at = dt.datetime(2026, 12, 24, 20, tzinfo=IST)
    full, gone = Repo(facts), Repo({k: [r for r in v if r[0] != days[-1]] for k, v in facts.items()})
    assert run(full, bars, at) == run(gone, bars, at) == "STORED"
    names = lambda repo: {r["reason"]: r for r in repo.rows[days[-1]][0]}  # noqa: E731
    assert len(names(full)["futures"]["up"]) + len(names(full)["futures"]["down"]) == 80 and names(full)["delivery"]["up"] and not {"delivery", "futures"} & set(names(gone))


def test_reading_leaves_a_failed_stock_out_and_stops_at_a_rejected_token():
    """One failure is not the end; a rejected token is."""
    bars = market(sessions=70)["S000"]

    def load(key):
        """B breaks, C has no history."""
        if key == "b":
            raise OSError("secret")
        return bars.iloc[:0] if key == "c" else bars
    assert list(rg.read_all({"A": "a", "B": "b", "C": "c", "D": "d"}, load, pause=0)) == ["A", "D"]

    def rejected(key):
        """No."""
        raise PermissionError
    with pytest.raises(PermissionError):
        rg.read_all({"A": "a"}, rejected, pause=0)


def test_the_looks_read_only_their_own_years(monkeypatch):
    """The first look never shows the years kept aside; a confirmation shows those alone, for the reasons asked."""
    asked = []
    monkeypatch.setattr(rg, "look", lambda f, s, names, a, b: asked.append((tuple(names), a, b)) or {n: {"status": "RIGHT"} for n in names})
    bars = market(sessions=320)
    assert set(rg.study(bars, INDUSTRY, {})) == {"version", "stocks", "period", "look", "results_period", "results"}
    rg.study(bars, INDUSTRY, {}, ["news"])
    first, aside = (dt.date(2019, 1, 1), dt.date(2023, 12, 31)), (dt.date(2024, 1, 1), dt.date(2026, 12, 16))
    assert asked == [((*rg.JUDGED, "coin"), *first), (("results",), dt.date(2025, 4, 1), dt.date(2026, 12, 16)), (("news",), *first), (("news", "coin"), *aside)]
    asked.clear()
    monkeypatch.setattr(rg, "look", lambda f, s, names, a, b: asked.append(a) or {n: {"status": "NOT SHOWN" if n == "trend" else "RIGHT"} for n in names})
    with pytest.raises(RuntimeError, match="only a reason that was RIGHT"):
        rg.study(bars, INDUSTRY, {}, ["news", "trend"])
    assert asked == [first[0]]


def test_the_command_refuses_a_reason_that_has_no_years_kept_aside(monkeypatch):
    """Forward-only reasons cannot be confirmed; without its keys the command does nothing."""
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert rg.main(["--confirm", "delivery"]) == rg.main(["--confirm", "news"]) == rg.main([]) == 2


@pytest.mark.parametrize("now, read", [((2026, 12, 28, 7, 30), True), ((2026, 12, 28, 9, 0), False), ((2026, 12, 28, 19, 30), False), ((2026, 12, 26, 12, 0), True)])
def test_a_run_after_the_open_asks_for_nothing(monkeypatch, now, read):
    """Monday 07:30 and a Saturday read the stocks; from 09:00 on a weekday the run ends at once."""
    import alert_rule_study
    import fundamental_load
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    filed = [("RELIANCE", dt.date(2026, 9, 30), dt.datetime(2026, 10, 30, 16, tzinfo=dt.timezone.utc)), ("RELIANCE", dt.date(2026, 6, 30), dt.datetime(2026, 10, 30, 16, tzinfo=dt.timezone.utc))]

    class Conn:
        """The driver's connection: the results are the one thing asked."""

        def __enter__(self):
            """Itself."""
            return self

        def __exit__(self, *a):
            """Fine."""

        def execute(self, sql, args=()):
            """Only the filings."""
            assert "fundamental_filings" in sql
            return SimpleNamespace(fetchall=lambda: filed)
    monkeypatch.setattr(fundamental_load, "_connect", lambda url: Conn())          # the real Db and the real reader
    monkeypatch.setattr(alert_rule_study, "stock_keys", lambda repo, day: {"RELIANCE": "k"})
    asked = []
    monkeypatch.setattr(rg, "read_all", lambda keys, load: asked.append(keys) or {})
    given = []
    monkeypatch.setattr(rg, "run_day", lambda *a: given.append(a[4]) or "STORED")

    class Clock(dt.datetime):
        """A fixed now."""

        @classmethod
        def now(cls, tz=None):
            """That moment."""
            return dt.datetime(*now, tzinfo=tz)
    monkeypatch.setattr(rg.dt, "datetime", Clock)
    assert rg.main([]) == 0 and bool(asked) is read and given == ([{"RELIANCE": [filed[0][2]]}] if read else [])

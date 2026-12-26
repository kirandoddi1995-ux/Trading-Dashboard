"""Ranked lists: invented prices, every pick and result worked out by hand (no network, no database)."""
import datetime as dt
import json
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

import ranked_lists as rl
import share_codes

DAY = dt.date(2026, 12, 22)
SESSIONS = pd.bdate_range(end="2026-12-21", periods=300)
AFTER = pd.bdate_range("2026-12-23", periods=130)
LATER = [d.date() for d in AFTER]
PAST = [d.date() for d in SESSIONS[-251:]]
NOW = dt.datetime(2026, 12, 22, 14, 0, tzinfo=dt.timezone.utc)          # 19:30 IST


def frame(close, index=None):
    """Bars that open where they close."""
    close = np.asarray(close, dtype=float)
    return pd.DataFrame({"Open": close, "Close": close}, index=SESSIONS[-len(close):] if index is None else index)


def flat(value=100.0, n=300):
    """A stock that never moves."""
    return frame(np.full(n, value))


def closes(*tail, start=100.0):
    """252 closes: `start` until the given last ones."""
    return pd.Series([start] * (252 - len(tail)) + list(tail), index=[*SESSIONS[-251:], pd.Timestamp(DAY)])


def test_the_days_own_price_joins_a_history_on_the_same_basis():
    """251 earlier closes plus the exchange price; a bar already dated that day is replaced; exactly 1% off the exchange's price of the day before still passes."""
    late = pd.concat([flat(), frame([777.0], [pd.Timestamp(DAY)])])
    out = rl.closes_to(DAY, PAST, late, 101.0, 100.0)
    assert len(out) == 252 and out.iloc[-1] == 101.0 and out.index[-1] == pd.Timestamp(DAY) and 777.0 not in out.tolist()
    assert len(rl.closes_to(DAY, PAST, flat(101.0), 101.0, 100.0)) == 252


@pytest.mark.parametrize("bars, spot, before, why", [(flat(n=250), 100, 100, "without"), (flat().drop(SESSIONS[-3]), 100, 100, "without"), (flat(), 50, 50, "basis"), (frame([100.0] * 299 + [140.0]), 140, 140, "jump"), (flat(), 140, 100, "jump"),
                                                     (frame([100.0] * 200 + [float("nan")] + [100.0] * 99), 100, 100, "without")])
def test_a_history_that_cannot_be_trusted_is_refused(bars, spot, before, why):
    """Too short, one session missing though older bars fill the count, another price basis (a split not adjusted), a +40% day in the bars or today, a missing close."""
    with pytest.raises(rl.NoList, match=why):
        rl.closes_to(DAY, PAST, bars, spot, before)


@pytest.mark.parametrize("today, fine", [(74.0, True), (135.0, True), (73.9, False), (135.1, False)])
def test_the_jump_bounds_themselves_are_allowed(today, fine):
    """-26% and +35% exactly pass; beyond them is a jump."""
    if fine:
        assert rl.closes_to(DAY, PAST, flat(), today, 100.0).iloc[-1] == today
    else:
        with pytest.raises(rl.NoList, match="jump"):
            rl.closes_to(DAY, PAST, flat(), today, 100.0)


def test_too_many_failures_stop_the_lane():
    """7 of 70 stocks out is 10%: allowed. 8 is not. 59 stocks are too few. Indices are not stocks."""
    chain = {f"S{i:02d}": {"spot": 100.0} for i in range(70)} | {"NIFTY": {"spot": 1.0}}
    bars = {s: flat() for s in chain if s != "NIFTY"}
    drop = lambda n: {s: b for s, b in bars.items() if int(s[1:]) >= n}
    assert len(rl.checked(DAY, PAST, chain, chain, drop(7))) == 63 and "NIFTY" not in rl.checked(DAY, PAST, chain, chain, bars)
    with pytest.raises(rl.NoList, match="8 of 70"):
        rl.checked(DAY, PAST, chain, chain, drop(8))
    few = {f"S{i:02d}": {"spot": 100.0} for i in range(59)}
    with pytest.raises(rl.NoList):
        rl.checked(DAY, PAST, few, few, bars)
    with pytest.raises(rl.NoList, match="index history"):
        rl.checked(DAY, PAST[1:], chain, chain, bars)


def test_swing_takes_the_ten_nearest_their_yearly_high():
    """S00 is 11% under its high, S10 1% under, S11 at it: the list is S11, S10 ... S02; ties fall in symbol order."""
    held = {f"S{i:02d}": closes(89.0 + i) for i in range(12)}
    rows = rl.swing(held)
    assert [r["symbol"] for r in rows] == [f"S{i:02d}" for i in range(11, 1, -1)] and rows[0] == {"symbol": "S11", "side": "long", "rank": 1, "score": 1.0, "price": 100.0} and rows[1]["score"] == 0.99
    assert [r["symbol"] for r in rl.swing({"B": closes(), "A": closes()})] == ["A", "B"]


def test_futures_ranks_open_interest_growth_on_each_side_of_the_price():
    """Risers and fallers over five sessions are ranked apart; an unmoved stock or one without earlier open interest is in neither."""
    up = {f"U{i:02d}": closes(100.0, 100.0, 100.0, 100.0, 101.0) for i in range(30)}
    down = {f"D{i:02d}": closes(102.0, 100.0, 100.0, 100.0, 100.0, 101.0) for i in range(30)}          # up on the day, down on the close five sessions back
    held = up | down | {"FLAT": closes(), "NEW": closes(101.0)}
    chain = {s: {"future_oi": 1000 + 10 * int(s[1:]) if s[1:].isdigit() else 9000, "future_expiry": "2026-12-29"} for s in held}
    earlier = lambda expiry: {s: {"future_oi": 1000, "future_expiry": expiry} for s in held if s != "NEW"}
    rows, ranked = rl.futures(held, chain, earlier("2026-12-29"))
    assert [r["symbol"] for r in rows if r["side"] == "long"] == [f"U{i:02d}" for i in range(29, 19, -1)] and [r["symbol"] for r in rows if r["side"] == "short"] == [f"D{i:02d}" for i in range(29, 19, -1)]
    assert rows[0]["score"] == 0.29 and ranked == sorted([*up, *down])
    with pytest.raises(rl.NoList, match="30 risers and 0 fallers"):
        rl.futures(up, chain, earlier("2026-12-29"))
    with pytest.raises(rl.NoList, match="monthly expiry"):
        rl.futures(held, chain, earlier("2026-11-24"))
    with pytest.raises(rl.NoList, match="only 59"):
        rl.futures({s: c for s, c in held.items() if s != "U00"}, chain, earlier("2026-12-29"))


def wave(size):
    """252 closes whose last 20 daily log returns are +size, -size, ...: their yearly volatility is size x sqrt(20/19) x sqrt(252)."""
    return closes(*[100.0 * np.exp(size * (i % 2 == 0)) for i in range(20)])


def test_options_ranks_implied_over_realised_and_keeps_the_implied():
    """60 stocks with one realised volatility: the richest and cheapest are the highest and lowest implied. An expiry 6 days off is out, 7 is in."""
    held = {f"S{i:02d}": wave(0.01) for i in range(61)}
    chain = {s: {"atm_iv": 10.0 + int(s[1:]), "option_expiry": "2026-12-29" if s != "S60" else "2026-12-28"} for s in held}
    vol = 1.0 * np.sqrt(20 / 19) * np.sqrt(252)
    assert rl.realised_vol(held["S00"]) == pytest.approx(vol)
    rows, ranked = rl.options(DAY, held, chain)
    assert [r["symbol"] for r in rows[:2]] == ["S59", "S58"] and [r["symbol"] for r in rows[10:12]] == ["S00", "S01"] and {r["side"] for r in rows[10:]} == {"cheap"} and len(rows) == 20 and len(ranked) == 60
    assert rows[0]["iv"] == 69.0 and rows[0]["score"] == pytest.approx(69.0 / vol, abs=1e-6)
    with pytest.raises(rl.NoList, match="only 59"):
        rl.options(DAY, {s: c for s, c in held.items() if s != "S00"}, chain)


def test_a_near_expiry_counts_with_the_stocks_already_left_out():
    """70 stocks, 3 already out: 4 near expiries make 7 (10%, allowed), 5 make 8. A stock without an implied volatility is not a failed check. An index is not a stock."""
    held = {f"S{i:02d}": wave(0.01) for i in range(3, 70)}
    chain = lambda near: {f"S{i:02d}": {"atm_iv": 20.0 + i, "option_expiry": "2026-12-28" if 3 <= i < 3 + near else "2026-12-29"} for i in range(70)} | {"NIFTY": {}}
    assert len(rl.options(DAY, held, chain(4))[1]) == 63
    with pytest.raises(rl.NoList, match="3 of 70 .* 5 expire"):
        rl.options(DAY, held, chain(5))
    no_iv = chain(4)
    no_iv["S69"]["atm_iv"] = None
    assert len(rl.options(DAY, held, no_iv)[1]) == 62


def index_file(day=DAY, skip=None, **values):
    """NSE's all-indices file with every sector at 100 unless given (underscores for spaces)."""
    named = {k.replace("_", " "): v for k, v in values.items()}
    return ("Index Name,Index Date,Closing Index Value\n" + "".join(f"{n},{day:%d-%m-%Y},{named.get(n, 100)}\n" for n in (*rl.SECTORS, "Nifty 50") if n != skip)).encode()


def test_sectors_need_all_thirteen_of_the_right_day():
    """Top three by growth; a missing sector or another date is refused."""
    now, then = rl.sector_closes(index_file(Nifty_IT=130, Nifty_Auto=120, Nifty_Metal=110), DAY), rl.sector_closes(index_file(), DAY)
    assert [(r["symbol"], r["score"]) for r in rl.sectors(now, then)] == [("Nifty IT", 0.3), ("Nifty Auto", 0.2), ("Nifty Metal", 0.1)] and len(now) == 13
    for raw in (index_file(skip="Nifty Realty"), index_file(day=dt.date(2026, 12, 21))):
        with pytest.raises(rl.NoList, match="lacks"):
            rl.sector_closes(raw, DAY)


def filings(n=60, end="2026-03-31"):
    """Companies whose three ratios all improve with their number."""
    return pd.DataFrame({"fy_end": end, "roce": [float(i) for i in range(n)], "cash_conversion_cfo_to_profit": [i / 10 for i in range(n)], "debt_to_equity": [5 - i / 100 for i in range(n)]}, index=[f"S{i:02d}" for i in range(n)])


def test_quality_uses_recent_filings_with_all_three_ratios():
    """The best on all three leads with the top rank; a year end exactly 18 months back is in, also when that is 549 days; a day more is out; a blank or infinite ratio takes the company out."""
    rows, ranked = rl.quality(DAY, filings())
    assert [r["symbol"] for r in rows[:2]] == ["S59", "S58"] and rows[0]["score"] == 1.0 and len(rows) == 20 and len(ranked) == 60
    assert rl.quality(DAY, filings(end="2025-06-22")) and rl.quality(dt.date(2027, 2, 26), filings(end="2025-08-26"))
    assert "S70" not in rl.quality(DAY, filings(71), {"S70"})[1] and rl.quality(DAY, filings(71), {"S70"})[0][0]["symbol"] == "S69"          # a bank is not ranked
    blank = filings()
    blank.iloc[0, 1] = float("inf")
    for table in (filings(end="2025-06-21"), blank, pd.DataFrame()):
        with pytest.raises(rl.NoList):
            rl.quality(DAY, table)


def test_a_list_is_only_stored_before_the_next_session():
    """Tuesday's list until Wednesday 09:00 IST; Friday's over the weekend until Monday 09:00."""
    ist = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m, tzinfo=rl.ed.IST)
    assert rl.in_time(DAY, ist(23, 8, 59)) and not rl.in_time(DAY, ist(23, 9)) and rl.in_time(dt.date(2026, 12, 18), ist(21, 8, 59)) and not rl.in_time(dt.date(2026, 12, 18), ist(21, 9))


def after(first_open, last_close, held, extra=5):
    """Bars after DAY: opens at `first_open`, closes at `last_close` on the last held session, then runs away."""
    rows = [(first_open, first_open)] * held + [(1.0, 1.0)] * extra
    out = pd.DataFrame(rows, columns=["Open", "Close"], index=AFTER[:held + extra], dtype=float)
    out.iloc[0, 1] = 3 * first_open          # the first close must not matter
    out.iloc[held - 1, 1] = last_close
    return pd.concat([flat(50.0), frame([50.0], [pd.Timestamp(DAY)]), out])


def side(names, which="long", **more):
    """List members."""
    return [{"symbol": n, "side": which, **more} for n in names]


def test_the_result_runs_from_the_next_open_to_the_close_of_the_last_held_session():
    """Swing: the list +10%, the universe (it and a flat stock) +5%: 5. Futures: long +10%, short -10%: 20. One session short of the holding period: no result."""
    bars = {"A": after(100, 110, 10), "B": after(100, 100, 10)}
    assert rl.day_result("swing", DAY, side("A"), ["A", "B"], bars, LATER) == pytest.approx(5.0)
    assert rl.day_result("swing", DAY, side("A"), ["A", "B"], bars, [*PAST, DAY, *LATER[:9]]) is None
    assert rl.day_result("futures", DAY, side("A") + side("B", "short"), [], {"A": after(100, 110, 5), "B": after(100, 90, 5)}, LATER) == pytest.approx(20.0)


def test_a_side_needs_four_fifths_of_its_names():
    """4 of 5 priced: a result; 3 of 5: none. A stock with no bars, or a zero open, has no price."""
    bars = {s: after(100, 110, 10) for s in "ABCD"} | {"U": after(100, 100, 10)}
    assert rl.day_result("swing", DAY, side("ABCDE"), ["U"], bars, LATER) == pytest.approx(10.0)
    assert rl.day_result("swing", DAY, side("ABCDE"), ["U"], bars | {"D": after(0, 110, 10)}, LATER) is None


def test_every_name_uses_the_same_two_days():
    """Three of ten names have no bar on the entry day (or the exit day) but later ones: 70% priced, no result. Missing between the two days does not matter."""
    names = "ABCDEFGHIJ"
    bars = {s: after(100, 110, 10) for s in names} | {"U": after(100, 100, 10)}
    without = lambda i: bars | {s: bars[s].drop(AFTER[i]) for s in "ABC"}
    assert rl.day_result("swing", DAY, side(names), ["U"], without(0), LATER) is None and rl.day_result("swing", DAY, side(names), ["U"], without(9), LATER) is None
    assert rl.day_result("swing", DAY, side(names), ["U"], without(4), LATER) == pytest.approx(10.0)


def test_the_options_result_is_implied_minus_later_realised():
    """A stock that does not move later realises 0: rich 40 minus cheap 15 leaves 25 volatility points."""
    bars = {s: pd.concat([flat(100.0), frame([100.0] * 11, [pd.Timestamp(DAY), *AFTER[:10]])]) for s in "RC"}
    assert rl.day_result("options", DAY, side("R", "rich", iv=40.0) + side("C", "cheap", iv=15.0), [], bars, LATER) == pytest.approx(25.0)
    moving = pd.concat([flat(100.0), frame([100.0] + [100.0 * np.exp(0.01 * (i % 2 == 0)) for i in range(10)], [pd.Timestamp(DAY), *AFTER[:10]])])
    assert rl.day_result("options", DAY, side("R", "rich", iv=40.0) + side("C", "cheap", iv=15.0), [], bars | {"R": moving}, LATER) == pytest.approx(25.0 - np.sqrt(10 / 9) * np.sqrt(252))
    for gone in (pd.Timestamp(DAY), AFTER[4]):          # a missing starting or middle close would shift the returns
        assert rl.day_result("options", DAY, side("R", "rich", iv=40.0) + side("C", "cheap", iv=15.0), [], bars | {"R": moving.drop(gone)}, LATER) is None


def test_no_average_leaves_before_a_registered_look():
    """124 days: only a count. Quality: a count until 24 monthly lists, then their mean after cost and nothing more. 125: a verdict on 125 days; 200 days still read the first 125; 250 read 250."""
    good = list(np.random.default_rng(1).normal(3.0, 0.5, 260))
    assert rl.verdict("swing", good[:124]) == {"status": "COUNTING", "days": 124, "needed": 125}
    assert rl.verdict("quality", good[:23]) == {"status": "COUNTING", "days": 23, "needed": 24}
    assert rl.verdict("quality", good) == {"status": "DESCRIBED", "days": 24, "mean": pytest.approx(np.mean(good[:24]) - 0.60)}
    first = rl.verdict("swing", good[:125])
    assert first["status"] == "EDGE" and first["mean"] == pytest.approx(np.mean(good[:125]) - 0.60) and first["low"] < first["mean"] < first["high"]
    assert rl.verdict("swing", good[:125] + [-99.0] * 75) == first and rl.verdict("swing", good)["days"] == 250


def test_an_edge_must_survive_double_cost_and_a_loss_is_named():
    """A steady 1.0% a day less 0.60% is above 0 but not at double cost: not shown. A steady loss is reversed. Noise is not shown."""
    assert rl.verdict("swing", [1.0] * 125)["status"] == "NOT SHOWN" and rl.verdict("swing", [1.3] * 125)["status"] == "EDGE" and rl.verdict("swing", [0.1] * 125)["status"] == "REVERSED"
    assert rl.verdict("futures", list(np.random.default_rng(2).normal(0.4, 5, 125)))["status"] == "NOT SHOWN"
    assert {rl.verdict(lane, [5.0] * 125)["status"] for lane in ("options", "sectors")} == {"DESCRIBED"}          # never called an edge


def test_blocks_keep_neighbouring_days_together(monkeypatch):
    """Runs of good and bad days leave the mean far less certain than the same days shuffled. The worst end of the three block lengths decides."""
    runs = ([4.0] * 25 + [-2.0] * 25) * 3
    shuffled = list(np.random.default_rng(3).permutation(runs[:125]))
    wide, narrow = rl.verdict("swing", runs[:125]), rl.verdict("swing", shuffled)
    assert wide["high"] - wide["low"] > 1.5 * (narrow["high"] - narrow["low"])
    days, single = [1.0 + 3.0 * np.sin(i / 20) for i in range(125)], []          # slow waves: longer blocks keep more of them whole
    whole = rl.verdict("swing", days)
    for blocks in ((), (21,), (63,)):
        with monkeypatch.context() as m:
            m.setattr(rl, "BLOCKS", blocks)
            single.append(rl.verdict("swing", days))
    assert whole["low"] == min(x["low"] for x in single) and whole["high"] == max(x["high"] for x in single) and len({x["low"] for x in single}) > 1


class Repo:
    """Serves stored F&O figures by day and keeps the inserts; like the real table it ignores a list it already has."""

    def __init__(self, facts, month=0):
        """`facts`: {day: {symbol: figures}}."""
        self.facts, self.month, self.lists, self.rowcount, self.commits = facts, month, {}, 0, 0

    @contextmanager
    def connect(self):
        """A connection."""
        yield self

    @contextmanager
    def cursor(self):
        """That is its own cursor."""
        yield self

    def execute(self, sql, params=None):
        """Answer each statement of the module."""
        if sql == rl.DAY_SQL:
            self.out = [(max(self.facts, default=None),)]
        elif sql == rl.MONTH_SQL:
            assert params == (rl.QUALITY_VERSION, dt.date(2026, 12, 1))
            self.out = [(self.month,)]
        elif sql == rl.FACTS_SQL:
            self.out = list(self.facts.get(params[0], {}).items())
        else:
            assert sql == rl.INSERT_SQL
            self.rowcount = int(params[:3] not in self.lists)
            self.lists.setdefault(params[:3], (json.loads(params[3]), json.loads(params[4])))

    def fetchone(self):
        """One row."""
        return self.out[0]

    def fetchall(self):
        """All rows."""
        return self.out

    def commit(self):
        """Count commits."""
        self.commits += 1


NAMES = [f"S{i:02d}" for i in range(64)]


def world(**over):
    """64 stocks, half risen 1% and half fallen 1% today, with everything every lane needs."""
    figures = lambda spot, oi: {s: {"spot": spot(int(s[1:])), "future_oi": oi, "atm_iv": 20.0 + int(s[1:]), "option_expiry": "2026-12-29", "future_expiry": "2026-12-29"} for s in NAMES}
    facts = {DAY: figures(lambda i: 101.0 if i % 2 else 99.0, 1100), SESSIONS[-1].date(): figures(lambda i: 100.0, 1000), SESSIONS[-5].date(): figures(lambda i: 100.0, 1000)}
    files = {rl.index_url(DAY): (200, index_file(Nifty_IT=130)), rl.index_url(SESSIONS[-126].date()): (200, index_file(day=SESSIONS[-126].date()))}
    kw = {"load": lambda key: flat(), "get": lambda url: files.get(url, (404, b"")), "members": {s: {"isin": s, "industry": "Financial Services" if s == "S63" else "X"} for s in NAMES}, "filings": lambda: filings(64), "now": NOW, "pause": 0}
    return Repo(facts), kw | over


@pytest.fixture(autouse=True)
def _count_already_begun(monkeypatch):
    """The invented evenings lie in December 2026: let the quality lane's new count begin before them."""
    monkeypatch.setattr(rl, "QUALITY_FROM", dt.date(2026, 12, 1))


def test_the_new_quality_count_begins_in_january(monkeypatch):
    """No list of the new version in December, so January's first evening is its first; the other lanes go on."""
    monkeypatch.undo()
    assert rl.QUALITY_FROM == dt.date(2027, 1, 1) and rl.version_of("quality") != rl.version_of("swing") == rl.VERSION
    repo, kw = world()
    out = rl.build(repo, **kw)
    assert out["no_list"] == {"quality": "its new count begins on 2027-01-01"} and set(out["stored"]) == {"swing", "futures", "options", "sectors"}


def test_an_evening_stores_all_five_lists_once():
    """Every lane is stored for the file's day with its universe, in one commit; a second run changes nothing."""
    repo, kw = world()
    out = rl.build(repo, **kw)
    assert out == {"day": "2026-12-22", "stored": dict.fromkeys(("swing", "futures", "options", "sectors", "quality"), True), "no_list": {}} and repo.commits == 1
    kept = dict(repo.lists)
    members, universe = kept["sectors", rl.VERSION, DAY]
    assert members[0]["symbol"] == "Nifty IT" and universe == list(rl.SECTORS) and kept["swing", rl.VERSION, DAY][1] == NAMES and kept["quality", rl.QUALITY_VERSION, DAY][1] == NAMES[:63]
    assert set(rl.build(repo, **kw)["stored"].values()) == {False} and repo.lists == kept


def test_one_missing_input_costs_only_its_own_lane():
    """No index file: only sectors missing. No file five sessions back: only futures. No earlier day: the three stock lanes. A stored month: no second quality list."""
    repo, kw = world(get=lambda url: (404, b""))
    assert set(rl.build(repo, **kw)["no_list"]) == {"sectors"}
    repo, kw = world()
    del repo.facts[SESSIONS[-5].date()]
    assert set(rl.build(repo, **kw)["no_list"]) == {"futures"}
    repo, kw = world()
    del repo.facts[SESSIONS[-1].date()]
    assert set(rl.build(repo, **kw)["no_list"]) == {"swing", "futures", "options"}
    repo, kw = world()
    repo.month = 1
    assert rl.build(repo, **kw)["no_list"] == {"quality": "this month's list is stored"}


def test_unreadable_bars_are_counted_and_a_rejected_token_stops_at_once():
    """7 of 64 stocks unreadable is over 10%: the stock lanes stop. A rejected token is raised, not swallowed."""
    def broken(key):
        """Seven stocks fail."""
        if key in {"NSE_EQ|" + s for s in NAMES[:7]}:
            raise OSError("x")
        return flat()
    repo, kw = world(load=broken)
    assert "7 of 64" in rl.build(repo, **kw)["no_list"]["swing"]
    repo, kw = world()
    repo.facts[DAY] |= {f"X{i}": {"spot": 1.0} for i in range(20)}          # F&O stocks outside the NIFTY 500 list are no failures
    assert not rl.build(repo, **kw)["no_list"]

    def rejected(key):
        """The index works, the first stock is refused."""
        if key.startswith("NSE_EQ"):
            raise PermissionError("no")
        return flat()
    with pytest.raises(PermissionError):
        rl.build(*[world()[0]], **{**world()[1], "load": rejected})


@pytest.mark.parametrize("earlier, enough", [(251, True), (250, False)])
def test_a_short_index_history_makes_no_list_and_no_crash(earlier, enough):
    """251 sessions before the list day are enough; one fewer means a broken source: a reason, nothing stored."""
    def short(key):
        """NIFTY's history cut to `earlier` sessions before the list day."""
        bars = flat()
        return bars[bars.index < pd.Timestamp(DAY)].iloc[-earlier:] if key.startswith("NSE_INDEX") else bars
    repo, kw = world(load=short)
    if enough:
        assert not rl.build(repo, **kw)["no_list"]
    else:
        with pytest.raises(rl.NoList, match="holds 251 sessions, 252 needed"):
            rl.build(repo, **kw)
        assert repo.lists == {}


@pytest.mark.parametrize("took, kept", [(59, True), (60, False)])
def test_a_run_that_crosses_the_cutoff_stores_nothing(monkeypatch, took, kept):
    """Begun at 08:59 IST: done within the minute it stores, at 09:00 it does not."""
    ticks = iter([1000.0, 1000.0 + took])
    monkeypatch.setattr(rl.time, "monotonic", lambda: next(ticks))
    repo, kw = world(now=dt.datetime(2026, 12, 23, 3, 29, tzinfo=dt.timezone.utc))
    if kept:
        assert rl.build(repo, **kw)["stored"] and repo.lists
    else:
        with pytest.raises(rl.NoList, match="took until 09:00"):
            rl.build(repo, **kw)
        assert repo.lists == {}


def test_a_late_run_and_an_empty_store_are_refused():
    """The next morning at 09:00 IST, and with nothing stored: no list."""
    repo, kw = world(now=dt.datetime(2026, 12, 23, 3, 30, tzinfo=dt.timezone.utc))
    with pytest.raises(rl.NoList, match="too late"):
        rl.build(repo, **kw)
    with pytest.raises(rl.NoList, match="no F&O"):
        rl.build(Repo({}), **world()[1])
    assert repo.lists == {}


def test_the_command_line(monkeypatch, capsys):
    """A real run without its two secrets: 2. A dry run reads two index files and needs no secret; none found: 1."""
    import exchange_probe
    import nse_fundamental_load as nfl
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert rl.main([]) == 2
    monkeypatch.setattr(exchange_probe, "make_opener", lambda: None)

    def any_day(url):
        """Every weekday's file."""
        return 200, index_file(day=dt.datetime.strptime(url[-12:-4], "%d%m%Y").date())
    monkeypatch.setattr(nfl, "make_get", lambda opener: any_day)
    assert rl.main(["--dry-run"]) == 0 and capsys.readouterr().out.count('"sectors": 13') == 2
    monkeypatch.setattr(nfl, "make_get", lambda opener: (lambda url: (404, b"")))
    assert rl.main(["--dry-run"]) == 1


@pytest.mark.parametrize("error, code", [(rl.NoList("too late"), 0), (PermissionError("no"), 1), (None, 0)])
def test_a_real_run_only_fails_when_something_is_wrong(monkeypatch, capsys, error, code):
    """No list to make yet: 0 and the second evening run tries again. A rejected token: 1. A good run prints what was stored."""
    import exchange_probe
    import fundamental_load as fl
    import fundamentals_view as fv
    import nse_fundamental_load as nfl
    monkeypatch.setenv("DATABASE_URL", "x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "x")
    monkeypatch.setattr(exchange_probe, "make_opener", lambda: None)
    opened = []

    def make_get(opener):
        """NSE refuses the home page the first time."""
        opened.append(1)
        if len(opened) == 1:
            raise nfl.NseBlocked("x")
        return lambda url: (200, b"")
    monkeypatch.setattr(nfl, "make_get", make_get)

    read_at = []

    class Db:
        """One stored filing."""

        description = [("symbol",), ("lines",)]

        def __init__(self, url):
            """The address is not used."""

        @contextmanager
        def connect(self):
            """Itself."""
            yield self

        def execute(self, sql, params=None):
            """The share codes in a read-only transaction, or the filings."""
            assert sql in (fv.FILINGS_SQL, share_codes.CODES_SQL, "SET TRANSACTION READ ONLY")
            self.sql = sql
            return self

        def fetchall(self):
            """One filing, or a stock whose code changed today."""
            read_at.append(dt.datetime.now(dt.timezone.utc))
            return [("AAA", {})] if self.sql == fv.FILINGS_SQL else [("RELIANCE", "NSE_EQ|INE002A09999")]

    def ratios(rows, basis, as_of):
        """Rows arrive by column name, consolidated, as public now."""
        assert rows == [{"symbol": "AAA", "lines": {}}] and basis == "consolidated" and as_of.tzinfo is not None
        return "ratios", []
    monkeypatch.setattr(fl, "Db", Db)
    monkeypatch.setattr(fv, "ratio_table", ratios)

    def build(repo, **kw):
        """The run itself is tested above; here only its wiring."""
        assert set(kw) == {"load", "get", "members", "filings", "now"} and len(kw["members"]) > 400 and kw["members"]["RELIANCE"]["isin"] == "INE002A09999" and kw["filings"]() == "ratios" and not opened
        assert kw["now"] >= read_at[0]          # the cutoff clock starts after the share codes are read
        with pytest.raises(rl.NoList, match="NSE refused"):          # costs its own lane, not the run
            kw["get"]("u")
        assert kw["get"]("u") == kw["get"]("u") == (200, b"") and len(opened) == 2
        if error:
            raise error
        return {"stored": {}}
    monkeypatch.setattr(rl, "build", build)
    assert rl.main([]) == code and ("stored" in capsys.readouterr().out) == (error is None)


def test_the_page_reads_after_the_role_check_and_only_reads():
    """Role check, READ ONLY, one SELECT bound to this version."""
    log = []

    class Page:
        """A repository that records."""

        description = [("lane",), ("version",), ("days",)]

        def ensure_schema(self):
            """The role check."""
            log.append("checked")

        @contextmanager
        def connect(self):
            """Itself."""
            yield self

        def execute(self, sql, params=None):
            """Keep the call."""
            log.append((sql.split()[0], params))
            return self

        def fetchall(self):
            """A lane, and both versions of the quality lane, the new one first."""
            return found
    old, new = ("quality", rl.VERSION, 1), ("quality", rl.QUALITY_VERSION, 2)
    found = [("swing", rl.VERSION, 3), new, old]
    shown = rl.read_page(Page())
    assert {k: (v["version"], v["days"]) for k, v in shown.items()} == {"swing": (rl.VERSION, 3), "quality": (rl.QUALITY_VERSION, 2)} and log == ["checked", ("SET", None), ("SELECT", ([rl.VERSION, rl.QUALITY_VERSION],))]
    found = [old, new]
    assert rl.read_page(Page())["quality"]["version"] == rl.QUALITY_VERSION          # in whatever order the rows come
    found = [old]
    assert rl.read_page(Page())["quality"]["version"] == rl.VERSION          # until January the old one is what there is


def test_the_shown_table_uses_plain_words():
    """Side in words, score to three places."""
    shown = rl.table(side("A", "rich", rank=1, score=1.23456, price=10.0) + side("B", "short", rank=1, score=0.5, price=None))
    assert shown["side"].tolist() == ["dear", "sell side"] and shown["score"].tolist() == [1.235, 0.5] and list(shown) == ["side", "rank", "name", "score", "price that day"]
    assert set(rl.TITLES) == set(rl.HELD) == set(rl.COST_PCT)


def test_the_registered_rules_match_the_code():
    """The locked document names this version and the numbers the code uses."""
    from pathlib import Path
    text = (Path(rl.__file__).parent / "PREREG5_RANKED_LISTS_2026-12-22.md").read_text(encoding="utf-8")
    assert all(x in text for x in (rl.VERSION, rl.QUALITY_VERSION, "first list day of January 2027", str(rl.SEED), "first 125 and the first 250", "twice the holding period, 21 and 63", "at most 18 months", "13 fixed NSE sector")) and (rl.YEAR, rl.OI_DAYS, rl.VOL_DAYS, rl.SECTOR_DAYS) == (252, 5, 20, 126)
    for lane, held in rl.HELD.items():
        line = next(x for x in text.splitlines() if x.startswith(f"| {lane} |"))
        assert f"| {held} sessions |" in line and (lane == "options" or f"{rl.COST_PCT[lane]:.2f}%" in line)

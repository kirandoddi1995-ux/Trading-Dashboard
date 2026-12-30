"""The closing auction's rows and PREREG40, on invented prices only."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import closing_auction as ca

DAY = dt.date(2026, 12, 31)
NOW = dt.datetime(2026, 12, 31, 19, 30, tzinfo=ca.ed.IST)


def minutes(day=DAY, last=100.0, auction=98.0, volume=500.0, first="09:15"):
    """A session: 15:29 at `last`, then the provider's filled minutes without volume, then the auction."""
    rows = {first: (99.0, 99.5, 10.0), "12:00": (99.0, 99.0, 10.0), "15:29": (last, last, 10.0), "15:30": (last, last, 0.0), "15:35": (last, last, 0.0)}
    if auction:
        rows["15:39"] = (auction, auction, volume)
    index = pd.DatetimeIndex([pd.Timestamp(f"{day} {t}") for t in rows])
    return pd.DataFrame({"Open": [r[0] for r in rows.values()], "Close": [r[1] for r in rows.values()], "Volume": [r[2] for r in rows.values()]}, index=index)


def test_one_day_of_a_stock():
    """The normal price is the last one that traded, the auction the last minute with a volume; without an auction, or without a late price, there is nothing."""
    assert ca.one(minutes(), DAY) == [99.0, 100.0, 98.0, 500.0, 530.0]
    assert ca.one(minutes(first="09:17"), DAY)[0] is None
    assert ca.one(minutes(auction=None), DAY) is None and ca.one(minutes(day=dt.date(2026, 12, 30)), DAY) is None and ca.one(pd.DataFrame(), DAY) is None
    assert ca.one(minutes().drop(pd.Timestamp(f"{DAY} 15:29")), DAY) is None


def test_the_address_that_worked_is_asked_first_and_one_failure_costs_one_stock():
    """History has nothing in the evening: from the second stock on the running day's address comes first."""
    asked = []

    def ask(path):
        """History is empty, the running day's address answers, one stock fails."""
        asked.append(path)
        if "BAD" in path:
            raise OSError("x")
        return minutes() if path.startswith("intraday/") else pd.DataFrame()
    found = ca.read("T", {"A": "NSE_EQ|A", "B": "NSE_EQ|BAD", "C": "NSE_EQ|C"}, DAY, NOW, ask=ask, sleep=lambda s: None)
    assert sorted(found) == ["A", "C"] and len(asked) == 5 and asked[0].startswith(f"NSE_EQ%7CA/minutes/1/{DAY}/") and not asked[0].endswith(str(DAY)) and asked[-1] == "intraday/NSE_EQ%7CC/minutes/1"

    def refuse(path):
        raise PermissionError("no")
    with pytest.raises(PermissionError):
        ca.read("T", {"A": "K"}, DAY, NOW, ask=refuse, sleep=lambda s: None)


class Repo:
    """A store in memory: is the day there, what did the exchange say, what was written."""

    def __init__(self, stored=False, spot=None):
        """`spot`: the exchange's close by stock."""
        self.stored, self.spot, self.wrote, self.rowcount = stored, spot or {}, [], 1

    def connect(self):
        return self

    cursor = connect

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def commit(self):
        pass

    def execute(self, sql, params):
        """Keep what is written."""
        self.sql = sql
        if sql == ca.ed.INSERT_SQL:
            self.wrote.append(json.loads(params[0]))
        return self

    def fetchone(self):
        """Is the day stored?"""
        return (1,) if self.stored else None

    def fetchall(self):
        return list(self.spot.items())


def test_a_day_is_stored_whole_and_once():
    """Ten stocks: nine that agree with the exchange are enough, eight are not; one with another close is left out; a stored day is not read again."""
    keys = {f"S{i}": f"K{i}" for i in range(10)}
    how = {"ask": lambda path: minutes(), "sleep": lambda s: None}
    repo = Repo(spot={s: 98.01 for s in keys} | {"S0": 90.0})
    assert ca.run(repo, "T", keys, DAY, NOW, **how) == {"status": "STORED", "day": "2026-12-31", "stocks": 9, "of": 10}
    row, = repo.wrote[0]
    assert (row["kind"], row["symbol"], row["key"], row["value"]) == ("closing_auction", "*", "all", 9.0) and "S0" not in row["detail"] and row["detail"]["S1"] == [99.0, 100.0, 98.0, 500.0, 530.0]
    few = Repo(spot={s: 98.0 for s in list(keys)[:8]})
    assert ca.run(few, "T", keys, DAY, NOW, **how)["status"] == "WAITS" and not few.wrote
    assert ca.run(Repo(), "T", keys, DAY, NOW, **how)["why"].startswith("the exchange's")
    assert ca.run(Repo(stored=True), "T", keys, DAY, NOW, ask=None)["status"] == "DONE BEFORE"


def test_a_night_by_hand():
    """A fell 2% in the auction and opens 1% higher; B and C did not move and open unchanged and 0.2% lower. Bought A: 1.0 less the mean 0.8/3 less 0.30. A stock with an ex-date, a split or no opening price is out; an evening without its next session is none."""
    then = dt.date(2027, 1, 1)
    assert ca.after(DAY) == then
    rows = {DAY: {"A": [1, 100.0, 98.0, 1, 1], "B": [1, 50.0, 50.0, 1, 1], "C": [1, 10.0, 10.0, 1, 1], "X": [1, 100.0, 97.0, 1, 1], "S": [1, 100.0, 97.0, 1, 1], "N": [1, 100.0, 97.0, 1, 1]},
            then: {"A": [98.98, 1, 1, 1, 1], "B": [50.0, 1, 1, 1, 1], "C": [9.98, 1, 1, 1, 1], "X": [99.0, 1, 1, 1, 1], "S": [48.5, 1, 1, 1, 1], "N": [None, 1, 1, 1, 1]}}
    found = ca.nights(rows, {(then, "X")})
    assert len(found) == 1 and sorted(found[0][2]) == ["A", "B", "C"]
    assert ca.figures(found) == {DAY: pytest.approx(1.0 - 0.8 / 3 - 0.30)}
    assert ca.figures(found, side=1) == {} and ca.figures(found, 0.03) == {}
    assert ca.nights({dt.date(2026, 12, 30): rows[DAY], DAY: rows[then]}, set()) == []          # before the first counted night


def invented(back, n=60, seed=3, heavy=6):
    """`n` nights of 60 stocks, `heavy` of them pushed by 2% either way; `back`: the share of the push that comes back by the morning."""
    rng, day, out = np.random.default_rng(seed), DAY, []
    for _ in range(n):
        push = np.r_[np.full(heavy, -0.02), np.full(heavy, 0.02), rng.normal(0, 0.003, 60 - 2 * heavy)]
        move = -push * back * 100 + rng.normal(0, 0.8, 60) + rng.normal(0, 0.5)
        out.append((day, {str(i): p for i, p in enumerate(push)}, {str(i): m for i, m in enumerate(move)}))
        day = ca.after(day)
    return out


def test_a_planted_return_is_found_and_nothing_is_not():
    """Half of a 2% push coming back is 0.7% a night after cost: shown. Nothing coming back only costs. The first 40 nights are judged, whatever is there later."""
    good = ca.look(invented(0.5), dt.date(2027, 4, 1))
    assert good["status"] == "SHOWN" and good["nights"] == 40 and good["a_night_after_cost"] == pytest.approx(0.7, abs=0.25) and good["described"]["share_come_back"] == pytest.approx(0.5, abs=0.15)
    assert good["described"]["pushed_up"] > 0.3 and good == ca.look(invented(0.5, n=40), dt.date(2027, 3, 1))
    assert all(ca.look(invented(0.0, seed=s), dt.date(2027, 4, 1))["status"] == "NOT SHOWN" for s in range(8))


def test_the_look_waits():
    """Under 40 nights nothing but their number; at the end 20 are enough and 19 are not."""
    assert ca.look(invented(0.5, n=39), dt.date(2027, 6, 29)) == {"version": "prereg40-v1", "status": "TOO EARLY", "nights": 39}
    assert ca.look(invented(0.5, n=20), ca.LAST_DAY)["status"] == "SHOWN" and ca.look(invented(0.5, n=19), ca.LAST_DAY)["status"] == "NO VERDICT"


def test_the_rules_say_what_the_program_does(monkeypatch):
    """The figures of the text, the place in the evening's job, and nothing without keys."""
    root = Path(__file__).resolve().parents[1]
    text = (root / "PREREG40_CLOSING_AUCTION_2026-12-31.md").read_text(encoding="utf-8")
    assert all(x in text for x in ("40 nights", "at least 20", "0.30%", "1.5%", "3, 5 and 10 nights", "seed 20261231", "31 December 2026", "30 June 2027"))
    assert (ca.READY, ca.LEAST, ca.COST, ca.PUSH, ca.BLOCKS, ca.SEED, ca.FIRST_NIGHT, ca.LAST_DAY) == (40, 20, 0.30, 0.015, (3, 5, 10), 20261231, DAY, dt.date(2027, 6, 30))
    job = (root / ".github" / "workflows" / "exchange-daily.yml").read_text(encoding="utf-8")
    assert job.index("name: Extras load") < job.index("run: python closing_auction.py") and "--look" not in job
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert ca.main([]) == 2 and ca.main(["--look"]) == 2


def test_a_price_exactly_on_the_limit_counts_everywhere_and_a_full_return_is_one():
    """22.00 to 21.67 is 1.5%, which the computer stores as a little less; the next open is 22.00 again."""
    push, move = 21.67 / 22.0 - 1.0, (22.0 / 21.67 - 1.0) * 100.0
    days, day = [], ca.FIRST_NIGHT
    while len(days) < ca.READY:
        days.append(day)
        day = ca.after(day)
    found = [(d, {"A": push, "B": 0.0}, {"A": move, "B": 0.0}) for d in days]
    said = ca.look(found, dt.date(2027, 3, 31))
    assert push > -ca.PUSH and said["nights"] == said["cases"] == said["on_the_limit"] == ca.READY and said["described"]["share_come_back"] == pytest.approx(1.0)


def test_nights_after_the_last_day_never_count():
    """Nineteen nights to the end of June; more nights later change nothing."""
    days, day = [], dt.date(2027, 6, 1)
    while len(days) < 40:
        days.append(day)
        day = ca.after(day)
    before = [d for d in days if ca.after(d) <= ca.LAST_DAY][-19:]
    late = [d for d in days if ca.after(d) > ca.LAST_DAY]
    night = lambda d: (d, {"A": -0.03, "B": 0.0}, {"A": 2.0, "B": 0.0})
    assert len(late) > 5 and ca.look([night(d) for d in [*before, *late]], dt.date(2027, 8, 1)) == {"version": ca.VERSION, "status": "NO VERDICT", "nights": len(before)}

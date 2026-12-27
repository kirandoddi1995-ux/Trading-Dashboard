"""PREREG23 on invented prices: the frozen trees say what the library's say and learn nothing later, the ten of an evening, the files of a quarter, the store, the refusals, and the one look."""
import datetime as dt
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import month_live as live
import month_model as mm
import option_range as om
import ranked_lists as rl
import test_lab as lab
import weak_live as wl
from tests.test_test_lab import NAMES, panel

RULES = Path(wl.__file__).with_name("PREREG23_NOT_TODAY_2026-12-27.md")
DAY = dt.date(2024, 12, 30)


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """40 of the 48 invented stocks are `large`; 20 option figures are enough."""
    monkeypatch.setattr(lab, "LARGE", 40)
    monkeypatch.setattr(wl, "LEAST_OPTIONS", 20)


@pytest.fixture(scope="module")
def taught():
    """(prices with a rule in them, the trees learnt from them)."""
    was, lab.LARGE = lab.LARGE, 40
    try:
        data = panel(planted=0.4)
        return data, wl.learn(*data)
    finally:
        lab.LARGE = was


def test_the_plain_trees_are_the_librarys_and_know_no_later_day(taught):
    """200 trees over the 44 signals and four states; learnt up to January 2025; other prices after that change nothing."""
    (step, t, inside, iv), kept = taught
    assert len(kept["trees"]) == 200 and len(kept["inputs"]) == 48 and tuple(kept["inputs"][-4:]) == wl.STATES and kept["evenings"] == "2013-01-01 to 2025-01-30"
    turned = lambda x, by: x.mul(np.where(x.index >= wl.LEARN_UNTIL, by, 1.0), axis=0)
    again = wl.learn(turned(step, -1.0), {k: turned(v, 1.7) for k, v in t.items()}, inside, iv)
    assert again["trees"] == kept["trees"] and again["base"] == kept["base"]


def test_one_tree_by_hand():
    """At the threshold: left. A blank goes where the tree says. The base and all trees are added."""
    kept = {"base": 1.0, "trees": [[[0, 0.5, 0, 1, 2], [10.0], [20.0]], [[1, 0.0, 1, 1, 2], [0.1], [0.2]]]}
    x = np.array([[0.5, 0.1], [0.6, -1.0], [np.nan, np.nan]])
    assert wl.predict(kept, x).round(6).tolist() == [11.2, 21.1, 21.1]


def test_the_ten_of_an_evening_are_the_weakest_of_the_large(taught):
    """The invented rule: what rose tonight falls tomorrow. The ten rose more than the others, all are large, the weakest stands first."""
    (step, t, inside, iv), kept = taught
    ten, large = wl.choice(kept, step, t, inside, iv)
    assert len(ten) == 10 and len(large) == 40 and set(ten.index) <= set(large) and ten.is_monotonic_increasing
    tonight = step.iloc[-1]
    assert tonight[ten.index].mean() > tonight[[s for s in large if s not in ten.index]].mean() + 0.01


def test_an_evening_that_cannot_be_judged(taught, monkeypatch):
    """Too few option figures or large stocks: no list. Signals in another order than learnt: a fault."""
    (step, t, inside, iv), kept = taught
    with pytest.raises(rl.NoList, match="option figure"):
        wl.choice(kept, step, t, inside, iv.mul(np.where(iv.columns.isin(NAMES[-19:]), 1.0, np.nan), axis=1))
    with pytest.raises(rl.NoList, match="large stocks"):
        wl.choice(kept, step, t, inside & inside.columns.isin(NAMES[:30]), iv)
    with pytest.raises(RuntimeError, match="signals"):
        wl.choice(kept | {"inputs": kept["inputs"][::-1]}, step, t, inside, iv)


def test_a_year_and_a_half_of_files_gives_the_same_ten(taught, monkeypatch, tmp_path):
    """The live way against the whole history, and the swing of the judged figure; neither tells a result."""
    data, kept = taught
    monkeypatch.setattr(wl, "TREES", tmp_path / "t.json")
    wl.TREES.write_text(json.dumps(kept), encoding="utf-8")
    assert wl.same(*data, evenings=3) == {"evenings": 3, "of_ten_the_same": [10, 10, 10]}
    seen = wl.spread(*data, first="2024-11-01")
    assert set(seen) == {"sessions", "swing", "swing_of_ten_session_means"} and seen["sessions"] == 65 and 5 < seen["swing"] < 40
    wl.TREES.write_text(json.dumps(kept | {"version": "other"}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="other"):
        wl.trees()


def test_only_finished_quarters_that_are_still_needed_are_kept(tmp_path):
    """On 30 December 2024 the window begins with 2023Q2."""
    for q in ("2023Q1", "2023Q2", "2024Q3", "2024Q4", "2025Q1"):
        (tmp_path / f"{q}.parquet").write_text("x")
    wl.keep_whole_quarters(tmp_path, DAY)
    assert sorted(p.stem for p in tmp_path.iterdir()) == ["2023Q2", "2024Q3"]


class Companies:
    """Every symbol is its own company, with a share code."""

    def __init__(self):
        """The invented names."""
        self.by_code = {f"INE{n}": n for n in NAMES}

    def find(self, record):
        """The symbol, when it is known."""
        return record["symbol"] if record["symbol"] in NAMES else None


def files(monkeypatch, data, day=DAY, delivery=True, there=True):
    """The exchange's files of these prices up to `day`; returns what `month_model.ready` was asked."""
    step, t, inside, iv = data
    cut = lambda x: x.loc[:pd.Timestamp(day)]
    asked = []
    table = {k: cut(v) for k, v in t.items()}
    if not delivery:
        table["share"] = table["share"].mul(np.where(table["share"].index < pd.Timestamp(day), 1.0, np.nan), axis=0)
    monkeypatch.setattr(mm, "day_rows", lambda get, d: "rows" if there else None)
    names = pd.DataFrame([(pd.Timestamp(d), f"{was}{n}", f"INE{n}") for d, was in ((day - dt.timedelta(days=3), "OLD"), (day, "")) for n in NAMES], columns=["day", "symbol", "isin"])
    monkeypatch.setattr(mm, "collect", lambda get, folder, first, last: names.to_parquet(folder / f"{pd.Period(last, 'Q')}.parquet"))
    monkeypatch.setattr(mm, "ready", lambda get, folder, period, today: asked.append((period, today)) or (Companies(), table, cut(step), cut(inside), {}))
    monkeypatch.setattr(om, "_rows", lambda get, d: d)
    monkeypatch.setattr(om, "day_figures", lambda rows, d: [{"symbol": s, "iv": iv.loc[pd.Timestamp(d), s]} for s in NAMES] + [{"symbol": "ZZZ", "iv": 9.0}])
    return asked


def test_the_evenings_files(taught, monkeypatch, tmp_path):
    """Option figures of eight sessions; the evening's own ranking only on a month's last session; a missing price, delivery or F&O file is no list."""
    data, _ = taught
    asked = files(monkeypatch, data)
    called, *_, iv = wl.read(None, tmp_path / "new", DAY)
    assert called["S07"] == ("S07", "INES07") and len(called) == 48          # today's symbol, not the one of three days ago
    assert iv.shape == (8, 48) and iv.iloc[-1].tolist() == data[3].loc[pd.Timestamp(DAY)].tolist() and asked == [((live.window(DAY), DAY), None)]
    last = dt.date(2024, 12, 31)
    asked = files(monkeypatch, data, last)
    wl.read(None, tmp_path, last)
    assert asked[0][1] == pd.Timestamp(last)
    files(monkeypatch, data, delivery=False)
    with pytest.raises(rl.NoList, match="delivery"):
        wl.read(None, tmp_path, DAY)
    files(monkeypatch, data, there=False)
    with pytest.raises(rl.NoList, match="not there yet"):
        wl.read(None, tmp_path, DAY)
    files(monkeypatch, data)
    monkeypatch.setattr(om, "_rows", lambda get, d: None)
    with pytest.raises(rl.NoList, match="F&O"):
        wl.read(None, tmp_path, DAY)
    files(monkeypatch, data)
    with pytest.raises(rl.NoList, match="the files end"):
        wl.read(None, tmp_path, dt.date(2025, 3, 10))


class Repo:
    """The list table."""

    def __init__(self, rows=()):
        """What is stored already."""
        self.rows = list(rows)

    def connect(self):
        """Answers the two statements the program makes."""
        repo = self

        class Cursor:
            rowcount = 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params):
                """One insert a day, or the question for all lists."""
                if sql == rl.INSERT_SQL:
                    lane, version, day, members, universe, written = params
                    assert (lane, version) == (wl.LANE, wl.VERSION) and written.tzinfo
                    self.rowcount = int(day not in [r[0] for r in repo.rows])
                    if self.rowcount:
                        repo.rows.append((day, json.loads(members), json.loads(universe)))
                else:
                    assert (sql, params) == (wl.STORED_SQL, (wl.LANE, wl.VERSION))

            def fetchall(self):
                """Every list."""
                return repo.rows

        class Conn:
            def cursor(self):
                """A cursor."""
                return Cursor()

            def commit(self):
                """Nothing to do."""

        @contextmanager
        def cm():
            """One connection."""
            yield Conn()
        return cm()


@pytest.fixture
def kept(taught, monkeypatch, tmp_path):
    """The learnt trees as the kept ones."""
    monkeypatch.setattr(wl, "TREES", tmp_path / "t.json")
    wl.TREES.write_text(json.dumps(taught[1]), encoding="utf-8")


def test_the_list_is_stored_once_in_time_and_without_a_name_in_the_log(taught, kept, monkeypatch, tmp_path):
    """Ten names with their place, all large ones with their share code. Too late: nothing. A dry run stores nothing. The half quarter does not stay in the kept folder, not even after a refusal."""
    files(monkeypatch, taught[0])
    repo, folder = Repo(), tmp_path / "days"
    early = lambda: dt.datetime(2024, 12, 30, 15, 0, tzinfo=dt.UTC)
    late = lambda: dt.datetime(2024, 12, 31, 3, 31, tzinfo=dt.UTC)
    with pytest.raises(rl.NoList, match="too late"):
        wl.tonight(repo, None, folder, DAY, late)
    assert not repo.rows and not list(folder.glob("*.parquet"))
    assert not wl.tonight(None, None, folder, DAY, late, dry=True)["stored"]
    out = wl.tonight(repo, None, folder, DAY, early)
    assert out == {"day": "2024-12-30", "large": 40, "ten": 10, "with_option": 40, "stored": True} and not any(n in json.dumps(out) for n in NAMES)
    (day, members, universe), = repo.rows
    assert day == DAY and [m["rank"] for m in members] == list(range(1, 11)) and {m["side"] for m in members} == {"weak"} and len(universe) == 40
    assert {m["symbol"] for m in members} <= {s for s, _ in universe} and all(code == f"INE{s}" for s, code in universe)
    assert not wl.tonight(repo, None, folder, DAY, early)["stored"]


def made(sessions=100, ten=0.6, others=0.5, first=dt.date(2027, 1, 4), seed=5):
    """(lists, sold, back) of invented sessions: 100 stocks, the first ten chosen; the shares are how often each side falls."""
    r, days, day = np.random.default_rng(seed), [], first
    while len(days) < sessions:
        days.append(day)
        day = live.next_session(day)
    codes = [f"C{n}" for n in range(100)]
    lists = [(d, [{"symbol": f"S{n}"} for n in range(10)], [[f"S{n}", codes[n]] for n in range(100)]) for d in days]
    index = pd.DatetimeIndex([live.next_session(d) for d in days])
    fell = r.random((sessions, 100)) < np.r_[np.full(10, ten), np.full(90, others)]
    sold = pd.DataFrame(100.0, index=index, columns=codes)
    return lists, sold, sold.where(~fell, 99.0).where(fell, 101.0)


def test_the_look():
    """A true difference of ten points is found, none is not; the figures are plain shares."""
    good, none = wl.judge(*made(ten=0.65)), wl.judge(*made(ten=0.5))
    assert good["status"] == "PASSED" and none["status"] == "NOT SHOWN" and good["sessions"] == 100 and 0 < good["low"] < good["points"]
    assert abs(good["described"]["ten_fell"] - 65) < 4 and abs(good["points"] - (good["described"]["ten_fell"] - good["described"]["others_fell"])) < 1e-9
    lists, sold, _ = made()
    flat = wl.judge(lists, sold, sold)
    assert flat["points"] == 0.0 and flat["status"] == "NOT SHOWN"          # unchanged is not fallen


def test_what_does_not_count():
    """89 sessions: no verdict. A session with 7 of the ten or 69 of the others, one without any bar, one after 25 June 2027: not counted."""
    assert wl.judge(*made(89))["status"] == "NO VERDICT" and "points" not in wl.judge(*made(89)) and wl.judge([], pd.DataFrame(), pd.DataFrame())["status"] == "NO VERDICT"
    lists, sold, back = made(94)
    sold.iloc[0, :3] = np.nan
    sold.iloc[1, 10:31] = np.nan
    sold.iloc[2, :2] = np.nan
    assert wl.judge(lists, sold.drop(sold.index[3]), back.drop(back.index[3]))["sessions"] == 91
    late = made(100, first=dt.date(2027, 3, 1))
    counted = wl.judge(*late)["sessions"]
    assert counted == sum(live.next_session(d) <= wl.LAST_SESSION for d, _, _ in late[0]) < 90


def test_the_look_has_its_days(monkeypatch):
    """Refused before and after; within them it reads the bars of the sessions after the lists, by share code."""
    for wrong in (dt.date(2027, 6, 25), dt.date(2027, 7, 1), DAY):
        with pytest.raises(RuntimeError, match="once"):
            wl.look(Repo(), "t", wrong)
    assert wl.look(Repo(), "t", wl.LOOK_FROM) == {"version": wl.VERSION, "lists": 0, "sessions": 0, "status": "NO VERDICT"}
    lists, sold, back = made()
    asked = {}
    monkeypatch.setattr(wl.weak_ten, "prices", lambda read, tries, days: asked.update(tries=tries, days=days) or {wl.weak_ten.SOLD: sold, wl.weak_ten.BACK: back})
    assert wl.look(Repo(lists), "t", dt.date(2027, 6, 28))["sessions"] == 100
    assert asked["tries"]["C7"] == ["NSE_EQ|C7"] and len(asked["tries"]) == 100 and list(asked["days"]) == list(sold.index)


def test_the_newest_finished_session():
    """From 18:00 on today, before that an earlier day; Christmas, Saturday and Sunday are none."""
    at = lambda *a: dt.datetime(*a, tzinfo=wl.ed.IST)
    assert wl.last_session(at(2026, 12, 28, 18, 0)) == dt.date(2026, 12, 28) and wl.last_session(at(2026, 12, 28, 17, 59)) == wl.last_session(at(2026, 12, 27, 20, 0)) == dt.date(2026, 12, 24)


def test_the_command_line(monkeypatch, capsys, tmp_path):
    """No database: 2. Stored already: 0 without reading a file. No list: 0 in the evening, 1 on the last chance. A fault: 1."""
    import fundamental_load as fl
    import nse_fundamental_load as nse
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert wl.main([]) == 2
    monkeypatch.setenv("DATABASE_URL", "x")
    assert wl.main(["--look"]) == 2
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(fl, "Db", lambda url: Repo())
    monkeypatch.setattr(nse, "make_get", lambda opener: None)
    monkeypatch.setattr(wl, "LOOK_FROM", dt.date(2099, 6, 26))
    assert wl.main(["--look"]) == 1          # not today
    today = dt.datetime.now(wl.ed.IST).date()
    for day, code in ((today, 0), (today - dt.timedelta(days=1), 1)):
        monkeypatch.setattr(wl, "last_session", lambda local, d=day: d)
        monkeypatch.setattr(wl, "tonight", lambda *a: (_ for _ in ()).throw(rl.NoList("not yet")))
        assert wl.main([]) == code
    monkeypatch.setattr(wl, "tonight", lambda *a: (_ for _ in ()).throw(RuntimeError("broken")))
    assert wl.main(["--dry-run"]) == 1
    monkeypatch.setattr(wl, "tonight", lambda *a: {"stored": True})
    assert wl.main([]) == 0 and json.loads(capsys.readouterr().out) == {"stored": True}
    monkeypatch.setattr(fl, "Db", lambda url: Repo([(today, [], [])]))
    assert wl.main([]) == 0 and not capsys.readouterr().out


def test_learning_and_comparing_from_the_command_line(monkeypatch, capsys, taught, kept):
    """The trees come out as text that holds them whole; the comparison tells no result."""
    import base64
    import gzip
    data, trees = taught
    monkeypatch.setattr(wl.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(mm, "ready", lambda get, folder: (Companies(), data[1], data[0], data[2], {}))
    monkeypatch.setattr(om, "table", lambda folder, companies: (data[3], None, {}))
    monkeypatch.setattr(wl, "learn", lambda *a: trees)
    assert wl.main(["--learn"]) == 0
    *lines, last = capsys.readouterr().out.strip().splitlines()
    assert json.loads(gzip.decompress(base64.b64decode("".join(x.removeprefix("TREES ") for x in lines)))) == trees and json.loads(last)["trees"] == 200
    monkeypatch.setattr(wl, "spread", lambda *a: {"swing": 1.0})
    assert wl.main(["--same"]) == 0 and set(json.loads(capsys.readouterr().out)) == {"evenings", "of_ten_the_same", "swing"}


def test_the_program_keeps_to_the_rules_and_the_kept_trees_fit():
    """The numbers of the rules file are those of the program; the trees in the repository are these, over the lab's signals."""
    rules = RULES.read_text(encoding="utf-8")
    assert (wl.LEAST_TEN, wl.LEAST_OTHERS, wl.LEAST_SESSIONS, wl.BLOCKS, wl.SEED, wl.POINTS[0], lab.TEN) == (8, 70, 90, (5, 10, 20), 20270626, 1.25, 10)
    assert (wl.LAST_SESSION, wl.LOOK_FROM, wl.LOOK_UNTIL, str(wl.LEARN_UNTIL.date())) == (dt.date(2027, 6, 25), dt.date(2027, 6, 26), dt.date(2027, 6, 30), "2025-02-01") and rl.DRAWS == 10_000
    for words in ("up to 25 June 2027", "from 26 to 30 June 2027", "at least 8 of the ten and 70 of the others", "Fewer than 90 sessions", "1.25%", "blocks of 5, 10 and 20", "seed 20270626", "1 February 2025", "last eight sessions", "under 50 of the 100", "half of the 500"):
        assert words in rules, words
    assert hashlib.sha256(wl.TREES.read_bytes()).hexdigest() in rules
    kept, data = wl.trees(), panel()
    assert len(kept["trees"]) == 200 and kept["inputs"] == wl.inputs(*(data[0], data[1], data[3], lab.groups(data[1]["value"], data[2])["all"]))[1] and kept["evenings"].endswith("2025-01-30")

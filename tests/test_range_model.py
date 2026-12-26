"""PREREG17's program on invented prices: calm and wild stocks whose size of move lasts."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import range_model as rm


def world(stocks=40, first="2013-06-03", last="2025-03-07", seed=3):
    """Daily returns: each stock has its own usual size, which drifts slowly; all have their wild months together."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(first, last)
    slow = np.cumsum(rng.normal(0, 0.03, (len(days), stocks)), axis=0) * 0.5
    market = 1.0 + 0.8 * (np.sin(np.arange(len(days)) / 60.0) > 0.7)
    size = 0.012 * np.exp(np.clip(slow, -1, 1) + rng.normal(0, 0.3, stocks)) * market[:, None]
    step = pd.DataFrame(np.expm1(rng.normal(0, 1, size.shape) * size), index=days, columns=[f"S{i}" for i in range(stocks)])
    ends = pd.DatetimeIndex(pd.Series(days, index=days).groupby(days.to_period("M")).last())[:-1]
    return step, pd.DataFrame(True, index=ends, columns=step.columns)


def test_where_size_lasts_the_range_is_right_and_sharper():
    """Ranges of one and five sessions hold what they say and beat both simple ways."""
    looked = rm.study(*world())
    for h in ("1", "5"):
        out = looked[h]
        assert out["PASSED"] and 78 < out["inside"] < 82 and all(v["interval"][0] > 0 for v in out["against"].values()) and out["moved_over_5"][-1] > out["moved_over_5"][0]
    assert set(looked) == {"version", "1", "5", "20"} and set(looked["1"]["learnt"]) == set(range(2016, 2026)) and json.dumps(looked, sort_keys=True)


def test_nothing_is_known_beforehand():
    """Other prices after a day change neither the inputs of that day nor what was learnt for its year, but do change what followed."""
    step, inside = world(stocks=12)
    move, now = np.log1p(step), inside.reindex(step.index).shift().ffill().eq(True)
    other = move.copy()
    other.loc["2018-01-01":] = other.loc["2018-01-01":] * 3.0
    cut = move.index.searchsorted(pd.Timestamp("2018-01-01"))
    assert np.array_equal(rm.inputs(move, now)[:cut], rm.inputs(other, now)[:cut], equal_nan=True)
    (rows, learnt, _), (rows2, learnt2, _) = rm.cases(move, now, 20), rm.cases(other, now, 20)
    assert learnt[2018] == learnt2[2018] and learnt[2019] != learnt2[2019]
    before = rows["day"] < "2018-01-01"
    assert rows.loc[before, ["low", "high", "own_year_low", "textbook_high"]].equals(rows2.loc[before, ["low", "high", "own_year_low", "textbook_high"]])
    assert not rows.loc[before, "y"].equals(rows2.loc[before, "y"])


def test_days_without_a_simple_range_are_learnt_from(monkeypatch):
    """The rules learn from every day whose move is known, also where the simple ways have no range yet; judged are only days with both."""
    step, inside = world(stocks=8)
    move, now = np.log1p(step), inside.reindex(step.index).shift().ffill().eq(True)
    plain, whole = rm.cases(move, now, 5), rm.simple
    late = move.index < "2016-03-01"
    monkeypatch.setattr(rm, "simple", lambda m, n: {k: tuple(np.where(late[:, None], np.nan, e) for e in pair) for k, pair in whole(m, n).items()})
    rows, learnt, _ = rm.cases(move, now, 5)
    assert learnt == plain[1] and rows["day"].min() >= pd.Timestamp("2016-03-01") > plain[0]["day"].min()


def test_the_move_ahead():
    """From this close to the one two sessions later; a blank day blanks every window over it."""
    move = pd.DataFrame({"A": [0.1, 0.2, 0.3, np.nan, 0.5, 0.6]})
    assert rm.ahead(move, 2)["A"].tolist()[:1] == pytest.approx([0.5]) and rm.ahead(move, 2)["A"].isna().tolist() == [False, True, True, False, True, True]


def test_penalty_by_hand():
    """Inside a range from -2% to 3%: a tenth of the way to each end. Below it: nine tenths of the miss."""
    assert rm.penalty(np.array([0.0]), np.array([-0.02]), np.array([0.03]))[0] == pytest.approx(0.1 * 2 + 0.1 * 3)
    assert rm.penalty(np.array([-0.05]), np.array([-0.02]), np.array([0.03]))[0] == pytest.approx(0.9 * 3 + 0.1 * 8)


def test_each_demand_can_fail():
    """Too narrow: not right. Right on average only: not for calm and wild ones. Not sharper: the others' own range given as the forecast."""
    rng = np.random.default_rng(1)
    days = np.repeat(pd.bdate_range("2016-01-01", "2025-02-28"), 20)
    size = np.tile(np.linspace(0.01, 0.04, 20), len(days) // 20)
    y = rng.normal(0, 1, len(days)) * size
    rows = pd.DataFrame({"day": days, "y": y, "low": -1.2816 * size, "high": 1.2816 * size})
    for way, k in (("own_year", 1.6), ("textbook", 0.9)):
        rows[f"{way}_low"], rows[f"{way}_high"] = -1.2816 * k * size, 1.2816 * k * size
    assert rm.judge(rows)["PASSED"]
    narrow = rm.judge(rows.assign(low=-0.9 * size, high=0.9 * size))
    assert not narrow["right"] and not narrow["PASSED"]
    wrong = 1.2816 * size * np.linspace(0.6, 1.8, 20)[np.tile(np.arange(20), len(days) // 20)]
    assert not rm.judge(rows.assign(low=-wrong, high=wrong))["kinds"]
    same = rm.judge(rows.assign(own_year_low=rows["low"], own_year_high=rows["high"]))
    assert same["sharper"] == [False, True] and not same["PASSED"]
    with pytest.raises(RuntimeError, match="109 months"):
        rm.judge(rows[rows["day"] < "2025-02-01"])


def test_the_command(monkeypatch, capsys):
    """`--check` gives counts only; a refusal of the exchange is an error."""
    step, inside = world(stocks=5)
    monkeypatch.setattr(rm.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(rm.mm, "ready", lambda get, folder: (None, {}, step, inside, {}))
    assert rm.main(["--check"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["months"] == rm.MONTHS and out["stocks_a_day"] == 5.0 and out["blank_moves"] == 0 and out["long_gaps"] == {} and out["sessions_by_year"]["2016"] == 261 and not {"inside", "PASSED"} & set(out)

    def refused(get, folder):
        """The exchange says no."""
        raise RuntimeError("no")
    monkeypatch.setattr(rm.mm, "ready", refused)
    assert rm.main(["--study"]) == 1


def test_the_registered_rules_match_the_code():
    """The document names the numbers the code uses; the job reads nothing new and has no secret."""
    here = Path(rm.__file__).parent
    text = (here / "PREREG17_RANGE_FORECAST_2026-12-26.md").read_text(encoding="utf-8")
    assert all(x in text for x in ("last 5, 20, 60 and 250 sessions", "1.2816", "77% to 83%", "74% to 86%", "7 of the 9 full years", "blocks 3, 6 and 12", str(rm.SEED), "0.4% and 99.6%", "a quarter of that 60-session", "By month (110)"))
    assert (rm.RIGHT, rm.NEAR, rm.GOOD_YEARS, len(rm.FULL_YEARS), rm.BLOCKS, rm.POINTS, rm.OWN, rm.LEAST) == ((77.0, 83.0), (74.0, 86.0), 7, 9, (3, 6, 12), (0.4, 99.6), (5, 20, 60, 250), 0.25)
    job = (here / ".github/workflows/range-model.yml").read_text(encoding="utf-8")
    assert "secrets." not in job and "schedule:" not in job and "--collect" not in job

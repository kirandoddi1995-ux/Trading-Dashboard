"""PREREG25 on invented markets: excursions by hand, what is put right, no look into the future, a forecast that is right passes and one that is not fails, only the registered days are asked for."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import touch_model as tm

ROOT = Path(__file__).resolve().parents[1]
DAYS = pd.bdate_range("2011-09-01", "2025-02-28")


def made(stocks=12, seed=1, days=DAYS):
    """Bars with calm and wild times: a daily spread that wanders slowly, highs and lows from steps within the day."""
    rng = np.random.default_rng(seed)
    out = {}
    whole = np.zeros(len(days))
    for i in range(1, len(days)):
        whole[i] = 0.97 * whole[i - 1] + rng.normal(0, 0.12)
    for n in range(stocks):
        spread = (0.008 + 0.0015 * n) * np.exp(whole)
        steps = rng.normal(0, 1, (len(days), 8)) * (spread / np.sqrt(8))[:, None]
        path = np.exp(np.cumsum(steps, axis=1))
        close = 100.0 * np.cumprod(path[:, -1])
        start = close / path[:, -1]
        body = np.column_stack([np.ones(len(days)), path])
        out[f"S{n:02d}"] = pd.DataFrame({"Open": start, "High": start * body.max(axis=1), "Low": start * body.min(axis=1), "Close": close, "Volume": 1000.0}, index=days)
    return out


@pytest.fixture(scope="module")
def usual():
    """One invented market, prepared once."""
    return tm.market(made())[0]


def small(highs, lows, closes):
    """One stock's bars and a second one that stands still, so that a session is a session."""
    days = pd.bdate_range("2024-01-01", periods=len(closes))
    one = pd.DataFrame({"Open": closes, "High": highs, "Low": lows, "Close": closes, "Volume": 1.0}, index=days, dtype=float)
    return {"A": one, "B": one.assign(Open=10.0, High=10.0, Low=10.0, Close=10.0)}


def test_the_way_to_the_highest_and_lowest_price():
    """From the close, over the sessions after it, never below nothing; the last windows are not known."""
    m, mended = tm.market(small([100, 104, 103, 101], [100, 99, 95, 100], [100, 102, 98, 101]))
    gone = tm.excursions(m, 2)
    assert np.exp(gone["up"][0, 0]) == pytest.approx(1.04) and np.exp(gone["down"][0, 0]) == pytest.approx(100 / 95) and np.exp(gone["up"][1, 0]) == pytest.approx(103 / 102)
    assert np.isnan(gone["up"][2:, 0]).all() and gone["up"][0, 1] == 0.0 and set(mended.values()) == {0}
    assert tm.far(0.05, "up") == pytest.approx(np.log(1.05)) and tm.far(0.05, "down") == pytest.approx(-np.log(0.95))


def test_wrong_figures_and_jumps():
    """A mad high is replaced by the body of the day and counted; a split nobody worked in blanks every window it lies in; a day without a bar stands still."""
    m, mended = tm.market(small([100, 1000, 103, 101], [100, 99, 1, 100], [100, 102, 98, 101]))
    assert mended == {"wrong highs": 1, "wrong lows": 1, "jumps": 0} and m["H"].iloc[1, 0] == 102 and m["L"].iloc[2, 0] == 98
    m, mended = tm.market(small([100, 104, 52, 51], [100, 99, 49, 50], [100, 102, 50, 51]))
    assert mended["jumps"] == 1 and np.isnan(tm.excursions(m, 1)["up"][1, 0]) and np.isfinite(tm.excursions(m, 1)["up"][2, 0]) and np.isnan(tm.excursions(m, 2)["down"][:2, 0]).all()
    bars = small([100, 104, 103, 101], [100, 99, 95, 100], [100, 102, 98, 101])
    bars["C"] = bars["B"].copy()
    bars["A"] = bars["A"].drop(bars["A"].index[2])
    m, _ = tm.market(bars)
    assert m["C"]["A"].iloc[2] == 102 and m["H"]["A"].iloc[2] == 102 and m["move"]["A"].iloc[2] == 0.0


def test_the_two_simple_ways():
    """own_year counts only windows that had ended by tonight; the textbook figure by hand."""
    n = 270
    closes = 100.0 * np.exp(np.cumsum(np.where(np.arange(n) % 2, 0.01, -0.01)))
    highs = closes * np.where(np.arange(n) >= 255, 1.2, 1.0)
    m, _ = tm.market(small(highs, closes, closes))
    ways = tm.simple(m, tm.excursions(m, 1), 1)("up", 0.12)
    first = np.nonzero(np.nan_to_num(ways["own_year"][:, 0]) > 0)[0][0]
    assert first == 255 and ways["own_year"][255, 0] == pytest.approx(1 / 250)          # the session with the first high touch ended the window
    spread = m["move"]["A"].iloc[100 - 19:101].std()
    from statistics import NormalDist
    assert ways["textbook"][100, 0] == pytest.approx(2 * (1 - NormalDist().cdf(np.log(1.12) / spread)), abs=1e-3)
    assert tm.chance(np.array([1.0, 2.0, 3.0, 4.0]), np.array([0.5, 2.0, 5.0])).tolist() == [1.0, 0.75, 0.0]


def test_a_right_forecast_passes_and_the_live_table_fits(usual):
    """In a market whose size of moves wanders, the chances come true for every group, year and fifth and beat both simple ways."""
    sums, beside = tm.one_horizon(usual, 5)
    out = tm.judge(sums)
    assert out["as_often_as_said"] and out["fifths"] and out["years"] and out["better"] == [True, True] and out["PASSED"], out
    assert len(beside["live"]["up"]) == 101 and beside["live"]["up"] == sorted(beside["live"]["up"]) and beside["cases"] > 20_000 and json.dumps(out | beside)
    wrong = {k: t.assign(hit=t["hit"] * 1.3) if k in ("groups", "years", "fifths") else t for k, t in sums.items()}
    assert not tm.judge(wrong)["PASSED"]
    worse = sums | {"months": sums["months"].assign(own_year=sums["months"]["forecast"])}
    assert tm.judge(worse)["better"] == [False, True] and not tm.judge(worse)["PASSED"]
    with pytest.raises(RuntimeError, match="109 months"):
        tm.judge(sums | {"months": sums["months"].iloc[1:]})


def test_nothing_after_a_window_can_change_it(usual):
    """Other prices from 2020 on leave every month before December 2019 as it was: chances, simple ways and touches."""
    bars = made()
    cut = pd.Timestamp("2020-01-01")
    other = np.exp(np.random.default_rng(9).normal(0, 0.03, len(DAYS)))
    later = {s: b.assign(**{c: b[c].where(b.index < cut, b[c] * other) for c in ("Open", "High", "Low", "Close")}) for s, b in bars.items()}
    a, b = (tm.one_horizon(m, 20)[0]["months"] for m in (usual, tm.market(later)[0]))
    before = a.index < pd.Period("2019-12")
    pd.testing.assert_frame_equal(a[before], b[before])
    assert not a[~before].equals(b[~before])


def test_the_check_counts_no_touch(usual):
    """Sessions, months, stocks and what was put right."""
    out = tm.check(usual, {"jumps": 0})
    assert out["months"] == 110 and out["ready"] is False and out["stocks_with_a_year"]["2016"] == 12 and "hit" not in json.dumps(out) and "PASSED" not in out          # business days: 260 a year


def test_only_the_registered_days_are_asked_for():
    """Two requests a stock, none after February 2025; a young stock has one part; a later day sent anyway ends the run."""
    asked = []

    def load(last, days):
        """Keeps what is asked for."""
        def one(key):
            """Two days of bars."""
            asked.append((key, last - dt.timedelta(days=days), last))
            if key == "B" and last < tm.LAST:
                return pd.DataFrame()
            return pd.DataFrame({"Close": [1.0, 2.0]}, index=[pd.Timestamp(last) - pd.Timedelta(days=1), pd.Timestamp(last)])
        return one
    out = tm.read({"S": "A", "T": "B"}, load)
    assert {a[1:] for a in asked} == {(dt.date(2018, 7, 1), tm.LAST), (tm.START, dt.date(2018, 6, 30))} and len(out["S"]) == 4 and len(out["T"]) == 2
    def broken(last, days):
        """The provider does not answer."""
        def one(key):
            """An error."""
            raise OSError("down")
        return one
    with pytest.raises(RuntimeError, match="only 0 of 1 requests"):
        tm.read({"S": "A"}, broken)
    names = {f"S{i}": str(i) for i in range(20)}
    with pytest.raises(RuntimeError, match="only 18 of 20 requests up to 2018"):          # two missing in one period are too many, however good the other is
        tm.read(names, lambda last, days: lambda key: load(last, days)(key) if last == tm.LAST or int(key) > 1 else 1 / 0)
    with pytest.raises(RuntimeError, match="after the last allowed"):
        tm.read({"S": "A"}, lambda last, days: lambda key: pd.DataFrame({"Close": [1.0]}, index=[pd.Timestamp("2025-03-03")]))


def test_failures_are_told_by_kind(monkeypatch, caplog):
    """No address in the log; nothing starts without the settings."""
    import share_codes

    def down(*args):
        """Fails with its address."""
        raise OSError("postgresql://secret")
    monkeypatch.setattr(share_codes, "read", down)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    assert tm.main(["--check"]) == 1 and "secret" not in caplog.text and "OSError" in caplog.text
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN")
    assert tm.main(["--check"]) == 2


def test_no_look_on_incomplete_sessions(monkeypatch, capsys, caplog, usual):
    """The study refuses years that are not whole (here 260 business days a year); the check says it."""
    import share_codes
    monkeypatch.setattr(share_codes, "read", lambda *a: {})
    monkeypatch.setattr(tm, "read", lambda keys, load: {})
    monkeypatch.setattr(tm, "market", lambda bars: (usual, {"jumps": 0}))
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    assert tm.main(["--study"]) == 1 and "no look: the sessions are not complete" in caplog.text and capsys.readouterr().out == ""
    assert tm.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["ready"] is False


def test_the_rules_and_the_program_agree():
    """Numbers of the rules file, and a job by hand on main only."""
    rules = (ROOT / "PREREG25_CHANCE_OF_A_TOUCH_2026-12-28.md").read_text(encoding="utf-8")
    assert all(x in rules for x in ("1 September 2011 to 28 February 2025", "1, 2, 3, 5, 8, 12 and 20%", "within 4 points", "within 6 points", "seed 20261229, points 0.05% and 99.95%", "fewer than 1,000 cases", "at least six", "244 to 252")) and tm.DISTANCES == (0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.20)
    job = (ROOT / ".github/workflows/touch-model.yml").read_text(encoding="utf-8")
    assert "schedule" not in job and "refs/heads/main" in job and 'python touch_model.py "--$MODE"' in job


def test_the_study_judges_three_horizons(usual):
    """Each on its own, with its live table; the answer can be printed."""
    out = tm.study(usual)
    assert set(out) == {"version", "1", "5", "20"} and all(isinstance(out[h]["PASSED"], bool) and set(out[h]["live"]) == {"up", "down"} for h in ("1", "5", "20")) and json.loads(json.dumps(out))["version"] == tm.VERSION

"""PREREG19's program on invented markets: options that see a change of pace before the past does, options that are noise, and files in both of the exchange's layouts."""
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import fo_chain as fc
import option_range as om
import range_model as rm

HERE = Path(om.__file__).parent
DAY = dt.date(2019, 6, 14)
NEAR, NEXT = dt.date(2019, 6, 27), dt.date(2019, 7, 25)


def world(knows=True, stocks=12, seed=5):
    """(returns, the stocks of each month, option volatility a year). Every stock changes its pace every 15 sessions; options that know see it at once, the others name any figure."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2013-06-03", "2025-03-07")
    pace = 0.015 * np.exp(np.repeat(rng.normal(0, 0.5, (len(days) // 15 + 2, stocks)), 15, axis=0))
    step = pd.DataFrame(np.expm1(rng.normal(0, 1, (len(days), stocks)) * pace[:len(days)]), index=days, columns=[f"S{i}" for i in range(stocks)])
    ends = pd.DatetimeIndex(pd.Series(days, index=days).groupby(days.to_period("M")).last())[:-1]
    iv = pace[1:len(days) + 1] * math.sqrt(252) if knows else 0.25 * np.exp(rng.normal(0, 0.5, step.shape))
    return step, pd.DataFrame(True, index=ends, columns=step.columns), pd.DataFrame(iv, index=days, columns=step.columns).loc[:"2024-12-31"]


def rows_of(contracts, new=False):
    """The file's rows from (kind, symbol, expiry, strike, type, close, settle, traded)."""
    names, kinds = (om.NEW, {"F": "STF", "O": "STO"}) if new else (om.OLD, {"F": "FUTSTK", "O": "OPTSTK"})
    return [{names["kind"]: kinds[k], names["symbol"]: s, names["expiry"]: str(e) if new else f"{e:%d-%b-%Y}".upper(), names["strike"]: str(q), names["type"]: t, names["close"]: str(c), names["settle"]: str(z), names["traded"]: str(v)} for k, s, e, q, t, c, z, v in contracts]


def chain(symbol, expiry, vol, forward=1000.0, strikes=(960, 980, 1000, 1020, 1040), traded=5):
    """A future and its options at one volatility, the price of the settlement column wrong on purpose."""
    out = [("F", symbol, expiry, 0, "XX", forward + 3, forward, 9)]
    for call in (True, False):
        price = fc._black(forward, np.array(strikes, float), (expiry - DAY).days / 365.0, np.full(len(strikes), vol), np.array([call] * len(strikes)))
        out += [("O", symbol, expiry, k, "CE" if call else "PE", p, 1.0, traded) for k, p in zip(strikes, price)]
    return out


@pytest.mark.parametrize("new", [False, True])
def test_the_figure_of_a_day(new):
    """The volatility the prices were made with comes back in both layouts, from three strikes of the first expiry with a week left; a stock whose options did not trade has none."""
    found = om.day_figures(rows_of([*chain("AAA", NEAR, 0.32), *chain("AAA", NEXT, 0.5), *chain("BBB", NEAR, 0.2, traded=0), ("F", "CCC", NEAR, 0, "XX", 5, 5, 1)], new), DAY)
    assert [(r["symbol"], r["left"], r["strikes"]) for r in found] == [("AAA", 13, 3)] and found[0]["iv"] == pytest.approx(0.32, abs=1e-4)


def test_the_expiry_and_the_strikes():
    """A week or more left goes first; without a usable strike there the nearest expiry steps in, never one of tomorrow; strikes far from the price or with one side only do not count."""
    late = dt.date(2019, 6, 18)
    far = chain("AAA", NEAR, 0.4, strikes=(700, 1300))
    assert om.day_figures(rows_of([*chain("AAA", late, 0.6), *chain("AAA", NEAR, 0.3)]), DAY)[0]["left"] == 13
    assert om.day_figures(rows_of([*chain("AAA", late, 0.6), *far]), DAY)[0]["left"] == 4
    assert om.day_figures(rows_of([*chain("AAA", dt.date(2019, 6, 15), 0.6), *far]), DAY) == []
    assert om.day_figures(rows_of([*chain("AAA", late, 0.6, strikes=(700,)), *far, *chain("AAA", NEXT, 0.3)]), DAY)[0]["left"] == 41
    calls_only = [c for c in chain("AAA", NEAR, 0.3) if c[4] != "PE"]
    assert om.day_figures(rows_of(calls_only), DAY) == [] and om.volatility(0.0, 13, {1000.0: {"CE": 5.0, "PE": 5.0}}) is None
    assert om.volatility(1000.0, 13, {1000.0: {"CE": 0.05, "PE": 0.05}}) is None          # a price no volatility explains


def test_a_changed_file_stops_the_run():
    """A column gone, or a figure that is none: an error with the day, never a day without options."""
    rows = rows_of(chain("AAA", NEAR, 0.3))
    with pytest.raises(RuntimeError, match="2019-06-14 has no"):
        om.day_figures([{k: v for k, v in r.items() if k != "CONTRACTS"} for r in rows], DAY)
    with pytest.raises(RuntimeError, match="cannot be read"):
        om.day_figures([{**r, "CLOSE": "abc"} for r in rows], DAY)


def test_a_damaged_download_is_asked_for_again(monkeypatch, caplog):
    """Whole at the third asking: used. Never whole: the run stops. Not there: said at once."""
    answers = [RuntimeError("unreadable"), RuntimeError("unreadable"), [{"a": "1"}]]

    def file(get, old, new, day):
        """The next prepared answer."""
        found = answers.pop(0)
        if isinstance(found, RuntimeError):
            raise found
        return found
    monkeypatch.setattr(om.rh, "_file", file)
    assert om._rows(None, DAY) == [{"a": "1"}] and caplog.text.count("asked again") == 2
    answers[:] = [RuntimeError("unreadable")] * 3
    with pytest.raises(RuntimeError, match="unreadable"):
        om._rows(None, DAY)
    answers[:] = [None]
    assert om._rows(None, DAY) is None and not answers


def test_collect_goes_on_where_it_stopped(tmp_path, monkeypatch, caplog):
    """Whole quarters are kept and not asked for again; a quarter cut short is not; a session the exchange has no file for is left out by name; nothing after 2024."""
    asked, clock = [], [0.0]

    def file(get, old, new, day):
        """Ten seconds a day."""
        asked.append(day)
        clock[0] += 10.0
        return ["rows"] if day != dt.date(2012, 10, 3) else None
    monkeypatch.setattr(om.rh, "_file", file)
    monkeypatch.setattr(om, "day_figures", lambda rows, day: [{"symbol": "AAA", "iv": 0.3, "left": 20, "strikes": 3}])
    days = pd.DatetimeIndex(["2012-08-31", "2012-09-03", "2012-09-04", "2012-10-01", "2012-10-02", "2025-01-01"])
    assert om.collect(None, tmp_path, days, 0.4, lambda: clock[0]) is False and [p.name for p in tmp_path.iterdir()] == ["2012Q3.parquet"]
    asked.clear()
    assert om.collect(None, tmp_path, days, 9, lambda: clock[0]) is True and asked == [dt.date(2012, 10, 1), dt.date(2012, 10, 2)]
    assert om.collect(None, tmp_path / "x", pd.DatetimeIndex(["2012-10-02", "2012-10-03"]), 9, lambda: clock[0]) and "no F&O file for the session 2012-10-03" in caplog.text
    assert pd.read_parquet(tmp_path / "x" / "2012Q4.parquet")["day"].tolist() == [pd.Timestamp("2012-10-02")]
    with pytest.raises(RuntimeError, match="no option figure in the whole of 2012Q4"):
        om.collect(None, tmp_path / "y", pd.DatetimeIndex(["2012-10-03"]), 9, lambda: clock[0])


def test_the_company_of_the_day_gets_the_figure(tmp_path):
    """A symbol that went to another company: each day its own. A symbol no price file knows is counted, not used."""
    companies = om.mm.Companies()
    companies.day("2016-01-01", [("OLDNAME", "INE1")])
    companies.day("2017-01-02", [("NEWNAME", "INE1")])
    days = pd.to_datetime(["2016-01-01", "2017-01-02", "2017-01-02"])
    pd.DataFrame({"symbol": ["OLDNAME", "NEWNAME", "NOBODY"], "iv": [0.2, 0.3, 0.4], "left": 10, "strikes": 3, "day": days}).to_parquet(tmp_path / "2016Q1.parquet")
    iv, rows, unknown = om.table(tmp_path, companies)
    assert iv["INE1"].tolist() == [0.2, 0.3] and unknown == {"NOBODY": 1} and len(rows) == 2


def test_options_that_know_more_pass_and_noise_does_not():
    """Both ranges are right 8 times in 10; only the options that see the change of pace make it sharper, and then the days they differ most are the days ours is wrong most."""
    knows, noise = om.study(*world()), om.study(*world(knows=False))
    for h in ("1", "5"):
        out = knows[h]
        assert out["PASSED"] and out["both_against"]["ours"]["gain_pct_of_penalty"] > 2 and out["both_against"]["ours_same"]["interval"][0] > 0 and all(78 < out["inside"][w] < 82 for w in ("ours", "ours_same", "options", "both"))
        assert out["by_gap"]["1"]["ours"] > 85 and out["by_gap"]["5"]["ours"] < 75 and abs(out["by_gap"]["5"]["both"] - 80) < 4
        assert not noise[h]["PASSED"] and not noise[h]["worth"] and abs(noise[h]["both_against"]["ours"]["gain_pct_of_penalty"]) < 0.5
    assert json.dumps(knows, sort_keys=True) and set(knows["1"]["learnt"]) == set(range(2016, 2025)) and knows["1"]["stocks_a_day"] == 12


def test_ours_is_prereg17s_and_the_future_is_not_known():
    """`ours` has the very ends PREREG17's program gives. Other moves and option figures from 2018 on change nothing before."""
    step, inside, iv = world(stocks=8)
    move, now = om._ready(step, inside)
    rows, learnt = om.cases(move, now, iv, 5)
    old, old_learnt, _ = rm.cases(move, now, 5)
    old = old[old["day"] <= om.LAST].reset_index(drop=True)
    assert np.allclose(rows["ours_low"], old["low"]) and np.allclose(rows["ours_high"], old["high"]) and learnt[2020]["ours"] == old_learnt[2020]
    move2, iv2 = move.copy(), iv.copy()
    move2.loc["2018-01-01":] *= 3.0
    iv2.loc["2018-01-01":] *= 2.0
    rows2, learnt2 = om.cases(move2, now, iv2, 5)
    before = rows["day"] < "2018-01-01"
    ends = [c for c in rows if c.endswith(("low", "high"))]
    assert rows.loc[before, ends].equals(rows2.loc[before, ends]) and learnt[2018] == learnt2[2018] and learnt[2019]["both"] != learnt2[2019]["both"]


def test_a_stock_without_an_option_figure_is_left_out_for_all():
    """The same cases for every range."""
    step, inside, iv = world(stocks=8)
    iv["S0"] = np.nan
    move, now = om._ready(step, inside)
    rows, _ = om.cases(move, now, iv, 1)
    assert rows.groupby("day").size().max() == 7 and rows.notna().all().all()


def test_the_command(tmp_path, monkeypatch, capsys):
    """`--check` gives counts and says when the data is not enough; the look is refused then; a run out of time says so."""
    step, inside, iv = world(stocks=8)
    long = iv.stack().rename("iv").reset_index().set_axis(["day", "symbol", "iv"], axis=1).assign(left=10, strikes=3)
    long.to_parquet(tmp_path / "all.parquet")
    companies = om.mm.Companies()
    companies.day("2013-01-01", [(s, s) for s in step])
    monkeypatch.setattr(om.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(om.mm, "ready", lambda get, folder: (companies, {}, step, inside, {}))
    assert om.main(["--check", "--folder", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ready"] is False and out["stocks_usual_day"]["2016"] == 8 and out["days_left"] == {"10": len(long)} and not {"inside", "PASSED"} & set(out)
    assert om.main(["--study", "--folder", str(tmp_path)]) == 1
    many = pd.concat([iv] * 13, axis=1).set_axis([f"S{i}" for i in range(104)], axis=1)
    many.loc["2014-03-03"] = np.nan          # a day without any before the judged years does not stop the look
    wide, members = pd.concat([step] * 13, axis=1).set_axis(many.columns, axis=1), pd.DataFrame(True, index=inside.index, columns=many.columns)
    seen = om.check(wide, members, many, long, {})
    assert seen["ready"] is True and seen["sessions_without_any"][-1] == "2014-03-03"
    many.loc["2017-01-02":"2017-02-28"] = np.nan          # more than one in a hundred of the judged ones does
    assert om.check(wide, members, many, long, {})["ready"] is False
    monkeypatch.setattr(om.mm, "tables", lambda folder: (companies, {"close": step}))
    monkeypatch.setattr(om, "collect", lambda *a: False)
    assert om.main(["--collect", "1", "--folder", str(tmp_path)]) == om.TIME_UP


def test_the_registered_rules_match_the_code():
    """The document names the numbers the code uses; the job has no secret, no schedule, and looks only when told to."""
    text = (HERE / "PREREG19_OPTIONS_IN_THE_RANGE_2026-12-27.md").read_text(encoding="utf-8")
    assert all(x in text for x in ("3 September 2012 to 31 December 2024", "(108 months)", "at least 7 calendar days left", "at least 2 days left", "within 5% of the forward, the 3 nearest", "Below 5% or above 300%", str(om.SEED), "0.4% and 99.6%", "at least 1% below", "at most 1% of the sessions from 2016", "to June 2020, from July 2020", "77% to 83%", "7 of the 9 years"))
    assert (om.USUAL_LEFT, om.LEAST_LEFT, om.NEAR, om.STRIKES, om.SANE, om.MONTHS, om.WORTH, om.FILES[1], rm.BLOCKS, rm.POINTS) == (7, 2, 0.05, 3, (0.05, 3.0), 108, 1.0, dt.date(2024, 12, 31), (3, 6, 12), (0.4, 99.6))
    job = (HERE / ".github/workflows/option-range.yml").read_text(encoding="utf-8")
    assert "secrets." not in job and "schedule:" not in job and "refs/heads/main" in job

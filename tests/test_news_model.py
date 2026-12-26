"""PREREG13 on invented announcements: collecting, the 15:00 line, names taken out, the list of words, no look ahead, a planted word found, noise not."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import month_model as mm
import news_model as nm
import results_hold as rh
from tests.test_month_model import market, ready, shrink

RULES = Path(nm.__file__).with_name("PREREG13_NEWS_WORDS_2026-12-25.md")


@pytest.fixture
def small(monkeypatch):
    """The month model's small market."""
    shrink(monkeypatch)


def record(day, symbol="S001", desc="Updates", text="has informed the Exchange", **more):
    """One announcement as the exchange lists it."""
    return {"symbol": symbol, "sm_isin": f"INE{symbol}", "sm_name": "Acme Steel Limited", "an_dt": day, "desc": desc, "attchmntText": text} | more


def test_collect(tmp_path, monkeypatch):
    """A file a quarter, cut to the period, doubles once, not asked twice; too many without a time end the run and leave no file."""
    asked = []
    monkeypatch.setattr(rh, "_ask", lambda get, path, a, b: asked.append((a, b)) or [record(f"{a:%d-%b-%Y} 10:00:00"), record(f"{a:%d-%b-%Y} 10:00:00")])
    nm.collect(None, tmp_path, dt.date(2012, 6, 20), dt.date(2012, 7, 10))
    assert [p.name for p in sorted(tmp_path.glob("*"))] == ["2012Q2.parquet", "2012Q3.parquet"] and asked[0][0] == dt.date(2012, 6, 20) and asked[-1][1] == dt.date(2012, 7, 10)
    rows = pd.read_parquet(tmp_path / "2012Q3.parquet")
    assert len(rows) == 1 and rows.loc[0, "text"] == "Updates has informed the Exchange" and rows["at"].iloc[0] == pd.Timestamp("2012-07-01 10:00")
    asked.clear()
    nm.collect(None, tmp_path, dt.date(2012, 6, 20), dt.date(2012, 7, 10))
    assert not asked
    monkeypatch.setattr(rh, "_ask", lambda *a: [record("-")])
    with pytest.raises(RuntimeError, match="without a readable time"):
        nm.collect(None, tmp_path / "b", dt.date(2012, 6, 20), dt.date(2012, 6, 22))
    assert not list((tmp_path / "b").glob("*.parquet"))


def test_no_piece_is_a_lonely_sunday(tmp_path, monkeypatch):
    """Every day of the quarter once, never fewer than 7 days at a time (30 September 2012 was a Sunday on its own)."""
    asked = []
    monkeypatch.setattr(rh, "_ask", lambda get, path, a, b: asked.append((a, b)) or [record(f"{a:%d-%b-%Y} 10:00:00")])
    nm.collect(None, tmp_path, dt.date(2012, 7, 1), dt.date(2012, 9, 30))
    assert all((b - a).days in (6, 7) for a, b in asked) and [a for a, _ in asked[1:]] == [b + dt.timedelta(days=1) for _, b in asked[:-1]]
    assert asked[0][0] == dt.date(2012, 7, 1) and asked[-1][1] == dt.date(2012, 9, 30)


def test_said_until_three_o_clock(tmp_path, monkeypatch):
    """15:00 of the ranking day counts, a second later belongs to the next one; the company's name and symbol are no news; unknown companies and those never among the stocks are left out."""
    days = pd.DatetimeIndex(["2020-01-31", "2020-02-28"])
    inside = pd.DataFrame([[True, False], [True, False]], index=days, columns=["INES001", "INES002"])
    companies = mm.Companies()
    companies.day("2020-01-01", [("S001", "INES001"), ("S002", "INES002")])
    rows = [("S001", "INES001", "Acme Steel Limited", pd.Timestamp("2020-01-31 15:00:00"), "Acme wins ORDER order, 25 crore"), ("S001", "INES001", "Acme Steel Limited", pd.Timestamp("2020-01-31 15:00:01"), "fraud"),
            ("S001", "INES001", "Acme Steel Limited", pd.Timestamp("2020-03-02 10:00:00"), "late"), ("S002", "INES002", "B", pd.Timestamp("2020-01-15 10:00"), "never"), ("ZZZ", "INEZ", "Z", pd.Timestamp("2020-01-15 10:00"), "unknown")]
    pd.DataFrame(rows, columns=["symbol", "isin", "name", "at", "text"]).to_parquet(tmp_path / "2020Q1.parquet")
    monkeypatch.setattr(nm, "NEWS", (dt.date(2020, 1, 1), dt.date(2020, 4, 1)))
    with pytest.raises(RuntimeError, match="2020Q2 were never read"):
        nm.said(tmp_path, companies, inside)
    monkeypatch.setattr(nm, "NEWS", (dt.date(2020, 1, 1), dt.date(2020, 3, 31)))
    month, facts = nm.said(tmp_path, companies, inside)
    assert month == [{"INES001": {"wins", "order", "crore"}}, {"INES001": {"fraud"}}] and facts == {"announcements": {"2020": 5}, "of_no_known_company": 1}
    assert nm.windows(month, list(inside.columns), inside.to_numpy()) == [{0: {"wins", "order", "crore"}}, {0: {"wins", "order", "crore", "fraud"}}]


def test_three_windows_and_no_more():
    """A word is forgotten after the third ranking day."""
    month = [{"A": frozenset({w})} for w in ("one", "two", "three", "four")]
    assert nm.windows(month, ["A"], np.ones((4, 1), bool))[3] == {0: {"two", "three", "four"}}


def test_vocabulary(monkeypatch):
    """Common enough in all and in enough months; the commonest first; no more than WORDS."""
    monkeypatch.setattr(nm, "SEEN", 4)
    monkeypatch.setattr(nm, "IN_MONTHS", 2)
    texts = [{i: frozenset({"often", "once"} if i < 4 else {"often", "both"}) for i in range(6)}, {0: frozenset({"often", "both"}), 1: frozenset({"both"})}]
    assert nm.vocabulary(texts) == {"often": 0, "both": 1}
    monkeypatch.setattr(nm, "WORDS", 1)
    assert nm.vocabulary(texts) == {"often": 0}


def test_table():
    """Said or not, less the month's mean; a word not on the list is nothing."""
    assert nm.table({3: frozenset({"up", "odd"}), 7: frozenset()}, {"up": 0, "down": 1}).tolist() == [[0.5, 0.0], [-0.5, 0.0]]
    assert nm.table({3: frozenset()}, {"up": 0}).tolist() == [[0.0]]


def spoken(t, inside, planted, seed=3):
    """Random words for each stock and month; `planted`: "good" is said more often of the stocks that will do well."""
    rng, words = np.random.default_rng(seed), np.array([f"word{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(60)])
    after = mm.month_returns(rh.returns(t["close"], {}), t["open"], t["close"], inside).reindex(inside.index)
    better = after.gt(after.median(axis=1), axis=0).to_numpy()
    out = []
    for m in range(len(inside)):
        draw, luck = rng.random((inside.shape[1], len(words))) < 0.2, rng.random(inside.shape[1])
        out.append({c: frozenset(words[draw[i]]) | ({"good"} if luck[i] < (0.45 if planted and better[m, i] else 0.1) else set()) for i, c in enumerate(inside.columns)})
    return out


def test_a_planted_word_is_found_and_noise_is_not(small, monkeypatch):
    """The word that comes before good months is the best word and the look says CANDIDATE; random words give NOT SHOWN."""
    monkeypatch.setattr(nm, "WINDOWS", 1)
    t = market()
    step, inside = ready(t)
    found = {p: nm.study(step, t, inside, spoken(t, inside, p)) for p in (True, False)}
    assert found[True]["look"]["status"] == "CANDIDATE" and found[True]["described"]["best_words"][0] == "good" and found[True]["look"]["months"] == 110
    assert found[False]["look"]["status"] == "NOT SHOWN" and abs(found[False]["described"]["order"]) < 0.03
    json.dumps(found)


def test_the_future_changes_no_ranking(small):
    """Other prices and other words after a ranking day: the scores up to that day stay the same."""
    t = market(end="2018-03-07")
    step, inside = ready(t)
    after, month = mm.month_returns(step, t["open"], t["close"], inside), spoken(t, inside, True)
    cut = len(inside) - 4
    late = after.copy()
    late.iloc[cut - 1:] = np.random.default_rng(5).normal(0, 0.1, late.iloc[cut - 1:].shape)          # the month sold after the ranking day `cut` and all later ones
    changed = month[:cut + 1] + [{c: frozenset({"else"}) for c in inside.columns}] * (len(month) - cut - 1)
    texts = [nm.windows(m, list(inside.columns), inside.to_numpy()) for m in (month, changed)]
    one, two = nm.scores(texts[0], after, inside)[0], nm.scores(texts[1], late, inside)[0]
    assert one.iloc[:cut + 1].notna().any().any() and not one.iloc[-1].equals(two.iloc[-1])
    pd.testing.assert_frame_equal(one.iloc[:cut + 1], two.iloc[:cut + 1])


def test_the_check_shows_no_result(small):
    """Counts and words only."""
    t = market(end="2016-03-07")
    _, inside = ready(t)
    out = nm.check(inside, spoken(t, inside, False), {"announcements": {}})
    assert not {"look", "described"} & set(out) and out["words_kept"] == 61 and out["stocks_with_words"]["2014"] == 1.0
    json.dumps(out)


def test_the_rules_say_what_the_code_does():
    """Every number of the rules file is the code's."""
    words = RULES.read_text(encoding="utf-8")
    for text in (f"The {nm.WORDS:,} commonest", f"at least {nm.SEEN} stocks", f"at least {nm.IN_MONTHS} months", f"Penalty {nm.PENALTY}", f"seed {nm.SEED}", f"first {nm.TEXT:,} letters", "up to 15:00", "third ranking day", "1 April 2012 to 31 January 2025", f"{mm.MONTHS} months"):
        assert text in words, text


def test_the_command_line(monkeypatch, tmp_path, capsys):
    """--study prints one line of JSON; a fault ends it with 1."""
    import exchange_probe as ep
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(nm.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(mm, "ready", lambda get, folder: (None, {}, None, None, {}))
    monkeypatch.setattr(nm, "said", lambda *a: ([], {"n": 1}))
    monkeypatch.setattr(nm, "study", lambda *a: {"look": 1})
    monkeypatch.setattr(nm, "check", lambda inside, month, facts: facts)
    assert nm.main(["--study", "--folder", str(tmp_path)]) == 0 and json.loads(capsys.readouterr().out) == {"look": 1}
    assert nm.main(["--check"]) == 0 and json.loads(capsys.readouterr().out) == {"n": 1}
    monkeypatch.setattr(nm, "collect", lambda *a: (_ for _ in ()).throw(RuntimeError("no list")))
    assert nm.main(["--collect"]) == 1

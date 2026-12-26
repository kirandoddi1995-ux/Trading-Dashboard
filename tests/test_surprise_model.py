"""PREREG14 on invented filings: the layouts, one basis, the first version, the unit, who told what when, nothing before it was told, a planted signal, and the run that breaks off."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import month_model as mm
import surprise_model as sm
from tests.test_month_model import market, shrink

RULES = Path(sm.__file__).with_name("PREREG14_PROFIT_SURPRISE_2026-12-25.md")
Q = pd.Period


def page(*rows):
    """An old result page: the script and the comments must not be read as text."""
    body = "".join(f"<tr><td>{a}</td><td></td><td>{b}</td></tr>" for a, b in rows)
    return f"<html><script>Net Profit / (Loss) for the period | 9 |</script><!-- Net Profit / (Loss) for the period | 8 | --><table>{body}</table></html>".encode()


@pytest.mark.parametrize("rows,profit", [
    ((("Net Profit(+)/Loss(-) from Ordinary Activities after tax", "7.00"), ("Net Profit (+) / Loss (-) for the period", "-2,710.41"), ("Consolidated Net Profit (+) / Loss (-) for the period", "-2,700.00")), -2700.0),
    ((("Net Profit (+) / Loss (-) for the period", "1458.00"), ("Consolidated Net Profit (+) / Loss (-) for the period", ""), ("Face Value (in Rs.)", "2.00")), 1458.0),
    ((("Net Profit (+) / Loss (-) for the period", "1458.00"), ("Consolidated Net Profit (+) / Loss (-) for the period", "-"), ("Face Value (in Rs.)", "2.00")), 1458.0),
    ((("Net Profit / (Loss) for the period", "11112.00"), ("Net Profit / (Loss) after taxes, minority interest and share of profit / (loss) of associates", "12777")), 12777.0),
    ((("Net Profit / (Loss) for the period", "9568.00"), ("Consolidated Net Profit/Loss for the period", "9074.00")), 9074.0)])
def test_the_old_pages(rows, profit):
    """After minority interest where that line holds a figure, otherwise the profit of the period."""
    assert sm.from_page(page(*rows))["profit"] == profit


def test_the_shares_of_a_page_and_no_profit():
    """Earnings per share, face value and capital beside the profit; a page without one is no filing."""
    assert sm.from_page(page(("Net Profit / (Loss) for the period", "529.73"), ("Face Value (in Rs.)", "10.00"), ("Paid-up equity share capital", "2319.90"), ("Earnings per share", ""), ("(a) Basic", "2.28"))) == {"profit": 529.73, "eps": 2.28, "face": 10.0, "paid": 2319.9}
    assert sm.from_page(page(("Net Sales", "5"))) is None and sm.from_page(b"\xff") is None


def answer(**fields):
    """The exchange's detail answer."""
    return json.dumps({"resultsData2": fields}).encode()


def test_the_detail_answer():
    """After minority interest first; a profit of nothing is a profit; no data, a list or broken text is none."""
    assert sm.from_answer(answer(re_con_pro_loss="429856", re_net_profit="439595", re_basic_eps="62.84", re_face_val="10", re_pdup="68403")) == {"profit": 429856.0, "eps": 62.84, "face": 10.0, "paid": 68403.0}
    assert sm.from_answer(answer(re_net_profit="0"))["profit"] == 0.0 and sm.from_answer(answer(re_net_profit=None)) is None
    assert all(sm.from_answer(b) is None for b in (b'{"data":[],"msg":"no data found"}', b"[]", b"null", b"<html>"))


def record(symbol="AAA", quarter="2016Q2", basis="Consolidated", at="10-Aug-2016 12:00:00", **more):
    """One line of the exchange's list."""
    q = Q(quarter)
    return {"symbol": symbol, "isin": None, "broadCastDate": at, "fromDate": f"{q.start_time:%d-%b-%Y}", "toDate": f"{q.end_time:%d-%b-%Y}", "consolidated": basis, "cumulative": "Non-cumulative", "params": "a b", "seqNumber": "1", "industry": "-", "oldNewFlag": "N", "indAs": "Ind-AS", "format": "New",
            "resultDetailedDataLink": "https://nsearchives.nseindia.com/archives/financial_results/x.html", **more}


def test_one_quarters_own_figures_only():
    """Six months, a running total, an unknown day and a quarter that ends in mid-month are left out."""
    good = sm.one_quarter(record())
    assert good["quarter"] == Q("2016Q2") and good["basis"] == "group" and good["day"] == "2016-08-10" and sm.one_quarter(record(basis="Non-Consolidated"))["basis"] == "alone"
    assert all(sm.one_quarter(record(**bad)) is None for bad in ({"fromDate": "01-Jan-2016"}, {"cumulative": "Cumulative"}, {"broadCastDate": "-"}, {"fromDate": "15-Mar-2016", "toDate": "14-Jun-2016"}, {"cumulative": None}))


def test_where_a_filing_is_read():
    """The detail answer first and the page after it; the other way round for the oldest; a refusal ends the run; a page elsewhere is never opened."""
    asked = []

    def get(url):
        """Answers with data only on the page."""
        asked.append("page" if "archives" in url else "answer")
        return (200, page(("Net Profit / (Loss) for the period", "5"))) if "archives" in url else (200, b"[]")
    assert sm.read_filing(get, sm.one_quarter(record()))["source"] == "page" and asked == ["answer", "page"]
    asked.clear()
    assert sm.read_filing(get, sm.one_quarter(record(quarter="2012Q1", at="10-May-2012 12:00:00")))["profit"] == 5.0 and asked == ["page"]
    asked.clear()
    assert sm.read_filing(get, sm.one_quarter(record(resultDetailedDataLink="https://example.com/x.html"))) is None and asked == ["answer"]
    assert sm.read_filing(lambda u: (404, b""), sm.one_quarter(record())) is None
    with pytest.raises(RuntimeError, match="AAA was not read"):
        sm.read_filing(lambda u: (503, b""), sm.one_quarter(record()))


class Names:
    """Symbols that are their own companies."""

    def find(self, r):
        """Every symbol but the unknown one."""
        return None if r["symbol"] == "NOBODY" else r["symbol"]


INSIDE = pd.DataFrame({"AAA": [True, True], "BBB": [False, False]}, index=pd.to_datetime(["2016-08-31", "2016-09-30"]))


def test_what_must_be_read():
    """Only stocks of a month, only quarters a ranking reaches, the first version first; the company alone only where two group figures cannot be compared."""
    rows = [sm.one_quarter(r) for r in (
        record(at="20-Aug-2016 12:00:00"), record(at="10-Aug-2016 12:00:00"), record(quarter="2015Q2", at="10-Aug-2015 12:00:00"), record(quarter="2014Q2", basis="Non-Consolidated", at="10-Aug-2014 12:00:00"),
        *(record(quarter=q, basis="Non-Consolidated", at=f"11-Aug-{q[:4]} 12:00:00") for q in ("2016Q2", "2015Q2")), record("BBB"), record("NOBODY"), record(quarter="2011Q2", at="10-Aug-2011 12:00:00"))]
    found = sm.wanted(rows, Names(), INSIDE)
    assert set(found) == {Q("2016Q2"), Q("2015Q2"), Q("2014Q2")} and set(found[Q("2016Q2")]) == {("AAA", "group")}          # 2016 against 2015: both groups
    assert set(found[Q("2015Q2")]) == {("AAA", "group"), ("AAA", "alone")} and set(found[Q("2014Q2")]) == {("AAA", "alone")}          # 2015 against 2014: the company alone
    assert [r["at"].day for r in found[Q("2016Q2")]["AAA", "group"]] == [10, 20]


def test_the_reading_goes_on_where_it_stopped(tmp_path, monkeypatch):
    """The list is asked for once, an empty fortnight is counted and a refusal is not taken for one; a quarter is there whole or not at all; the first version without a profit gives way to the next."""
    monkeypatch.setattr(sm, "FILED", (dt.date(2016, 8, 1), dt.date(2016, 8, 28)))
    asked = []

    def get(url):
        """Two filings of the June quarter in the first fortnight."""
        asked.append(url)
        if sm.LIST in url:
            return 200, json.dumps([record(seqNumber="1"), record(seqNumber="2", at="11-Aug-2016 12:00:00"), record(quarter="2016Q1", at="02-Aug-2016 12:00:00")] if "01-08-2016" in url else []).encode()
        return 200, answer(re_net_profit="7") if "seq_id=2" in url or "2016" not in url and "Q1" in url else b"[]"
    ticks = iter([0.0, 1.0, 61.0])
    assert sm.collect(get, tmp_path, Names(), INSIDE, 1, clock=lambda: next(ticks)) is False
    assert [p.name for p in tmp_path.glob("*.parquet")] == ["2016Q1.parquet"] and pd.read_parquet(tmp_path / "2016Q1.parquet")["profit"].isna().all()
    before = sum(sm.LIST in u for u in asked)
    assert sm.collect(get, tmp_path, Names(), INSIDE, 1, clock=lambda: 0.0) is True and sum(sm.LIST in u for u in asked) == before
    row = pd.read_parquet(tmp_path / "2016Q2.parquet").iloc[0]
    assert row["profit"] == 7.0 and row["source"] == "answer" and row["basis"] == "group"
    with pytest.raises(RuntimeError, match="were not read"):
        sm.listed(lambda u: (403, b""), tmp_path / "..")


def stored(folder, rows):
    """Quarter files from (company, quarter, basis, profit, eps)."""
    frame = pd.DataFrame([{"company": c, "quarter": q, "basis": b, "profit": p, "eps": e, "face": 10.0, "paid": 100.0, "source": "answer"} for c, q, b, p, e in rows])
    for q, part in frame.groupby("quarter"):
        part[sm.COLUMNS].to_parquet(folder / f"{q}.parquet")


def test_a_wrong_unit_is_left_out(tmp_path):
    """Rupees for lakhs: contradicted by its own earnings per share and by the other quarters. A real jump, a small profit and a wrong share capital stay."""
    quarters = [str(q) for q in pd.period_range("2014Q1", "2015Q4", freq="Q")]
    rows = [("A", q, "alone", 100.0, 10.0) for q in quarters[:-1]] + [("A", "2015Q4", "alone", 1e7, 10.0)]
    rows += [("B", q, "alone", 100.0, 10.0) for q in quarters[:-1]] + [("B", "2015Q4", "alone", 5000.0, 500.0)]
    rows += [("C", q, "alone", 100.0, 100.0) for q in quarters[:-1]] + [("C", "2015Q4", "alone", 0.0, 0.0)]
    stored(tmp_path, rows)
    table, facts = sm.profits(tmp_path)
    last = table["alone"].loc["2015Q4"]
    assert np.isnan(last["A"]) and last["B"] == 5000.0 and last["C"] == 0.0 and facts["wrong_unit"] == 1 and facts["against_shares_only"] == 7 and facts["filings"]["2015"] == [12, 11]
    with pytest.raises(RuntimeError, match="no profits"):
        sm.profits(tmp_path / "none")


def frames(group, alone):
    """Both tables for one company from {quarter: profit}."""
    return {name: pd.DataFrame({"A": pd.Series({Q(k): float(v) for k, v in x.items()})}).reindex(sm.QUARTERS) for name, x in (("group", group), ("alone", alone))}


def test_the_surprise_by_hand():
    """The difference to a year before over the spread of the eight before it; four must be known; never group against alone."""
    first = pd.period_range("2012Q1", "2016Q2", freq="Q")
    profit = dict(zip(map(str, first), [10, 20, 30, 40, 11, 23, 32, 44, 13, 26, 37, 46, 14, 30, 39, 50, 20, 60]))
    d = np.array([1, 3, 2, 4, 2, 3, 5, 2, 1, 4, 2, 4, 6, 30], float)
    found = sm.surprises(frames({}, profit))["A"]
    assert found["2016Q2"] == pytest.approx(30 / d[5:13].std(ddof=1)) and found["2014Q1"] == pytest.approx(d[4] / d[:4].std(ddof=1)) and np.isnan(found["2013Q4"])
    mixed = sm.surprises(frames({"2016Q2": 900.0}, profit))["A"]          # a group figure without one a year before: the company alone for both
    assert mixed["2016Q2"] == found["2016Q2"]
    both = sm.surprises(frames({"2016Q2": 900.0, "2015Q2": 100.0}, profit))["A"]
    assert both["2016Q2"] == pytest.approx(800 / d[5:13].std(ddof=1))
    assert sm.surprises(frames({}, {str(q): 5 for q in first}))["A"].isna().all()          # never any swing: no scale


def test_which_quarter_a_meeting_told():
    """In turn; a March quarter told in July is not taken for June, and June keeps its own day in August. A meeting too late for a quarter goes to the next one."""
    at = lambda *x: dt.datetime(*x, tzinfo=dt.UTC)
    told = sm.when_told({"A": [at(2020, 8, 10, 16), at(2020, 7, 5, 12), at(2020, 2, 10, 12)], "B": [at(2016, 1, 14, 9), at(2015, 10, 12, 9), at(2016, 6, 1, 9)]})
    assert told["A"] == {Q("2019Q4"): dt.datetime(2020, 2, 10, 12), Q("2020Q1"): dt.datetime(2020, 7, 5, 12), Q("2020Q2"): dt.datetime(2020, 8, 10, 16)}
    assert told["B"] == {Q("2015Q2"): dt.datetime(2015, 10, 12, 9), Q("2015Q3"): dt.datetime(2016, 1, 14, 9), Q("2016Q1"): dt.datetime(2016, 6, 1, 9)}          # one meeting is missing: later, never earlier


def test_nothing_before_it_was_told():
    """Told at 15:00 of the ranking day counts, a minute later not; after 63 sessions it is forgotten."""
    sessions = pd.bdate_range("2016-01-01", "2016-12-30")
    days = pd.DatetimeIndex(["2016-07-29", "2016-08-31", "2016-10-31", "2016-11-30"])
    inside = pd.DataFrame(True, index=days, columns=["A"])
    surprise = pd.DataFrame({"A": {Q("2016Q1"): 1.0, Q("2016Q2"): 2.0}})
    told = {"A": {Q("2016Q1"): dt.datetime(2016, 5, 20, 12), Q("2016Q2"): dt.datetime(2016, 7, 29, 15)}}
    now = sm.known(surprise, told, sessions, inside)["A"]
    assert now.iloc[:2].tolist() == [2.0, 2.0] and now.iloc[2:].isna().all()
    told["A"][Q("2016Q2")] = dt.datetime(2016, 7, 29, 15, 1)
    assert sm.known(surprise, told, sessions, inside)["A"].iloc[:2].tolist() == [1.0, 2.0]


def test_a_planted_signal_and_the_unknown_in_the_middle(monkeypatch):
    """When the surprise is next month's return, the look finds it; without any known surprise there is no lead worth the cost. Check gives no result."""
    shrink(monkeypatch)
    t = market()
    step = sm.rh.returns(t["close"], {})
    inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index))
    after = mm.month_returns(step, t["open"], t["close"], inside)
    span = after.index[after.notna().any(axis=1) & inside.reindex(after.index).any(axis=1)]
    monkeypatch.setattr(mm, "span", lambda a: span)
    good = sm.study(step, t, inside, after.reindex(inside.index).where(inside))
    none = sm.study(step, t, inside, pd.DataFrame(np.nan, index=inside.index, columns=inside.columns))
    assert good["look"]["after_cost"] > 1.0 and good["look"]["status"] == "CANDIDATE" and none["look"]["status"] == "NOT SHOWN" and none["described"]["known"] == 0.0 and good["described"]["known"] > 0.9


def test_the_check_wants_sixty_percent(monkeypatch):
    """Known shares by year; one year under 60% is said."""
    monkeypatch.setattr(mm, "FIRST", pd.Timestamp("2016-01-01"))
    days = pd.DatetimeIndex(["2016-06-30", "2017-06-30"])
    inside = pd.DataFrame(True, index=days, columns=list("ABCDE"))
    found = pd.DataFrame(1.0, index=days, columns=list("ABCDE"))
    found.iloc[1, :3] = np.nan
    out = sm.check(inside, found, {"A": {Q("2016Q1"): dt.datetime(2016, 5, 20)}}, {"filings": {}})
    assert out["known"] == {"2016": 1.0, "2017": 0.4} and out["enough"] is False and out["days_until_told"] == [50.0, 50.0, 50.0] and not {"look", "after_cost"} & set(out)


def test_the_command_line(monkeypatch, tmp_path, capsys):
    """Time up is 3; a quarter not read yet, or too little known, ends before the look; otherwise one line."""
    sessions = pd.bdate_range("2016-01-01", "2016-12-30")
    monkeypatch.setattr(sm.ep, "make_opener", lambda: None)
    monkeypatch.setattr(sm.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(sm.mm, "ready", lambda get, prices: (Names(), {"close": pd.DataFrame(index=sessions)}, None, INSIDE, {}))
    monkeypatch.setattr(sm, "collect", lambda *a: a[-1] > 5)
    assert sm.main(["--collect", "1", "--folder", str(tmp_path)]) == 3 and sm.main(["--collect", "9"]) == 0
    monkeypatch.setattr(sm, "listed", lambda get, folder: [sm.one_quarter(record())])
    assert sm.main(["--study", "--folder", str(tmp_path)]) == 1
    stored(tmp_path, [("AAA", "2016Q2", "group", 5.0, 0.5)])
    monkeypatch.setattr(sm.rh, "read_lists", lambda *a: ([{"bm_date": "10-Aug-2016", "bm_symbol": "AAA"}, {"bm_date": "-", "bm_symbol": "AAA"}], [{"an_dt": "10-Aug-2016 12:00:00", "symbol": "AAA"}], []))
    seen = []
    monkeypatch.setattr(sm, "check", lambda inside, found, told, facts: seen.append(told) or {"enough": len(seen) != 2, "known": {}})
    monkeypatch.setattr(sm, "study", lambda *a: {"look": 1})
    assert sm.main(["--check", "--folder", str(tmp_path)]) == 0 and seen[0] == {"AAA": {Q("2016Q2"): dt.datetime(2016, 8, 10, 12)}}
    assert sm.main(["--study", "--folder", str(tmp_path)]) == 1 and sm.main(["--study", "--folder", str(tmp_path)]) == 0 and '"look": 1' in capsys.readouterr().out


def test_the_numbers_are_those_of_the_rules():
    """The rules file and the workflow say what the code does."""
    words = RULES.read_text(encoding="utf-8")
    assert all(x in words for x in ("8 quarters before, at least 4", "Older than 63 sessions", "up to 15:00", "seed 20261229", "Under 60% in any year", "at most 125 days", "more than 5 times", "more than 10 times"))
    assert (sm.BEFORE, sm.LEAST, sm.OLD, sm.TOLD_BY, sm.SEED, sm.LATE, sm.UNIT, sm.FAR) == (8, 4, 63, dt.time(15), 20261229, 125, 5.0, 10.0)
    text = (RULES.parent / ".github/workflows/surprise-model.yml").read_text(encoding="utf-8")
    assert "schedule:\n" not in text and "secrets." not in text and "refs/heads/main" in text and text.index("--collect 300") < text.index("cache/save") < text.index('"--$MODE"')

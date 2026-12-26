"""One stock on one page: every figure worked out by hand on invented tables (no network, no database)."""
import ast
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import holding_notes as hn
import one_company as oc

ROOT = Path(__file__).resolve().parents[1]
MEMBERS = {**{s: {"industry": "Chemicals"} for s in "ABCDEFGHI"}, "X": {"industry": "Power"}, "BNK": {"industry": "Financial Services"}}


def table(**roe):
    """Yearly figures of some companies; every other figure is blank."""
    return pd.DataFrame({"roe": roe, "fy_end": "2026-03-31"}).assign(roce=np.nan, net_margin=np.nan, debt_to_equity=np.nan, pe=np.nan, pb=np.nan)


BANKS = pd.DataFrame({"kind": ["bank", "bank", "lender"], "return on assets %": [1.2, 0.5, 3.0], "return on equity %": [14.0, 5.0, 11.0], "bad loans % (net)": [0.4, 1.0, 2.0], "bad loans covered %": [75.0, 60.0, None],
                      "core capital %": [7.9, 13.0, 20.0], "profit growth %": [5.0, 0.0, -3.0], "P/E": [10.0, 8.0, 20.0], "P/B": [1.0, 0.7, 3.0]}, index=["BNK", "BN2", "LEN"])


def bars(closes, end="2026-12-24", **column):
    """Business days ending on `end`; high and low one above and below."""
    close = pd.Series(closes, dtype=float)
    out = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000.0}).assign(**column)
    return out.set_index(pd.bdate_range(end=end, periods=len(close)))


def test_a_company_is_compared_with_its_own_kind_only():
    """A maker with its industry, a bank with banks, a lender with lenders; without yearly figures nothing."""
    yearly = table(A=1.0, B=2.0, X=9.0)
    group, figures, words = oc.group_of("A", yearly, BANKS, MEMBERS)
    assert list(group.index) == ["A", "B"] and words == "Chemicals" and figures is oc.FIGURES
    group, figures, words = oc.group_of("BNK", yearly, BANKS, MEMBERS)
    assert list(group.index) == ["BNK", "BN2"] and words == "banks" and figures is oc.BANK_FIGURES
    assert list(oc.group_of("LEN", yearly, BANKS, MEMBERS)[0].index) == ["LEN"]
    assert oc.group_of("C", yearly, BANKS, MEMBERS)[0].empty and list(oc.group_of("Z", table(Z=1.0, Y=1.0), BANKS, MEMBERS)[0].index) == ["Z"]          # no industry known: never compared with other unknowns


def test_a_middle_needs_five_companies_with_the_figure():
    """1 to 5: the middle is 3. Four of them, or a fifth that is blank or infinite: none."""
    assert oc.middles(table(A=1, B=2, C=3, D=4, E=5), oc.FIGURES)["roe"] == 3.0
    for fifth in (np.nan, np.inf):
        assert oc.middles(table(A=1, B=2, C=3, D=4, E=fifth), oc.FIGURES)["roe"] is None
    assert oc.middles(table(A=1, B=2, C=3, D=4, E=5), oc.FIGURES)["pe"] is None and oc.middles(pd.DataFrame(), oc.FIGURES)["roe"] is None


def sales(**crore):
    """The newest quarter of some companies."""
    return pd.DataFrame({"revenue": crore, "revenue vs year ago %": 10.0, "profit vs year ago %": 20.0})


def test_similar_companies_are_the_nearest_in_sales_with_the_middle_of_all():
    """A sells 100; 8 others. The six nearest by ratio leave out 1 and 10,000. Largest first; the last row is the middle of all nine: sales 100, ROE 5. Only four of nine with an ROE: no middle of it."""
    yearly = table(**{s: i for i, s in enumerate("ABCDEFGHI", 1)})
    near = oc.similar("A", yearly, oc.FIGURES, sales(A=100, B=1, C=50, D=60, E=80, F=120, G=150, H=200, I=10_000))
    assert list(near.index) == ["H", "G", "F", "A", "E", "D", "C", "middle"] and near.iloc[-1]["sales, last quarter"] == 100.0 and near.iloc[-1]["ROE %"] == 5.0
    few = yearly.assign(roe=[1.0, 2.0, 3.0, 4.0] + [np.nan] * 5)
    row = oc.similar("A", few, oc.FIGURES, sales(**dict.fromkeys("ABCDEFGHI", 100.0))).loc["middle"]
    assert row["sales, last quarter"] == 100.0 and pd.isna(row["ROE %"])
    six = table(A=1.0, B=2.0, C=3.0, D=4.0, E=5.0, F=100.0)          # F filed no quarter: its yearly ROE still counts, 3.5 as under Figures
    row = oc.similar("A", six, oc.FIGURES, sales(**dict.fromkeys("ABCDE", 100.0))).loc["middle"]
    assert row["ROE %"] == 3.5 == oc.middles(six, oc.FIGURES)["roe"] and row["sales, last quarter"] == 100.0
    assert list(near.columns[:3]) == ["sales, last quarter", "sales on a year ago %", "profit on a year ago %"]
    assert list(oc.similar("A", yearly, oc.FIGURES, sales(A=100, B=1)).index) == ["A", "B", "middle"]          # two filed a quarter, nine a year
    for quarters in (pd.DataFrame(), sales(B=1.0), sales(A=0.0, B=1.0), sales(A=np.nan, B=1.0)):
        assert oc.similar("A", yearly, oc.FIGURES, quarters).empty


def test_a_bank_is_asked_a_banks_questions():
    """BNK: return on assets 1.2 of 1 good, core capital 7.9 of 8 to look at. The lender is asked neither core capital nor cover. 'Other finance' has no bad loans of its own."""
    lines = oc.bank_lines(BANKS.loc["BNK"].to_dict()).set_index("check")
    assert lines["reading"].to_dict() == {"Return on assets": hn.GOOD, "Return on equity": hn.GOOD, "Bad loans (net)": hn.GOOD, "Bad loans covered": hn.GOOD, "Core capital": hn.LOOK, "Profit growth": hn.GOOD}
    assert lines.at["Core capital", "the filings say"] == "7.9%" and lines.at["Bad loans (net)", "rule of thumb"] == "at most 1%"
    lender = oc.bank_lines(BANKS.loc["LEN"].to_dict()).set_index("check")["reading"].to_dict()
    assert lender == {"Return on assets": hn.GOOD, "Return on equity": hn.LOOK, "Bad loans (net)": hn.LOOK, "Profit growth": hn.LOOK}
    broker = oc.bank_lines({"kind": "other finance", "return on assets %": None}).set_index("check")["reading"].to_dict()
    assert broker == {"Return on assets": hn.UNKNOWN, "Return on equity": hn.UNKNOWN, "Profit growth": hn.UNKNOWN}


def quarter(change=None, profit=None, turned=""):
    """The newest quarter against a year ago."""
    return pd.DataFrame([{"revenue vs year ago %": change, "profit vs year ago %": profit, "turned": turned}], index=["2026-09-30"])


@pytest.mark.parametrize("change,profit,turned,read,says", [
    (5.0, 12.4, "", [hn.GOOD, hn.GOOD], "+12% on a year ago"), (-5.0, -1.0, "", [hn.LOOK, hn.LOOK], "-1% on a year ago"), (0.0, np.nan, "loss to profit", [hn.LOOK, hn.GOOD], "loss to profit against a year ago"),
    (np.nan, np.nan, "loss in both", [hn.UNKNOWN, hn.LOOK], "loss in both against a year ago"), (np.nan, np.nan, "", [hn.UNKNOWN, hn.UNKNOWN], "")])
def test_the_last_quarter_is_read_against_a_year_ago(change, profit, turned, read, says):
    """A change on a loss has no %, so its words decide; nothing known is not bad."""
    lines = oc.quarter_lines(quarter(change, profit, turned))
    assert lines["reading"].tolist() == read and lines["the filings say"].iloc[1] == says and lines["check"].iloc[1] == "Profit of the quarter to Sep 2026"
    assert oc.quarter_lines(pd.DataFrame())["reading"].tolist() == [hn.UNKNOWN, hn.UNKNOWN]


def test_good_bad_and_unknown_are_kept_apart():
    """The exchange's reasons come first under 'look twice'; an unknown line is on neither side."""
    good, careful, unknown = oc.for_and_against([oc.quarter_lines(quarter(5.0, -3.0)), oc.bank_lines({"kind": "lender", "return on assets %": 2.0})], ["on the GSM list (stage 1)"])
    assert good == ["Sales of the quarter to Sep 2026: +5% on a year ago", "Return on assets: 2.0% (rule of thumb: at least 1%)"]
    assert careful[0] == "On the GSM list (stage 1)" and careful[1].startswith("Profit of the quarter") and len(careful) == 2 and unknown == ["Return on equity", "Bad loans (net)", "Profit growth"]


def test_the_place_in_the_last_year():
    """Closes 100 to 109, lows and highs one beyond: the last, 109, stands at 9.9 of 10.9... by hand (109 - 99) / (110 - 99). Older bars do not count, and a young share says since when."""
    young = oc.year_range(bars(range(100, 110)))
    assert (young["low"], young["high"], young["last"], young["whole"]) == (99.0, 110.0, 109.0, False) and young["place"] == pytest.approx(10 / 11) and young["change"] == pytest.approx(100 / 108) and young["since"] == dt.date(2026, 12, 11)
    old = oc.year_range(bars([1.0] * 100 + [50.0] * 262))
    assert old["whole"] and old["low"] == 49.0 and old["place"] == 0.5
    assert oc.year_range(bars([5.0])) is None and oc.year_range(pd.DataFrame()) is None


def test_returns_use_the_same_two_days_for_both():
    """The stock doubles from a year ago, NIFTY rises 10% between the same days: +100, +10, +90. Three years are not on file: blank. NIFTY without the first day: blank, the stock's own stays."""
    day = pd.bdate_range(end="2026-12-24", periods=400)
    close, bench = pd.Series(200.0, index=day), pd.Series(110.0, index=day)
    first = day[day <= day[-1] - pd.DateOffset(years=1)][-1]
    close[day <= first], bench[day <= first] = 100.0, 100.0
    got = oc.returns(close, bench)
    assert got.loc["1 year"].tolist() == pytest.approx([100.0, 10.0, 90.0]) and got.loc["6 months"].tolist() == pytest.approx([0.0, 0.0, 0.0]) and got.loc["3 years"].isna().all() and list(got.index) == list(oc.SPANS)
    alone = oc.returns(close, bench.drop(first))
    assert alone.loc["1 year", "this stock %"] == pytest.approx(100.0) and alone.loc["1 year", ["NIFTY 50 %", "difference"]].isna().all()
    assert oc.returns(close, None)["NIFTY 50 %"].isna().all() and oc.returns(pd.Series(dtype=float), bench).isna().all().all()
    gap = close[(close.index > first) | (close.index < first - pd.Timedelta(days=30))]          # nothing traded for a month before the span: an older price is not the price of a year ago
    assert pd.isna(oc.returns(gap, bench).loc["1 year", "this stock %"])


def test_a_bar_on_another_scale_starts_the_history_again():
    """A price that halves overnight: the history begins that day. A zero low or a high far off is one broken bar: it is left out, the days before stay. Clean bars stay whole."""
    whole = bars([100.0] * 5)
    assert oc.usable_bars(whole)[0].equals(whole) and oc.usable_bars(whole)[1] is None and oc.usable_bars(pd.DataFrame())[1] is None
    split = bars([100.0] * 5 + [50.0] * 5)
    kept, day = oc.usable_bars(split)
    assert len(kept) == 5 and day == split.index[5].date()
    broken = bars([100.0] * 10)
    broken.iloc[3, broken.columns.get_loc("Low")] = 0.0
    broken.iloc[5, broken.columns.get_loc("High")] = 900.0
    kept, day = oc.usable_bars(broken)
    assert len(kept) == 8 and day is None and oc.usable_bars(broken.iloc[3:4])[0].empty
    wrong = bars([100.0] * 5 + [900.0] + [100.0] * 4)          # one wrong close jumps up and down again: the history begins when the prices are back
    assert oc.usable_bars(wrong)[1] == wrong.index[6].date()


def test_both_lines_begin_at_100():
    """The stock from 50 to 75 is 150, NIFTY from 200 to 210 is 105; the older year is left out."""
    stock = bars([9.0] * 50 + [50.0] * 260 + [75.0])["Close"]
    nifty = bars([200.0] * 310 + [210.0])["Close"]
    both = oc.against_nifty(stock, nifty, "A")
    assert both.iloc[0].tolist() == [100.0, 100.0] and both.iloc[-1].tolist() == pytest.approx([150.0, 105.0]) and list(both.columns) == ["A", "NIFTY 50"]
    assert all(list(oc.against_nifty(stock, other, "A").columns) == ["A"] and len(oc.against_nifty(stock, other, "A")) > 200 for other in (None, nifty.iloc[:0], nifty.iloc[-1:], nifty.shift(freq="2000D")))


def test_neutral_facts_of_the_exchange():
    """The next results that are still ahead and the daily limit; past days, other stocks and an unread list say nothing."""
    today = dt.date(2026, 12, 26)
    lists = [{"kind": "results_date", "key": "", "detail": {"A": ["2027-02-01", "2026-12-20", "2027-01-15"]}}, {"kind": "price_band", "key": "", "detail": {"A": 10, "B": 0}}]
    assert oc.exchange_facts("A", lists, today) == ["next results 15 Jan 2027", "NSE lets it move at most 10% a day"] and oc.exchange_facts("B", lists, today) == [] and oc.exchange_facts("A", [], today) == []


def test_the_module_is_pure():
    """Tables in, tables out: no network, no database, no page."""
    tree = ast.parse((ROOT / "one_company.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {"streamlit", "requests", "psycopg", "app", "urllib"}


def test_the_options_range_and_ours_cover_the_same_days():
    """24 December to the expiry of the 29th: two sessions (Christmas and a weekend between), ours wider by the root of two, the options' own by calendar days; both around the same close."""
    now = {"day": dt.date(2026, 12, 24), "price": 1000.0, "ends": {1: (990.0, 1012.0), 5: (975.0, 1030.0), 20: (930.0, 1080.0)}}
    got = oc.options_beside(now, {"atm_iv": 13.5, "option_expiry": "2026-12-29"}, dt.date(2026, 12, 27))
    assert got["sessions"] == 2 and got["ours"][0] == pytest.approx(1000 * 0.99 ** 2 ** 0.5) and got["ours"][1] == pytest.approx(1000 * 1.012 ** 2 ** 0.5)
    move = 1.2816 * 0.135 * (5 / 365) ** 0.5
    assert got["options"] == (pytest.approx(1000 * np.exp(-move)), pytest.approx(1000 * np.exp(move))) and got["says"].startswith("less") == (2 * move / np.log(1.012 / 0.99) / 2 ** 0.5 < 0.85)
    said = [oc.options_beside(now, {"atm_iv": v, "option_expiry": "2026-12-29"}, now["day"])["says"].split()[0] for v in (5.0, 10.5, 40.0)]
    assert said == ["less", "about", "more"]
    assert oc.options_beside(now, {"atm_iv": 13.5, "option_expiry": "2027-01-07"}, now["day"])["ours"][0] == pytest.approx(1000 * 0.975 ** (9 / 5) ** 0.5)


@pytest.mark.parametrize("figures,today", [({}, "2026-12-27"), ({"atm_iv": None, "option_expiry": "2026-12-29"}, "2026-12-27"), ({"atm_iv": 13.5, "option_expiry": "2026-12-29"}, "2026-12-30"), ({"atm_iv": 13.5, "option_expiry": "2026-12-29"}, "2026-12-29"),
                                           ({"atm_iv": 13.5, "option_expiry": "2026-12-24"}, "2026-12-24"), ({"atm_iv": 13.5, "option_expiry": "2027-02-23"}, "2026-12-27")])
def test_no_comparison_where_none_is_fair(figures, today):
    """No options, no volatility, an expiry gone by or on the day itself, or further off than our longest forecast."""
    now = {"day": dt.date(2026, 12, 24), "price": 1000.0, "ends": {1: (990.0, 1012.0), 20: (930.0, 1080.0)}}
    assert oc.options_beside(now, figures, dt.date.fromisoformat(today)) is None

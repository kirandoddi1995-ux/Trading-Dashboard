"""ETFs, IPOs and currency futures on invented answers in the exchange's shapes: values, blanks, wrong days, the growing plan, and the page's tables."""
import csv
import datetime as dt
import io
import json
import zipfile

import pytest

import exchange_daily as ed
import other_segments as seg
import segments_view as sv
from test_fo_positioning import Repo

DAY, NOW = dt.date(2026, 12, 24), dt.datetime(2026, 12, 24, 16, tzinfo=dt.timezone.utc)


def fund(symbol, **over):
    """One fund as the exchange lists it."""
    return {"symbol": symbol, "assets": "Gold", "ltP": "110", "prevClose": "105", "nav": "100", "per": "1.5", "perChange30d": 2.345, "perChange365d": -3, "trdVal": "1,50,00,000", **over}


def funds(*special, told="23-Dec-2026", n=150, **top):
    """The whole answer with enough ordinary funds."""
    return json.dumps({"timestamp": "24-Dec-2026 16:00:00", "navDate": told, "data": [*special, *(fund(f"F{i:03d}") for i in range(n - len(special)))], **top}).encode()


def detail(row):
    """The stored object."""
    return json.loads(row["detail"])


def test_a_funds_worth_is_compared_with_the_price_of_its_own_day():
    """Worth of the day before: against the close before (105 for 100 = +5%). Worth of today: against today's price (+10%). A week old, blank or zero: no comparison. Numbers with commas are read."""
    row, = seg.parse_funds(funds(fund("AAA"), fund("BBB", nav="-"), fund("CCC", nav="0", perChange365d="-", trdVal=None)), observed_at=NOW)
    d = detail(row)
    assert (row["kind"], row["symbol"], row["trade_date"], row["value"]) == ("etf", "*", DAY, 150.0)
    assert d["AAA"] == [110.0, 100.0, 5.0, 1.5, 2.35, -3.0, 1.5, "Gold"] or d["AAA"] == [110.0, 100.0, 5.0, 1.5, 2.34, -3.0, 1.5, "Gold"]
    assert d["BBB"][1:3] == [None, None] and d["CCC"][2] is None and d["CCC"][5:7] == [None, None]
    assert detail(seg.parse_funds(funds(fund("NAN", nav="NaN", ltP="inf")), observed_at=NOW)[0])["NAN"][:3] == [None, None, None]
    assert detail(seg.parse_funds(funds(told="24-Dec-2026"), observed_at=NOW)[0])["F000"][2] == 10.0
    for told in ("17-Dec-2026", "-", "25-Dec-2026"):
        assert detail(seg.parse_funds(funds(told=told), observed_at=NOW)[0])["F000"][2] is None


@pytest.mark.parametrize("raw, words", [(b"<html>", "not JSON"), (b"[]", "not a list of records"), (funds(n=149), "only 149"), (funds(timestamp="-"), "no date"), (json.dumps({"data": ["x"]}).encode(), "not a list of records")])
def test_a_broken_fund_list_is_refused(raw, words):
    """A page, another shape, too few funds, no date."""
    with pytest.raises(ed.FactError, match=words):
        seg.parse_funds(raw, observed_at=NOW)


def coming(**over):
    """One issue that opens soon."""
    return {"symbol": "NEW", "companyName": "New Limited", "series": "Equity", "issueStartDate": "28-Dec-2026", "issueEndDate": "30-Dec-2026", "issuePrice": "Rs.100 to Rs.106", "issueType": "Fresh Issue", **over}


def finished(**over):
    """One finished issue."""
    return {"symbol": "OLD", "company": "Old Limited", "securityType": "Equity", "ipoStartDate": "17-DEC-2026", "ipoEndDate": "21-DEC-2026", "priceRange": "Rs.404 to Rs.425", "issuePrice": "   425", "listingDate": "24-DEC-2026", **over}


def test_coming_issues_and_a_recorded_none():
    """Bonds and rows without days are left out; an empty list is stored as 'none'; an error object is refused."""
    row, = seg.parse_coming(json.dumps([coming(), coming(symbol="S", series="SME"), coming(symbol="B", series="DEBT"), coming(symbol="N", issueEndDate="-")]).encode(), DAY, observed_at=NOW)
    assert row["key"] == "coming" and detail(row) == {"NEW": ["New Limited", "Equity", "2026-12-28", "2026-12-30", "Rs.100 to Rs.106", "Fresh Issue"], "S": ["New Limited", "SME", "2026-12-28", "2026-12-30", "Rs.100 to Rs.106", "Fresh Issue"]}
    none, = seg.parse_coming(b"[]", DAY, observed_at=NOW)
    assert none["value"] == 0 and none["detail"] is None
    with pytest.raises(ed.FactError):
        seg.parse_coming(b'{"error": "x"}', DAY, observed_at=NOW)


def test_past_issues_take_the_close_only_when_listed():
    """No price yet, not listed yet, too long ago, a bond."""
    rows = [finished(), finished(symbol="WAIT", issuePrice="-", listingDate="-"), finished(symbol="LONG", ipoEndDate="26-JUN-2026"), finished(symbol="EDGE", ipoEndDate="27-JUN-2026"), finished(symbol="BOND", securityType="DEBT")]
    row, = seg.parse_past(json.dumps(rows).encode(), DAY, {"OLD": 500.0, "WAIT": 9.0}, observed_at=NOW)
    d = detail(row)
    assert set(d) == {"OLD", "WAIT", "EDGE"} and d["OLD"] == ["Old Limited", "Equity", "2026-12-17", "2026-12-21", "Rs.404 to Rs.425", 425.0, "2026-12-24", 500.0] and d["WAIT"][5:] == [None, None, None] and d["EDGE"][7] is None
    with pytest.raises(ed.FactError, match="none in"):
        seg.parse_past(b"[]", DAY, {}, observed_at=NOW)


def bids(*rows):
    """A bid page."""
    return json.dumps({"bidDetails": [{"srNo": n, "category": c, "noOfTime": t} for n, c, t in rows]}).encode()


def test_bids_by_group():
    """The three groups and the total; sub-groups are left out. No bids yet: nothing, no error. Another shape: refused."""
    row, = seg.parse_bids(bids(("1", "Qualified", "1.303"), ("1(a)", "Foreign", ""), ("2", "Non", "89.41"), ("2.1", "Non big", "108"), ("3", "Retail", "10.325"), ("4", "Employees", "1.8"), (None, "Total", "28.583")), "ABC", DAY, observed_at=NOW)
    assert (row["symbol"], row["key"], row["value"]) == ("ABC", "bids", 28.58) and detail(row) == {"institutions": 1.3, "wealthy investors": 89.41, "small investors": 10.32}
    assert seg.parse_bids(b"{}", "ABC", DAY, observed_at=NOW) == [] and seg.parse_bids(bids(("1", "Q", "")), "ABC", DAY, observed_at=NOW) == []
    with pytest.raises(ed.FactError):
        seg.parse_bids(b"[]", "ABC", DAY, observed_at=NOW)


def pack(rows, columns):
    """One CSV in a zip."""
    text = io.StringIO()
    w = csv.DictWriter(text, fieldnames=columns)
    w.writeheader()
    w.writerows(rows)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("x.csv", text.getvalue())
    return out.getvalue()


def future(pair="USDINR", expiry="2026-12-29", close="93", oi="100", **over):
    """One currency contract."""
    return {"TradDt": "2026-12-24", "FinInstrmTp": "CDF", "TckrSymb": pair, "XpryDt": expiry, "ClsPric": close, "PrvsClsgPric": "92", "UndrlygPric": "92.5", "OpnIntrst": oi, "TtlTradgVol": "10", **over}


def shares(day="2026-12-24"):
    """The equity file: a share, its small-company neighbour and a bond of the same name."""
    return pack([{"TradDt": day, "TckrSymb": s, "SctySrs": k, "ClsPric": p} for s, k, p in (("OLD", "EQ", "500"), ("TINY", "SM", "20"), ("OLD", "N1", "1000"))], ["TradDt", "TckrSymb", "SctySrs", "ClsPric"])


def test_the_nearest_held_future_of_each_pair():
    """One that ends today and one nobody holds are passed over; open contracts add up over the months; options and other names are left out."""
    raw = pack([future(expiry="2026-12-24", close="1"), future(expiry="2026-12-28", oi="0", close="2"), future(expiry="2027-01-27", close="94", oi="50"), future(), future("EURINR", UndrlygPric=""), future("ONMIBOR"), future(FinInstrmTp="CDO", close="3")], seg.CURRENCY_COLUMNS)
    row, = seg.parse_currency(raw, DAY, observed_at=NOW)
    assert detail(row) == {"EURINR": [None, 93.0, 1.09, "2026-12-29", 100.0, 10.0], "USDINR": [92.5, 93.0, 1.09, "2026-12-29", 150.0, 20.0]} and row["value"] == 2
    for bad, words in ((pack([future(TradDt="2026-12-23")], seg.CURRENCY_COLUMNS), "a row of"), (pack([future("EURINR")], seg.CURRENCY_COLUMNS), "no dollar"), (b"x", "unreadable zip"), (pack([{"TradDt": "x"}], ["TradDt"]), "header changed")):
        with pytest.raises(ed.FactError, match=words):
            seg.parse_currency(bad, DAY, observed_at=NOW)


def test_the_plan_asks_for_the_bids_of_open_and_just_closed_issues_once():
    """The current list and the past list both name NOW&1; OLD closed three days ago. The closes reach the past issues; a strange symbol is never put in an address."""
    current = json.dumps([{"symbol": "NOW&1", "series": "EQ", "issueEndDate": "28-Dec-2026"}, {"symbol": "a/b?c", "series": "EQ", "issueEndDate": "28-Dec-2026"}]).encode()
    past = json.dumps([finished(), finished(symbol="NOW&1", ipoEndDate="24-DEC-2026", listingDate="-"), finished(symbol="TINY", securityType="SME", ipoEndDate="23-DEC-2026")]).encode()
    good = {"funds": funds(), "ipo_coming": b"[]", "ipo_current": current, "closes": shares(), "ipo_past": past, "ipo_bids": bids(("1", "Q", "2"), ("", "Total", "3"))}

    def evening(today, files):
        """(requests, rows) of a run on `today` when only these days have an equity file; a missing file is never parsed."""
        asked, rows = [], []
        for name, url, parse in seg.latest_plan(today, observed_at=NOW):
            asked.append((name, url.split("/")[-1]))
            if name != "closes" or any(url == seg.closes_url(d) for d in files):
                rows += parse(shares(next(d for d in files if url == seg.closes_url(d)).isoformat()) if name == "closes" else good[name])
        return asked, rows
    asked, rows = evening(DAY, [DAY, DAY - dt.timedelta(days=1)])
    assert [a for a in asked if a[0] == "ipo_bids"] == [("ipo_bids", "ipo-detail?symbol=NOW%261&series=EQ"), ("ipo_bids", "ipo-detail?symbol=TINY&series=SME")] and len(asked) == 4 + seg.FILE_DAYS + 2
    listed = detail(next(r for r in rows if r["key"] == "past"))
    assert listed["OLD"][7] == 500.0 and listed["TINY"][7] == 20.0 and listed["NOW&1"][7] is None and [r["symbol"] for r in rows if r["key"] == "bids"] == ["NOW&1", "TINY"]
    morning = evening(DAY + dt.timedelta(days=1), [DAY])[1]          # no prices yet: the same day's lists once more, so the evening is never blocked by a list without prices
    assert {r["trade_date"] for r in rows + morning if r["kind"] == "ipo"} == {DAY} and [r["key"] for r in morning if r["kind"] == "ipo"] == [r["key"] for r in rows if r["kind"] == "ipo"]
    assert [r["kind"] for r in evening(DAY, [])[1]] == ["etf"]


def test_a_broken_equity_file_gives_no_price_at_all():
    """A good row before a row of another day: refused, and nothing of it is kept. No share in it: refused."""
    kept = {}
    columns = ["TradDt", "TckrSymb", "SctySrs", "ClsPric"]
    row = {"TradDt": DAY.isoformat(), "TckrSymb": "OLD", "SctySrs": "EQ", "ClsPric": "5"}
    for bad, words in ((pack([row, row | {"TradDt": "2026-12-23"}], columns), "a row of"), (pack([row | {"SctySrs": "N1"}], columns), "no share")):
        with pytest.raises(ed.FactError, match=words):
            seg.parse_closes(bad, DAY, kept)
    assert kept == {}


# the page's tables ----------------------------------------------------------------------------------------------------------------------------------------------

def stored(row):
    """A row as the database gives it back."""
    return {**row, "detail": detail(row) if row["detail"] else None}


def test_the_fund_table_gives_reasons_to_look_twice():
    """5% too dear, hardly traded, both, and none; a blank gives no warning. By what it follows, then by name."""
    row, = seg.parse_funds(funds(fund("DEAR"), fund("THIN", nav="105", trdVal="1000"), fund("BOTH", trdVal="0"), fund("FINE", nav="105", assets="Bank"), fund("BLANK", nav="-", trdVal=None)), observed_at=NOW)
    table, day = sv.funds([stored(row)])
    t = table.set_index("fund")["look twice"]
    assert day == DAY and table["fund"].iloc[0] == "FINE" and t["DEAR"] == "costs 5% more than it holds" and t["THIN"].startswith("hardly traded") and "; " in t["BOTH"] and t["FINE"] == t["BLANK"] == ""
    assert sv.funds([])[1] is None and sv.funds([])[0].empty


def test_the_issue_tables():
    """An issue that has closed leaves the coming table. The finished ones carry bids and the change since the issue; the summary counts only those with both prices."""
    soon = stored(seg.parse_coming(json.dumps([coming(), coming(symbol="GONE", issueStartDate="21-Dec-2026", issueEndDate="24-Dec-2026")]).encode(), DAY, observed_at=NOW)[0])
    done = stored(seg.parse_past(json.dumps([finished(), finished(symbol="DOWN", ipoEndDate="20-DEC-2026"), finished(symbol="WAIT", listingDate="-", issuePrice="-")]).encode(), DAY, {"OLD": 850.0, "DOWN": 212.5}, observed_at=NOW)[0])
    bid = {"symbol": "OLD", "trade_date": DAY, "value": 28.58, "detail": {"institutions": 1.3}}
    table, day = sv.coming([soon, done], [bid | {"symbol": "NEW"}], DAY + dt.timedelta(days=1))
    assert day == DAY and table["symbol"].tolist() == ["NEW"] and table["asked for, times"].tolist() == [28.58] and sv.coming([soon], [], DAY)[0]["asked for, times"].isna().all()
    table, day = sv.past([soon, done], [bid])
    t = table.set_index("symbol")
    assert list(t.index) == ["WAIT", "OLD", "DOWN"] and t.loc["OLD", "since the issue %"] == pytest.approx(100) and t.loc["OLD", "institutions, times"] == 1.3 and t.loc["OLD", "asked for, times"] == 28.58 and t.loc["WAIT"].isna()["since the issue %"]
    assert sv.past_facts(table) == {"Equity": {"listed": 2, "above %": 50.0, "middle %": pytest.approx(25.0)}}
    empty, none = sv.past([], [])
    assert none is None and sv.past_facts(empty) == {} and sv.coming([], [], DAY)[1] is None


def test_the_currency_table_looks_back_to_a_stored_day():
    """7 days back takes the last stored day at least that old; a month back is blank until stored."""
    def row(day, rate):
        """One stored day."""
        return {"trade_date": day, "detail": {"USDINR": [rate, 93.0, 0.2, "2026-12-29", 150.0, 20.0]}}
    table, rate, day = sv.currency([row(dt.date(2026, 12, 16), 90.0), row(dt.date(2026, 12, 18), 91.0), row(DAY, 92.5)])
    r = table.iloc[0]
    assert day == DAY and r["pair"] == "US dollar in rupees" and r["5 days %"] == pytest.approx((92.5 / 90 - 1) * 100) and table["a month %"].isna().all() and r["future above rate %"] == pytest.approx((93 / 92.5 - 1) * 100) and len(rate) == 3
    assert sv.currency([])[2] is None


def test_the_reader_is_checked_and_read_only():
    """Role check, READ ONLY, four SELECTs: the newest funds, the newest lists of issues, the last bids, a year of rates."""
    repo = Repo()
    assert set(sv.read(repo, DAY)) == {"funds", "issues", "bids", "currency"}
    assert repo.log == ["checked", ("SET TRANSACTION READ ONLY", None), (sv.FUNDS_SQL, ()), (sv.ISSUES_SQL, ()), (sv.BIDS_SQL, (dt.date(2026, 6, 7),)), (sv.CURRENCY_SQL, (dt.date(2025, 11, 19),))]
    assert all(q.startswith("SELECT") for q in (sv.FUNDS_SQL, sv.ISSUES_SQL, sv.BIDS_SQL, sv.CURRENCY_SQL))

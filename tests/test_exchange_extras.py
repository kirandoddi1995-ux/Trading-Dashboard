"""The extra NSE files on invented content in the real layouts (seen 22 Dec 2026)."""
import datetime as dt
import io
import json
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

import exchange_daily as ed
import exchange_extras as ex
from tests.test_fo_chain import future, option, pack
from tests.test_span_margin import elm_csv, span_zip

DAY = dt.date(2026, 12, 22)
NOW = dt.datetime(2026, 12, 22, 14, 0, tzinfo=dt.timezone.utc)
SURV_HEAD = "ScripCode,Symbol,Nse Exclusive,Status,Series,GSM,Long_Term_Additional_Surveillance_Measure (Long Term ASM),Insolvency_Resolution_Process(IRP),Short_Term_Additional_Surveillance_Measure (Short Term ASM),ESM,Filler4,Filler5"


def detail(row):
    """The stored map."""
    return json.loads(row["detail"]) if row["detail"] else {}


def surveillance(*special, n=2000):
    """`n` plain shares plus the special lines (symbol, series, gsm, ltasm, irp, stasm, esm)."""
    lines = [SURV_HEAD] + [f"NA,S{i},N,A,EQ,100,100,100,100,100,," for i in range(n)] + [f"NA,{s},N,A,{ser},{','.join(v)},," for s, ser, *v in special]
    return "\n".join(lines).encode()


def test_surveillance_keeps_each_list_and_the_series():
    """One stock per measure, one in trade-for-trade; bonds (series N1) are ignored; an empty list is a stored nobody."""
    rows = ex.parse_surveillance(surveillance(("AAA", "BE", "4", "100", "100", "100", "100"), ("BBB", "EQ", "100", "13", "100", "11", "100"), ("CCC", "SM", "100", "100", "100", "100", "1"), ("BOND", "N1", "1", "1", "1", "1", "1")), DAY, observed_at=NOW)
    got = {r["key"]: (r["value"], detail(r)) for r in rows}
    assert got == {"GSM": (1, {"AAA": "4"}), "LTASM": (1, {"BBB": "13"}), "STASM": (1, {"BBB": "11"}), "ESM": (1, {"CCC": "1"}), "INSOLVENCY": (0, {}), "SERIES": (2, {"AAA": "BE", "CCC": "SM"})}
    assert {(r["kind"], r["symbol"], r["trade_date"]) for r in rows} == {("surveillance", "*", DAY)}


def test_a_short_or_changed_surveillance_file_is_refused():
    """1,999 shares or a renamed column."""
    with pytest.raises(ed.FactError, match="only 1999"):
        ex.parse_surveillance(surveillance(n=1999), DAY, observed_at=NOW)
    with pytest.raises(ed.FactError, match="header changed"):
        ex.parse_surveillance(surveillance().replace(b",GSM,", b",XSM,", 1), DAY, observed_at=NOW)


def bands(*special, n=2000):
    """A band list."""
    return "\n".join(["Symbol,Series,Security Name,Band,Remarks"] + [f'S{i},EQ,NAME,20,"-"' for i in range(n)] + [f'{s},{ser},NAME,{b},"-"' for s, ser, b in special]).encode()


def test_bands_keep_only_the_unusual_ones():
    """2, 5 and 10 are kept, 'No Band' is 0, 20 and bonds are left out; an odd band or a short file is refused."""
    row, = ex.parse_bands(bands(("A", "EQ", "5"), ("B", "BZ", "2"), ("C", "EQ", "No Band"), ("D", "N1", "5")), DAY, observed_at=NOW)
    assert detail(row) == {"A": 5, "B": 2, "C": 0} and row["value"] == 3 and row["kind"] == "price_band"
    for raw, why in ((bands(("A", "EQ", "7")), "band '7'"), (bands(n=10), "only 10")):
        with pytest.raises(ed.FactError, match=why):
            ex.parse_bands(raw, DAY, observed_at=NOW)


def test_short_sales_are_filed_under_the_day_inside_the_file():
    """A file published on the 22nd reports the 21st; two lines of one stock add up; two dates are refused; only a header is no row."""
    head = '"Security Name","Symbol Name","Trade Date","Quantity"\n'
    row, = ex.parse_short_sales((head + '"A LTD","AAA","21-Dec-2026","25"\n"A LTD","AAA","21-Dec-2026","5"\n"B","BBB","21-Dec-2026","1"\n').encode(), observed_at=NOW)
    assert row["trade_date"] == dt.date(2026, 12, 21) and detail(row) == {"AAA": 30.0, "BBB": 1.0}
    assert ex.parse_short_sales(head.encode(), observed_at=NOW) == []
    with pytest.raises(ed.FactError, match="more than one"):
        ex.parse_short_sales((head + '"A","AAA","21-Dec-2026","1"\n"A","AAA","18-Dec-2026","1"\n').encode(), observed_at=NOW)


def test_lending_adds_the_months_up():
    """Two lending months of one stock are one figure."""
    raw = b"Sr no,Security,Series,Exp Dt,Outstanding Quantity at the end of the day\n1,AAA,X1,05-JAN-2027,100\n2,AAA,X2,02-FEB-2027,50\n3,BBB,X1,05-JAN-2027,7\n"
    row, = ex.parse_lending(raw, DAY, observed_at=NOW)
    assert detail(row) == {"AAA": 150.0, "BBB": 7.0} and row["trade_date"] == DAY


def limits(body, names=("c.csv", "c.xml")):
    """The position limit zip."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for n in names:
            z.writestr(n, "Date, ISIN, Scrip Name, NSE Symbol, MWPL, Open Interest, Future Equivalent Open Interest, Limit for Next Day\n" + body)
    return buffer.getvalue()


def test_position_limit_used_is_a_percentage_of_the_limit():
    """959 of 1,000 is 95.9%. Another day, a zero limit, no stocks, two CSVs or no zip are refused."""
    good = "22-DEC-2026,INE1,A LTD,AAA,1000,2000,959,No Fresh Positions\n"
    row, = ex.parse_limits(limits(good), DAY, observed_at=NOW)
    assert detail(row) == {"AAA": 95.9} and row["kind"] == "mwpl"
    for raw, why in ((limits(good.replace("22-DEC", "21-DEC")), "row dated"), (limits(good.replace("1000", "0", 1)), "no limit"), (limits(""), "no stocks"), (limits(good, ("a.csv", "b.csv")), "not one CSV"), (b"x", "not a zip")):
        with pytest.raises(ed.FactError, match=why):
            ex.parse_limits(raw, DAY, observed_at=NOW)


def test_chain_rows_carry_the_figures_and_a_bad_file_is_a_fact_error():
    """One row per underlying."""
    row, = ex.parse_chain(pack([future(), option(100, "CE", 5)]), DAY, observed_at=NOW)
    assert row["kind"] == "fo_chain" and row["symbol"] == "AAA" and detail(row)["basis_pct"] == 1.0
    with pytest.raises(ed.FactError, match="F&O file"):
        ex.parse_chain(b"x", DAY, observed_at=NOW)


def flows(**over):
    """The cash-flow answer."""
    fii = {"category": "FII/FPI", "date": "22-Dec-2026", "buyValue": "10,000.50", "sellValue": "12000.25", "netValue": "-1999.75", **over}
    return json.dumps([{"category": "DII", "date": "22-Dec-2026", "buyValue": "15436.64", "sellValue": "12105.2", "netValue": "3331.44"}, fii]).encode()


def test_cash_flows_need_both_groups_and_a_net_that_adds_up():
    """FII -1,999.75 crore, DII +3,331.44. A net that does not add up, an unknown group, one group only, text and non-JSON are refused."""
    got = {r["symbol"]: (r["value"], r["trade_date"], detail(r)) for r in ex.parse_cash_flows(flows(), observed_at=NOW)}
    assert got["FII"] == (-1999.75, DAY, {"bought": 10000.5, "sold": 12000.25}) and got["DII"][0] == 3331.44
    for raw, why in ((flows(netValue="5"), "not bought minus sold"), (flows(category="XYZ"), "category"), (flows(category="DII"), "not exactly one"), (flows(buyValue="abc"), "unreadable"), (b"<html>", "not JSON")):
        with pytest.raises(ed.FactError, match=why):
            ex.parse_cash_flows(raw, observed_at=NOW)


def filing(**over):
    """One holder filing."""
    return {"symbol": "AAA", "application_no": "18", "totAcqShare": "0.05", "totSaleShare": None, "totAftShare": "3.72", "timestamp": "21-Dec-2026 12:19", "promoterType": "Y", "acquisitionMode": "Open Market", "acquirerName": "A PERSON", **over}


def test_holder_filings_keep_the_size_and_never_the_name():
    """A purchase of 0.05% and a sale of 2%; filings without a symbol, size, date or number are skipped, and no name is stored."""
    raw = json.dumps({"data": [filing(), filing(application_no="19", totAcqShare=None, totSaleShare="2.0", promoterType="N", totAftShare="-"), filing(symbol="a b"), filing(application_no=None), filing(totAcqShare=None),
                               filing(timestamp="x"), filing(totAcqShare="n.a.")]}).encode()
    rows = ex.parse_holder_filings(raw, observed_at=NOW)
    assert [(r["key"], r["value"]) for r in rows] == [("18", 0.05), ("19", -2.0)] and detail(rows[0]) == {"after": 3.72, "promoter": True, "mode": "Open Market"}
    assert detail(rows[1])["after"] is None and detail(rows[1])["promoter"] is False and rows[0]["trade_date"] == dt.date(2026, 12, 21) and "PERSON" not in json.dumps([r["detail"] for r in rows])
    assert ex.parse_holder_filings(b'{"data": []}', observed_at=NOW) == ex.parse_holder_filings(b"{}", observed_at=NOW) == []


FUND_RAISING = b'[{"symbol": "BBB", "purpose": "Fund Raising", "date": "23-Dec-2026"}]'


def test_only_results_meetings_are_kept_once_each():
    """One row for the day the calendar was read: fund raising is not a results date, a meeting listed twice counts once, two meetings are both kept in date order. A calendar with no meeting at all is refused; one without results is stored as nobody."""
    raw = json.dumps([{"symbol": "AAA", "purpose": "Financial Results/Dividend", "date": "25-Jan-2027"}] * 2 + [{"symbol": "AAA", "purpose": "Financial Results", "date": "23-Jan-2027"}, {"symbol": "BBB", "purpose": "Fund Raising", "date": "23-Dec-2026"}]).encode()
    row, = ex.parse_results_dates(raw, DAY, observed_at=NOW)
    assert (row["kind"], row["symbol"], row["trade_date"], row["value"]) == ("results_date", "*", DAY, 1.0) and detail(row) == {"AAA": ["2027-01-23", "2027-01-25"]}
    later = ex.parse_results_dates(FUND_RAISING, DAY, observed_at=NOW + dt.timedelta(hours=2))[0]
    assert later["value"] == 0.0 and later["key"] != row["key"] and later["trade_date"] == DAY          # the evening's second reading is stored beside the first, not lost to it
    with pytest.raises(ed.FactError, match="no meetings at all"):
        ex.parse_results_dates(b"[]", DAY, observed_at=NOW)


def auction(n=100, stamp="22-Dec-2026 09:09:58", **over):
    """The pre-open answer: `n` flat stocks and AAA up 5%."""
    return json.dumps({"timestamp": stamp, "data": [{"metadata": {"symbol": f"S{i}", "iep": 100, "previousClose": 100}} for i in range(n)] + [{"metadata": {"symbol": "AAA", "iep": 105, "previousClose": 100, **over}}]}).encode()


def test_the_pre_open_gap_is_against_the_previous_close():
    """AAA +5%. A stock with no auction price is left out; under 100 stocks, no date or another shape is refused."""
    row, = ex.parse_pre_open(auction(), observed_at=NOW)
    assert detail(row)["AAA"] == 5.0 and row["value"] == 101 and row["trade_date"] == DAY and row["key"] == "FO"
    assert "AAA" not in detail(ex.parse_pre_open(auction(iep=None), observed_at=NOW)[0])
    for raw, why in ((auction(98), "only 99"), (auction(stamp="soon"), "ValueError"), (b'{"data": []}', "KeyError"), (b'[1]', "not a list of records")):
        with pytest.raises(ed.FactError, match=why):
            ex.parse_pre_open(raw, observed_at=NOW)


class Repo:
    """Keeps each insert's rows and says all were new."""

    def __init__(self):
        """Nothing yet."""
        self.stored, self.commits, self.rowcount = [], 0, 0

    @contextmanager
    def connect(self):
        """A connection."""
        yield self

    @contextmanager
    def cursor(self):
        """That is its own cursor."""
        yield self

    def execute(self, sql, params):
        """Keep the rows."""
        assert sql == ed.INSERT_SQL
        self.stored.append(json.loads(params[0]))
        self.rowcount = len(self.stored[-1])

    def commit(self):
        """Count commits."""
        self.commits += 1


def corporate(count=600, last=DAY, **over):
    """An answer with one dividend on each of `count` made-up shares, spread back over 300 days from `last`, plus the given record."""
    rows = [{"symbol": f"S{i}", "series": "EQ", "exDate": f"{last - dt.timedelta(days=i % 300):%d-%b-%Y}", "subject": "Dividend - Rs 1 Per Share"} for i in range(count)]
    return json.dumps(rows + ([{"symbol": "AAA", "series": "EQ", "exDate": "24-Dec-2026", "subject": "Bonus 1:1", **over}] if over else [])).encode()


def index_file(day=DAY, n=80, first="Nifty 50"):
    """NSE's index file of a day with `n` indices, the first named `first`."""
    lines = [f"{first if i == 0 else f'Index {i}'},{day:%d-%m-%Y},1,1,1,{25000 + i},5,.25,-,10,{20 + i / 10},3.1,1.2" for i in range(n)]
    return ("Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n" + "\n".join(lines) + "\n").encode()


def announcements(count=400, **over):
    """A week of announcements nobody needs, and one auditor who resigned."""
    dull = [{"symbol": "AAA", "desc": "Trading Window", "an_dt": "21-Dec-2026 10:00:00", "seq_id": str(i), "attchmntText": "x"} for i in range(count)]
    return json.dumps([*dull, {"symbol": "AAA", "desc": "Resignation of Statutory Auditor", "an_dt": "22-Dec-2026 18:59:35", "seq_id": "9001", "attchmntText": "A Limited has informed the Exchange about Resignation of Statutory Auditor", **over}]).encode()


def told(**over):
    """One promoter's purchase in the market."""
    return {"symbol": "AAA", "date": "22-Dec-2026 18:05", "secAcq": "1,000", "personCategory": "Promoters", "acqMode": "Market Purchase", "tdpTransactionType": "Buy", "secType": "Equity Shares", "acqName": "A Person",
            "acqfromDt": "18-Dec-2026", "acqtoDt": "21-Dec-2026", "afterAcqSharesPer": "51.3", "secVal": "9", **over}


def answers(day=DAY, **over):
    """Every address answered well, unless overridden by plan name."""
    good = {"surveillance": surveillance(), "bands": bands(), "short_sales": b'"Security Name","Symbol Name","Trade Date","Quantity"\n"A","AAA","21-Dec-2026","1"\n',
            "lending": b"Sr no,Security,Series,Exp Dt,Outstanding Quantity at the end of the day\n1,AAA,X1,05-JAN-2027,100\n", "limits": limits("22-DEC-2026,INE1,A,AAA,1000,1,500,x\n"),
            "fo_chain": pack([future()]), "margin_scan": span_zip(day), "margin_elm": elm_csv(day), "cash_flows": flows(), "holder_filings": json.dumps({"data": [filing()]}).encode(), "owner_trades": json.dumps({"data": [told()]}).encode(), "results_dates": FUND_RAISING, "pre_open": auction(), "indices": index_file(day), "corporate_actions": corporate(), "notices": announcements()}
    table = {url: over.get(name, (200, good[name])) if name in good | over else (404, b"") for name, url, _ in ex.day_plan(day, observed_at=NOW) + ex.latest_plan(DAY, observed_at=NOW)}
    return lambda url: table.get(url, (404, b""))


def actions(raw, first=dt.date(2026, 1, 1), last=dt.date(2027, 2, 5), today=DAY):
    """`parse_actions` with this file's days."""
    return ex.parse_actions(raw, first, last, today, observed_at=NOW)


def test_corporate_actions_keep_history_by_ex_date_and_a_calendar_of_what_is_near():
    """600 past dividends are 600 rows. A bonus two days ahead is only in the calendar, a bonus of today in both, one eight days ago only in the history; spaces are tidied."""
    *past, near = actions(corporate(subject="Bonus  1:1 "))
    assert len(past) == 600 and near["symbol"] == "*" and near["trade_date"] == DAY and near["key"] == f"{NOW:%H%M%S}" and detail(near)["AAA"] == [["2026-12-24", "Bonus 1:1"]]
    assert "S7" in detail(near) and "S8" not in detail(near) and near["value"] == len(detail(near)) and {r["kind"] for r in past} == {"ex_date"}
    *past, near = actions(corporate(exDate="22-Dec-2026"))
    row, = (r for r in past if r["symbol"] == "AAA")
    assert (row["trade_date"], row["key"], row["value"], row["detail"]) == (DAY, "Bonus 1:1", None, None) and "AAA" in detail(near)


def test_an_older_year_of_corporate_actions_has_no_calendar():
    """A window that ends before today: rows only."""
    old = dt.date(2025, 12, 22)
    assert {r["symbol"] == "*" for r in actions(corporate(last=old), dt.date(2024, 12, 23), old)} == {False}


def test_a_bare_meeting_is_left_out_and_one_that_pays_is_kept():
    """An annual or extraordinary meeting on its own is no action; with a dividend it is."""
    for words in ("Annual General Meeting", "Extra Ordinary General Meeting", "Extra- Ordinary General Meeting"):
        assert "AAA" not in detail(actions(corporate(subject=words))[-1]), words
    assert "AAA" in detail(actions(corporate(subject="Annual General Meeting/Dividend - Rs 5 Per Share"))[-1])


def test_bonds_repeats_and_undated_records_are_left_out_of_the_corporate_actions():
    """A government bond's interest, a record without an ex-date, a symbol that is none, and the same record twice."""
    for over in ({"series": "GS"}, {"exDate": "-"}, {"exDate": None}, {"symbol": "A B"}, {"symbol": "S0", "exDate": "22-Dec-2026", "subject": "Dividend - Rs 1 Per Share"}):
        rows = actions(corporate(**over))
        assert len(rows) == 601 and not {"AAA", "A B"} & detail(rows[-1]).keys(), over
    assert "AAA" in detail(actions(corporate(series="IV"))[-1]) and detail(actions(corporate(subject=None))[-1])["AAA"] == [["2026-12-24", "not named"]]


def test_a_short_an_old_or_a_foreign_corporate_actions_answer_is_refused():
    """499 records; newest ex-date 15 days old (14 is fine); a record outside the asked window; an unreadable date; an empty list."""
    assert len(actions(corporate(500))) == 501 and actions(corporate(last=DAY - dt.timedelta(days=14)))
    for raw in (corporate(499), corporate(last=DAY - dt.timedelta(days=15)), corporate(exDate="06-Feb-2027"), corporate(exDate="31-Dec-2025"), b"[]"):
        with pytest.raises(ed.FactError, match="corporate actions answer: "):
            actions(raw)
    with pytest.raises(ed.FactError):
        actions(corporate(exDate="soon"))


def test_the_corporate_action_requests_cover_the_years_without_a_gap_or_an_overlap():
    """Three years: the newest reaches 45 days ahead, each older one ends the day before the next begins; the parser of each knows its own window."""
    plan = ex.actions_plan(DAY, 3, observed_at=NOW)
    spans = [tuple(dt.datetime.strptime(part.split("=")[1], "%d-%m-%Y").date() for part in url.split("&")[1:]) for _, url, _ in plan]
    assert spans[0] == (dt.date(2025, 12, 23), dt.date(2027, 2, 5)) and all(newer[0] - older[1] == dt.timedelta(days=1) for newer, older in zip(spans, spans[1:]))
    assert all((last - first).days == 364 for first, last in spans[1:]) and len(ex.latest_plan(DAY, observed_at=NOW, action_years=3)) == len(ex.latest_plan(DAY, observed_at=NOW)) + 2
    assert len(plan[1][2](corporate(last=spans[1][1]))) == 600
    with pytest.raises(ed.FactError):
        plan[1][2](corporate())


def test_a_run_stores_each_day_and_then_the_present():
    """Monday is a holiday here (all 404): nothing stored for it. Tuesday's nine files make 14 rows, the present answers 606 more (600 ex-dates and their calendar): two inserts, dates as text, details as objects."""
    repo = Repo()
    out = ex.run([dt.date(2026, 12, 21), DAY], get=answers(), repo=repo, now=NOW, today=DAY)
    assert out["errors"] == [] and out["unavailable"] == 0 and out["rows_new"] == out["rows_offered"] == 622 and [len(s) for s in repo.stored] == [14, 608] and repo.commits == 2
    assert out["files"]["bands"] == {"missing": 1, "ok": 1} and out["per_kind"]["surveillance"] == 6
    first = next(r for r in repo.stored[0] if r["kind"] == "mwpl")
    assert first["detail"] == {"AAA": 50.0} and first["trade_date"] == "2026-12-22" and first["observed_at"] == NOW.isoformat()


def test_one_bad_and_one_silent_file_cost_only_themselves():
    """A broken F&O file is named, an unanswered band file counted; the other rows are stored. A dry run stores nothing."""
    repo = Repo()
    out = ex.run([DAY], get=answers(fo_chain=(200, b"x"), bands=(503, b""), cash_flows=(200, b"x")), repo=repo, now=NOW, today=DAY)
    assert len(out["errors"]) == 2 and "2026-12-22 fo_chain" in out["errors"][0] and "latest cash_flows" in out["errors"][1] and out["unavailable"] == 1 and out["files"]["fo_chain"] == {"bad": 1} and out["files"]["bands"] == {"unavailable": 1}
    assert {r["kind"] for s in repo.stored for r in s} == {"surveillance", "short_sale", "lending", "mwpl", "margin", "holder_filing", "pre_open", "results_date", "ex_date", "index_close", "notice", "owner_trade"}
    dry = ex.run([DAY], get=answers(), repo=None, now=NOW, today=DAY)
    assert dry["dry_run"] and dry["rows_new"] == 0 and dry["rows_offered"] == 622


def test_an_answer_of_another_shape_is_refused_and_costs_only_itself(monkeypatch):
    """An error object where a list belongs, a list where an object belongs, a list of text: each is a FactError. A parser that breaks in an unforeseen way is named by its class and the rest is stored."""
    def calendar(raw, **kw):
        """The results calendar read today."""
        return ex.parse_results_dates(raw, DAY, **kw)
    for parse, raw in ((ex.parse_cash_flows, b'{"error": "x"}'), (calendar, b'{"error": "x"}'), (calendar, b'["x"]'), (ex.parse_holder_filings, b"[]"), (ex.parse_holder_filings, b'{"data": "x"}')):
        with pytest.raises(ed.FactError, match="not a list of records"):
            parse(raw, observed_at=NOW)
    monkeypatch.setattr(ex, "parse_bands", lambda *a, **k: 1 / 0)
    repo = Repo()
    out = ex.run([DAY], get=answers(), repo=repo, now=NOW, today=DAY)
    assert out["errors"] == ["2026-12-22 bands: ZeroDivisionError"] and out["rows_new"] == 621


def test_nothing_to_store_makes_no_request():
    """An empty list never opens a connection."""
    repo = Repo()
    assert ed.insert(repo, []) == 0 and repo.stored == []


def test_the_command_checks_its_input_and_its_exit_code(monkeypatch, capsys):
    """0 or 61 days, or a real run without a database: 2. A clean dry run: 0. A bad file: 1. NSE refusing: 1."""
    import exchange_probe
    import nse_fundamental_load as nfl
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(exchange_probe, "make_opener", lambda: None)
    assert [ex.main(a) for a in (["--dry-run", "--days-back", "0"], ["--dry-run", "--days-back", "61"], ["--dry-run", "--action-years", "0"], ["--dry-run", "--action-years", "11"], [])] == [2] * 5
    monkeypatch.setattr(nfl, "make_get", lambda opener: (lambda url: (404, b"")))
    assert ex.main(["--dry-run"]) == 0 and json.loads(capsys.readouterr().out)["dry_run"] is True
    assert ex.main(["--dry-run", "--action-years", "4"]) == 0 and json.loads(capsys.readouterr().out)["files"]["corporate_actions"] == {"missing": 4}
    assert ex.main(["--dry-run", "--index-days", "3"]) == 0 and json.loads(capsys.readouterr().out)["files"]["indices"] == {"missing": 3}
    monkeypatch.setattr(nfl, "make_get", lambda opener: (lambda url: (200, b"x")))
    assert ex.main(["--dry-run"]) == 1
    monkeypatch.setattr(nfl, "make_get", lambda opener: (lambda url: (None, b"")))
    assert ex.main(["--dry-run"]) == 1

    def refuse(opener):
        """NSE says no."""
        raise nfl.NseBlocked("no")
    monkeypatch.setattr(nfl, "make_get", refuse)
    assert ex.main(["--dry-run"]) == 1


def test_the_database_list_and_the_code_allow_the_same_kinds():
    """The applied SQL names exactly the kinds the code may write."""
    import re
    sql = (Path(__file__).resolve().parents[1] / "sql" / "exchange_daily_facts_owner_trade_kind_applied_2026-12-27.sql").read_text(encoding="utf-8")
    assert set(re.findall(r"'([a-z_]+)'", sql)) == set(ed.KINDS)


def test_the_index_closes_of_a_day_are_one_row():
    """80 indices with Nifty 50 among them. 79, no Nifty 50, or a page of text: refused. The day before once more (a holiday): nothing; a later day: refused."""
    row, = ex.parse_indices(index_file(), DAY, observed_at=NOW)
    assert (row["kind"], row["symbol"], row["trade_date"], row["value"], detail(row)["Nifty 50"]) == ("index_close", "*", DAY, 80.0, [25000.0, 0.25, 20.0, 3.1, 1.2])
    for raw in (index_file(n=79), index_file(first="Nifty 500"), b"<html>", index_file(DAY + dt.timedelta(days=1))):
        with pytest.raises(ed.FactError, match="index file"):
            ex.parse_indices(raw, DAY, observed_at=NOW)
    assert ex.parse_indices(index_file(DAY - dt.timedelta(days=1)), DAY, observed_at=NOW) == []


def test_older_index_days_read_the_index_file_only():
    """Three weekdays of closes, one of them also a full day: the full day is read once, the others with one request each."""
    asked = []
    files = {ex.index_url(d): (200, index_file(d)) for d in ed.weekdays_back(DAY, 3)}
    full = answers()

    def get(url):
        """The whole of today, the index files of the days before."""
        asked.append(url)
        return files.get(url) or full(url)
    repo = Repo()
    out = ex.run([DAY], get=get, repo=repo, now=NOW, today=DAY, index_days=ed.weekdays_back(DAY, 3))
    assert out["per_kind"]["index_close"] == 3 and out["errors"] == [] and len(asked) == len(set(asked)) == len(ex.day_plan(DAY, observed_at=NOW)) + 2 + len(ex.latest_plan(DAY, observed_at=NOW)) + 4 + ex.segments.FILE_DAYS          # and the lists of other segments
    assert ex.main(["--index-days", "0", "--dry-run"]) == 2 and ex.main(["--index-days", str(ex.MAX_INDEX_DAYS + 1), "--dry-run"]) == 2


def test_a_bad_file_of_a_holiday_is_no_fault():
    """The same broken band file: a fault on Thursday 24 Dec, nothing on Christmas."""
    holiday, open_day = dt.date(2026, 12, 25), dt.date(2026, 12, 24)
    table = {url: (200, b"x") for day in (holiday, open_day) for name, url, _ in ex.day_plan(day, observed_at=NOW) if name == "bands"}
    rest = answers()
    out = ex.run([open_day, holiday], get=lambda url: table.get(url) or rest(url), repo=None, now=NOW, today=DAY)
    assert len(out["errors"]) == 1 and out["errors"][0].startswith("2026-12-24 bands") and out["files"]["bands"] == {"bad": 1, "missing": 1}

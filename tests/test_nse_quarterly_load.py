"""The quarterly loader on invented filings: choosing, reading, refusing, resuming (no network, no database)."""
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest

import fundamental_ingest as fi
import nse_fundamental_load as nfl
import nse_quarterly_load as q

END = date(2026, 9, 30)
NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
SEEN = datetime(2026, 10, 8, 16, 37, 33, tzinfo=timezone.utc)
ALL = date(2025, 3, 31)


def result(quarter="30-SEP-2026", basis="Consolidated", at="08-Oct-2026 22:07:33", kind="Integrated Filing- Financials", name=None):
    """One record of the results list."""
    return {"type": kind, "qe_Date": quarter, "consolidated": basis, "broadcast_Date": at, "xbrl": f"https://nsearchives.nseindia.in/x/{name or quarter + basis}.xml"}


def body(*records):
    """The results answer."""
    return json.dumps({"data": list(records)}).encode()


def pattern(quarter="30-SEP-2026", at="19-OCT-2026 18:37:52"):
    """One record of the ownership list."""
    return {"date": quarter, "broadcastDate": at, "xbrl": f"https://nsearchives.nseindia.in/s/{quarter}{at[:2]}.xml"}


def filing(end=END, basis="consolidated", seen=SEEN):
    """One listed filing."""
    return q.Filing(end, basis, f"https://nsearchives.nseindia.in/{end}.xml", seen)


def xml(facts, end="2026-09-30", start="2026-07-01"):
    """A file with the quarter (OneD), a longer period (FourD) and a segment of the quarter; the last two hold other numbers."""
    def ctx(name, first, extra=""):
        """One context."""
        return f'<c:context id="{name}"><c:period><c:startDate>{first}</c:startDate><c:endDate>{end}</c:endDate></c:period>{extra}</c:context>'
    out = "".join(f'<b:{k} contextRef="FourD">{v * 2}</b:{k}><b:{k} contextRef="Seg">{v * 3}</b:{k}><b:{k} contextRef="OneD">{v}</b:{k}>' for k, v in facts.items())
    return f'<x xmlns:c="c" xmlns:b="b">{ctx("FourD", "2025-10-01")}{ctx("Seg", start, "<c:scenario/>")}{ctx("OneD", start)}{out}</x>'.encode()


MAKER = {"RevenueFromOperations": 5e10, "Income": 5.1e10, "OtherIncome": 1e9, "FinanceCosts": 2e9, "DepreciationDepletionAndAmortisationExpense": 3e9, "ProfitBeforeTax": 8e9, "ProfitLossForPeriod": 6e9,
         "ProfitOrLossAttributableToOwnersOfParent": 5.9e9, "BasicEarningsLossPerShareFromContinuingOperations": 11.0, "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations": 12.5}


def test_a_company_that_reports_consolidated_is_read_consolidated_and_the_newest_filing_speaks():
    """Governance filings, odd quarter ends, other hosts and unreadable times are left out. A revision replaces the original wherever it stands in the list."""
    found = q.listed_results(body(result(name="old", at="08-Oct-2026 22:07:33"), result(name="new", at="09-Oct-2026 10:00:00"), result(name="older", at="07-Oct-2026 10:00:00"), result(basis="Standalone"),
                                  result("30-JUN-2026"), result("31-MAY-2026"), result("31-DEC-2024"), result("31-MAR-2026", kind="Integrated Filing- Governance"), result("31-DEC-2025", at="-"), {**result("30-SEP-2025"), "xbrl": "https://example.com/a.xml"}))
    assert [(f.end, f.basis, f.url.rsplit("/", 1)[1]) for f in found] == [(END, "consolidated", "new.xml"), (date(2026, 6, 30), "consolidated", "30-JUN-2026Consolidated.xml")]
    assert found[0].seen == datetime(2026, 10, 9, 4, 30, tzinfo=timezone.utc)
    alone = q.listed_results(body(result(basis="Standalone"), result("30-JUN-2026", basis="Consolidated"), result("30-JUN-2026", basis="Standalone")))
    assert [(str(f.end), f.basis) for f in alone] == [("2026-09-30", "standalone"), ("2026-06-30", "standalone")] and q.listed_results(b'{"data": null}') == []


def test_at_most_nine_quarters_and_ownership_begins_in_june_2025():
    """Eleven quarters listed: the newest nine. An ownership form of March 2025 has other table names and is not asked for."""
    ends = [f"{d}-{y}" for y in (2026, 2027, 2028) for d in ("31-MAR", "30-JUN", "30-SEP", "31-DEC")][:11]
    found = q.listed_results(body(*(result(e) for e in ends)))
    assert len(found) == 9 and found[0].end == date(2028, 9, 30) and found[-1].end == date(2026, 9, 30)
    owners = q.listed_owners(json.dumps([pattern("31-MAR-2025"), pattern("30-JUN-2025"), pattern("22-OCT-2025"), pattern(), pattern(at="25-OCT-2026 10:00:00")]).encode())
    assert [str(f.end) for f in owners] == ["2026-09-30", "2025-06-30"] and owners[0].url.endswith("202625.xml") and owners[0].basis == ""


def test_the_quarters_own_lines_are_read_in_crore():
    """Rupees to crore, the quarter and not the half year or a segment, the owners' share of the profit, the EPS of all operations unscaled. EBITDA by hand: 800 + 200 - 100 + 300 = 1,200."""
    assert q.quarter_lines(xml(MAKER), END) == {"revenue": 5000.0, "other_income": 100.0, "interest_expense": 200.0, "depreciation": 300.0, "pbt": 800.0, "net_profit": 590.0, "ebitda": 1200.0, "eps": 12.5}
    assert "ebitda" not in q.quarter_lines(xml({k: v for k, v in MAKER.items() if k != "FinanceCosts"}), END)


def test_the_profit_is_the_figure_that_fits_the_eps():
    """472 million shares of 10 rupees at an EPS of 12.5 mean 590 crore. The owners' line says 590: taken. It says 0, or 90: whole profit 600 less 10 for minorities, 590, is nearest. No minority line: the whole, 600.
    A bank's own group line wins over its whole profit. Nothing within 15%: no profit, the rest stays. Without a share count or with an EPS under 0.1 the owners' line is believed."""
    capital = {"PaidUpValueOfEquityShareCapital": 4.72e9, "FaceValueOfEquityShareCapital": 10}

    def told(**changes):
        """The profit read when these facts change (None drops one)."""
        facts = {**MAKER, **capital, "ProfitOrLossAttributableToNonControllingInterests": 1e8, **changes}
        return q.quarter_lines(xml({k: v for k, v in facts.items() if v is not None}), END).get("net_profit")
    owners, minority, basic = "ProfitOrLossAttributableToOwnersOfParent", "ProfitOrLossAttributableToNonControllingInterests", "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations"
    assert told() == 590.0 and told(**{owners: 0}) == 590.0 and told(**{owners: 9e8}) == 590.0 and told(**{owners: 0, minority: None}) == 600.0 and told(**{owners: None}) == 590.0
    assert told(**{owners: 6.78e9, "ProfitLossForPeriod": None}) == 678.0 and told(**{owners: 6.79e9, "ProfitLossForPeriod": None}) is None          # 15% over 590 is 678.5
    assert told(**{owners: 9e8, "ProfitLossForPeriod": None}) is None          # far too small is as wrong as far too large
    crores = {k: v / 1e7 if k in q.LINES["revenue"] + q.LINES["net_profit"] + (minority,) else v for k, v in {**MAKER, **capital, minority: 1e8}.items()}
    assert q.quarter_lines(xml(crores), END) is None          # money in crore beside a share capital in rupees: the revenue is as wrong as the profit
    small = q.quarter_lines(xml({**MAKER, "PaidUpValueOfEquityShareCapital": 2e7, "FaceValueOfEquityShareCapital": 10, owners: 2.2e7, "ProfitLossForPeriod": 2.2e7}), END)
    assert small is not None and small["net_profit"] == 2.2          # 2 million shares, 12% under the EPS: confirmed, so the quarter stays
    assert "'nse-xbrl/integrated-filing-v3#%'" in q.RESULTS_STATE          # rows of the first reading do not count as read
    assert told(**{owners: 9e8, "FaceValueOfEquityShareCapital": None}) == 90.0 and told(**{owners: 9e8, "PaidUpValueOfEquityShareCapital": 0}) == 90.0 and told(**{owners: 9e8, basic: 0.09, "BasicEarningsLossPerShareFromContinuingOperations": None}) == 90.0
    assert told(**{owners: 9e8, "PaidUpValueOfEquityShareCapital": 472}) == 90.0          # a share capital filed in crore says nothing about the shares
    assert told(**{owners: 0, "FaceValueOfEquityShareCapital": None}) == 600.0 and told(**{owners: 0, "FaceValueOfEquityShareCapital": None, "ProfitLossForPeriod": None}) == 0.0
    assert told(**{owners: 0, "FaceValueOfEquityShareCapital": None, basic: None, "BasicEarningsLossPerShareFromContinuingOperations": None}) == 0.0          # nothing contradicts the 0
    loss = {k: -v for k, v in {owners: 0, "ProfitLossForPeriod": 6e9, minority: 1e8, basic: 12.5}.items()}
    assert told(**loss) == -590.0
    shared = lambda own, others: told(**{owners: own, minority: others})          # noqa: E731
    assert shared(4e9, 2e9) == 400.0 and shared(4e9, 2.05e9) == 400.0 and shared(3.54e9, 2.46e9) == 354.0          # adds up to the whole 600, within 1% and within 40% of 590: the owners' line stands, though the whole is nearer to the EPS
    assert shared(4e9, 2.07e9) == 600.0 and shared(3.53e9, 2.47e9) == 600.0          # does not add up, or is too far off: the nearest figure
    bank = {"Income": 9e10, "ProfitLossForThePeriod": 6.4e9, "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates": 5.9e9, "BasicEarningsPerShareAfterExtraordinaryItems": 12.5, **capital}
    assert q.quarter_lines(xml(bank), END)["net_profit"] == 590.0


def test_a_company_that_files_every_quarter_in_the_wrong_unit_is_refused_by_its_eps():
    """590 crore at an EPS of 12.5 is 472 million shares. The same file in lakhs would mean 4,720 shares, 100,000 times too large 47 trillion: refused. Exactly two million shares pass; an EPS under 0.1 says nothing."""
    def scaled(by, eps=12.5):
        """The file with every amount, but not the EPS, multiplied."""
        return q.quarter_lines(xml({k: eps if k.startswith("Basic") else v * by for k, v in MAKER.items()}), END)
    assert scaled(1) and scaled(1e-5) is None and scaled(1e5) is None and scaled(1e-5, eps=0.09) and scaled(1e-5, eps=0) and scaled(1e-5, eps=-0.1) is None
    exact = {**MAKER, "ProfitOrLossAttributableToOwnersOfParent": 2.5e7}
    assert q.quarter_lines(xml(exact), END) and q.quarter_lines(xml({**exact, "ProfitOrLossAttributableToOwnersOfParent": 2.49e7}), END) is None


def test_banks_and_insurers_have_their_own_names_for_revenue_and_profit():
    """A bank's total income, a life insurer's net premium, a general insurer's earned premium; none gets an operating figure."""
    bank = q.quarter_lines(xml({"InterestEarned": 7e11, "Income": 9e11, "OtherIncome": 2e11, "InterestExpended": 4e11, "DepreciationDepletionAndAmortisationExpense": 1e9, "ProfitLossFromOrdinaryActivitiesBeforeTax": 2.4e11, "ProfitLossForThePeriod": 1.9e11,
                                "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates": 1.8e11, "BasicEarningsPerShareAfterExtraordinaryItems": 11.0}), END)
    assert bank == {"revenue": 90000.0, "other_income": 20000.0, "interest_expense": 40000.0, "depreciation": 100.0, "pbt": 24000.0, "net_profit": 18000.0, "eps": 11.0}
    assert q.quarter_lines(xml({"NetPremiumIncome": 2e11, "Income": 3e11, "ProfitLossAfterTaxAndExtraordinaryItems": 5e9}), END) == {"revenue": 20000.0, "net_profit": 500.0}
    assert q.quarter_lines(xml({"PremiumEarned": 5e10, "ProfitLossAfterTax": 7e9}), END) == {"revenue": 5000.0, "net_profit": 700.0}


def test_a_file_without_its_quarter_is_refused():
    """Another quarter's file, a period of 79 or 101 days, no revenue, no profit, and text that is no XML."""
    assert q.quarter_lines(xml(MAKER), date(2026, 6, 30)) is None and q.quarter_lines(b"<html>", END) is None
    for start, good in (("2026-07-13", False), ("2026-07-12", True), ("2026-06-22", True), ("2026-06-21", False)):
        assert (q.quarter_lines(xml(MAKER, start=start), END) is not None) is good, start
    for missing in ({"RevenueFromOperations", "Income"}, {"ProfitLossForPeriod", "ProfitOrLossAttributableToOwnersOfParent"}):
        assert q.quarter_lines(xml({k: v for k, v in MAKER.items() if k not in missing}), END) is None


def shares(whole=100.0, **held):
    """An ownership file; every group sits in its own context."""
    names = {**{q.OWNERS[k]: v for k, v in held.items()}, q.WHOLE: whole}
    ctx = "".join(f'<c:context id="{n}_ContextI"><c:period><c:instant>2026-09-30</c:instant></c:period><c:scenario/></c:context>' for n in names)
    facts = "".join(f'<b:NumberOfShares contextRef="{n}_ContextI">7</b:NumberOfShares><b:{q.SHARE} contextRef="{n}_ContextI">{v}</b:{q.SHARE}>' for n, v in names.items())
    single = f'<c:context id="MutualFundsOrUTI_Context15"/><b:{q.SHARE} contextRef="MutualFundsOrUTI_Context15">1.5</b:{q.SHARE}>'
    return f'<x xmlns:c="c" xmlns:b="b">{ctx}{facts}{single}</x>'.encode()


def test_ownership_is_read_as_percent_of_all_shares():
    """A file that counts in fractions gives the same as one in percent. One fund's own holding is not the funds' total. A company without promoters has 0; a group that is not in the file is left out."""
    whole = {"promoter": 71.77, "public": 28.23, "fii": 10.5, "dii": 12.0, "mutual_funds": 5.0, "retail": 4.25}
    assert q.owners(shares(**whole)) == whole and q.owners(shares(1.0, **{k: v / 100 for k, v in whole.items()})) == pytest.approx(whole)
    assert q.owners(shares(public=100.0, fii=50.0)) == {"promoter": 0.0, "public": 100.0, "fii": 50.0}


def test_an_ownership_file_that_does_not_add_up_is_refused():
    """Promoters and public together between 85 and 100.5; institutions within the public; no total, no public or no XML: refused."""
    for good in ({"promoter": 60.0, "public": 40.5}, {"promoter": 45.0, "public": 40.0}, {"promoter": 60.0, "public": 40.0, "fii": 20.5, "dii": 20.0}):
        assert q.owners(shares(**good)), good
    for bad in ({"promoter": 60.0, "public": 40.6}, {"promoter": 45.0, "public": 39.9}, {"promoter": 60.0, "public": 40.0, "fii": 20.6, "dii": 20.0}, {"promoter": 100.0}, {"promoter": -1.0, "public": 100.0}):
        assert q.owners(shares(**bad)) is None, bad
    assert q.owners(shares(0, promoter=60.0, public=40.0)) is None and q.owners(b"x") is None


def test_a_quarter_in_the_wrong_unit_is_refused():
    """Fifty times the middle of the others is allowed, more is not, either way. The only quarter has nothing to compare with."""
    assert [q.odd(v, [100.0, 90.0, 110.0]) for v in (5000.0, 5001.0, 2.0, 1.99)] == [False, True, False, True] and not q.odd(1.0, []) and not q.odd(1.0, [0.0])
    now, year = filing(), filing(date(2026, 6, 30))
    lakhs = xml({k: v / 1e5 for k, v in MAKER.items()})
    rows = q.result_rows("AAA", [(now, lakhs), (year, xml(MAKER, end="2026-06-30", start="2026-04-01"))], {date(2026, 3, 31): 4800.0, date(2025, 12, 31): 4700.0}, NOW)
    assert [r["period_end"] for r in rows] == [date(2026, 6, 30)]
    r, = rows
    assert q.result_rows("AAA", [(now, lakhs), (year, xml(MAKER, end="2026-06-30", start="2026-04-01"))], {}, NOW) == []          # two quarters that disagree: which one is wrong is not known
    assert (r["symbol"], r["period_type"], r["basis"], r["statement"], r["source"], r["available_at"], r["observed_at"]) == ("AAA", "quarterly", "consolidated", "profit-loss", q.SOURCE + "#20261008T163733", SEEN, NOW) and json.loads(r["lines"])["revenue"] == 5000.0


class Repo:
    """Serves the state query and counts what is inserted."""

    def __init__(self, state=()):
        """`state`: rows of the state query."""
        self.state, self.rows, self.rowcount = list(state), [], 1

    @contextmanager
    def connect(self):
        """One connection."""
        yield self

    cursor = connect

    def execute(self, sql, params=None):
        """Keep inserts."""
        if params:
            self.rows.append((sql, params))

    def fetchall(self):
        """The stored state."""
        return self.state

    def commit(self):
        """Nothing to do."""


def world(asked, lists, files):
    """A `get` over prepared answers: {symbol: (status, body)} and {part of the file name: (status, body)}."""
    def get(url):
        """Serve one address."""
        asked.append(url)
        if "symbol=" in url:
            return lists[url.rsplit("symbol=", 1)[1]]
        return next(v for k, v in files.items() if k in url)
    return get


def go(lists, files, *, state=(), kind="results", dry=False, symbols=None, **kw):
    """One run; returns (summary, what was stored, what was asked)."""
    asked, repo = [], Repo(state)
    out = q.run(q.KINDS[kind], symbols or list(lists), get=world(asked, lists, files), repo=None if dry else repo, dry_run=dry, now=NOW, deadline=kw.get("deadline", 1e18), clock=kw.get("clock", lambda: 0.0))
    return out, repo.rows, asked


def test_a_run_reads_only_what_is_newer_than_the_store():
    """Two quarters listed, one stored from the same filing: one file is asked for. The same quarter filed again later is read again. A symbol with & is escaped."""
    lists = {"M%26M": (200, body(result(), result("30-JUN-2026", at="10-Jul-2026 10:00:00")))}
    files = {"30-SEP": (200, xml(MAKER)), "30-JUN": (200, xml(MAKER, end="2026-06-30", start="2026-04-01"))}
    june = ("M&M", date(2026, 6, 30), "consolidated", datetime(2026, 7, 10, 4, 30, tzinfo=timezone.utc), 4900.0)
    out, rows, asked = go(lists, files, state=[june], symbols=["M&M"])
    assert len(asked) == 2 and "30-SEP" in asked[1] and len(rows) == 1 and rows[0][0] == fi.FILINGS_SQL and rows[0][1]["symbol"] == "M&M"
    assert out == {"companies": 1, "done": 1, "with_new_rows": 1, "failed": 0, "rows_offered": 1, "rows_new": 1, "judged": 0, "judged_unusable": 0, "dry_run": False, "by_quarter": {"2026-09-30": 1}}
    earlier = (*june[:3], june[3] - timedelta(seconds=1), 4900.0)
    assert len(go(lists, files, state=[earlier], symbols=["M&M"])[2]) == 3
    every = [june, ("M&M", END, "consolidated", SEEN, 5000.0)]
    out, rows, asked = go(lists, files, state=every, symbols=["M&M"])
    assert len(asked) == 1 and rows == [] and out["done"] == 1 and out["with_new_rows"] == 0


def test_a_changed_form_is_seen_from_the_recent_files():
    """A dry run judges every file it read, a real run only those filed in the last 30 days: an old unusable one, read again every week, does not count."""
    lists = {"A": (200, body(result(at="23-Nov-2026 10:00:00"), result("30-JUN-2026", at="23-Nov-2026 05:00:00")))}
    files = {"30-SEP": (200, b"<html>"), "30-JUN": (200, xml(MAKER, end="2026-06-30", start="2026-04-01"))}
    out, _, _ = go(lists, files, dry=True)
    assert (out["judged"], out["judged_unusable"]) == (2, 1)
    assert [go(lists, files)[0][k] for k in ("judged", "judged_unusable", "rows_new")] == [1, 1, 1]          # 30 days before NOW is 05:30 IST on 23 November


def test_a_filing_that_restores_the_first_figures_is_a_new_row():
    """A, then B, then A again: three keys, so the last one is stored and speaks. The same filing read twice is one key. Keys of other sources are as before."""
    def key(seen, facts):
        """The row's key."""
        return q.result_rows("A", [(filing(seen=seen), xml(facts))], {}, NOW)[0]["filing_id"]
    other = {**MAKER, "RevenueFromOperations": 4e10}
    keys = [key(SEEN, MAKER), key(SEEN + timedelta(days=1), other), key(SEEN + timedelta(days=2), MAKER)]
    assert len(set(keys)) == 3 and key(SEEN, MAKER) == keys[0]
    held = {"promoter": 60.0, "public": 40.0}
    rows = [q.owner_rows("A", [(filing(basis="", seen=s), shares(**held))], {}, NOW)[0]["snapshot_id"] for s in (SEEN, SEEN + timedelta(days=1), SEEN)]
    assert rows[0] == rows[2] != rows[1]
    plain = fi.shareholding_row("A", END, {"pledged": 1.0}, observed_at=NOW)["snapshot_id"]
    import hashlib
    assert plain == hashlib.sha256(b'A|2026-09-30|{"pledged":1.0}').hexdigest()


def test_one_company_never_costs_another_and_new_ones_go_first():
    """A list that is no JSON, a list that answers 500 and a file that answers 503 fail their company; a 404 file is skipped. Companies with nothing stored are asked first. A dry run stores nothing."""
    ok = (200, body(result(name="ok")))
    lists = {"A": ok, "B": (200, b"<html>"), "C": (500, b""), "D": (200, body(result(name="busy"))), "E": (200, body(result(name="gone")))}
    files = {"ok": (200, xml(MAKER)), "busy": (503, b""), "gone": (404, b"")}
    out, rows, asked = go(lists, files, state=[("A", date(2026, 6, 30), "consolidated", SEEN, 5000.0)])
    assert (out["done"], out["failed"], out["rows_new"]) == (2, 3, 1) and [u[-1] for u in asked if "symbol=" in u] == ["B", "C", "D", "E", "A"]
    out, rows, _ = go({"A": ok}, files, dry=True)
    assert out["rows_offered"] == 1 and out["rows_new"] == 0 and rows == []


def test_the_deadline_and_a_refusal_by_nse_stop_the_run():
    """No company is started after the deadline. When NSE refuses altogether, nothing more is asked."""
    ticks = iter([0.0, 10.0])
    ok = (200, body(result(name="ok")))
    out, _, asked = go({"A": ok, "B": ok}, {"ok": (200, xml(MAKER))}, deadline=10.0, clock=lambda: next(ticks))
    assert out["done"] == 1 and out["stopped_at_deadline"] is True

    def refuse(url):
        """NSE says no."""
        raise nfl.NseBlocked("no")
    out = q.run(q.KINDS["results"], ["A", "B"], get=refuse, repo=None, dry_run=True, now=NOW, deadline=1.0, clock=lambda: 0.0)
    assert out["stopped_by_nse"] is True and out["failed"] == 0


def test_ownership_rows_go_to_their_own_table():
    """One quarter: the snapshot with its own publication time; an unusable file is skipped."""
    lists = {"A": (200, json.dumps([pattern(), pattern("30-JUN-2026")]).encode())}
    files = {"30-SEP": (200, shares(promoter=60.0, public=40.0)), "30-JUN": (200, shares(promoter=60.0, public=60.0))}
    out, rows, _ = go(lists, files, kind="ownership")
    (sql, row), = rows
    assert sql == fi.HOLDINGS_SQL and json.loads(row["holding_pct"]) == {"promoter": 60.0, "public": 40.0} and row["quarter_end"] == END and row["available_at"] == datetime(2026, 10, 19, 13, 7, 52, tzinfo=timezone.utc) and out["by_quarter"] == {"2026-09-30": 1}


def test_the_command_reports_failure_and_hides_the_address(monkeypatch, caplog, capsys):
    """No database for a real run: 2. NSE refusing the first page, or a database error: 1 without the address. Over a tenth failed: 1, a tenth: 0. Three of five files unusable: 1; half of them, or four files in all: 0."""
    fine = {"done": 9, "failed": 0, "judged": 0, "judged_unusable": 0}
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert q.main(["results"]) == 2
    monkeypatch.setattr(nfl, "make_get", lambda opener: "get")
    seen = {}

    def answer(result):
        """The exit code when `run` gives or raises `result`."""
        def run(kind, symbols, **kw):
            """Remember the call."""
            seen.update(kw, kind=kind, symbols=symbols)
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(q, "run", run)
        return q.main(["ownership", "--dry-run", "--symbols", "tcs, itc"])
    assert [answer(r) for r in ({**fine, "failed": 1}, {**fine, "done": 8, "failed": 1}, {**fine, "stopped_by_nse": True}, {**fine, "judged": 5, "judged_unusable": 3}, {**fine, "judged": 6, "judged_unusable": 3}, {**fine, "judged": 4, "judged_unusable": 4}, RuntimeError("postgresql://hidden"), nfl.NseBlocked("no"))] == [0, 1, 1, 1, 0, 0, 1, 1]
    assert seen["symbols"] == ["TCS", "ITC"] and seen["kind"] is q.KINDS["ownership"] and seen["repo"] is None and seen["dry_run"] and "hidden" not in caplog.text + capsys.readouterr().out


def test_the_workflow_reads_for_real_only_when_asked():
    """The schedule and a manual run with dry_run off write, after the storage check; a pull request reads six companies without the secret."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/nse-quarterly-load.yml").read_text(encoding="utf-8")
    assert "REAL_RUN: ${{ github.event_name == 'schedule' || (github.event_name == 'workflow_dispatch' && !inputs.dry_run) }}" in text and text.index("--check") < text.index("run: python nse_quarterly_load.py results --max-minutes")
    dry = text[text.index("- name: Results, dry run"):text.index("- name: Results\n")]
    assert "secrets." not in dry and dry.count("--dry-run") == 3 and sum(map(int, __import__("re").findall(r"--max-minutes (\d+)", text))) + 10 <= 330 and "steps.admission.outcome == 'success'" in text and "'TCS,HDFCBANK,BAJFINANCE,SBILIFE,ICICIGI,ABB'" in text


# ---------------------------------------------------------------- yearly statements

MARCH = date(2026, 3, 31)
YEAR_OF = {"RevenueFromOperations": 5e10, "OtherIncome": 1e9, "FinanceCosts": 2e9, "DepreciationDepletionAndAmortisationExpense": 3e9, "ProfitBeforeTax": 8e9, "ProfitLossForPeriod": 6e9, "ProfitOrLossAttributableToOwnersOfParent": 5.9e9,
           "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations": 12.5, "PaidUpValueOfEquityShareCapital": 4.72e9, "FaceValueOfEquityShareCapital": 10, "CashFlowsFromUsedInOperatingActivities": 7e9}
LAST_DAY = {"Assets": 9e10, "EquityAndLiabilities": 9e10, "EquityAttributableToOwnersOfParent": 4e10, "BorrowingsNoncurrent": 1e10, "BorrowingsCurrent": 5e9}
BANK_YEAR = {"Income": 1.1e11, "InterestEarned": 9e10, "InterestExpended": 5e10, "OperatingExpenses": 3e10, "ProvisionsOtherThanTaxAndContingencies": 5e9, "ProfitLossForThePeriod": 1.875e10, "BasicEarningsPerShareAfterExtraordinaryItems": 12.5,
             "PaidUpValueOfEquityShareCapital": 1.5e10, "FaceValueOfEquityShareCapital": 10, "GrossNonPerformingAssets": 1.4e10, "NonPerformingAssets": 4e9, "CET1Ratio": 0.16}
BANK_DAY = {"Assets": 1e12, "CapitalAndLiabilities": 1e12, "Capital": 1.5e10, "ReservesAndSurplus": 8.5e10, "Deposits": 8e11, "Advances": 6.9e11, "Borrowings": 6e10}
LENDER_YEAR = {"Income": 1.3e10, "InterestEarned": 1.2e10, "FinanceCosts": 6e9, "Expenses": 9e9, "ImpairmentOnFinancialInstruments": 1e9, "ProfitLossForPeriod": 3e9, "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations": 30.0,
               "PaidUpValueOfEquityShareCapital": 1e9, "FaceValueOfEquityShareCapital": 10}
LENDER_DAY = {"Assets": 1e11, "EquityAndLiabilities": 1e11, "EquityAttributableToOwnersOfParent": 2e10, "Loans": 9e10, "Borrowings": 4e10, "DebtSecurities": 3e10, "SubordinatedLiabilities": 2e9, "Deposits": 1e9}


def year_xml(flows, stocks, end="2026-03-31", start="2025-04-01"):
    """A March file: the year (FourD), its last quarter (OneD, a quarter of it) and the last day (OneI)."""
    ctx = "".join(f'<c:context id="{n}"><c:period>{p}</c:period></c:context>' for n, p in (("OneD", f"<c:startDate>2026-01-01</c:startDate><c:endDate>{end}</c:endDate>"), ("FourD", f"<c:startDate>{start}</c:startDate><c:endDate>{end}</c:endDate>"),
                                                                                           ("OneI", f"<c:instant>{end}</c:instant>")))
    facts = "".join(f'<b:{k} contextRef="OneD">{v / 4}</b:{k}><b:{k} contextRef="FourD">{v}</b:{k}>' for k, v in flows.items() if v is not None) + "".join(f'<b:{k} contextRef="OneI">{v}</b:{k}>' for k, v in stocks.items() if v is not None)
    return f'<x xmlns:c="c" xmlns:b="b">{ctx}{facts}</x>'.encode()


def test_a_companys_year_is_read_with_its_balance_sheet_and_a_checked_profit():
    """Rupees become crore whatever the header says; the year is taken, not the quarter beside it. A wrong owners' profit is replaced by the one the EPS confirms; one nothing confirms is left out."""
    got = q.year_statements(year_xml(YEAR_OF, LAST_DAY), MARCH)
    pl, bs = got["profit-loss"], got["balance-sheet"]
    assert (pl["revenue"], pl["net_profit"], pl["net_profit_checked"], pl["eps"], pl["ebitda"]) == (5000.0, 590.0, 590.0, 12.5, 1200.0) and got["cash-flow"]["cfo"] == 700.0
    assert (bs["total_assets"], bs["equity"], bs["total_debt"], bs["total_liabilities"]) == (9000.0, 4000.0, 1500.0, 5000.0)
    wrong = q.year_statements(year_xml({**YEAR_OF, "ProfitOrLossAttributableToOwnersOfParent": 3e9}, LAST_DAY), MARCH)["profit-loss"]
    assert wrong["net_profit"] == wrong["net_profit_checked"] == 600.0
    none = q.year_statements(year_xml({**YEAR_OF, "ProfitOrLossAttributableToOwnersOfParent": 3e9, "ProfitLossForPeriod": 3.1e9}, LAST_DAY), MARCH)["profit-loss"]
    assert "net_profit" not in none and "net_profit_checked" not in none and none["revenue"] == 5000.0
    unsure = q.year_statements(year_xml({**YEAR_OF, "PaidUpValueOfEquityShareCapital": None}, LAST_DAY), MARCH)["profit-loss"]
    assert unsure["net_profit"] == 590.0 and "net_profit_checked" not in unsure


def test_years_that_cannot_be_used():
    """No balance, no revenue, no whole year, money in the wrong unit, not a file: None. An insurer: nothing, without a complaint."""
    assert q.year_statements(year_xml(YEAR_OF, {**LAST_DAY, "EquityAndLiabilities": 8e10}), MARCH) is None and q.year_statements(year_xml({**YEAR_OF, "RevenueFromOperations": None}, LAST_DAY), MARCH) is None
    assert q.year_statements(year_xml(YEAR_OF, LAST_DAY, start="2025-07-01"), MARCH) is None and q.year_statements(b"x", MARCH) is None
    crores = {k: v / 1e7 if k not in ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "FaceValueOfEquityShareCapital") else v for k, v in YEAR_OF.items()}
    assert q.year_statements(year_xml(crores, {k: v / 1e7 for k, v in LAST_DAY.items()}), MARCH) is None
    assert q.year_statements(year_xml({"Income": 5e10}, {"SourcesOfFunds": 9e10, "Assets": 9e10}), MARCH) == {}


def test_a_banks_year():
    """Net advances of 69,000 crore and provisions of 1,000 give 70,000 gross. A zero for bad loans or core capital is not filled in: left out. The core ratio may come as a share or in %."""
    got = q.year_statements(year_xml(BANK_YEAR, BANK_DAY), MARCH)
    assert list(got) == ["bank"] and got["bank"] == {"interest_earned": 9000.0, "interest_expended": 5000.0, "other_income": 2000.0, "total_assets": 100000.0, "equity": 10000.0, "deposits": 80000.0, "opex": 3000.0, "provisions": 500.0,
                                                     "net_advances": 69000.0, "borrowings": 6000.0, "gnpa": 1400.0, "nnpa": 400.0, "provisions_held_npa": 1000.0, "gross_advances": 70000.0, "cet1": 16.0, "kind": q.BANK, "eps": 12.5,
                                                     "net_profit": 1875.0, "net_profit_checked": 1875.0}
    bare = q.year_statements(year_xml({**BANK_YEAR, "GrossNonPerformingAssets": 0, "NonPerformingAssets": 0, "CET1Ratio": 0}, BANK_DAY), MARCH)["bank"]
    assert not {"gnpa", "nnpa", "gross_advances", "cet1"} & set(bare) and q.year_statements(year_xml({**BANK_YEAR, "CET1Ratio": 16.86}, BANK_DAY), MARCH)["bank"]["cet1"] == 16.86
    assert "gnpa" not in q.year_statements(year_xml({**BANK_YEAR, "NonPerformingAssets": 2e10}, BANK_DAY), MARCH)["bank"]
    for bad in ({"CapitalAndLiabilities": 9e11}, {"Capital": 0, "ReservesAndSurplus": 0}, {"Assets": None}):
        assert q.year_statements(year_xml(BANK_YEAR, {**BANK_DAY, **bad}), MARCH) is None
    assert q.year_statements(year_xml({**BANK_YEAR, "Income": 0}, BANK_DAY), MARCH) is None


def test_a_year_in_the_wrong_unit_is_refused_by_the_companys_other_years():
    """Another source has 100 times this file's revenue for the two years before: nothing is stored. At 50 times it is still believed, and the file's own year does not judge itself. A year known only from elsewhere is still read."""
    lists = {"MAKER": (200, body(result("31-MAR-2026", at="08-May-2026 10:00:00")))}
    files = {"31-MAR-2026": (200, year_xml(YEAR_OF, LAST_DAY))}
    sales = json.loads(next(r["lines"] for _, r in go(lists, files, kind="annual")[1] if r["statement"] == "profit-loss"))["revenue"]
    for times, stored in ((100, 0), (50, 3)):
        state = [("MAKER", date(year, 3, 31), "consolidated", None, sales * times, None) for year in (2024, 2025)] + [("MAKER", MARCH, "consolidated", None, sales, None)]
        assert len(go(lists, files, kind="annual", state=state)[1]) == stored
    assert go(lists, files, kind="annual", state=[("MAKER", date(2025, 3, 31), "consolidated", None, sales * 60, None)])[1] == []          # one other year, 60 times: the file's own year must not soften that
    lists = {"MAKER": (200, body(*(result(f"31-MAR-{year}", at=f"08-May-{year} 10:00:00") for year in (2025, 2026))))}
    small = {"31-MAR-2025": (200, year_xml({**YEAR_OF, "RevenueFromOperations": 1.0}, LAST_DAY, end="2025-03-31", start="2024-04-01")), **files}
    state = [("MAKER", date(year, 3, 31), "consolidated", None, sales, None) for year in (2025, 2026)]
    assert {r["period_end"] for _, r in go(lists, small, kind="annual", state=state)[1]} == {MARCH}          # the wrong year is refused by what is on file and does not take the right one with it
    small["31-MAR-2025"] = (200, year_xml({**YEAR_OF, "RevenueFromOperations": 0}, LAST_DAY, end="2025-03-31", start="2024-04-01"))
    assert {r["period_end"] for _, r in go(lists, small, kind="annual", state=state)[1]} == {MARCH}          # a revenue of 0 is as odd
    banks = ({"BANK": (200, body(*(result("31-MAR-2026", b, at="08-May-2026 10:00:00", name=b[0]) for b in ("Consolidated", "Standalone"))))}, {"C": (200, year_xml({**BANK_YEAR, "CET1Ratio": 0}, BANK_DAY)), "S": (200, year_xml(BANK_YEAR, BANK_DAY))})
    for wrong in ("consolidated", "standalone"):          # a bank is judged by its income of 11,000, its own file by its own years
        state = [("BANK", date(2025, 3, 31), b, None, 11000.0 * (100 if b == wrong else 1), None) for b in ("consolidated", "standalone")]
        assert [r["basis"] for _, r in go(*banks, kind="annual", state=state)[1]] == ([] if wrong == "consolidated" else ["consolidated"])
    two = {name: (200, body(result("31-MAR-2026", at="08-May-2026 10:00:00"))) for name in ("A", "B")}
    asked = go(two, files, kind="annual", state=[("A", MARCH, "consolidated", SEEN, None, None), ("B", MARCH, "consolidated", None, sales, None)])[2]
    assert [u[-1] for u in asked if "symbol=" in u] == ["B", "A"]          # B is known from another source only: it goes first


def test_a_silent_group_file_sends_the_run_to_the_banks_own_file():
    """The group's March file leaves bad loans at 0: the bank's own file of that year, and only of that year, is read too. A group file that states both figures, or a company that is no bank, costs no second file. A stored silent year is made good later."""
    def lists(symbol="BANK"):
        """March 2026 on both bases, and an own file of March 2025 without a group file."""
        return {symbol: (200, body(*(result("31-MAR-2026", b, at="08-May-2026 10:00:00", name=f"{b[0]}26") for b in ("Consolidated", "Standalone")), result("31-MAR-2025", "Standalone", at="08-May-2025 10:00:00", name="S25")))}
    silent, full = (200, year_xml({**BANK_YEAR, "GrossNonPerformingAssets": 0}, BANK_DAY)), (200, year_xml(BANK_YEAR, BANK_DAY))
    _, stored, asked = go(lists(), {"C26": silent, "S26": full}, kind="annual")
    assert len(asked) == 3 and [(r["basis"], r["period_end"], "gnpa" in r["lines"]) for _, r in stored] == [("consolidated", MARCH, False), ("standalone", MARCH, True)]
    assert len(go(lists(), {"C26": full, "S26": full}, kind="annual")[2]) == 2 and go(lists(), {"C26": silent, "S26": full}, kind="annual", dry=True)[0]["judged"] == 2
    counts = go(lists(), {"C26": silent, "S26": (200, b"<html>")}, kind="annual", dry=True)[0]
    assert (counts["judged"], counts["judged_unusable"]) == (2, 1)          # published in the same second: the readable file does not vouch for the other
    assert len(go(lists(), {"C26": (200, year_xml({**BANK_YEAR, "CET1Ratio": 0}, BANK_DAY)), "S26": full}, kind="annual")[2]) == 3
    assert len(go(lists(), {"C26": (200, year_xml(LENDER_YEAR, LENDER_DAY)), "S26": full}, kind="annual")[2]) == 2
    seen = datetime(2026, 5, 8, 4, 30, tzinfo=timezone.utc)
    _, stored, asked = go(lists(), {"S26": full}, kind="annual", state=[("BANK", MARCH, "consolidated", seen, None, 1)])
    assert len(asked) == 2 and [r["basis"] for _, r in stored] == ["standalone"]
    known = [("BANK", MARCH, "consolidated", seen, None, 1), ("BANK", MARCH, "standalone", seen, None, None)]
    assert len(go(lists(), {}, kind="annual", state=known)[2]) == 1 and len(go(lists(), {}, kind="annual", state=[("BANK", MARCH, "consolidated", seen, None, None)])[2]) == 1


def test_a_lender_and_another_finance_company():
    """Running costs are what is left of the expenses after interest and bad loans. Under 40% of the assets lent out: neither bank nor lender."""
    got = q.year_statements(year_xml(LENDER_YEAR, LENDER_DAY), MARCH)["bank"]
    assert (got["kind"], got["interest_expended"], got["opex"], got["provisions"], got["other_income"], got["net_advances"], got["borrowings"], got["equity"], got["net_profit"]) == (q.LENDER, 600.0, 200.0, 100.0, 100.0, 9000.0, 7200.0, 2000.0, 300.0)
    kinds = [q.year_statements(year_xml(LENDER_YEAR, {**LENDER_DAY, "Loans": loans}), MARCH)["bank"]["kind"] for loans in (4e10, 3.9e10)]
    assert kinds == [q.LENDER, q.OTHER] and q.year_statements(year_xml(LENDER_YEAR, {**LENDER_DAY, "EquityAttributableToOwnersOfParent": None, "Equity": 2.1e10}), MARCH)["bank"]["equity"] == 2100.0


def test_a_run_reads_march_filings_only_and_stores_one_row_a_statement():
    """Three quarters listed, one of them March: one file. The rows are annual, public since the filing, and the next run asks for nothing."""
    lists = {"MAKER": (200, body(result("30-JUN-2026"), result("31-MAR-2026", at="08-May-2026 10:00:00"), result("31-DEC-2025")))}
    files = {"31-MAR-2026": (200, year_xml(YEAR_OF, LAST_DAY))}
    out, stored, asked = go(lists, files, kind="annual")
    assert len(asked) == 2 and out["rows_new"] == 3 and out["with_new_rows"] == 1
    rows = [params for _, params in stored]
    assert {r["statement"] for r in rows} == {"profit-loss", "balance-sheet", "cash-flow"} and {(r["period_type"], r["period_end"], r["source"], r["available_at"]) for r in rows} == {
        ("annual", MARCH, "nse-xbrl/integrated-annual-v2#20260508T043000", datetime(2026, 5, 8, 4, 30, tzinfo=timezone.utc))}
    seen = datetime(2026, 5, 8, 4, 30, tzinfo=timezone.utc)
    out, stored, asked = go(lists, files, kind="annual", state=[("MAKER", MARCH, "consolidated", seen, None, None)])
    assert len(asked) == 1 and stored == [] and "integrated-annual-v2#%" in q.ANNUAL_STATE
    out, stored, _ = go(lists, {"31-MAR-2026": (200, year_xml({"Income": 1.0}, {"SourcesOfFunds": 1.0}))}, kind="annual")
    assert stored == [] and out["failed"] == 0

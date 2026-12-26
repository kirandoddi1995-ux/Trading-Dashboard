import json
from datetime import date, datetime, timezone

import pytest

import fundamental_ingest as fi
import fundamental_ratios as fr

T0 = datetime(2026, 12, 17, 4, 0, tzinfo=timezone.utc)


def _items(**series):
    """Provider-shaped payload lines from invented numbers: key -> three yearly values, newest first."""
    return [{"key": k, "label": k, "section": None, "values": v} for k, v in series.items()]


PL = dict(basis="consolidated", periods=["Mar 26", "Mar 25", "Mar 24"], line_items=_items(
    TotalOperatingRevenues=[1000, 900, 800], OtherIncome=[10, 9, 8], CostOfMaterialsConsumed=[400, 380, 350], PurchaseOfStockInTrade=[100, 90, 80],
    OperatingAndDirectExpenses=[50, 45, 40], ChangesIninventoriesOfFGWIPAndStockInTrade=[-10, -5, 0], FinanceCosts=[30, 30, 30],
    DepreciationAndAmortisationExpenses=[40, 38, 36], ProfitLossBeforeTax=[120, 100, 80], ProfitLossForThePeriod=[90, 75, 60],
    ProfitLossAfterMIAndAssociates=[80, 70, 55], BasicEPS=[8, 7, 5.5], EquityShareDividend=[16, 14, 11]))
BS = dict(basis="consolidated", periods=["Mar 26", "Mar 25", "Mar 24"], line_items=_items(
    TotalAssets=[1000, 950, 900], TotalCurrentAssets=[400, 380, 350], TotalCurrentLiabilities=[200, 205, 210], Inventories=[100, 95, 90], TradeReceivables=[150, 140, 130],
    TradePayables=[80, 78, 76], CashAndCashEquivalents=[50, 45, 40], TotalShareHoldersFunds=[500, 450, 400], TotalReservesAndSurplus=[300, 270, 240],
    LongTermBorrowings=[150, 170, 190], ShortTermBorrowings=[100, 110, 120]))
CF = dict(basis="consolidated", periods=["Mar 26", "Mar 25", "Mar 24"], line_items=_items(NetCashFlowFromOperatingActivities=[130, 110, 100]))


def _all_rows(symbol="TESTCO", available_at=None):
    """Filing rows for all three invented statements of one company."""
    rows = []
    for payload, statement in ((PL, "profit-loss"), (BS, "balance-sheet"), (CF, "cash-flow")):
        rows += fi.rows_from_payload(symbol, payload, statement, observed_at=T0, available_at=available_at)
    return rows


def test_period_labels_become_fiscal_period_ends():
    """`Mar 26` is 31 Mar 2026, `Dec 25` is 31 Dec 2025, a leap February ends on the 29th, and nonsense is rejected."""
    assert fi.period_end("Mar 26") == date(2026, 3, 31) and fi.period_end("Dec 25") == date(2025, 12, 31) and fi.period_end("Feb 24") == date(2024, 2, 29)
    for bad in ("2026", "Foo 26", ""):
        with pytest.raises(ValueError):
            fi.period_end(bad)


def test_profit_loss_lines_and_derived_figures():
    """Derived lines follow the stated rules: ebit = pbt + finance costs - other income, ebitda adds depreciation, gross profit nets materials, purchases, direct costs and the inventory change."""
    (end, lines), *_ = fi.parse_statement(PL, "profit-loss")
    assert end == date(2026, 3, 31) and lines["revenue"] == 1000 and lines["net_profit"] == 80 and lines["pbt"] == 120
    assert lines["ebit"] == 140 and lines["ebitda"] == 180 and lines["dividends_paid"] == -16
    assert lines["gross_profit"] == 1000 - (400 + 100 + 50 - 10)
    assert "capex" not in fi.parse_statement(CF, "cash-flow")[0][1]


def test_profit_falls_back_and_missing_cost_lines_leave_gross_profit_out():
    """Without the owners' profit line the period profit is used; with no cost lines at all (a services company) there is no gross profit rather than a made-up one."""
    slim = dict(periods=["Mar 26"], line_items=_items(TotalOperatingRevenues=[500], ProfitLossForThePeriod=[40]))
    lines = fi.parse_statement(slim, "profit-loss")[0][1]
    assert lines["net_profit"] == 40 and "gross_profit" not in lines and "ebit" not in lines
    services = dict(periods=["Mar 26"], line_items=_items(TotalOperatingRevenues=[500], CostOfMaterialsConsumed=[0], PurchaseOfStockInTrade=[0], OperatingAndDirectExpenses=[20]))
    assert "gross_profit" not in fi.parse_statement(services, "profit-loss")[0][1]   # zeros and a small direct-cost line must not read as a 96% gross margin
    trader = dict(services, line_items=_items(TotalOperatingRevenues=[500], CostOfMaterialsConsumed=[0], PurchaseOfStockInTrade=[300]))
    assert fi.parse_statement(trader, "profit-loss")[0][1]["gross_profit"] == 200


def test_balance_sheet_derived_lines():
    """Total debt is long plus short term borrowings, long-term debt is kept apart, liabilities are assets less shareholders' funds."""
    lines = fi.parse_statement(BS, "balance-sheet")[0][1]
    assert lines["total_debt"] == 250 and lines["long_term_debt"] == 150 and lines["total_liabilities"] == 500 and lines["equity"] == 500
    assert fi.parse_statement(dict(periods=["Mar 26"], line_items=_items(ShortTermBorrowings=[7])), "balance-sheet")[0][1]["total_debt"] == 7


def test_unknown_statement_and_empty_periods():
    """Only the three statements are ingested; a period with no usable value is dropped."""
    with pytest.raises(ValueError):
        fi.parse_statement(PL, "ratios")
    assert fi.parse_statement(dict(periods=["Mar 26"], line_items=_items(Unmapped=[5])), "profit-loss") == []


def test_filing_row_is_content_addressed_and_validated():
    """Same figures give the same id; a restated figure gives a new id; the filing date is used when known, the fetch time otherwise; bad basis is rejected."""
    a = fi.filing_row("X", date(2026, 3, 31), "consolidated", "profit-loss", {"revenue": 1.0}, observed_at=T0)
    b = fi.filing_row("X", date(2026, 3, 31), "consolidated", "profit-loss", {"revenue": 1.0}, observed_at=T0)
    c = fi.filing_row("X", date(2026, 3, 31), "consolidated", "profit-loss", {"revenue": 2.0}, observed_at=T0)
    d = fi.filing_row("X", date(2026, 3, 31), "standalone", "profit-loss", {"revenue": 1.0}, observed_at=T0)
    assert a["filing_id"] == b["filing_id"] and len({a["filing_id"], c["filing_id"], d["filing_id"]}) == 3
    assert a["available_at"] == T0
    filed = datetime(2026, 5, 20, tzinfo=timezone.utc)
    assert fi.filing_row("X", date(2026, 3, 31), "consolidated", "profit-loss", {"revenue": 1.0}, observed_at=T0, available_at=filed)["available_at"] == filed
    with pytest.raises(ValueError):
        fi.filing_row("X", date(2026, 3, 31), "weird", "profit-loss", {}, observed_at=T0)


def test_provider_basis_is_kept_when_it_falls_back():
    """A company with no consolidated accounts comes back standalone and is stored as standalone."""
    rows = fi.rows_from_payload("X", dict(PL, basis="standalone"), "profit-loss", observed_at=T0)
    assert {r["basis"] for r in rows} == {"standalone"} and len(rows) == 3


def test_shareholding_row_validation():
    """Percentages must be 0-100, unknown ones are skipped, and an empty set is refused."""
    row = fi.shareholding_row("X", date(2026, 3, 31), {"promoter": 50.5, "fii": 20.0, "pledged": None}, observed_at=T0)
    assert json.loads(row["holding_pct"]) == {"fii": 20.0, "promoter": 50.5}
    with pytest.raises(ValueError):
        fi.shareholding_row("X", date(2026, 3, 31), {"promoter": 120.0}, observed_at=T0)
    with pytest.raises(ValueError):
        fi.shareholding_row("X", date(2026, 3, 31), {}, observed_at=T0)


class _Cursor:
    """Records executes; rowcount is 0 for a repeated id (ON CONFLICT DO NOTHING)."""
    def __init__(self, seen, log):
        self.seen, self.log, self.rowcount = seen, log, 0
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, row):
        """Count a repeated id as not inserted."""
        key = row.get("filing_id") or row.get("snapshot_id")
        self.rowcount = 0 if key in self.seen else 1
        self.seen.add(key)
        self.log.append(sql)


class _Conn:
    def __init__(self, repo): self.repo = repo
    def cursor(self): return _Cursor(self.repo.seen, self.repo.sql)
    def commit(self): self.repo.commits += 1


class _Repo:
    def __init__(self): self.seen, self.sql, self.commits = set(), [], 0
    def connect(self):
        repo = self
        class _Ctx:
            def __enter__(self): return _Conn(repo)
            def __exit__(self, *a): return False
        return _Ctx()


def test_insert_is_idempotent_and_insert_only():
    """Loading the same rows twice adds nothing the second time, commits once per load, and the SQL never updates or deletes."""
    repo, rows = _Repo(), _all_rows()
    assert fi.insert_rows(repo, fi.FILINGS_SQL, rows) == len(rows) == 9
    assert fi.insert_rows(repo, fi.FILINGS_SQL, rows) == 0 and repo.commits == 2
    assert "ON CONFLICT(filing_id) DO NOTHING" in repo.sql[0] and "UPDATE" not in fi.FILINGS_SQL.upper() and "DELETE" not in fi.HOLDINGS_SQL.upper()


def test_insert_failure_is_raised_not_swallowed():
    """A database error propagates (nothing is committed), so a partial load cannot look like success."""
    class Boom(_Repo):
        def connect(self):
            raise RuntimeError("db down")
    with pytest.raises(RuntimeError):
        fi.insert_rows(Boom(), fi.FILINGS_SQL, _all_rows())


def test_ratio_inputs_feed_the_ratio_library_including_piotroski():
    """Stored rows rebuild three consecutive years; the ratio library accepts them and the Piotroski score is defined when shares are supplied."""
    years = fi.ratio_inputs(_all_rows())
    assert len(years) == 3 and years[0]["revenue"] == 1000 and years[0]["total_assets"] == 1000 and years[0]["cfo"] == 130
    with_shares = [dict(y, shares_outstanding=1e8) for y in years]
    ratios = fr.compute_ratios(with_shares[0], with_shares[1], with_shares[2], price=100.0)
    assert ratios["roe"] is not None and ratios["piotroski_f"] is not None and ratios["fcf"] is None   # capex is not provided, so FCF stays undefined


def test_ratio_inputs_respect_as_of_basis_and_year_gaps():
    """Rows not yet public are ignored, the other basis is ignored, a restated row (later available_at) wins, and a missing fiscal year cuts the list."""
    early, late = datetime(2026, 5, 1, tzinfo=timezone.utc), datetime(2026, 8, 1, tzinfo=timezone.utc)
    old = _all_rows(available_at=early)
    assert fi.ratio_inputs(old, as_of=datetime(2026, 4, 1, tzinfo=timezone.utc)) == []
    assert len(fi.ratio_inputs(old, as_of=late)) == 3
    assert fi.ratio_inputs(old, basis="standalone") == []
    restated = fi.rows_from_payload("TESTCO", dict(PL, line_items=_items(TotalOperatingRevenues=[1111, 900, 800])), "profit-loss", observed_at=T0, available_at=late)
    assert fi.ratio_inputs(old + restated, as_of=late)[0]["revenue"] == 1111 and fi.ratio_inputs(old + restated, as_of=early)[0]["revenue"] == 1000
    gappy = [r for r in old if r["period_end"] != date(2025, 3, 31)]
    assert len(fi.ratio_inputs(gappy)) == 1


def test_ebit_without_other_income_line_is_unchanged():
    """A filing with no other-income line keeps ebit = pbt + finance costs (nothing to subtract)."""
    items = dict(periods=["Mar 26"], line_items=_items(TotalOperatingRevenues=[500], ProfitLossBeforeTax=[100], FinanceCosts=[20], DepreciationAndAmortisationExpenses=[30]))
    lines = fi.parse_statement(items, "profit-loss")[0][1]
    assert lines["ebit"] == 120 and lines["ebitda"] == 150


def test_ratio_inputs_recompute_ebit_without_other_income_for_old_rows_and_leave_others_alone():
    """A stored row whose ebit included other income (pbt 120, finance 30, other 10, depreciation 40, old ebit 150) is read as ebit 140, ebitda 180; a row without pbt is untouched; the inputs are not mutated."""
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    def row(end, lines):
        """An annual consolidated profit-loss row."""
        return {"basis": "consolidated", "period_type": "annual", "available_at": now, "period_end": end, "statement": "profit-loss", "lines": lines}
    old = {"pbt": 120.0, "interest_expense": 30.0, "other_income": 10.0, "depreciation": 40.0, "ebit": 150.0, "ebitda": 190.0}
    got = fi.ratio_inputs([row(date(2026, 3, 31), old), row(date(2025, 3, 31), {"revenue": 5.0})])
    assert got[0]["ebit"] == 140.0 and got[0]["ebitda"] == 180.0 and got[1] == {"revenue": 5.0} and old["ebit"] == 150.0
    assert fi.ratio_inputs([row(date(2026, 3, 31), dict(old, ebit=140.0, ebitda=180.0))])[0]["ebitda"] == 180.0


def sheet(year, equity, source, *, public=None, basis="consolidated", **more):
    """One stored balance sheet of the year to March."""
    return {"symbol": "A", "period_end": date(year, 3, 31), "period_type": "annual", "basis": basis, "statement": "balance-sheet", "source": source,
            "available_at": public or datetime(year, 5, 1, tzinfo=timezone.utc), "lines": {"equity": equity, "total_assets": 300.0, "total_liabilities": 300.0 - equity, "total_debt": 40.0, **more}}


def test_equity_is_that_of_the_parents_own_shareholders():
    """NSE's file says 100, DataStandard's later one 120 with the outside owners of subsidiaries: 100 speaks. A year that only the second file has is on another meaning: its equity goes, its debt stays. Both agree: the older year is kept."""
    nse, other = "nse-xbrl/integrated-annual-v2#1", "datastandard-xbrl/screen_companies#doc=1"
    later = datetime(2026, 9, 1, tzinfo=timezone.utc)
    get = lambda *rows, as_of=None: [lines for _, lines in fi.ratio_years(rows, as_of=as_of)]
    years = get(sheet(2026, 100.0, nse), sheet(2026, 120.0, other, public=later), sheet(2025, 110.0, other))
    assert years[0]["equity"] == 100.0 and years[0]["total_liabilities"] == 200.0 and "equity" not in years[1] and "total_liabilities" not in years[1] and years[1]["total_debt"] == 40.0
    same = get(sheet(2026, 100.0, nse), sheet(2026, 100.9, other, public=later), sheet(2025, 90.0, other))
    assert [y["equity"] for y in same] == [100.0, 90.0]
    assert get(sheet(2026, 120.0, other))[0]["equity"] == 120.0          # nothing to hold it against
    assert get(sheet(2026, 100.0, nse), sheet(2026, 105.0, nse, public=later))[0]["equity"] == 105.0          # a corrected file of the exchange
    assert get(sheet(2026, 100.0, nse, public=later), sheet(2026, 120.0, other), as_of=datetime(2026, 8, 1, tzinfo=timezone.utc))[0]["equity"] == 120.0          # not before NSE's was public
    assert get(sheet(2026, 100.0, nse, basis="standalone"), sheet(2026, 120.0, other))[0]["equity"] == 120.0
    silent = {**sheet(2026, 1.0, nse), "lines": {"total_assets": 300.0}}          # a file of the exchange without the equity line
    kept = get(silent, sheet(2026, 120.0, other, public=later))[0]
    assert kept["equity"] == 120.0 and kept["total_debt"] == 40.0
    fuller = sheet(2026, 120.0, other, public=later)
    filled = get(sheet(2026, 100.0, nse), {**fuller, "lines": {**fuller["lines"], "cash": 7.0}})[0]          # a line only the other file has is not lost with its equity
    assert filled["equity"] == 100.0 and filled["cash"] == 7.0

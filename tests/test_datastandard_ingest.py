import json
import math
from datetime import date, datetime, timezone

import pytest

import datastandard_ingest as di
import fundamental_ingest as fi
import fundamental_ratios as fr

T0 = datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc)
CR = 1e7   # invented numbers below are in rupees, as the provider sends them


def _row(i=0, **over):
    """One invented compact-screen row for TESTCO, fiscal years 2025, 2024, 2023 for i = 0, 1, 2: profit falls 10% a year back in time, balance sheet steady."""
    year = 2025 - i
    vals = {"company": "TESTCO", "fiscal_year": year, "period_start": f"{year - 1}-04-01", "period_end": f"{year}-03-31", "basis": "consolidated", "document_id": f"doc-{year}",
            "Revenue from operations": (1000 - 100 * i) * CR, "Other income": 20 * CR, "Finance costs": 30 * CR, "Depreciation depletion and amortisation expense": 40 * CR,
            "Profit before tax": 120 * CR, "Profit or loss attributable to owners of parent": (90 - 9 * i) * CR, "Profit loss for period": 95 * CR,
            "Assets": (1000 - 50 * i) * CR, "Equity": (500 - 50 * i) * CR, "Current assets": 400 * CR, "Current liabilities": 200 * CR, "Inventories": 100 * CR,
            "Trade receivables current": 150 * CR, "Trade payables current": 80 * CR, "Cash and cash equivalents": 50 * CR, "Borrowings current": 110 * CR,
            "Borrowings noncurrent": 150 * CR, "Cash flows from used in operating activities": 130 * CR,
            "Purchase of property plant and equipment classified as investing activities": 35 * CR, "Dividends paid classified as financing activities": 12 * CR}
    vals[di.EPS] = round(9.0 - 0.9 * i, 2)   # owners' profit / EPS = 10 crore shares
    vals.update(over)
    return vals


def _screen(*rows):
    """A compact screen `results` table built from dict rows (columns in the provider's order, plus the always-present reason column)."""
    cols = list(di.META) + ["quarter"] + [n for n in di.LINE_NAMES] + ["reason"]
    return {"columns": [{"name": c} for c in cols], "rows": [[r.get(c) for c in cols] for r in rows]}


def _by(rows):
    """Rows keyed by (period_end, statement) with the stored lines decoded."""
    return {(r["period_end"], r["statement"]): json.loads(r["lines"]) for r in rows}


def test_rupees_become_crore_with_derived_lines():
    """Money lines are divided by 10^7; ebit is operating (pbt + finance costs - other income); debt, liabilities, capex and dividends follow the stated rules."""
    got = _by(di.rows_from_screen(_screen(_row()), observed_at=T0))
    pl, bs, cf = (got[(date(2025, 3, 31), s)] for s in ("profit-loss", "balance-sheet", "cash-flow"))
    assert pl == {"revenue": 1000.0, "other_income": 20.0, "interest_expense": 30.0, "depreciation": 40.0, "pbt": 120.0, "net_profit": 90.0, "ebit": 130.0, "ebitda": 170.0}
    assert bs["total_assets"] == 1000.0 and bs["equity"] == 500.0 and bs["total_debt"] == 260.0 and bs["long_term_debt"] == 150.0 and bs["total_liabilities"] == 500.0
    assert cf == {"cfo": 130.0, "capex": 35.0, "dividends_paid": -12.0}
    assert got[(date(2025, 3, 31), "ratios")] == {"eps": 9.0}   # rupees per share as filed, never divided into crore
    none_paid = _by(di.rows_from_screen(_screen(_row(**{"Dividends paid classified as financing activities": 0})), observed_at=T0))[(date(2025, 3, 31), "cash-flow")]
    assert json.dumps(none_paid["dividends_paid"]) == "0.0"   # a filed zero dividend is stored as plain zero, not -0.0


def test_net_profit_is_the_owners_share_and_falls_back_to_profit_for_the_period():
    """Profit attributable to owners is preferred; when the filing has none the profit for the period is used."""
    assert _by(di.rows_from_screen(_screen(_row()), observed_at=T0))[(date(2025, 3, 31), "profit-loss")]["net_profit"] == 90.0
    got = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": None})), observed_at=T0))
    assert got[(date(2025, 3, 31), "profit-loss")]["net_profit"] == 95.0


def test_without_other_income_pbt_is_not_stored_so_ebit_cannot_include_it():
    """No filed other income: pbt, ebit and ebitda are all left out (the read-time EBIT would otherwise include other income); the rest stays."""
    pl = _by(di.rows_from_screen(_screen(_row(**{"Other income": None})), observed_at=T0))[(date(2025, 3, 31), "profit-loss")]
    assert not {"pbt", "ebit", "ebitda", "other_income"} & set(pl) and pl["revenue"] == 1000.0 and pl["interest_expense"] == 30.0
    zero = _by(di.rows_from_screen(_screen(_row(**{"Other income": 0})), observed_at=T0))[(date(2025, 3, 31), "profit-loss")]
    assert zero["ebit"] == 150.0   # a filed zero is a real zero


def test_a_filed_zero_owners_profit_beside_a_real_profit_is_not_used():
    """Owners' share 0 with a non-zero profit for the period (an unfilled tag in a real filing) falls back to the profit for the period; both zero stays zero."""
    got = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": 0})), observed_at=T0))
    assert got[(date(2025, 3, 31), "profit-loss")]["net_profit"] == 95.0
    both = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": 0, "Profit loss for period": 0})), observed_at=T0))
    assert both[(date(2025, 3, 31), "profit-loss")]["net_profit"] == 0.0


def test_a_tiny_or_wrong_sign_owners_profit_is_not_used_but_a_real_minority_share_is():
    """Owners' share under a tenth of the profit for the period, or of the opposite sign, is a mis-scaled tag (a real filing had 29 beside 1,425); 70 beside 95 is a real minority split."""
    for owners, want in ((7 * CR, 95.0), (-60 * CR, 95.0), (70 * CR, 70.0), (9.5 * CR, 9.5)):
        got = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": owners})), observed_at=T0))
        assert got[(date(2025, 3, 31), "profit-loss")]["net_profit"] == want
    loss = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": -40 * CR, "Profit loss for period": -50 * CR})), observed_at=T0))
    assert loss[(date(2025, 3, 31), "profit-loss")]["net_profit"] == -40.0


def test_owners_profit_is_judged_in_rupees_before_rounding_to_crore():
    """A small company's real owners' share must not be rejected because it rounds to 0.00 crore: 40,000 against 150,000 rupees is 27%, so it is kept."""
    small = di.lines_by_statement({"Profit or loss attributable to owners of parent": 40_000, "Profit loss for period": 150_000})
    assert small["profit-loss"]["net_profit"] == 0.0
    shaved = di.lines_by_statement({"Profit or loss attributable to owners of parent": 40_000, "Profit loss for period": 950 * CR})
    assert shaved["profit-loss"]["net_profit"] == 950.0


def test_only_full_years_are_stored_so_an_interim_balance_sheet_never_poses_as_annual():
    """A short-start, unreadable-start or quarterly period makes no row at all (not even a balance sheet); a missing start with an empty quarter is a full year."""
    for over in ({"period_start": "2024-10-01"}, {"period_start": "garbage"}, {"quarter": "Q4"}):
        assert di.rows_from_screen(_screen(_row(**over)), observed_at=T0) == []
    both = _by(di.rows_from_screen(_screen(_row(), _row(quarter="Q2", period_end="2025-09-30")), observed_at=T0))
    assert {k[0] for k in both} == {date(2025, 3, 31)}
    annual_report = _by(di.rows_from_screen(_screen(_row(period_start=None)), observed_at=T0))
    assert set(annual_report) == {(date(2025, 3, 31), s) for s in di.STATEMENTS}
    assert di.is_year("2024-04-01", date(2025, 3, 31)) and di.is_year("2025-01-01", date(2025, 12, 31)) and di.is_year(None, date(2025, 3, 31))
    assert not di.is_year("2024-04-01", date(2024, 9, 30)) and not di.is_year("2024-04-01", date(2025, 3, 31), "Q4")


def test_rows_with_no_figures_are_skipped_even_with_an_unresolved_company():
    """A prospectus or unresolved-company row (all figures empty) is skipped instead of raising, so one such row cannot stop a whole batch."""
    empty = {n: None for n in di.LINE_NAMES}
    table = _screen(_row(**empty, company="b92e5f7a-b4f1-4c60-84ad-83f479f1ced4", basis="standalone"), _row())
    assert len(di.rows_from_screen(table, observed_at=T0)) == 4


def test_missing_nonfinite_and_boolean_values_are_dropped_but_a_filed_zero_is_kept():
    """None, NaN, infinity, text and True never become a stored number; zero borrowings stay zero debt; an all-empty period makes no row."""
    for bad in (None, math.nan, math.inf, -math.inf, "12", True):
        assert di.crore(bad) is None
    assert di.crore(0) == 0.0 and di.crore(-35 * CR) == -35.0
    got = _by(di.rows_from_screen(_screen(_row(**{"Borrowings current": 0, "Borrowings noncurrent": 0, "Revenue from operations": math.nan})), observed_at=T0))
    assert got[(date(2025, 3, 31), "balance-sheet")]["total_debt"] == 0.0 and "revenue" not in got[(date(2025, 3, 31), "profit-loss")]
    one_missing = _by(di.rows_from_screen(_screen(_row(**{"Borrowings current": 110 * CR, "Borrowings noncurrent": None})), observed_at=T0))
    assert "total_debt" not in one_missing[(date(2025, 3, 31), "balance-sheet")] and one_missing[(date(2025, 3, 31), "balance-sheet")]["equity"] == 500.0
    no_debt = _by(di.rows_from_screen(_screen(_row(**{"Borrowings current": None, "Borrowings noncurrent": None})), observed_at=T0))
    assert "total_debt" not in no_debt[(date(2025, 3, 31), "balance-sheet")]
    blank = {n: None for n in di.LINE_NAMES}
    assert di.rows_from_screen(_screen(_row(**blank)), observed_at=T0) == []


def test_rows_are_public_ninety_days_after_period_end_and_trace_to_their_filing():
    """available_at is period end + 90 days (never before the real filing); the source names the filing's document; the period type is annual."""
    rows = di.rows_from_screen(_screen(_row()), observed_at=T0)
    assert {r["available_at"] for r in rows} == {datetime(2025, 6, 29, tzinfo=timezone.utc)} and {r["observed_at"] for r in rows} == {T0}
    assert {r["source"] for r in rows} == {f"{di.SOURCE}#doc=doc-2025"} and {r["period_type"] for r in rows} == {"annual"}


def test_ratio_pipeline_gives_operating_ebit_ratios_and_free_cash_flow():
    """Fed through ratio_inputs and compute_ratios, three loaded years give margin, leverage, EBIT-based and cash-flow ratios from the stored lines."""
    rows = di.rows_from_screen(_screen(_row(0), _row(1), _row(2)), observed_at=T0)
    years = fi.ratio_inputs(rows, as_of=datetime(2026, 12, 21, tzinfo=timezone.utc))
    assert len(years) == 3 and years[0]["ebit"] == 130.0
    out = fr.compute_ratios(years[0], years[1], years[2], price=100.0, shares=1e7)
    assert out["net_margin"] == pytest.approx(9.0) and out["debt_to_equity"] == pytest.approx(0.52) and out["interest_coverage"] == pytest.approx(130 / 30)


def test_a_period_not_yet_public_is_ignored_by_the_ratio_reader():
    """As of a date before period end + 90 days the year is not available, so a back-test cannot see it early."""
    rows = di.rows_from_screen(_screen(_row(0), _row(1)), observed_at=T0)
    assert len(fi.ratio_inputs(rows, as_of=datetime(2025, 6, 28, tzinfo=timezone.utc))) == 1
    assert len(fi.ratio_inputs(rows, as_of=datetime(2025, 6, 29, tzinfo=timezone.utc))) == 2


def test_bad_inputs_are_refused():
    """A missing column, a bad symbol, an unknown basis, a bad date and one period filed twice with different figures raise."""
    table = _screen(_row())
    table["columns"] = [c for c in table["columns"] if c["name"] != "document_id"]
    with pytest.raises(ValueError, match="lacks columns"):
        di.rows_from_screen(table, observed_at=T0)
    with pytest.raises(ValueError, match="bad symbol"):
        di.rows_from_screen(_screen(_row(company="bad symbol;")), observed_at=T0)
    with pytest.raises(ValueError, match="unknown basis"):
        di.rows_from_screen(_screen(_row(basis="pro-forma")), observed_at=T0)
    with pytest.raises(ValueError):
        di.rows_from_screen(_screen(_row(period_end="not-a-date")), observed_at=T0)
    with pytest.raises(ValueError, match="filed twice"):
        di.rows_from_screen(_screen(_row(), _row(**{"Revenue from operations": 1.0 * CR})), observed_at=T0)
    assert len(di.rows_from_screen(_screen(_row(), _row()), observed_at=T0)) == 8   # an identical repeat is harmless (same row key)


def test_same_figures_from_another_source_are_a_separate_row():
    """The content hash includes the source, so identical numbers from Moneycontrol and from here never collide."""
    lines = {"revenue": 1000.0}
    a = fi.filing_row("TESTCO", date(2025, 3, 31), "consolidated", "profit-loss", lines, observed_at=T0)
    b = fi.filing_row("TESTCO", date(2025, 3, 31), "consolidated", "profit-loss", lines, observed_at=T0, source=di.SOURCE)
    assert a["filing_id"] != b["filing_id"]


def test_fill_only_skips_every_symbol_already_stored_from_any_source():
    """A symbol already in the table is skipped whole (all periods, all statements), so its history never mixes sources; other symbols pass."""
    rows = di.rows_from_screen(_screen(_row(), _row(company="NEWCO")), observed_at=T0)
    kept = di.fill_only(rows, {"TESTCO", "OTHER"})
    assert {r["symbol"] for r in kept} == {"NEWCO"} and len(kept) == 4
    assert di.fill_only(rows, set()) == rows and di.fill_only(rows, {"TESTCO", "NEWCO"}) == []


def test_insert_sql_is_insert_only_and_escapes_quotes():
    """One INSERT with ON CONFLICT DO NOTHING; a quote in any text is doubled; no rows means no statement."""
    rows = di.rows_from_screen(_screen(_row()), observed_at=T0)[:2]
    rows[0] = dict(rows[0], source="x'y")
    sql = di.insert_sql(rows)
    assert sql.startswith("INSERT INTO quant_app.fundamental_filings(") and sql.endswith("ON CONFLICT(filing_id) DO NOTHING")
    assert "'x''y'" in sql and sql.count("::jsonb") == 2 and "'2025-06-29T00:00:00+00:00'" in sql
    assert di.insert_sql([]) == ""


def test_compact_sql_groups_statements_per_period_and_rebuilds_the_row_fields():
    """One tuple per symbol and period carries the three statements side by side (empty text where one is missing); key, availability and source are rebuilt in SQL."""
    rows = di.rows_from_screen(_screen(_row(0), _row(1, **{n: None for n in ("Cash flows from used in operating activities", di.CAPEX, di.DIVIDENDS)})), observed_at=T0)
    sql = di.compact_sql(rows)
    assert sql.startswith("INSERT INTO quant_app.fundamental_filings(") and sql.endswith("ON CONFLICT(filing_id) DO NOTHING")
    assert sql.count("('TESTCO','2025-03-31','c','doc-2025',") == 1 and sql.count("('TESTCO','2024-03-31','c','doc-2024',") == 1
    assert sql.count("}','','{\"eps\":8.1}')") == 1   # 2024 has no cash-flow text: an empty string sits between its balance sheet and its ratios
    assert "sha256(convert_to(src||'|'||sym||'|'||e||'|annual|'||bs||'|'||st||'|'||body" in sql and f"e::date+{di.LAG_DAYS}" in sql and sql.count("::jsonb") == 1
    assert "WHERE body<>'' ON CONFLICT" in sql   # a missing statement (empty text) must not become a row
    assert di.compact_sql([]) == ""
    standalone = di.compact_sql(di.rows_from_screen(_screen(_row(basis="standalone")), observed_at=T0))
    assert "'TESTCO','2025-03-31','s'," in standalone


def test_eps_is_stored_as_filed_rupees_and_gives_the_page_its_share_count():
    """EPS goes into the `ratios` statement undivided; the page's net profit / EPS then yields shares, so P/E, P/B, EV and the yields can be priced."""
    import fundamentals_view as fv
    rows = di.rows_from_screen(_screen(_row()), observed_at=T0)
    ratios = [r for r in rows if r["statement"] == "ratios"]
    assert len(ratios) == 1 and ratios[0]["lines"] == '{"eps":9.0}'
    [(end, lines)] = fi.ratio_years(rows)[:1]
    assert fv.implied_shares(lines) == pytest.approx(1e8)
    got = fr.compute_ratios(lines, price=90.0, shares=fv.implied_shares(lines))
    assert got["pe"] == pytest.approx(10.0) and got["pb"] == pytest.approx(90.0 * 1e8 / CR / 500.0)


def test_other_equity_joins_eps_in_the_ratios_row_and_completes_the_altman_inputs():
    """Other equity (rupees) is stored as retained_earnings in crore beside EPS, never in the balance-sheet row, so Z is defined with a price; unusable values are dropped, a negative reserve is kept."""
    import fundamentals_view as fv
    plain, full = _by(di.rows_from_screen(_screen(_row()), observed_at=T0)), di.rows_from_screen(_screen(_row(**{di.OTHER_EQUITY: 400 * CR})), observed_at=T0)
    got = _by(full)
    assert got[(date(2025, 3, 31), "ratios")] == {"eps": 9.0, "retained_earnings": 400.0} and got[(date(2025, 3, 31), "balance-sheet")] == plain[(date(2025, 3, 31), "balance-sheet")]
    [(end, lines)] = fi.ratio_years(full)[:1]
    z = 1.2 * 200 / 1000 + 1.4 * 400 / 1000 + 3.3 * (120 + 30 - 20) / 1000 + 0.6 * 900 / 500 + 1000 / 1000
    assert fr.altman_z(lines, 90.0, fv.implied_shares(lines)) == pytest.approx(z)
    for bad in (None, float("nan"), "4", True):
        assert _by(di.rows_from_screen(_screen(_row(**{di.OTHER_EQUITY: bad})), observed_at=T0))[(date(2025, 3, 31), "ratios")] == {"eps": 9.0}
    only = _by(di.rows_from_screen(_screen(_row(**{di.OTHER_EQUITY: -5 * CR})), observed_at=T0, eps_only=True))
    assert only == {(date(2025, 3, 31), "ratios"): {"eps": 9.0, "retained_earnings": -5.0}}


def test_a_loss_keeps_its_negative_eps_and_unusable_eps_is_dropped_not_zeroed():
    """A loss-making year keeps a negative EPS (same sign as its loss, so shares still imply); None, NaN, inf, text and bool are dropped; a filed zero is stored as plain 0.0."""
    loss = _by(di.rows_from_screen(_screen(_row(**{"Profit or loss attributable to owners of parent": -50 * CR, "Profit loss for period": -55 * CR, di.EPS: -5.0})), observed_at=T0))
    assert loss[(date(2025, 3, 31), "ratios")] == {"eps": -5.0} and loss[(date(2025, 3, 31), "profit-loss")]["net_profit"] == -50.0
    for bad in (None, float("nan"), float("inf"), "9.0", True):
        got = _by(di.rows_from_screen(_screen(_row(**{di.EPS: bad})), observed_at=T0))
        assert (date(2025, 3, 31), "ratios") not in got and (date(2025, 3, 31), "profit-loss") in got
    zero = di.rows_from_screen(_screen(_row(**{di.EPS: -0.0})), observed_at=T0)
    assert [r["lines"] for r in zero if r["statement"] == "ratios"] == ['{"eps":0.0}']


def test_compact_sql_carries_the_ratios_statement_with_the_same_key_as_the_python_row():
    """The SQL-side key (source|symbol|end|annual|basis|statement|lines) must equal the Python key, or a re-run would insert duplicates."""
    import hashlib
    rows = di.rows_from_screen(_screen(_row()), observed_at=T0)
    sql = di.compact_sql(rows)
    assert "('ratios',rt)" in sql and "'{\"eps\":9.0}')".replace('\\"', '"') in sql
    r = next(x for x in rows if x["statement"] == "ratios")
    assert r["filing_id"] == hashlib.sha256(f"{r['source']}|TESTCO|2025-03-31|annual|consolidated|ratios|{r['lines']}".encode()).hexdigest()


def test_a_period_with_a_balance_sheet_but_no_income_figures_is_not_stored():
    """A balance sheet with no profit-and-loss lines (seen: a half-year filing at a new year end) would become the newest 'year' and blank every income ratio, so it is dropped;
    a row that has EPS alone (the backfill case) is still kept."""
    income = ("Revenue from operations", "Other income", "Finance costs", "Depreciation depletion and amortisation expense", "Profit before tax",
              "Profit or loss attributable to owners of parent", "Profit loss for period")
    bs_only = {n: None for n in income}
    assert di.rows_from_screen(_screen(_row(**bs_only)), observed_at=T0) == []   # EPS beside no income figures does not keep the period either
    assert di.rows_from_screen(_screen(_row(**{**bs_only, di.EPS: None})), observed_at=T0) == []


def test_eps_backfill_keeps_only_ratios_rows_and_sql_inserts_them_only_for_stored_periods():
    """`eps_only` (companies stored before EPS was read) yields ratios rows alone, whatever else the screen carries; the SQL adds a row only where that period's profit-loss row exists."""
    rows = di.rows_from_screen(_screen(_row()), observed_at=T0, eps_only=True)
    assert [r["statement"] for r in rows] == ["ratios"] and rows[0]["lines"] == '{"eps":9.0}'
    only = _row(**{n: None for n in di.LINE_NAMES if n != di.EPS})
    assert [r["statement"] for r in di.rows_from_screen(_screen(only), observed_at=T0, eps_only=True)] == ["ratios"]
    assert di.rows_from_screen(_screen(only), observed_at=T0) == []   # the normal load never lets EPS alone create a period
    guarded, plain = di.compact_sql(rows, only_existing=True), di.compact_sql(rows)
    assert "EXISTS (SELECT 1 FROM quant_app.fundamental_filings f WHERE f.symbol=p.sym AND f.period_end=p.e::date AND f.basis=p.bs AND f.statement='profit-loss')" in guarded
    assert "'','','','{\"eps\":9.0}')" in plain   # a backfill tuple has no profit, balance-sheet or cash-flow text: all three stay empty, never "{}"
    assert "EXISTS" not in plain and guarded.endswith("ON CONFLICT(filing_id) DO NOTHING")


def test_eps_keeps_the_precision_it_was_filed_with():
    """A tiny filed EPS is stored unrounded (rounding 0.00004 to 0.0 would make the page reject it)."""
    got = _by(di.rows_from_screen(_screen(_row(**{di.EPS: 0.00014})), observed_at=T0))
    assert got[(date(2025, 3, 31), "ratios")] == {"eps": 0.00014}


def test_figures_for_fifteen_months_under_a_twelve_month_label_are_not_stored():
    """The provider's `covers_period` says the figures span another length than the dates: dropped. Empty: stored as usual."""
    table = _screen(_row(), _row(company="BBB"))
    table["columns"].append({"name": "covers_period"})
    table["rows"] = [table["rows"][0] + [None], table["rows"][1] + [{"start": "2025-01-01", "end": "2026-03-31", "months": 15}]]
    kept = {r["symbol"] for r in di.rows_from_screen(table, observed_at=T0)}
    assert kept == {_row()["company"]}

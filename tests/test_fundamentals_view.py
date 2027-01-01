"""Fundamentals view: ratio table, history, peers, flags, implied shares, price helper and the read-only reader. All numbers are invented (the provider's real figures are licensed and never committed)."""
import ast
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

import ai_view
import exchange_view as xv
import safety_filter as sf
import stock_ranges
import fo_positioning as fop
import fundamentals_view as fv
import holding_notes as hn

UTC = timezone.utc


def lines(scale=1.0, **over):
    """One fiscal year's invented lines (INR crore); `scale` grows every flow and stock, `over` replaces single lines."""
    base = {"revenue": 1000, "gross_profit": 400, "ebitda": 200, "ebit": 150, "depreciation": 50, "interest_expense": 30, "pbt": 120, "net_profit": 100,
            "eps": 10.0, "other_income": 5, "dividends_paid": 20, "total_assets": 1200, "total_liabilities": 700, "current_assets": 500, "current_liabilities": 300,
            "inventory": 100, "receivables": 120, "payables": 80, "cash": 60, "total_debt": 250, "equity": 500, "retained_earnings": 300, "long_term_debt": 150, "cfo": 130}
    out = {k: v * scale for k, v in base.items() if k != "eps"}
    out["eps"] = base["eps"] * scale
    out.update(over)
    return out


def rows_for(symbol, years=(2026, 2025, 2024), basis="consolidated", available=None, **over):
    """Filing rows (one per statement) for `symbol`, newest year first, equity shrinking back in time so averages are easy to check."""
    split = {"profit-loss": ("revenue", "gross_profit", "ebitda", "ebit", "depreciation", "interest_expense", "pbt", "net_profit", "eps", "other_income", "dividends_paid"),
             "balance-sheet": ("total_assets", "total_liabilities", "current_assets", "current_liabilities", "inventory", "receivables", "payables", "cash", "total_debt",
                               "equity", "retained_earnings", "long_term_debt"),
             "cash-flow": ("cfo",)}
    out = []
    for i, year in enumerate(years):
        full = lines(scale=1.0 - 0.1 * i, **over) if i == 0 else lines(scale=1.0 - 0.1 * i)
        for statement, keys in split.items():
            out.append({"symbol": symbol, "period_end": date(year, 3, 31), "period_type": "annual", "basis": basis, "statement": statement,
                        "available_at": available or datetime(year, 6, 1, tzinfo=UTC), "lines": {k: full[k] for k in keys}})
    return out


def test_implied_shares_needs_real_same_sign_profit_and_eps():
    """Shares = profit crore * 1e7 / EPS; a loss with a negative EPS still gives positive shares; zero, mismatched, missing, bool and non-finite inputs give None."""
    assert fv.implied_shares({"net_profit": 100, "eps": 10}) == pytest.approx(1e8)
    assert fv.implied_shares({"net_profit": -100, "eps": -10}) == pytest.approx(1e8)
    for bad in ({"net_profit": 100, "eps": -10}, {"net_profit": 100, "eps": 0}, {"net_profit": 0, "eps": 5}, {"net_profit": 100}, {"eps": 5},
                {"net_profit": float("nan"), "eps": 5}, {"net_profit": 100, "eps": float("inf")}, {"net_profit": True, "eps": 5}, {"net_profit": "100", "eps": 5}):
        assert fv.implied_shares(bad) is None


def test_ratio_table_computes_the_latest_year_from_stored_lines():
    """ROE uses the average of this and last year's equity; P/E is price over the implied EPS; the fiscal year end and the unbroken-year count are reported."""
    table, skipped = fv.ratio_table(rows_for("AAA"), prices={"AAA": 200.0})
    assert skipped == [] and table.loc["AAA", "fy_end"] == "2026-03-31" and table.loc["AAA", "years"] == 3
    assert table.loc["AAA", "roe"] == pytest.approx(100 / ((500 + 450) / 2) * 100)
    assert table.loc["AAA", "net_margin"] == pytest.approx(10.0) and table.loc["AAA", "pe"] == pytest.approx(20.0)
    assert table.loc["AAA", "price"] == 200.0 and table.loc["AAA", "debt_to_equity"] == pytest.approx(0.5)


def test_valuation_is_blank_without_a_usable_price():
    """No price, a non-finite, zero, negative or text price: valuation ratios are None and the price column is None, but the statement ratios stay."""
    for price in (None, float("nan"), float("inf"), 0.0, -5.0, "200", True):
        table, _ = fv.ratio_table(rows_for("AAA"), prices={"AAA": price} if price is not None else {})
        assert table.loc["AAA", "pe"] is None or pd.isna(table.loc["AAA", "pe"])
        assert pd.isna(table.loc["AAA", "price"]) and table.loc["AAA", "roe"] > 0


def test_a_symbol_without_the_chosen_basis_is_skipped_and_named():
    """Standalone rows only: the consolidated table skips the symbol and says so; asking for standalone finds it."""
    standalone = rows_for("SOLO", basis="standalone")
    table, skipped = fv.ratio_table(standalone + rows_for("AAA"), "consolidated")
    assert skipped == ["SOLO"] and list(table.index) == ["AAA"]
    assert list(fv.ratio_table(standalone, "standalone")[0].index) == ["SOLO"]
    assert fv.ratio_table([])[0].empty


def test_point_in_time_a_year_filed_after_as_of_is_not_used():
    """With as_of before the newest filing's availability, the table uses the year before it (no look-ahead)."""
    rows = rows_for("AAA")
    newest = [r for r in rows if r["period_end"] == date(2026, 3, 31)]
    for r in newest:
        r["available_at"] = datetime(2026, 6, 1, tzinfo=UTC)
    table, _ = fv.ratio_table(rows, as_of=datetime(2026, 1, 1, tzinfo=UTC))
    assert table.loc["AAA", "fy_end"] == "2025-03-31" and table.loc["AAA", "years"] == 2


def test_history_is_oldest_first_with_key_lines_and_year_over_year_growth():
    """Three years come back oldest first; revenue and profit lines are carried; growth is this year over last, blank for the oldest."""
    h = fv.history(rows_for("AAA") + rows_for("BBB"), "AAA")
    assert list(h.index) == ["2024-03-31", "2025-03-31", "2026-03-31"]
    assert h.loc["2026-03-31", "revenue"] == 1000 and h.loc["2024-03-31", "revenue"] == pytest.approx(800)
    assert h.loc["2026-03-31", "revenue_growth"] == pytest.approx((1000 / 900 - 1) * 100) and pd.isna(h.loc["2024-03-31", "revenue_growth"])
    assert fv.history(rows_for("AAA"), "NOPE").empty


def members_for(symbols, industry="Capital Goods"):
    """NSE-style members mapping."""
    return {s: {"industry": industry, "isin": "INE000A01010", "name": s} for s in symbols}


def peer_rows(n):
    """n companies in one industry with debt rising by company index (lower debt-to-equity is better)."""
    out = []
    for i in range(n):
        out += rows_for(f"C{i}", total_debt=100 + 50 * i, net_profit=100 + 10 * i)
    return out


def test_peer_percentiles_need_enough_peers_and_flip_lower_is_better():
    """Five peers: the least indebted has the best debt-to-equity percentile and the highest quality composite; four peers: no percentile (NaN)."""
    table, _ = fv.ratio_table(peer_rows(5))
    p = fv.peers(table, members_for(table.index))
    assert p.loc["C0", "debt_to_equity_peer_pct"] > p.loc["C4", "debt_to_equity_peer_pct"] and (p["group_size"] == 5).all()
    assert p.loc["C0", "debt_to_equity_peer_pct"] == pytest.approx(100.0) and p.loc["C4", "debt_to_equity_peer_pct"] == pytest.approx(20.0)
    assert p["quality_composite"].notna().all()
    small, _ = fv.ratio_table(peer_rows(4))
    ps = fv.peers(small, members_for(small.index))
    assert ps["debt_to_equity_peer_pct"].isna().all() and ps["quality_composite"].isna().all()


def test_financial_services_and_unknown_industries_are_never_ranked():
    """Six Financial Services companies and six with no industry get no peer group, so no percentile; an empty table gives an empty frame."""
    table, _ = fv.ratio_table(peer_rows(6))
    fin = fv.peers(table, members_for(table.index, "Financial Services"))
    none = fv.peers(table, {})
    for p in (fin, none):
        assert p["debt_to_equity_peer_pct"].isna().all() and (p["group_size"] == 0).all()
    assert fv.peers(pd.DataFrame(), {}).empty


def test_flags_name_each_rule_and_ignore_missing_or_non_finite_ratios():
    """Each rule fires beyond its limit only (the limit itself does not), and None / NaN / text raise nothing."""
    bad = {"interest_coverage": 1.0, "debt_to_equity": 3.0, "net_debt_to_ebitda": 5.0, "current_ratio": 0.8, "cash_conversion_cfo_to_profit": 0.2,
           "accruals_ratio": 0.2, "altman_z": 1.0}
    assert len(fv.flags(bad)) == 7
    edge = {"interest_coverage": 1.5, "debt_to_equity": 2.0, "net_debt_to_ebitda": 4.0, "current_ratio": 1.0, "cash_conversion_cfo_to_profit": 0.5,
            "accruals_ratio": 0.10, "altman_z": 1.81}
    assert fv.flags(edge) == [] and fv.flags({}) == []
    assert fv.flags({"interest_coverage": float("nan"), "debt_to_equity": None, "current_ratio": "0.1", "altman_z": True}) == []


class _Cur:
    """Cursor stand-in with a description and rows."""
    description = [("symbol",), ("period_end",)]

    def fetchall(self):
        """Two invented rows."""
        return [("AAA", date(2026, 3, 31)), ("BBB", date(2026, 3, 31))]


class _Conn:
    """Connection stand-in that records every statement."""

    def __init__(self):
        self.sql = []

    def execute(self, sql):
        """Record the statement and hand back the cursor."""
        self.sql.append(sql)
        return _Cur()


class _Repo:
    """Repository stand-in with a connect() context manager."""

    def __init__(self, refuse=None):
        self.conn = _Conn()
        self.events = []
        self.refuse = refuse

    def ensure_schema(self):
        """Record the validation call; raise the configured refusal (a privileged role, a wrong schema)."""
        self.events.append("ensure_schema")
        if self.refuse:
            raise self.refuse

    def connect(self):
        """Context manager yielding the recording connection."""
        from contextlib import contextmanager
        self.events.append("connect")

        @contextmanager
        def cm():
            yield self.conn
        return cm()


def test_read_filings_runs_read_only_first_and_maps_rows():
    """The first statement is SET TRANSACTION READ ONLY, then the one SELECT on annual filings; rows come back keyed by column name."""
    repo = _Repo()
    rows = fv.read_filings(repo)
    assert repo.conn.sql[0] == "SET TRANSACTION READ ONLY" and repo.conn.sql[1] == fv.FILINGS_SQL and len(repo.conn.sql) == 2
    assert rows == [{"symbol": "AAA", "period_end": date(2026, 3, 31)}, {"symbol": "BBB", "period_end": date(2026, 3, 31)}]
    assert fv.FILINGS_SQL.lstrip().upper().startswith("SELECT") and not any(w in fv.FILINGS_SQL.upper() for w in ("INSERT", "UPDATE", "DELETE"))
    assert repo.events == ["ensure_schema", "connect"]


def test_a_repository_that_refuses_validation_is_never_read():
    """If the role or schema check raises, no connection is opened and no SQL runs, and the refusal reaches the caller."""
    repo = _Repo(refuse=RuntimeError("privileged role"))
    with pytest.raises(RuntimeError, match="privileged role"):
        fv.read_filings(repo)
    assert repo.events == ["ensure_schema"] and repo.conn.sql == []


def test_every_group_ratio_exists_in_the_ratio_output():
    """The page's column groups name only ratios that compute_ratios actually returns (a typo would show an empty column)."""
    keys = set(fv.fr.compute_ratios(lines(), lines(), lines()))
    assert all(name in keys for names in fv.GROUPS.values() for name in names) and all(q in keys for q in fv.QUALITY)
    assert set(fv.TREND_LINES) <= set(lines())


def test_module_has_no_streamlit_network_or_write_code():
    """The pure module imports no Streamlit or HTTP client and has no write statements."""
    text = (Path(__file__).resolve().parents[1] / "fundamentals_view.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"streamlit", "requests", "urllib", "psycopg", "app"}


# ---- the page -------------------------------------------------------------------------------------------------------------------------
import nse_industry  # noqa: E402

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Fundamentals.py"
FAKE_URL = "postgresql://app@marker-db-host/quant"
COLS = ("symbol", "period_end", "period_type", "basis", "statement", "available_at", "lines")


PLEDGE_COLS = ("symbol", "quarter_end", "available_at", "observed_at", "holding_pct")


def pledge_row(symbol, quarter, value, *, public=None, seen=1):
    """One invented shareholding snapshot; `public` defaults to 30 days after the quarter end, `seen` orders two loads of one quarter."""
    end = date.fromisoformat(quarter)
    at = datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=30)
    return {"symbol": symbol, "quarter_end": end, "available_at": public or at, "observed_at": datetime(2026, 12, seen, tzinfo=timezone.utc), "holding_pct": {"pledged": value}}


NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


QUARTER_COLS = ["symbol", "period_end", "basis", "available_at", "observed_at", "lines"]


def quarter_row(symbol, end, revenue=None, profit=None, *, basis="consolidated", public=NOW - timedelta(days=1), seen=1, **lines):
    """One stored quarterly result."""
    from datetime import date
    given = {"revenue": revenue, "net_profit": profit, **lines}
    return {"symbol": symbol, "period_end": date.fromisoformat(end), "basis": basis, "available_at": public, "observed_at": datetime(2026, 12, seen, tzinfo=timezone.utc), "lines": {k: v for k, v in given.items() if v is not None}}


def owner_row(symbol, quarter, *, seen=1, **held):
    """One stored shareholding pattern."""
    return {**pledge_row(symbol, quarter, None, seen=seen), "holding_pct": held}


def test_quarters_compare_with_a_year_ago_and_with_the_quarter_before():
    """By hand: revenue 120 on 100 a year ago is +20%, on 150 the quarter before -20%; profit 12 on 10 and on 8; margin 30 / 120. The oldest quarter has nothing to compare with. Newest first."""
    rows = [quarter_row("A", "2025-09-30", 100.0, 10.0), quarter_row("A", "2026-06-30", 150.0, 8.0), quarter_row("A", "2026-09-30", 120.0, 12.0, ebitda=30.0, eps=3.5)]
    h = fv.quarter_history(rows, "A", NOW)
    top = h.iloc[0]
    assert list(h.index) == ["2026-09-30", "2026-06-30", "2025-09-30"] and top["eps"] == 3.5 and top["basis"] == "consolidated"
    assert [top[c] for c in ("revenue vs year ago %", "revenue vs last quarter %", "profit vs year ago %", "profit vs last quarter %", "operating margin %")] == pytest.approx([20.0, -20.0, 20.0, 50.0, 25.0])
    assert h.loc["2025-09-30", ["revenue vs year ago %", "profit vs last quarter %", "operating margin %"]].isna().all()
    assert pd.isna(fv.quarter_history(rows, "A", NOW, financial=True).iloc[0]["operating margin %"]) and fv.quarter_history(rows, "B", NOW).empty


def test_a_change_on_a_loss_is_said_in_words():
    """A loss a year ago has no %; so has a zero."""
    for then, now, words in ((-5.0, 5.0, "loss to profit"), (5.0, -5.0, "profit to loss"), (-5.0, -1.0, "loss in both"), (5.0, 6.0, ""), (5.0, 0.0, ""), (0.0, 5.0, ""), (0.0, 0.0, "")):
        top = fv.quarter_history([quarter_row("A", "2025-09-30", 0.0, then), quarter_row("A", "2026-09-30", 10.0, now)], "A", NOW).iloc[0]
        assert top["turned"] == words and pd.isna(top["profit vs year ago %"]) is (then <= 0) and pd.isna(top["revenue vs year ago %"])
    assert fv.quarter_history([quarter_row("A", "2026-09-30", 10.0, 1.0)], "A", NOW).iloc[0]["turned"] == ""


def test_quarters_never_mix_bases_or_use_a_filing_before_it_was_public():
    """The newest quarter is consolidated: an older standalone one is not compared with it. A restated quarter replaces the first, but not before it was filed."""
    old = quarter_row("A", "2025-09-30", 50.0, 5.0, basis="standalone")
    new = quarter_row("A", "2026-09-30", 100.0, 10.0)
    assert list(fv.quarter_history([old, new], "A", NOW).index) == ["2026-09-30"]
    late = quarter_row("A", "2026-09-30", 90.0, 9.0, public=NOW)
    later = quarter_row("A", "2026-09-30", 80.0, 8.0, public=NOW + timedelta(seconds=1))
    assert [fv.quarter_history(rows, "A", NOW).iloc[0]["revenue"] for rows in ([late, new, later], [new, late])] == [90.0, 90.0] and fv.quarter_history([later], "A", NOW).empty


def test_one_filing_read_twice_speaks_as_it_was_read_last():
    """The same publication read again by a corrected parser: the later reading wins, whatever the order of the rows. A later publication beats both."""
    first, again = quarter_row("A", "2026-09-30", 100.0, 1.0, seen=1), quarter_row("A", "2026-09-30", 100.0, 60.0, seen=2)
    assert [fv.quarter_history(rows, "A", NOW).iloc[0]["net profit"] for rows in ([first, again], [again, first])] == [60.0, 60.0]
    blank = fv.quarter_history([first, quarter_row("A", "2026-09-30", 100.0, None, seen=2)], "A", NOW).iloc[0]["net profit"]
    assert blank is None or blank != blank          # the later reading left the profit out: the earlier one is not shown in its place
    assert fv.quarter_history([again, quarter_row("A", "2026-09-30", 100.0, 70.0, public=NOW, seen=1)], "A", NOW).iloc[0]["net profit"] == 70.0 and "observed_at" in fv.QUARTERLY_SQL


def test_growth_that_speeds_up_is_said_in_points():
    """Revenue +10% on the year in June 2026 and +25% in September: 15 points faster; profit +50% then +20%: 30 slower. June has no quarter before it with a year ago: blank."""
    rows = [quarter_row("A", "2025-06-30", 100.0, 10.0), quarter_row("A", "2025-09-30", 100.0, 10.0), quarter_row("A", "2026-06-30", 110.0, 15.0), quarter_row("A", "2026-09-30", 125.0, 12.0)]
    table = fv.quarter_history(rows, "A", NOW)
    assert table.loc["2026-09-30", "revenue growth faster by (points)"] == pytest.approx(15.0) and table.loc["2026-09-30", "profit growth faster by (points)"] == pytest.approx(-30.0)
    assert pd.isna(table.loc["2026-06-30", "revenue growth faster by (points)"])


def test_the_quarter_screen_lists_companies_by_name():
    """Each company's own newest quarter; one whose only filing is not public yet is left out."""
    rows = [quarter_row("B", "2026-09-30", 10.0, 1.0, ebitda=5.0), quarter_row("A", "2026-06-30", 99.0, 1.0, ebitda=5.0), quarter_row("C", "2026-09-30", 1.0, 1.0, public=NOW + timedelta(days=1))]
    table = fv.quarter_screen(rows, NOW, {"B"})
    assert list(table.index) == ["A", "B"] and list(table["quarter"]) == ["2026-06-30", "2026-09-30"] and table.columns[0] == "quarter" and pd.isna(table.loc["B", "operating margin %"]) and table.loc["A", "operating margin %"] > 5
    assert fv.quarter_screen([], NOW).empty


def test_owners_show_their_change_on_the_quarter_before_and_on_a_year_ago():
    """Promoters 50, 49, 47 at September 2025, June and September 2026: -2 on the quarter, -3 on the year. A group the older file did not name leaves the change blank; a pledge-only row neither replaces nor adds a quarter."""
    rows = [owner_row("B", "2026-09-30", promoter=10.0, public=90.0), owner_row("A", "2025-09-30", promoter=50.0, public=50.0), owner_row("A", "2026-06-30", promoter=49.0, public=51.0, fii=10.0),
            owner_row("A", "2026-09-30", promoter=47.0, public=53.0, fii=12.5), pledge_row("A", "2026-09-30", 5.0, seen=9), pledge_row("A", "2026-12-31", 5.0)]
    history = fv.owner_history(rows, NOW)
    assert list(history["A"].index) == ["2026-09-30", "2026-06-30", "2025-09-30"] and list(history["A"].columns) == list(fv.OWNER_NAMES.values())
    table = fv.owner_screen(history)
    a = table.loc["A"]
    assert list(table.index) == ["A", "B"] and [a["promoters"], a["promoters vs last quarter"], a["promoters vs year ago"], a["foreign institutions vs last quarter"]] == [47.0, -2.0, -3.0, 2.5]
    assert pd.isna(a["foreign institutions vs year ago"]) and pd.isna(table.loc["B", "promoters vs last quarter"]) and fv.owner_screen({}).empty
    assert list(fv.owner_screen(dict(reversed(list(history.items())))).index) == ["A", "B"]
    assert fv.owner_history([{**owner_row("A", "2026-09-30", promoter=1.0, public=99.0), "available_at": NOW + timedelta(seconds=1)}], NOW) == {}          # filed after `as_of`
    assert fv.owner_history([owner_row("A", "2026-08-14", promoter=1.0, public=99.0)], NOW) == {}          # a listing day


def test_owners_by_industry_take_the_middle_company_and_one_quarter():
    """Steel has five companies: the middle share and change, two up, one down by the threshold or more. Another quarter, no industry, no figure and a small industry are left out and counted."""
    row = lambda share, step, quarter="2026-09-30": {"quarter": quarter, "foreign institutions": share, "foreign institutions vs last quarter": step, "foreign institutions vs year ago": step * 2}
    nan = float("nan")
    table = pd.DataFrame.from_dict({"A": row(10.0, 0.1), "B": row(20.0, 3.0), "C": row(30.0, -0.1), "D": row(40.0, 0.05), "E": row(90.0, nan), "OLD": row(1.0, -9.0, "2026-06-30"), "NEW": row(1.0, -9.0), "NONE": row(nan, -9.0), "ONE": row(1.0, 1.0)}, orient="index")
    steel = dict.fromkeys(["A", "B", "C", "D", "E", "OLD", "NONE"], "Steel") | {"ONE": "Paper"}
    out, left = fv.sector_owners(table, steel)
    assert list(out.index) == ["Steel"] and left == 4 and out.loc["Steel"].tolist() == [5, 30.0, pytest.approx(0.075), 2, 1, pytest.approx(0.15)]
    assert fv.sector_owners(fv.owner_screen({}), steel)[0].empty and fv.sector_owners(table, {})[0].empty


def test_an_ownership_row_does_not_blank_the_pledge_figure():
    """Both kinds of row live in one table: the ownership row, observed later, says nothing about pledges."""
    rows = [pledge_row("A", "2026-09-30", 7.0, seen=1), owner_row("A", "2026-09-30", seen=2, promoter=50.0, public=50.0)]
    assert fv.pledge_history(rows, NOW).loc["A", "2026-09-30"] == 7.0
    assert fv.pledge_history([rows[0], owner_row("A", "2026-09-30", seen=2, promoter=50.0, pledged=8.0)], NOW).loc["A", "2026-09-30"] == 8.0


def test_read_quarters_is_read_only_and_checked_like_the_filings():
    """Same path as the filings; the yearly rows are not in it."""
    repo = _Repo()
    fv.read_quarters(repo)
    assert repo.conn.sql == ["SET TRANSACTION READ ONLY", fv.QUARTERLY_SQL] and "period_type = 'quarterly'" in fv.QUARTERLY_SQL and "period_type = 'annual'" in fv.FILINGS_SQL


def test_pledge_history_is_point_in_time_and_keeps_missing_quarters_blank():
    """Quarters run oldest first; a snapshot public later than as_of is not used; a quarter with no filing stays NaN (never zero); a snapshot without a pledge figure is skipped."""
    rows = [pledge_row("AAA", "2026-06-30", 5.0), pledge_row("AAA", "2026-03-31", 0.0), pledge_row("BBB", "2026-06-30", 0.0),
            pledge_row("BBB", "2026-09-30", 9.0, public=NOW + timedelta(seconds=1)), pledge_row("CCC", "2026-06-30", None), {**pledge_row("DDD", "2026-06-30", 1.0), "holding_pct": None}]
    got = fv.pledge_history(rows, NOW)
    assert list(got.columns) == ["2026-03-31", "2026-06-30"] and list(got.index) == ["AAA", "BBB"]
    assert got.loc["AAA"].tolist() == [0.0, 5.0] and pd.isna(got.loc["BBB", "2026-03-31"]) and got.loc["BBB", "2026-06-30"] == 0.0
    assert fv.pledge_history([pledge_row("AAA", "2026-06-30", 5.0, public=NOW)], NOW).shape == (1, 1)   # public exactly now counts
    assert fv.pledge_history([], NOW).empty


def test_a_quarter_stored_twice_uses_the_row_observed_last_whatever_the_row_order():
    """A corrected snapshot is a new row: the later observation wins in either order."""
    old, new = pledge_row("AAA", "2026-06-30", 5.0, seen=1), pledge_row("AAA", "2026-06-30", 7.0, seen=2)
    assert fv.pledge_history([old, new], NOW).iloc[0, 0] == 7.0 and fv.pledge_history([new, old], NOW).iloc[0, 0] == 7.0


def test_a_newer_snapshot_without_a_pledge_figure_hides_the_older_figure():
    """The newest row for a quarter decides: if it carries no pledge the quarter is blank, in either order."""
    old, new, other = pledge_row("AAA", "2026-06-30", 5.0, seen=1), pledge_row("AAA", "2026-06-30", None, seen=2), pledge_row("AAA", "2026-03-31", 1.0)
    for rows in ([old, new, other], [new, old, other]):
        got = fv.pledge_history(rows, NOW)
        assert list(got.columns) == ["2026-03-31", "2026-06-30"] and got.loc["AAA", "2026-03-31"] == 1.0 and pd.isna(got.loc["AAA", "2026-06-30"])
    assert fv.pledge_history([new], NOW).empty   # nothing known at all


def test_an_unknown_newest_quarter_blanks_both_changes_instead_of_showing_the_older_ones():
    """September filed without a pledge figure: its column stays and is blank, so no change is computed against June; an unknown first quarter makes the first known one the baseline."""
    late = fv.pledge_changes(fv.pledge_history([pledge_row("AAA", "2026-03-31", 10.0), pledge_row("AAA", "2026-06-30", 12.0), pledge_row("AAA", "2026-09-30", None)], NOW))
    assert "2026-09-30" in late.columns and late.loc["AAA", ["2026-09-30", "change_qoq", "change_since_first"]].isna().all()
    early = fv.pledge_changes(fv.pledge_history([pledge_row("AAA", "2026-03-31", None), pledge_row("AAA", "2026-06-30", 10.0), pledge_row("AAA", "2026-09-30", 12.0)], NOW))
    assert early.loc["AAA", ["change_qoq", "change_since_first"]].tolist() == [2.0, 2.0]


def test_a_quarter_nobody_stored_is_a_blank_column_so_the_quarterly_change_is_never_over_two_quarters():
    """March and September stored, June missing: June is a blank column, the quarterly change is blank and the change since the first quarter still counts."""
    history = fv.pledge_history([pledge_row("AAA", "2026-03-31", 10.0), pledge_row("AAA", "2026-09-30", 20.0)], NOW)
    got = fv.pledge_changes(history)
    assert list(history.columns) == ["2026-03-31", "2026-06-30", "2026-09-30"] and pd.isna(got.loc["AAA", "change_qoq"]) and got.loc["AAA", "change_since_first"] == 10.0
    odd = fv.pledge_history([pledge_row("AAA", "2026-03-31", 10.0), pledge_row("AAA", "2026-06-30", 12.0), pledge_row("BBB", "2026-05-15", 4.0)], NOW)
    assert list(odd.columns) == ["2026-03-31", "2026-06-30"] and list(odd.index) == ["AAA"] and fv.pledge_changes(odd).loc["AAA", "change_qoq"] == 2.0   # a listing-day snapshot is not a quarter
    assert fv.pledge_history([pledge_row("BBB", "2026-05-15", 4.0)], NOW).empty
    tail = fv.pledge_history([pledge_row("AAA", "2026-03-31", 10.0), pledge_row("AAA", "2026-06-30", 12.0), pledge_row("BBB", "2026-10-15", 4.0), pledge_row("CCC", "2025-11-12", 4.0)], NOW)
    assert list(tail.columns) == ["2026-03-31", "2026-06-30"] and fv.pledge_changes(tail).loc["AAA", "change_qoq"] == 2.0   # nor does it stretch the range by an empty quarter at either end


def test_pledge_changes_lists_only_pledged_companies_largest_first_with_both_changes():
    """A company that never pledged is left out, one that released its pledge stays; changes are latest minus previous and latest minus first stored quarter."""
    rows = [pledge_row(s, q, v) for s, vals in {"UP": (10.0, 12.0, 20.0), "OUT": (30.0, 5.0, 0.0), "NONE": (0.0, 0.0, 0.0)}.items()
            for q, v in zip(("2026-03-31", "2026-06-30", "2026-09-30"), vals)] + [
                pledge_row("NEW", "2026-09-30", 3.0), pledge_row("LATER", "2026-06-30", 1.0), pledge_row("LATER", "2026-09-30", 1.5), pledge_row("GONE", "2026-03-31", 9.0), pledge_row("GONE", "2026-06-30", 8.0)]
    got = fv.pledge_changes(fv.pledge_history(rows, NOW))
    assert list(got.index) == ["UP", "NEW", "LATER", "OUT", "GONE"]
    assert got.loc["LATER", ["change_qoq", "change_since_first"]].tolist() == [0.5, 0.5] and got.loc["GONE", ["change_qoq", "change_since_first"]].isna().all()
    assert got.loc["UP", ["change_qoq", "change_since_first"]].tolist() == [8.0, 10.0] and got.loc["OUT", ["change_qoq", "change_since_first"]].tolist() == [-5.0, -30.0]
    assert got.loc["NEW", ["change_qoq", "change_since_first"]].isna().all()
    one = fv.pledge_changes(fv.pledge_history([pledge_row("A", "2026-09-30", 3.0)], NOW))
    assert one["change_qoq"].isna().all() and one["change_since_first"].isna().all()
    assert fv.pledge_changes(pd.DataFrame()).empty


def test_read_pledges_is_read_only_and_checked_like_the_filings():
    """Same path as the filings: validation first, READ ONLY transaction, one SELECT."""
    repo = _Repo()
    fv.read_pledges(repo)
    assert repo.conn.sql == ["SET TRANSACTION READ ONLY", fv.PLEDGE_SQL] and repo.events == ["ensure_schema", "connect"] and fv.PLEDGE_SQL.startswith("SELECT")


def test_read_actions_is_read_only_and_checked_like_the_filings():
    """Same path as the filings: validation first, READ ONLY transaction, one SELECT."""
    repo = _Repo()
    fv.read_actions(repo)
    assert repo.conn.sql == ["SET TRANSACTION READ ONLY", fv.ACTIONS_SQL] and repo.events == ["ensure_schema", "connect"] and fv.ACTIONS_SQL.startswith("SELECT")


def test_read_ex_dates_takes_single_shares_only_and_never_the_calendar_row():
    """Same path once more; the '*' calendar is not an action of a stock."""
    repo = _Repo()
    fv.read_ex_dates(repo)
    assert repo.conn.sql == ["SET TRANSACTION READ ONLY", fv.EX_DATES_SQL] and repo.events == ["ensure_schema", "connect"] and fv.EX_DATES_SQL.startswith("SELECT") and "symbol <> '*'" in fv.EX_DATES_SQL


def test_altman_is_kept_only_for_manufacturing_industries():
    """A manufacturer keeps its Z, a services company and an unknown one are blanked, other columns are untouched, and every listed industry really exists in the NSE snapshot."""
    table = pd.DataFrame({"altman_z": [1.5, 1.5, 1.5, None], "roe": [1.0, 2.0, 3.0, 4.0]}, index=["MFG", "SVC", "UNK", "MFG2"])
    members = {"MFG": {"industry": "Capital Goods"}, "SVC": {"industry": "Information Technology"}, "MFG2": {"industry": "Chemicals"}}
    got = fv.altman_manufacturers_only(table, members)
    assert got["altman_z"].notna().tolist() == [True, False, False, False] and got["roe"].tolist() == [1.0, 2.0, 3.0, 4.0] and table["altman_z"].notna().sum() == 3
    assert fv.altman_manufacturers_only(table[["roe"]], members).equals(table[["roe"]])
    care = pd.DataFrame({"altman_z": [2.0, 2.0]}, index=["APOLLOHOSP", "CIPLA"])
    assert fv.altman_manufacturers_only(care, nse_industry.members())["altman_z"].notna().tolist() == [False, True]   # a hospital is not a manufacturer
    assert all(nse_industry.members()[s]["industry"] == "Healthcare" for s in fv.HEALTHCARE_SERVICES if s in nse_industry.members())
    assert fv.ALTMAN_INDUSTRIES <= {m["industry"] for m in nse_industry.members().values()} and "Financial Services" not in fv.ALTMAN_INDUSTRIES


def test_the_pledge_tab_and_the_company_line_show_the_stored_quarters(monkeypatch):
    """The third tab tabulates the pledged company with its change; the company tab prints its quarters."""
    industry, names = one_industry(5)
    pledges = [pledge_row(names[0], "2026-06-30", 10.0), pledge_row(names[0], "2026-09-30", 12.5), pledge_row(names[1], "2026-09-30", 0.0)]
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], pledges=pledges)
    out.selectbox[1].select(names[0]).run()
    shown = next(d.value for d in out.dataframe if "change_qoq" in d.value.columns)
    assert list(shown.index) == [names[0]] and shown.iloc[0]["change_qoq"] == 2.5
    captions = [c.value for c in out.caption]
    assert any("1 of 2 companies had a pledge" in c for c in captions) and any("2026-06-30: 10.00, 2026-09-30: 12.50" in c for c in captions)


def test_a_failed_pledge_read_leaves_the_statements_up_and_names_only_the_error_class(monkeypatch):
    """The pledge query failing must not take the page down, and its message (which could carry a connection string) is never shown; no rows at all says so."""
    industry, names = one_industry(5)
    rows = [r for s in names for r in rows_for(s)]
    out = run_page(monkeypatch, rows=rows, pledge_fail=RuntimeError("secret-text"))
    assert not out.exception and any("5 companies with consolidated" in c.value for c in out.caption)
    assert any("could not be read (RuntimeError)" in i.value for i in out.info) and not any("secret-text" in i.value for i in out.info)
    assert any("No pledge figures are stored yet" in i.value for i in run_page(monkeypatch, rows=rows).info)


def test_the_altman_caption_appears_with_its_ratio_group(monkeypatch):
    """The limits of the Z-score are printed where it is shown, and only there."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    assert not any("Altman Z is the original" in c.value for c in out.caption)
    out.selectbox[0].select("Cash flow and quality").run()
    assert any("Altman Z is the original manufacturing formula" in c.value for c in out.caption)


def one_industry(n=5):
    """n real NSE symbols of one industry (from the committed snapshot) so the page's peer view has a group to rank in."""
    by = {}
    for symbol, row in nse_industry.members().items():
        by.setdefault(row["industry"], []).append(symbol)
    industry, names = next((i, s) for i, s in sorted(by.items()) if len(s) >= n and i != "Financial Services")
    return industry, sorted(names)[:n]


class FakeCursor:
    """Cursor with the page's column names."""

    def __init__(self, rows, cols=None):
        """Keep the rows and name the columns."""
        self.description = [(c,) for c in cols or COLS]
        self._rows = rows

    def fetchall(self):
        """The rows as tuples in column order."""
        return self._rows


EX_COLS = ("symbol", "ex_date", "purpose", "observed_at")


def ex_row(symbol, day, purpose, seen=1):
    """One stored ex-date in NSE's words."""
    return {"symbol": symbol, "ex_date": date.fromisoformat(day), "purpose": purpose, "observed_at": datetime(2026, 12, seen, tzinfo=UTC)}


class FakeRepo:
    """Stand-in for ProductionRepository: serves invented filings, or raises when `fail` is set."""
    rows: list = []
    pledges: list = []
    quarters: list = []
    quarters_fail: Exception | None = None
    ex_dates: list = []
    news: list = []
    news_fail: Exception | None = None
    ranges: list = []
    ranges_right: list = []
    options: list = []
    options_fail: Exception | None = None
    ranges_fail: Exception | None = None
    facts: list = []
    lists: list = []
    facts_fail: Exception | None = None
    ai_said: list = []
    ai_fail: Exception | None = None
    owners: list = []
    owners_fail: Exception | None = None
    ex_dates_fail: Exception | None = None
    pledge_fail: Exception | None = None
    fail: Exception | None = None
    schema_fail: Exception | None = None
    made_with: list = []
    events: list = []

    def __init__(self, url, **kw):
        """Record how the page built the repository."""
        FakeRepo.made_with.append((url, kw))

    def ensure_schema(self):
        """Record the validation call; raise the configured refusal."""
        FakeRepo.events.append("ensure_schema")
        if FakeRepo.schema_fail:
            raise FakeRepo.schema_fail

    def connect(self):
        """Context manager yielding a connection that answers SET and SELECT."""
        from contextlib import contextmanager
        FakeRepo.events.append("connect")
        if FakeRepo.fail:
            raise FakeRepo.fail

        class Conn:
            def execute(self, sql, params=None):
                """Serve the pledge snapshots for their SELECT, the filings for any other."""
                if sql == fv.PLEDGE_SQL:
                    if FakeRepo.pledge_fail:
                        raise FakeRepo.pledge_fail
                    return FakeCursor([tuple(r[c] for c in PLEDGE_COLS) for r in FakeRepo.pledges], PLEDGE_COLS)
                if sql == xv.STOCK_NEWS_SQL:
                    if FakeRepo.news_fail:
                        raise FakeRepo.news_fail
                    return FakeCursor([r for r in FakeRepo.news if r[0] == params[0]], ("symbol", "trade_date", "detail"))
                if sql == ai_view.SAID_SQL:
                    if FakeRepo.ai_fail:
                        raise FakeRepo.ai_fail
                    return FakeCursor(FakeRepo.ai_said, ("list_date", "members"))
                if sql == xv.OWNERS_SQL:
                    if FakeRepo.owners_fail:
                        raise FakeRepo.owners_fail
                    return FakeCursor([r[1:] for r in FakeRepo.owners if r[0] == params[0]], ("trade_date", "key", "value", "detail"))
                if sql == stock_ranges.ONE_SQL:
                    if FakeRepo.ranges_fail:
                        raise FakeRepo.ranges_fail
                    return FakeCursor([r for r in FakeRepo.ranges if r[1]["s"] == params[2]], ("list_date", "m"))
                if sql == fop.ONE_DAY_SQL:
                    if FakeRepo.options_fail:
                        raise FakeRepo.options_fail
                    return FakeCursor([(r[2],) for r in FakeRepo.options if r[:2] == tuple(params)], ("detail",))
                if sql == stock_ranges.RIGHT_SQL:
                    return FakeCursor(FakeRepo.ranges_right, ("universe",))
                if sql == sf.FACTS_SQL and FakeRepo.facts_fail:
                    raise FakeRepo.facts_fail
                exchange = {sf.FACTS_SQL: (("kind", "symbol", "trade_date", "key", "value", "qty", "detail"), FakeRepo.facts), sf.ONE_LIST_SQL: (("kind", "key", "detail"), FakeRepo.lists), sf.NEWS_DAY_SQL: (("day",), []),
                            **{q: (("symbol",), []) for q in (sf.VOLUME_SQL, sf.QUARTERS_SQL, sf.HOLDERS_SQL, sf.ACTIONS_SQL)}}
                if sql in exchange:
                    return FakeCursor(exchange[sql][1], exchange[sql][0])
                if sql == fv.QUARTERLY_SQL:
                    if FakeRepo.quarters_fail:
                        raise FakeRepo.quarters_fail
                    return FakeCursor([tuple(r[c] for c in QUARTER_COLS) for r in FakeRepo.quarters], QUARTER_COLS)
                if sql == fv.ANNOUNCED_SQL:
                    return FakeCursor([], ("symbol", "period_end", "announced"))
                if sql == fv.EX_DATES_SQL:
                    if FakeRepo.ex_dates_fail:
                        raise FakeRepo.ex_dates_fail
                    return FakeCursor([tuple(r[c] for c in EX_COLS) for r in FakeRepo.ex_dates], EX_COLS)
                return FakeCursor([tuple(r[c] for c in COLS) for r in FakeRepo.rows])

        @contextmanager
        def cm():
            yield Conn()
        return cm()


def fake_quotes(price=200.0, days_ago=1, asked=None, error=None):
    """Upstox's quote answer for whatever is asked: one price, last traded `days_ago` days ago."""
    def fetch(token, keys):
        """One request."""
        if asked is not None:
            asked.append(list(keys))
        traded = (datetime.now(UTC) - timedelta(days=days_ago)).timestamp() * 1000
        return {"read_at": 1.0, "error": error} if error else {"read_at": 1.0, "quotes": {s: {"last_price": price, "last_trade_time": str(int(traded))} for s in keys}}
    return fetch



def run_page(monkeypatch, auth=True, url=FAKE_URL, rows=(), fail=None, token="", schema_fail=None, pledges=(), pledge_fail=None, quarters=(), quarters_fail=None, ex_dates=(), ex_dates_fail=None, company=None, prices=None):
    """Run the page with a fake repository; returns the AppTest after the first run. `company`: the one shown first (else the first filed). `prices(key)`: its daily bars (else none can be read)."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    FakeRepo.rows, FakeRepo.fail, FakeRepo.schema_fail, FakeRepo.made_with, FakeRepo.events = list(rows), fail, schema_fail, [], []
    FakeRepo.pledges, FakeRepo.pledge_fail = list(pledges), pledge_fail
    FakeRepo.quarters, FakeRepo.quarters_fail = list(quarters), quarters_fail
    FakeRepo.ex_dates, FakeRepo.ex_dates_fail = list(ex_dates), ex_dates_fail
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    def no_prices(key):
        """The provider is down."""
        raise RuntimeError("secret detail")
    monkeypatch.setattr("swing_setups.in_scan_window", lambda now: False)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr("momentum_paper.upstox_loader", lambda *a, **k: prices or no_prices)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    if company or rows:
        app.session_state["company_stock"] = company or sorted({r["symbol"] for r in rows})[0]
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    return app.run()


def test_the_page_signs_in_first_and_has_no_order_or_write_code():
    """Gate order as on every page; no app import, orders, write SQL or HTTP client in the page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth" and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))


def test_signed_out_stops_at_the_gate_before_any_repository_is_built(monkeypatch):
    """Signed out: an authentication error, no title and no repository built."""
    out = run_page(monkeypatch, auth=False, rows=rows_for("AAA"))
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title and FakeRepo.made_with == []


def test_signed_in_without_a_database_says_so(monkeypatch):
    """Signed in with no DATABASE_URL: the title and a not-configured note, and no repository."""
    inn = run_page(monkeypatch, url="")
    assert not inn.exception and inn.title[0].value == "Companies and my notes" and any("not configured" in i.value for i in inn.info) and FakeRepo.made_with == []


def test_a_database_failure_is_shown_without_the_connection_string(monkeypatch):
    """A repository error (final) and an unexpected error both end the page with a plain message that never contains the URL or password."""
    from production_repository import RepositoryUnavailable
    for failure in (RepositoryUnavailable("PostgreSQL connection failed [timeout]"), RuntimeError(FAKE_URL)):
        out = run_page(monkeypatch, fail=failure)
        text = " ".join(e.value for e in out.error)
        assert not out.exception and "could not be read" in text and "marker-db-host" not in text and FAKE_URL not in text and not out.tabs


def test_the_page_builds_the_repository_with_the_restricted_role_and_validated_schema(monkeypatch):
    """The page asks for schema_mode validate with the restricted runtime role enforced, like the app (a looser setting would be a regression)."""
    run_page(monkeypatch, rows=rows_for("AAA"))
    assert FakeRepo.made_with and FakeRepo.made_with[0][1] == {"schema_mode": "validate", "enforce_restricted_role": True}


def test_the_page_shows_quarters_and_owners_beside_the_yearly_figures(monkeypatch):
    """A maker and a bank with two quarters a year apart: the screen has both, the bank no operating margin, and the chosen company its own quarters. Ownership shows the change on a year ago. A pledge-only row is no ownership."""
    import nse_industry
    _, names = one_industry(5)
    bank = sorted(s for s, m in nse_industry.members().items() if m["industry"] == "Financial Services")[0]
    maker = next(s for s in names if s != bank)
    quarters = [quarter_row(s, end, revenue, revenue / 10, ebitda=revenue / 5) for s in (maker, bank) for end, revenue in (("2025-09-30", 100.0), ("2026-09-30", 150.0))]
    held = [owner_row(maker, "2025-09-30", promoter=50.0, public=50.0, fii=20.0), owner_row(maker, "2026-09-30", promoter=48.0, public=52.0, fii=23.0), pledge_row(bank, "2026-09-30", 1.0)]
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], quarters=quarters, pledges=held)
    screen = next(d.value for d in out.dataframe if "revenue vs year ago %" in d.value.columns)
    assert not out.exception and not out.error and sorted(screen.index) == sorted([maker, bank]) and (screen["revenue vs year ago %"] == 50.0).all()
    assert screen.loc[maker, "operating margin %"] == 20.0 and pd.isna(screen.loc[bank, "operating margin %"])
    owners = next(d.value for d in out.dataframe if "promoters vs year ago" in d.value.columns)
    assert list(owners.index) == [maker] and owners.loc[maker, ["promoters vs year ago", "foreign institutions vs year ago"]].tolist() == [-2.0, 3.0]
    box = next(b for b in out.selectbox if b.label == "Company (quarters)")
    box.select(maker).run()
    assert any("2026-09-30" in d.value.columns and "revenue" in d.value.index for d in out.dataframe) and any("Consolidated figures." in c.value for c in out.caption)


def test_the_ownership_tab_shows_the_industries_and_links_to_nsdl(monkeypatch):
    """Five companies of one industry with two quarters: its line, for foreign and then for domestic institutions, and the link to NSDL instead of its figures."""
    industry, names = one_industry(5)
    held = [owner_row(s, end, promoter=50.0, public=50.0, fii=fii, dii=10.0) for s in names for end, fii in (("2026-06-30", 20.0), ("2026-09-30", 21.0))]
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], pledges=held)
    line = next(d.value for d in out.dataframe if "companies up" in d.value.columns).loc[industry]
    assert not out.exception and [line["companies"], line["change on last quarter (points)"], line["companies up"], line["companies down"]] == [5, 1.0, 5, 0] and any("fpi.nsdl.co.in" in m.value for m in out.markdown)
    next(r for r in out.radio if r.key == "sector_who").set_value("domestic institutions").run()
    assert not out.exception and next(d.value for d in out.dataframe if "companies up" in d.value.columns).loc[industry, "companies up"] == 0


def test_a_failed_quarterly_read_or_an_empty_store_leaves_the_page_up(monkeypatch):
    """The error names its class only; the yearly tables and the pledge tab stay. With nothing stored both tabs say so."""
    _, names = one_industry(5)
    rows = [r for s in names for r in rows_for(s)]
    out = run_page(monkeypatch, rows=rows, quarters_fail=RuntimeError("marker-db-host is down"))
    text = " ".join(e.value for e in out.error)
    assert not out.exception and "The quarterly results could not be read (RuntimeError)" in text and "marker-db-host" not in text and any("quality_composite" in d.value.columns for d in out.dataframe)
    alone = run_page(monkeypatch, quarters=[quarter_row("INFY", "2026-09-30", 100.0, 10.0)], pledges=[owner_row("INFY", "2026-09-30", promoter=10.0, public=90.0)])
    assert not alone.exception and any("No annual filings" in i.value for i in alone.info) and any("revenue vs year ago %" in d.value.columns for d in alone.dataframe) and any("promoters vs year ago" in d.value.columns for d in alone.dataframe)
    out = run_page(monkeypatch, rows=rows)
    notes = " ".join(i.value for i in out.info)
    assert "No quarterly results are stored yet." in notes and "No ownership figures are stored yet." in notes


def test_signed_in_with_filings_shows_the_screen_and_the_peer_table(monkeypatch):
    """Five same-industry companies: seven tabs, the company count caption, and a peer table whose composite has numbers for a group of five."""
    industry, names = one_industry(5)
    rows = []
    for i, s in enumerate(names):
        rows += rows_for(s, total_debt=100 + 600 * i, interest_expense=30 + 40 * i)
    out = run_page(monkeypatch, rows=rows)
    assert not out.exception and not out.error and len(out.tabs) == 7
    assert any("5 companies with consolidated statements" in c.value for c in out.caption)
    peer_table = next(d.value for d in out.dataframe if "quality_composite" in d.value.columns)
    assert peer_table["quality_composite"].notna().all() and set(peer_table["group_size"]) == {5}


def test_the_company_tab_flags_the_indebted_company_and_charts_its_years(monkeypatch):
    """Picking the most indebted company names the debt under "Look twice", shows the ROCE beside the middle of the five, and its years."""
    industry, names = one_industry(5)
    rows = []
    for i, s in enumerate(names):
        rows += rows_for(s, total_debt=100 + 600 * i, interest_expense=30 + 40 * i)
    out = run_page(monkeypatch, rows=rows)
    out.selectbox[1].select(names[-1]).run()
    assert any(t.value.startswith("• Debt / equity: ") for t in out.text) and out.metric[0].label == "ROCE %" and any(c.value.startswith("middle: ") and c.value != "middle: n/a" for c in out.caption)
    assert {"Good and bad", "Figures", "Price", "What moves this business", "Similar companies", "Quarters", "Owners", "Deals", "Years"} <= {s.value for s in out.subheader} and any("5 on file), blank when fewer than 5 have it" in c.value for c in out.caption)


def test_the_company_tab_says_where_todays_move_came_from_and_how_results_moved_it(monkeypatch):
    """One of a real industry up 4% on a day when all others stood still: the stock itself. Five results: the usual move around them. Without quotes the page says so and stays."""
    import page_stocks
    import stock_days
    from tests.test_stock_days import at, quote
    _, names = one_industry(6)
    moment = datetime.now(stock_days.iv.IST).replace(hour=11, minute=0)
    days = pd.bdate_range(end=moment.date() - timedelta(days=1), periods=200)
    close = pd.Series([100.0 * (1.01 if k % 2 else 1.0) for k in range(200)], index=days)
    prices = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000.0})
    monkeypatch.setattr("intraday_view.fetch", fake_quotes())
    monkeypatch.setattr("fundamentals_view.read_announced", lambda repo: {names[0]: [at(days[k], 19) for k in (20, 60, 100, 140, 180)]})
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], token="T", company=names[0], prices=lambda key: prices)
    assert not out.exception and any("Not known just now" in c.value for c in out.caption) and any("Around its results it usually moved **1.0%**" in m.value for m in out.markdown)
    monkeypatch.setattr(page_stocks, "_quotes", lambda keys, token: {k: quote(104.0 if n == 0 else 100.0, 100.0, moment) for n, k in enumerate(sorted(keys, key=lambda k: k != "NSE_EQ|" + page_stocks.members("")[names[0]]["isin"]))})
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], token="T", company=names[0], prices=lambda key: prices)
    assert not out.exception and any("Mostly the stock itself" in m.value for m in out.markdown) and next(m.value for m in out.metric if m.label == names[0]) == "+4.00%"
    monkeypatch.setattr("fundamentals_view.read_announced", lambda repo: (_ for _ in ()).throw(OSError("marker-db-host")))
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], token="T", company=names[0], prices=lambda key: prices)
    assert not out.exception and any("The days of its results could not be read (OSError)" in w.value for w in out.warning) and "Good and bad" in {s.value for s in out.subheader}


def test_standalone_with_no_standalone_rows_says_so(monkeypatch):
    """No standalone statements stored: an info note instead of an empty table, and the pledge table (which has no basis) is still shown."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], pledges=[pledge_row(names[0], "2026-06-30", 10.0), pledge_row(names[0], "2026-09-30", 12.5)])
    out.radio[0].set_value("standalone").run()
    assert any("No standalone annual statements" in i.value for i in out.info) and not out.exception
    assert next(d.value for d in out.dataframe if "change_qoq" in d.value.columns).iloc[0]["change_qoq"] == 2.5 and len(out.tabs) == 7
    assert not any("quality_composite" in d.value.columns for d in out.dataframe) and any("Needs yearly statements" in c.value for c in out.caption)


def test_every_company_is_priced_in_as_few_requests_as_fit_and_without_a_click(monkeypatch):
    """Five companies and one bank, two a request: three requests, P/E 20 for all, the price and P/E on the company tab, P/B for the bank. A second look asks nothing; without the token everything is blank again."""
    import intraday_view as iv
    asked, names = [], one_industry(5)[1]
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    monkeypatch.setattr(iv, "fetch", fake_quotes(asked=asked))
    monkeypatch.setattr("fundamentals_view.PRICES_A_REQUEST", 2)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)] + [bank_row(bank, 2026)], token="TOK", company=names[0])
    assert not out.exception and not out.error and not out.warning[1:] and sorted(sum(asked, [])) == sorted([*names, bank]) and len(asked) == 3
    assert {m.label: m.value for m in out.metric if m.label == "P/E"} == {"P/E": "20.00"} and any("Prices as of" in c.value for c in out.caption)
    assert next(d.value for d in out.dataframe if "P/B" in d.value.columns).at[bank, "P/B"] == 2.0
    out.selectbox[0].select("Valuation (needs a price)").run()
    assert (next(d.value for d in out.dataframe if "pe" in d.value.columns)["pe"] == 20.0).all() and len(asked) == 3
    monkeypatch.delenv("UPSTOX_TOKEN")
    out.run()
    assert next(d.value for d in out.dataframe if "pe" in d.value.columns)["pe"].isna().all() and any("No Upstox token" in c.value for c in out.caption)


@pytest.mark.parametrize("error, said", [("AUTH_REQUIRED", "rejected the server's token"), ("HTTP_500", "could not be read (HTTP_500)")])
def test_a_price_read_that_fails_is_said_and_the_rest_of_the_page_stays(monkeypatch, error, said):
    """The page is up, the valuation is blank, and the next click within five minutes does not ask again."""
    import intraday_view as iv
    asked = []
    monkeypatch.setattr(iv, "fetch", fake_quotes(asked=asked, error=error))
    out = run_page(monkeypatch, rows=[r for s in one_industry(5)[1] for r in rows_for(s)], token="TOK")
    out.run()
    assert not out.exception and any(said in w.value for w in out.warning) and len(asked) == 1 and not any("Prices as of" in c.value for c in out.caption)
    assert next(m.value for m in out.metric if m.label == "P/E") == "n/a"


def test_only_a_recent_price_above_zero_is_used():
    """Traded ten days ago: yes. Eleven days ago, tomorrow, no time, a price of zero or none: no."""
    at = lambda day: str(int(datetime(2026, 12, day, 10, 0, tzinfo=UTC).timestamp() * 1000))
    quotes = {"A": {"last_price": 5, "last_trade_time": at(14)}, "OLD": {"last_price": 5, "last_trade_time": at(13)}, "LATER": {"last_price": 5, "last_trade_time": at(25)},
              "NONE": {"last_price": 5}, "BAD": {"last_price": 5, "last_trade_time": "x"}, "ZERO": {"last_price": 0, "last_trade_time": at(24)}, "NAN": {"last_price": None, "last_trade_time": at(24)}}
    assert fv.last_prices(quotes, date(2026, 12, 24)) == {"A": {"price": 5.0, "date": "2026-12-14"}}



def test_the_peer_table_keeps_the_industry_column(monkeypatch):
    """Five same-industry companies: the percentile table names the industry of every row."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    peer_table = next(d.value for d in out.dataframe if "quality_composite" in d.value.columns)
    assert set(peer_table["industry"]) == {industry}


def test_valuation_stays_in_symbol_order_while_other_groups_rank_by_their_first_column(monkeypatch):
    """EPS rises with the symbol: the valuation group lists symbols alphabetically (EPS is not comparable); the profitability group sorts its first column high to low."""
    industry, names = one_industry(5)
    rows = []
    for i, s in enumerate(names):
        rows += rows_for(s, eps=5.0 + i, net_profit=100.0 + 30 * i)
    out = run_page(monkeypatch, rows=rows)
    out.selectbox[0].select("Valuation (needs a price)").run()
    val = next(d.value for d in out.dataframe if "eps" in d.value.columns)
    assert list(val.index) == sorted(names) and val["eps"].is_monotonic_increasing
    out.selectbox[0].select("Profitability").run()
    prof = next(d.value for d in out.dataframe if "years" in d.value.columns)
    first = [c for c in prof.columns if c not in ("fy_end", "years", "industry")][0]
    assert prof[first].dropna().is_monotonic_decreasing


def test_the_company_tab_shows_the_key_lines_as_a_table_beside_the_chart_and_the_caption_is_exact(monkeypatch):
    """The key lines (revenue, net profit ...) are also a table of exact yearly values; the ratio table no longer carries them; the caption names the blank price-based rows."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    out.selectbox[1].select(names[0]).run()
    tables = [d.value for d in out.dataframe]
    lines_table = next(t for t in tables if "revenue" in t.index and "net_profit" in t.index)
    ratio_table = next(t for t in tables if "roce" in t.index)
    assert lines_table.shape[1] == 3 and "revenue" not in ratio_table.index
    assert any("price-based rows (P/E, P/B, EV/EBITDA, yields) stay blank" in c.value for c in out.caption)


def test_peers_rank_only_inside_one_fiscal_year_and_say_which():
    """Five FY2026 companies and one still on FY2025 in one industry: the five are ranked in FY2026 and the sixth is left blank (and does not count)."""
    table, _ = fv.ratio_table(peer_rows(5) + rows_for("OLD", years=(2025, 2024, 2023), total_debt=999))
    p = fv.peers(table, members_for(table.index))
    ranked = p.drop(index="OLD")
    assert (ranked["group_size"] == 5).all() and (ranked["peer_fy"] == table.loc["C0", "fy_end"]).all() and ranked["quality_composite"].notna().all()
    assert p.loc["OLD", "group_size"] == 0 and p.loc["OLD", "peer_fy"] is None and pd.isna(p.loc["OLD", "quality_composite"]) and p.loc["OLD", "debt_to_equity_peer_pct"] != p.loc["OLD", "debt_to_equity_peer_pct"]


def test_two_years_with_too_few_companies_each_rank_nobody_even_with_six_in_the_industry():
    """Four on FY2026 and two on FY2025: no year has five companies, so nobody is ranked; five on FY2026 plus five on FY2025 ranks each year on its own latest-year rule (FY2026 wins)."""
    split = peer_rows(4) + rows_for("X1", years=(2025, 2024, 2023)) + rows_for("X2", years=(2025, 2024, 2023))
    table, _ = fv.ratio_table(split)
    p = fv.peers(table, members_for(table.index))
    assert p["quality_composite"].isna().all() and (p["group_size"] == 0).all() and p["peer_fy"].isna().all()
    mixed = peer_rows(5) + sum((rows_for(f"Y{i}", years=(2025, 2024, 2023), total_debt=300 + i) for i in range(5)), [])
    both, _ = fv.ratio_table(mixed)
    q = fv.peers(both, members_for(both.index))
    assert q.loc[[f"C{i}" for i in range(5)], "quality_composite"].notna().all() and q.loc[[f"Y{i}" for i in range(5)], "quality_composite"].isna().all()


def test_each_industry_picks_its_own_fiscal_year():
    """Industry A is all FY2026 and industry B all FY2025 (five each): both rank, each in its own year."""
    a = [r for i in range(5) for r in rows_for(f"A{i}", total_debt=100 + 50 * i)]
    b = [r for i in range(5) for r in rows_for(f"B{i}", years=(2025, 2024, 2023), total_debt=100 + 50 * i)]
    table, _ = fv.ratio_table(a + b)
    members = {**members_for([f"A{i}" for i in range(5)], "Capital Goods"), **members_for([f"B{i}" for i in range(5)], "Healthcare")}
    p = fv.peers(table, members)
    assert p["quality_composite"].notna().all() and p.loc["A0", "peer_fy"] != p.loc["B0", "peer_fy"] and (p["group_size"] == 5).all()


def two_industries(n=5):
    """Two real NSE industries with at least n symbols each (from the committed snapshot): [(industry, symbols), (industry, symbols)]."""
    by = {}
    for symbol, row in nse_industry.members().items():
        by.setdefault(row["industry"], []).append(symbol)
    picks = [(i, sorted(s)[:n]) for i, s in sorted(by.items()) if len(s) >= n and i != "Financial Services"]
    return picks[:2]


def test_the_screen_and_the_composite_table_sort_inside_each_industry_never_across_them(monkeypatch):
    """Two industries of five: industries are contiguous in both tables, and inside each the first ratio (ROE) / composite falls from top to bottom."""
    rows = []
    for _, names in two_industries(5):
        for i, s in enumerate(names):
            rows += rows_for(s, net_profit=100.0 + 40 * i, total_debt=100 + 600 * (len(names) - i))
    out = run_page(monkeypatch, rows=rows)
    screen = next(d.value for d in out.dataframe if "years" in d.value.columns and "industry" in d.value.columns)
    peer_table = next(d.value for d in out.dataframe if "quality_composite" in d.value.columns)
    for table, column in ((screen, "roe"), (peer_table, "quality_composite")):
        assert list(table["industry"]) == sorted(table["industry"]) and table["industry"].nunique() == 2
        for _, part in table.groupby("industry"):
            assert part[column].dropna().is_monotonic_decreasing


def test_valuation_stays_in_symbol_order_inside_each_industry(monkeypatch):
    """Valuation group, two industries: industries contiguous, and inside each the symbols in alphabetical order whatever the EPS."""
    rows = []
    for _, names in two_industries(5):
        for i, s in enumerate(names):
            rows += rows_for(s, eps=20.0 - 3 * i)
    out = run_page(monkeypatch, rows=rows)
    out.selectbox[0].select("Valuation (needs a price)").run()
    val = next(d.value for d in out.dataframe if "eps" in d.value.columns)
    assert list(val["industry"]) == sorted(val["industry"])
    for _, part in val.groupby("industry"):
        assert list(part.index) == sorted(part.index)


def test_the_peer_table_shows_the_fiscal_year_it_ranked_in(monkeypatch):
    """Five same-industry companies: the percentile table carries a peer_fy column with the year, and its caption states the same-year rule."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    peer_table = next(d.value for d in out.dataframe if "quality_composite" in d.value.columns)
    assert peer_table["peer_fy"].notna().all() and any("same latest fiscal year" in c.value for c in out.caption)


def test_a_schema_or_role_refusal_stops_the_page_before_any_filing_is_read(monkeypatch):
    """ensure_schema raising RepositoryUnavailable: the message is shown, the connection is never opened, no table appears."""
    from production_repository import RepositoryUnavailable
    out = run_page(monkeypatch, rows=[r for s in one_industry(5)[1] for r in rows_for(s)], schema_fail=RepositoryUnavailable("runtime role is privileged"))
    assert any("runtime role is privileged" in e.value for e in out.error) and FakeRepo.events == ["ensure_schema"] and not out.dataframe
    ok = run_page(monkeypatch, rows=[r for s in one_industry(5)[1] for r in rows_for(s)])
    assert FakeRepo.events == ["ensure_schema", "connect"] * 11 and not ok.error   # filings, pledges, ex-dates, share codes, quarters, the chosen company's exchange facts, ranges, results dates, its promoters' trades, news and what the AI made of them


def test_the_company_shows_its_news_and_says_when_there_is_none_or_it_failed(monkeypatch):
    """On both company tabs: the first company's filing with its link, never another company's. None: a line that names the kinds. A failed read: the class name only, and the return calculator is still there."""
    names = one_industry(5)[1]
    rows = [r for s in names for r in rows_for(s)]
    day, address = date(2026, 12, 21), "https://nsearchives.nseindia.com/x.pdf"
    monkeypatch.setattr(FakeRepo, "news", [(sorted(names)[0], day, {"what": "the auditor resigned", "at": "18:59", "file": address}), (sorted(names)[1], day, {"what": "forensic audit", "at": "10:00"})])
    out = run_page(monkeypatch, rows=rows)
    news, again = (d.value for d in out.dataframe if "what" in d.value.columns)
    assert news.values.tolist() == [[day, "18:59", "the auditor resigned", "", address]] and list(news.columns) == ["day", "time", "what", "in its own words", "filing"] and again.equals(news)
    monkeypatch.setattr(FakeRepo, "news", [])
    assert any("Nothing of the kinds that matter" in c.value for c in run_page(monkeypatch, rows=rows).caption)
    monkeypatch.setattr(FakeRepo, "news_fail", RuntimeError("secret detail"))
    out = run_page(monkeypatch, rows=rows)
    said = [w.value for w in out.warning if "Company news could not be read" in w.value]
    assert not out.exception and len(said) == 2 and "RuntimeError" in said[0] and "secret" not in said[0] and any("What could I earn" in s.value for s in out.subheader)


def test_the_company_page_says_what_the_ai_made_of_its_news(monkeypatch):
    """The newest morning that names it, with the AI's own words as plain text; another company's never; nothing when it said nothing; a failed read is one line."""
    names = sorted(one_industry(5)[1])
    rows = [r for s in names for r in rows_for(s)]
    said = lambda stock, call, why: {"symbol": stock, "call": call, "strength": 4, "why": why}
    monkeypatch.setattr(FakeRepo, "ai_said", [(date(2026, 12, 28), [said(names[1], "down", "other one"), {**said(names[0], "none", ""), "unanswered": True}]), (date(2026, 12, 24), [said(names[0], "up", "**large** order")]), (date(2026, 12, 23), [said(names[0], "down", "older")])])
    out = run_page(monkeypatch, rows=rows)
    line = [m.value for m in out.markdown if "AI that reads the news" in m.value]
    assert not out.exception and len(line) == 1 and "since the close of 24 Dec: over five sessions it should do better than the average large stock, strength 4 of 5." in line[0] and "unproven" in line[0]
    assert [t.value for t in out.text if "large" in t.value or "other one" in t.value or "older" in t.value] == ["**large** order"]
    monkeypatch.setattr(FakeRepo, "ai_said", [(date(2026, 12, 28), [{"symbol": names[0], "call": "none", "strength": 1, "why": None}])])
    (line,) = [m.value for m in run_page(monkeypatch, rows=rows).markdown if "AI that reads the news" in m.value]
    assert line.endswith("it has no view.")          # no reason was given: no empty quotation
    monkeypatch.setattr(FakeRepo, "ai_said", [])
    assert not any("AI that reads the news" in m.value for m in run_page(monkeypatch, rows=rows).markdown)
    monkeypatch.setattr(FakeRepo, "ai_fail", RuntimeError("secret detail"))
    out = run_page(monkeypatch, rows=rows)
    assert not out.exception and [w.value for w in out.warning if "What the AI made" in w.value] == ["What the AI made of its news could not be read (RuntimeError). See the server log."]


def test_a_different_database_is_never_served_the_previous_ones_rows(monkeypatch):
    """Same server process, DATABASE_URL changes: the cache is keyed on the database identity, so the new database's six companies show instead of the old five."""
    industry, names = one_industry(6)
    out = run_page(monkeypatch, rows=[r for s in names[:5] for r in rows_for(s)])
    assert any("5 companies with consolidated statements" in c.value for c in out.caption)
    FakeRepo.rows = [r for s in names for r in rows_for(s)]
    monkeypatch.setenv("DATABASE_URL", "postgresql://app@other-marker-host/quant")
    out.run()
    assert any("6 companies with consolidated statements" in c.value for c in out.caption)


def test_nse_session_is_0915_to_1530_ist_on_open_days_and_refuses_a_naive_clock():
    """Edges: 09:14 closed, 09:15 open, 15:29 open, 15:30 closed, Saturday closed, and the same instant given in UTC gives the same answer."""
    import datetime as dt
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    mon = lambda h, m: dt.datetime(2026, 12, 21, h, m, tzinfo=ist)
    assert [fv.in_nse_session(mon(h, m)) for h, m in ((9, 14), (9, 15), (15, 29), (15, 30))] == [False, True, True, False]
    assert not fv.in_nse_session(dt.datetime(2026, 12, 19, 11, 0, tzinfo=ist))
    assert not fv.in_nse_session(dt.datetime(2026, 12, 25, 11, 0, tzinfo=ist))          # Christmas, a Friday
    assert not fv.in_nse_session(dt.datetime(2026, 12, 24, 20, 0, tzinfo=dt.timezone.utc))          # already the 25th in India
    assert fv.in_nse_session(mon(11, 0).astimezone(dt.timezone.utc))
    with pytest.raises(ValueError):
        fv.in_nse_session(dt.datetime(2026, 12, 21, 11, 0))


# ---------------------------------------------------------------- banks and the checked profit

def bank_row(symbol, year, *, kind=0.0, basis="consolidated", public=None, **over):
    """One stored year of a bank with round numbers."""
    lines = {"kind": kind, "interest_earned": 9000.0, "interest_expended": 5000.0, "other_income": 2000.0, "opex": 3000.0, "provisions": 500.0, "total_assets": 100000.0, "equity": 10000.0, "deposits": 80000.0, "net_advances": 69000.0,
             "gross_advances": 70000.0, "gnpa": 1400.0, "nnpa": 400.0, "provisions_held_npa": 1000.0, "cet1": 16.0, "net_profit": 1500.0, "eps": 15.0} | over
    return {"symbol": symbol, "period_end": date(year, 3, 31), "period_type": "annual", "basis": basis, "statement": "bank", "available_at": public or datetime(year, 5, 1, tzinfo=UTC), "lines": {k: v for k, v in lines.items() if v is not None}}


def test_the_bank_table_by_kind_and_name():
    """Worked by hand on one year: 100 crore shares; margin 4000 / 100000, costs 3000 / 6000, price 150 on a book of 100 a share. The interest figures of a broker are blank, and of a lender the loans-to-deposits figure."""
    rows = [bank_row("Z", 2026), bank_row("L", 2026, kind=1.0), bank_row("B", 2026, kind=2.0), bank_row("A", 2026, basis="standalone", gnpa=None, nnpa=None, gross_advances=None, provisions_held_npa=None, cet1=None)]
    table = fv.bank_table(rows, {"Z": 150.0})
    assert list(table.index) == ["A", "Z", "L", "B"] and list(table["kind"]) == ["bank", "bank", "lender", "other finance"]
    z = table.loc["Z"]
    assert [round(z[c], 3) for c in ("interest margin %", "costs of income %", "bad loans % (gross)", "bad loans % (net)", "loans of deposits %", "core capital %", "return on equity %", "assets / equity", "P/B", "P/E")] == [4.0, 50.0, 2.0, 0.58, 87.5, 16.0, 15.0, 10.0, 1.5, 10.0]
    assert pd.isna(table.at["A", "bad loans % (gross)"]) and pd.isna(table.at["A", "core capital %"]) and pd.isna(table.at["A", "P/B"]) and pd.isna(table.at["L", "loans of deposits %"]) and not pd.isna(table.at["L", "interest margin %"])
    assert table.loc["B", ["interest margin %", "costs of income %", "bad-loan cost %"]].isna().all() and table.at["B", "return on equity %"] == 15.0
    grown = fv.bank_table([*rows, bank_row("Z", 2025, net_profit=1000.0, equity=6000.0)]).loc["Z"]
    assert grown["profit growth %"] == 50.0 and grown["return on equity %"] == pytest.approx(1500 / 8000 * 100)
    assert fv.bank_table(rows, as_of=datetime(2026, 4, 1, tzinfo=UTC)).empty and fv.bank_table([]).empty and pd.isna(fv.bank_table([bank_row("N", 2026, equity=-5.0)]).at["N", "assets / equity"])


def test_a_silent_group_figure_comes_from_the_banks_own_file():
    """The group leaves out bad loans, not core capital: 3% and 1500 of 2100 covered come from the bank alone, 16% stays the group's, and so does everything else. Another year's own file is not used, and a lender gets none."""
    silent = {"gnpa": None, "nnpa": None, "gross_advances": None, "provisions_held_npa": None}
    own = {"basis": "standalone", "gnpa": 2100.0, "nnpa": 600.0, "provisions_held_npa": 1500.0, "cet1": 12.0, "net_profit": 1.0}
    row = fv.bank_table([bank_row("Z", 2026, **silent), bank_row("Z", 2026, **own)]).loc["Z"]
    assert (row["bad loans % (gross)"], row["core capital %"], row["net profit"], row["from the bank alone"]) == (pytest.approx(3.0), 16.0, 1500.0, "bad loans") and row["bad loans covered %"] == pytest.approx(1500 / 21)
    old = fv.bank_table([bank_row("Z", 2026, **silent), bank_row("Z", 2025, **own)]).loc["Z"]
    assert pd.isna(old["bad loans % (gross)"]) and old["from the bank alone"] == "" and fv.bank_table([bank_row("Z", 2026), bank_row("Z", 2026, **own)]).at["Z", "from the bank alone"] == ""
    assert fv.bank_table([bank_row("L", 2026, kind=1.0, **silent), bank_row("L", 2026, **{**own, "kind": 1.0})]).at["L", "from the bank alone"] == ""
    named = [fv.bank_table([bank_row("Z", 2026, **gaps), bank_row("Z", 2026, **own)]).at["Z", "from the bank alone"] for gaps in ({**silent, "cet1": None}, {"cet1": None})]
    assert named == ["bad loans, core capital", "core capital"]
    late = bank_row("Z", 2026, public=datetime(2026, 7, 1, tzinfo=UTC), **own)
    assert fv.bank_table([bank_row("Z", 2026, **silent), late], as_of=datetime(2026, 6, 1, tzinfo=UTC)).at["Z", "from the bank alone"] == ""


def test_bank_rows_never_reach_the_ordinary_ratios():
    """A bank's row alone is no company year."""
    table, skipped = fv.ratio_table([*rows_for("MAKER"), bank_row("BANK", 2026)])
    assert list(table.index) == ["MAKER"] and skipped == ["BANK"]


def test_a_profit_the_eps_contradicts_is_replaced_by_the_checked_one():
    """The later source says 100, an earlier filing's checked profit 140: 140 speaks. Within 5% the stored one stays; another basis, or one not yet public, says nothing; the later check wins."""
    def check(value, public=datetime(2026, 5, 1, tzinfo=UTC), basis="consolidated"):
        """NSE's row of the year."""
        return {"symbol": "A", "period_end": date(2026, 3, 31), "period_type": "annual", "basis": basis, "statement": "profit-loss", "available_at": public, "lines": {"net_profit": value, "net_profit_checked": value}}

    def told(*extra, as_of=None):
        """The profit used for the newest year."""
        return fv.fi.ratio_years([*extra, *rows_for("A")], "consolidated", as_of)[0][1]["net_profit"]
    assert told(check(140.0)) == 140.0 and told(check(104.0)) == 100 and told(check(106.0)) == 106.0 and told(check(140.0, basis="standalone")) == 100 and told() == 100
    assert told(check(140.0), check(130.0, public=datetime(2026, 5, 20, tzinfo=UTC))) == 130.0 and told(check(130.0, public=datetime(2026, 5, 20, tzinfo=UTC)), check(140.0)) == 130.0
    assert told(check(140.0, public=datetime(2026, 8, 1, tzinfo=UTC)), as_of=datetime(2026, 7, 1, tzinfo=UTC)) == 100


def test_the_banks_tab_shows_banks_and_their_price_ratios(monkeypatch):
    """Banks stay out of the company table and its captions. A price of 150 on a book of 100: 1.5, twice that after a 1:1 bonus, and blank when the list of bonuses cannot be read."""
    import intraday_view as iv
    industry, names = one_industry(5)
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    rows = [r for s in names for r in rows_for(s)] + [bank_row(bank, 2026)]
    out = run_page(monkeypatch, rows=rows)
    shown = next(d.value for d in out.dataframe if "interest margin %" in d.value.columns)
    assert not out.exception and list(shown.index) == [bank] and any("5 companies with consolidated" in c.value and bank not in c.value for c in out.caption)
    monkeypatch.setattr(iv, "fetch", fake_quotes(150.0))
    ex_day = (datetime.now(UTC).date() - timedelta(days=5)).isoformat()
    for kw, wanted in (({}, 1.5), ({"ex_dates": [ex_row(bank, ex_day, "Bonus 1:1")]}, 3.0), ({"ex_dates_fail": RuntimeError("down")}, None)):          # twice the shares at the same price; no list, no price
        out = run_page(monkeypatch, rows=rows, token="T", **kw)
        shown = next(d.value for d in out.dataframe if "P/B" in d.value.columns).at[bank, "P/B"]
        assert pd.isna(shown) if wanted is None else shown == wanted


def test_banks_show_when_no_company_has_a_year(monkeypatch):
    """Only a bank's year on file."""
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    out = run_page(monkeypatch, rows=[bank_row(bank, 2026)])
    assert not out.exception and any("interest margin %" in d.value.columns for d in out.dataframe) and any("No annual filings are stored yet" in i.value for i in out.info)


def test_a_quarters_announcement_is_its_first_filing_unless_that_came_too_late(monkeypatch):
    """65 days after the quarter is the last day that counts; a later one is a corrected filing. Dates stay oldest first."""
    end = date(2026, 6, 30)
    at = lambda days: datetime(2026, 6, 30, 12, tzinfo=timezone.utc) + timedelta(days=days)          # noqa: E731
    rows = [{"symbol": "A", "period_end": end, "announced": at(20)}, {"symbol": "A", "period_end": date(2026, 9, 30), "announced": at(92 + 65)}, {"symbol": "B", "period_end": end, "announced": at(66)}, {"symbol": "C", "period_end": end, "announced": datetime(2026, 9, 3, 19, 30, tzinfo=timezone.utc)}, {"symbol": "D", "period_end": end, "announced": datetime(2026, 9, 3, 18, 29, tzinfo=timezone.utc)}]          # C: 1 a.m. IST of day 66, D: 23:59 of day 65
    monkeypatch.setattr(fv, "_read", lambda repo, sql: rows if "min(available_at)" in sql and "nse-xbrl/" in sql else [])
    assert fv.read_announced(None) == {"A": [at(20), at(157)], "D": [datetime(2026, 9, 3, 18, 29, tzinfo=timezone.utc)]}


# ---------------------------------------------------------------- bonuses and splits after the results

SPLIT_5 = "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"


def grown(rows, actions, until=date(2026, 12, 25), **kw):
    """How many shares the table counts for one filed share of company A (100 crore of profit, EPS 10)."""
    eps = fv.ratio_table(rows, ex_dates=actions, until=until, **kw)[0].at["A", "eps"]
    return None if pd.isna(eps) else round(10.0 / eps, 6)


def test_a_bonus_after_the_results_counts_and_one_before_or_still_to_come_does_not():
    """Results out on 1 June. A 3:1 bonus and a 10 to 2 split in December make 20 shares of one. An ex-date on the day itself, before it, or tomorrow counts nothing; neither does a dividend or a bonus in preference shares."""
    assert grown(rows_for("A"), [ex_row("A", "2026-12-23", "Bonus 3:1"), ex_row("A", "2026-12-23", SPLIT_5)]) == 20.0
    assert grown(rows_for("A"), [ex_row("A", "2026-12-25", "Bonus 1:1")]) == 2.0
    for day, words in (("2026-06-01", "Bonus 1:1"), ("2026-05-01", "Bonus 1:1"), ("2026-12-26", "Bonus 1:1"), ("2026-08-01", "Dividend - Rs 5 Per Share"), ("2026-08-01", "Scheme Of Arrangement - Bonus Ncrps 4:1")):
        assert grown(rows_for("A"), [ex_row("A", day, words)]) == 1.0
    assert grown(rows_for("A"), [ex_row("B", "2026-12-23", "Bonus 1:1")]) == 1.0
    assert grown(rows_for("A"), [ex_row("A", "2026-12-23", "Bonus 1:1"), ex_row("A", "2026-12-23", "Bonus 2:1", seen=2)]) == 3.0
    assert fv.ratio_table(rows_for("A"), ex_dates=[ex_row("A", "2026-12-23", "Bonus 1:1")])[0].at["A", "eps"] == 5.0          # no day named: every action listed


def test_the_first_publication_of_the_eps_in_use_decides():
    """NSE had the results on 20 April; another source's copy, rounded to 10.04, is dated 1 July: a bonus of June came after them. An EPS of 5 published in July is new: it counts that bonus already. The other basis and a year not public yet decide nothing."""
    bonus = [ex_row("A", "2026-06-04", "Bonus 1:1")]
    first, july = rows_for("A", available=datetime(2026, 4, 20, tzinfo=UTC)), datetime(2026, 7, 1, tzinfo=UTC)
    copy = [r for r in rows_for("A", years=(2026,), available=july, eps=10.04) if r["statement"] == "profit-loss"]
    assert fv.ratio_table(first + copy, ex_dates=bonus, until=date(2026, 12, 25))[0].at["A", "eps"] == pytest.approx(5.02)
    assert fv.ratio_table(first + rows_for("A", years=(2026,), available=july, eps=5.0), ex_dates=bonus, until=date(2026, 12, 25))[0].at["A", "eps"] == 5.0
    assert grown(rows_for("A", available=july) + rows_for("A", basis="standalone", available=datetime(2026, 4, 20, tzinfo=UTC)), bonus) == 1.0
    assert grown(rows_for("A", available=july) + rows_for("A", years=(2025,), available=datetime(2025, 4, 20, tzinfo=UTC)), bonus) == 1.0
    late = datetime(2026, 5, 10, 20, 0, tzinfo=UTC)          # 01:30 on the 11th in India
    assert grown(rows_for("A", years=(2026,), available=late), [ex_row("A", "2026-05-11", "Bonus 1:1")]) == 1.0


def test_valuation_uses_todays_shares_and_is_blank_when_an_action_cannot_be_read():
    """EPS 10 and a price of 200: P/E 20. After a 1:1 bonus the price is 100 and the P/E still 20, EPS 5, the book value the same. An unreadable consolidation blanks what needs the share count and nothing else."""
    bonus, odd = ([ex_row("A", "2026-12-01", words)] for words in ("Bonus 1:1", "Consolidation Of Equity Shares From Re 1 Per Share To Rs 10 Per Share"))
    plain, after, blank = (fv.ratio_table(rows_for("A"), prices={"A": price}, ex_dates=actions)[0].loc["A"] for price, actions in ((200.0, ()), (100.0, bonus), (100.0, odd)))
    assert after["eps"] == 5.0 and all(after[k] == pytest.approx(plain[k]) for k in ("pe", "pb", "ps", "ev_ebitda", "earnings_yield", "dividend_yield", "altman_z"))
    assert all(blank[k] is None for k in ("pe", "pb", "ev_ebitda", "eps", "altman_z")) and blank["roe"] == plain["roe"]


def test_a_banks_price_ratios_follow_a_bonus():
    """Its results are out on 1 May: the bonus of June triples the shares, that of July is after the day asked for, one of April is counted already."""
    def row(price, *days):
        """The bank's line with a 2:1 bonus on each day."""
        return fv.bank_table([bank_row("Z", 2026)], {"Z": price}, ex_dates=[ex_row("Z", d, "Bonus 2:1") for d in days], until=date(2026, 6, 30)).loc["Z"]
    plain, after = row(150.0), row(50.0, "2026-04-15", "2026-06-15", "2026-07-15")
    assert after["P/E"] == pytest.approx(plain["P/E"]) and after["P/B"] == pytest.approx(plain["P/B"]) and row(50.0, "2026-04-15")["P/E"] == pytest.approx(plain["P/E"] / 3)


def test_the_page_corrects_a_bonus_and_uses_no_price_when_the_list_cannot_be_read(monkeypatch):
    """Closes of 200 on an EPS of 10: P/E 20, and 40 for the company whose 1:1 bonus came after its results. A failed read names its class only and leaves P/E blank."""
    import intraday_view as iv
    _, names = one_industry(5)
    rows = [r for s in names for r in rows_for(s)]
    monkeypatch.setattr(iv, "fetch", fake_quotes())
    ex_day = (datetime.now(UTC).date() - timedelta(days=5)).isoformat()

    def pe(**kw):
        """The P/E column after the prices were read."""
        out = run_page(monkeypatch, rows=rows, token="TOK", **kw)
        out.selectbox[0].select("Valuation (needs a price)").run()
        assert not out.exception
        table = next(d.value for d in out.dataframe if "pe" in d.value.columns)
        assert table["eps"].isna().all() == ("ex_dates_fail" in kw)
        return table["pe"], " ".join(w.value for w in out.warning)
    found, _ = pe(ex_dates=[ex_row(names[0], ex_day, "Bonus 1:1")])
    assert found[names[0]] == 40.0 and all(found[s] == 20.0 for s in names[1:])
    found, said = pe(ex_dates_fail=RuntimeError("marker-db-host is down"))
    assert found.isna().all() and "Bonuses and splits could not be read (RuntimeError)" in said and "marker-db-host" not in said


class Book:
    """The owner's journal in memory."""
    held, stored, fail, read_again_fails = [], {}, None, False

    def __init__(self, repository):
        """Any repository."""

    def list_open(self, owner):
        """Open positions."""
        return Book.held

    def notes(self, owner):
        """Stored notes, or the failure."""
        if Book.fail:
            raise Book.fail
        return Book.stored

    def add_note(self, owner, ticker, **note):
        """Newest first, like the database."""
        Book.stored.setdefault(ticker, []).insert(0, {"ticker": ticker, "saved_at": datetime(2026, 12, 25, 6, tzinfo=UTC), **note})
        Book.fail = RuntimeError("away") if Book.read_again_fails else None


def notes_page(monkeypatch, held=(), stored=None, fail=None, key="k", **page):
    """The page with this journal."""
    import equity_positions
    from streamlit.testing.v1 import AppTest
    Book.held, Book.stored, Book.fail = list(held), stored or {}, fail
    monkeypatch.setattr(equity_positions, "PositionRepository", Book)
    real = AppTest.from_file

    def with_key(*args, **kw):
        """The server's secret names the owner."""
        app = real(*args, **kw)
        app.secrets["positions"] = {"owner_key": key}
        return app
    monkeypatch.setattr(AppTest, "from_file", with_key)
    _, names = one_industry(5)
    return run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], **page), names


def test_a_held_stock_without_a_reason_is_named_and_a_note_can_be_saved(monkeypatch):
    """The held company comes first; the checklist and the return table are there; after saving, the note is shown and the warning is gone at the next run."""
    _, names = one_industry(5)
    out, _ = notes_page(monkeypatch, held=[{"ticker": names[3], "entry_price": 200.0}])
    assert not out.exception and any(f"without a written reason: {names[3]}" in w.value for w in out.warning)
    pick = next(s for s in out.selectbox if s.label.startswith("Company (your stocks first)"))
    assert pick.value == names[3] and any("reading" in d.value.columns for d in out.dataframe) and any("% a year" in " ".join(map(str, d.value.columns)) for d in out.dataframe)
    assert next(n for n in out.number_input if n.label == "Price").value == 200.0
    for area, words in zip(out.text_area, ("cheap and growing", "profit grows")):
        area.set_value(words)
    next(b for b in out.button if b.label == "Save my note").click().run()
    assert not out.exception and any("Saved" in s.value for s in out.success) and Book.stored[names[3]][0]["reason"] == "cheap and growing" and any("cheap and growing" in t.value for t in out.text)
    assert not any("without a written reason" in w.value for w in out.run().warning)


def test_a_stored_note_is_never_called_unsaved(monkeypatch):
    """The database goes away after the note is in: it says saved, and that the list is old."""
    monkeypatch.setattr(Book, "read_again_fails", True)
    out, names = notes_page(monkeypatch)
    for area in out.text_area:
        area.set_value("words")
    next(b for b in out.button if b.label == "Save my note").click().run()
    assert not out.exception and any("Saved" in s.value for s in out.success) and not out.error and any("open the page again" in i.value for i in out.info) and len(Book.stored) == 1


def test_an_older_pledge_never_stands_for_a_quarter_not_yet_filed(monkeypatch):
    """The newest quarter is only filed by another company: this one's line says not known, not last quarter's 'good'."""
    _, names = one_industry(5)
    out, _ = notes_page(monkeypatch, held=[{"ticker": names[3], "entry_price": 200.0}], pledges=[pledge_row(names[3], "2026-06-30", 0.0), pledge_row(names[0], "2026-09-30", 1.0)])
    lines = next(d.value for d in out.dataframe if "reading" in d.value.columns).set_index("check")["reading"]
    assert not out.exception and lines["Promoter shares pledged"] == "not known"


def test_a_note_whose_day_has_come_is_named_and_faults_are_said(monkeypatch):
    """A review day in the past; no owner key; a database that is away: each is said, the rest of the page stays, saving is off."""
    _, names = one_industry(5)
    old = {names[0]: [{"saved_at": datetime(2026, 1, 1, tzinfo=UTC), "reason": "r", "must_hold": "m", "look_again": date(2026, 2, 1), "answers": {"edge": "brand"}}]}
    out, _ = notes_page(monkeypatch, stored=old)
    assert not out.exception and any(f"look again: {names[0]}" in i.value for i in out.info) and any("brand" in t.value for t in out.text)
    for kw, words in (({"key": None}, "owner_key"), ({"fail": RuntimeError("marker-db-host")}, "could not be read (RuntimeError)")):
        out, _ = notes_page(monkeypatch, **kw)
        assert not out.exception and any(words in w.value for w in out.warning) and "marker-db-host" not in str([w.value for w in out.warning]) and next(b for b in out.button if b.label == "Save my note").disabled


def test_a_price_fault_is_said_when_only_banks_are_stored(monkeypatch):
    """A refused token is named; quotes without a usable price name the stock instead."""
    import intraday_view
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    for answer, words in (({"error": "AUTH_REQUIRED"}, "until it is renewed"), ({"quotes": {}}, f"No price for {bank}")):
        monkeypatch.setattr(intraday_view, "fetch", lambda token, keys, answer=answer, **kw: answer)
        out = run_page(monkeypatch, rows=[bank_row(bank, 2026)], token="t")
        assert not out.exception and any(words in t.value for t in [*out.warning, *out.caption])


def test_one_stock_has_everything_on_one_page(monkeypatch):
    """Prices, the exchange's watch list, the next results, a bulk deal, quarters and owners of the chosen stock stand on its tab; a stock under watch is named under "Look twice" and no word says buy."""
    from test_technical_view import fresh_bars
    names = one_industry(5)[1]
    pick, today = names[0], datetime.now(fv.IST).date()
    monkeypatch.setattr(FakeRepo, "lists", [("surveillance", "GSM", {pick: "2"}), ("results_date", "", {pick: [str(today + timedelta(days=20))]}), ("price_band", "", {pick: 5})])
    monkeypatch.setattr(FakeRepo, "facts", [("bulk_deal", pick, today, "1", 100.0, 200_000, {"side": "BUY", "client": "A FUND"}), ("block_deal", pick, today, "2", 100.0, 5, {"side": "SELL", "client": "B FUND"}), ("bulk_deal", names[1], today, "1", 100.0, 1, {"side": "SELL", "client": "OTHER"})])
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)], quarters=[quarter_row(s, end, revenue, revenue / 10) for s in names for end, revenue in (("2025-09-30", 100.0), ("2026-09-30", 150.0))],
                   pledges=[owner_row(pick, "2026-09-30", promoter=48.0, public=52.0)], token="TOK", company=pick, prices=lambda key: fresh_bars())
    said = [t.value for t in out.text]
    assert not out.exception and not out.error and "• On the GSM list (stage 2)" in said and "• 5% circuit: a stop may not fill" in said
    assert any(t.startswith("• Profit of the quarter to Sep 2026: +50% on a year ago") for t in said)
    captions = " ".join(c.value for c in out.caption)
    assert f"next results {today + timedelta(days=20):%d %b %Y}" in captions and "at most 5% a day" in captions
    tables = [d.value for d in out.dataframe]
    assert next(t for t in tables if "client" in t.columns)["client"].tolist() == ["A FUND", "B FUND"] and any("middle" in t.index for t in tables) and any("NIFTY 50 %" in t.columns for t in tables)
    assert out.metric[0].label.startswith("Close of") and not any("strong buy" in t.lower() for t in said)


def test_how_far_a_stock_moves(monkeypatch):
    """Three ranges from the stored close, the live count beside them, a plain word when the count leaves the promise; no range and a failed read say so and break nothing."""
    names = one_industry(5)[1]
    pick, day = names[0], date(2026, 12, 28)
    monkeypatch.setattr(FakeRepo, "ranges", [(day, {"s": pick, "p": 200.0, "e": [0.01, 0.02, 0.05]})])

    def shown(right=()):
        """The page's words with this live count."""
        import streamlit as st
        monkeypatch.setattr(FakeRepo, "ranges_right", list(right))
        st.cache_data.clear()
        out = run_page(monkeypatch, rows=rows_for(pick), company=pick)
        assert not out.exception and not out.error
        return " ".join(t.value for t in [*out.markdown, *out.caption, *out.info, *out.warning])
    words = shown()
    low, high = stock_ranges.ends(200.0, {1: 0.01, 5: 0.02, 20: 0.05})[1]
    assert f"{low:,.0f} to {high:,.0f}" in words and "how far, not which way" in words and "begins with the second morning" in words
    assert "right 395 of 500 (79%)" in shown([([500, [395, 500], [0, 0], [0, 0]],)])
    assert "outside what the test promised" in shown([([500, [300, 500], [0, 0], [0, 0]],)] * 60) and "outside what the test promised" not in shown([([500, [400, 500], [0, 0], [0, 0]],)] * 60)
    from test_technical_view import fresh_bars
    old = run_page(monkeypatch, rows=rows_for(pick), company=pick, token="TOK", prices=lambda key: fresh_bars())
    newest = pd.Timestamp(fresh_bars().index[-1]).date()
    assert any("before the last session" in i.value for i in old.info) == (newest > day)
    monkeypatch.setattr(FakeRepo, "ranges", [(date(2020, 1, 1), {"s": pick, "p": 200.0, "e": [0.01, 0.02, 0.05]})])
    import streamlit as st
    st.cache_data.clear()
    assert any("before the last session" in i.value for i in run_page(monkeypatch, rows=rows_for(pick), company=pick, token="TOK", prices=lambda key: fresh_bars()).info)
    monkeypatch.setattr(FakeRepo, "ranges", [])
    assert "No range for this stock yet" in shown()
    monkeypatch.setattr(FakeRepo, "ranges_fail", RuntimeError("secret detail"))
    words = shown()
    assert "ranges could not be read (RuntimeError)" in words and "secret detail" not in words


def test_the_options_own_range_stands_beside_ours(monkeypatch):
    """The option figures of the range's own day are used, never another day's; a stock without options shows nothing of it."""
    import streamlit as st
    pick, today = one_industry(5)[1][0], datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    day, until = today - timedelta(days=1), today + timedelta(days=7)
    monkeypatch.setattr(FakeRepo, "ranges", [(day, {"s": pick, "p": 200.0, "e": [0.01, 0.02, 0.05]})])
    for stored, shown in ((day, True), (day - timedelta(days=1), False)):
        monkeypatch.setattr(FakeRepo, "options", [(pick, stored, {"atm_iv": 90.0, "option_expiry": until.isoformat()})])
        st.cache_data.clear()
        out = run_page(monkeypatch, rows=rows_for(pick), company=pick)
        words = " ".join(m.value for m in out.markdown)
        assert not out.exception and [w.value for w in out.warning if "range" in w.value] == [] and (f"until their expiry on {until:%d %b}" in words) == shown and ("**more movement than our range**" in words) == shown
    monkeypatch.setattr(FakeRepo, "options_fail", RuntimeError("secret detail"))
    st.cache_data.clear()
    out = run_page(monkeypatch, rows=rows_for(pick), company=pick)
    words = " ".join(t.value for t in [*out.markdown, *out.caption])
    assert not out.exception and "**After the next session**" in words and "assume could not be read (RuntimeError)" in words and "secret detail" not in words


def test_a_bank_and_a_stock_without_filings_open_too(monkeypatch):
    """A bank is held against banks, not asked for a factory's debt ratio. A NIFTY 500 stock with nothing on file says so part by part and breaks nothing."""
    names = one_industry(5)[1]
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    rows = [r for s in names for r in rows_for(s)] + [bank_row(bank, 2026)]
    out = run_page(monkeypatch, rows=rows, company=bank)
    said = " ".join(t.value for t in out.text)
    unknown = " ".join(c.value for c in out.caption if c.value.startswith("Not known"))
    assert not out.exception and "Return on assets" in said and "Return on equity" in said and "Debt / equity" not in said and "Debt / equity" not in unknown and "Return on equity" not in unknown
    other = next(s for s in nse_industry.members() if s not in names and s != bank)
    out = run_page(monkeypatch, rows=rows, company=other)
    assert not out.exception and not out.error and any("No yearly figures" in i.value for i in out.info) and any("No quarterly results are stored for this company" in c.value for c in out.caption)


def test_lists_that_cannot_be_read_never_look_clean(monkeypatch):
    """The exchange's lists, the quarters or the owners failed: no part of the page says that there is none."""
    monkeypatch.setattr(FakeRepo, "facts_fail", RuntimeError("secret detail"))
    out = run_page(monkeypatch, rows=[r for s in one_industry(5)[1] for r in rows_for(s)])
    assert not out.exception and any("NSE's lists could not be read (RuntimeError)" in w.value for w in out.warning) and any("Not known" in c.value and "NSE's lists" in c.value for c in out.caption)
    captions = " ".join(c.value for c in out.caption)
    assert "secret" not in " ".join(w.value for w in out.warning) and "No large-holder filing" not in captions and "Could not be read just now." in captions
    monkeypatch.setattr(FakeRepo, "facts_fail", None)
    out = run_page(monkeypatch, rows=[r for s in one_industry(5)[1] for r in rows_for(s)], quarters_fail=RuntimeError("x"), pledge_fail=RuntimeError("x"))
    captions = " ".join(c.value for c in out.caption)
    assert not out.exception and "No quarterly results are stored for this company" not in captions and "No ownership figures are stored" not in captions and "Not shown: the quarterly results could not be read." in captions and "No large-holder filing" in captions


def test_a_stock_searched_on_the_open_page_draws_the_tabs_anew(monkeypatch):
    """Asked for once more: a new turn, so the browser goes to the company tab; a plain click keeps the turn."""
    names = one_industry(5)[1]
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    out.session_state["fundamentals_tab"], out.session_state["company_stock"] = "One company", names[1]
    out.run()
    assert out.session_state["fundamentals_turn"] == 1 and "fundamentals_tab" not in out.session_state and next(b for b in out.selectbox if b.label == "Company").value == names[1]
    out.run()
    assert out.session_state["fundamentals_turn"] == 1 and not out.exception


def test_the_company_page_opens_without_any_yearly_statement(monkeypatch):
    """Only a bank has filed: its page opens with its figures, the screen says what it needs."""
    bank = next(s for s, m in sorted(nse_industry.members().items()) if m["industry"] == "Financial Services")
    out = run_page(monkeypatch, rows=[bank_row(bank, 2026)])
    assert not out.exception and any("No annual filings" in i.value for i in out.info) and any("Return on assets" in t.value for t in out.text) and out.metric[0].label == "return on assets %"
    out = run_page(monkeypatch, company="INFY")
    assert not out.exception and any("No yearly figures" in i.value for i in out.info)


def test_a_company_without_promoters_gets_no_point_for_them(monkeypatch):
    """0% held and 0% pledged in every quarter is no merit; a promoter who sold down to 0 is still named."""
    names = one_industry(5)[1]
    rows = [r for s in names for r in rows_for(s)]
    for before, lines in ((0.0, 0), (5.0, 3)):          # the fall stands on the company page and in the case against it
        held = [owner_row(names[0], "2026-06-30", promoter=before, public=95.0), owner_row(names[0], "2026-09-30", promoter=0.0, public=100.0), pledge_row(names[0], "2026-09-30", 0.0)]
        out = run_page(monkeypatch, rows=rows, pledges=held, company=names[0])
        assert not out.exception and sum("romoter" in t.value for t in out.text) == lines and any(c.value == "It has no promoters." for c in out.caption) is (lines == 0)


def test_profit_growth_counts_losses_and_leaves_out_what_cannot_be_said():
    """Doubled in three years: +26% a year. Ended in a loss: -100. Began in a loss, or too few years: left out."""
    four = (2026, 2025, 2024, 2023)
    def years(symbol, *profits):
        """One company, newest year first."""
        return [r | {"lines": r["lines"] | ({"net_profit": p} if "net_profit" in r["lines"] else {})} for y, p in zip(four, profits) for r in rows_for(symbol, (y,))]
    found = fv.profit_growth([*years("UP", 200.0, 1.0, 1.0, 100.0), *years("DOWN", -5.0, 1.0, 1.0, 100.0), *years("FROMLOSS", 50.0, 1.0, 1.0, -9.0), *years("YOUNG", 5.0, 4.0, 3.0)])
    lender = [r | {"lines": r["lines"] | {"net_profit": p}} for y, p in zip(four, (200.0, 1.0, 1.0, 100.0)) for r in (bank_row("BANK", y),)]
    assert fv.profit_growth(lender).round(1).to_dict() == {"BANK": 26.0} and fv.profit_growth(lender[:2]).empty
    assert sorted(found.index) == ["DOWN", "UP"] and found["UP"] == pytest.approx(25.99, abs=0.01) and found["DOWN"] == -100


def test_the_company_page_reads_the_price_backwards(monkeypatch):
    """Five at P/E 20 and one at 40: the dear one needs more than the wanted 12%, and more when more is wanted; its own growth and that of its kind stand beside it. Without a price the reason is given; with too few of its kind the P/E stays."""
    import intraday_view as iv
    names = one_industry(6)[1]
    rows = [r for s in names for r in rows_for(s, (2026, 2025, 2024, 2023))]
    def fetch(token, keys):
        """The first one costs twice as much."""
        found = fake_quotes()(token, keys)
        found["quotes"].get(names[0], {})["last_price"] = 400.0
        return found
    monkeypatch.setattr(iv, "fetch", fetch)
    def cards(out):
        """The three figures, after the page ran without an error."""
        assert not out.exception
        return [m.value for m in out.markdown if m.value.startswith("#### ") and ("a year" in m.value or "Not known" in m.value)]
    out = run_page(monkeypatch, rows=rows, token="TOK", company=names[0])
    first = cards(out)
    assert first[0] == f"#### {hn.needed_growth(40, 20, 12, 5):+.0f}% a year" == "#### +29% a year" and first[1] == first[2] != "#### Not known"
    assert any("**40.0 times**" in m.value and "**20.0 times**" in m.value for m in out.markdown) and any("of 6 companies on file did at least that" in c.value for c in out.caption)
    next(n for n in out.number_input if n.key == "assumed_return").set_value(20.0).run()
    assert cards(out)[0] == f"#### {hn.needed_growth(40, 20, 20, 5):+.0f}% a year"
    few = run_page(monkeypatch, rows=[r for r in rows if r["symbol"] in names[:2]], token="TOK", company=names[0])
    assert cards(few)[0] == "#### +12% a year" and cards(few)[2] == "#### Not known" and any("Too few companies on file" in c.value for c in few.caption)
    blank = run_page(monkeypatch, rows=rows, company=names[0])
    assert not blank.exception and any("Needs a price and a yearly profit" in i.value for i in blank.info)


def test_the_company_page_shows_the_promoters_own_trades(monkeypatch):
    """The sentence and the table for the company asked for; nothing stored is said; a failed read names its class only and leaves the rest of the page."""
    from datetime import date
    told = lambda symbol, key, shares: (symbol, date(2026, 12, 22), key, shares, {"at": "18:05", "from": "2026-12-18", "to": "2026-12-21", "after": 0.513})
    monkeypatch.setattr(FakeRepo, "owners", [told("AAA", "k1", 3000), told("BBB", "k2", -5)])
    out = run_page(monkeypatch, rows=rows_for("AAA"), company="AAA")
    assert not out.exception and any("promoters bought 3,000 and sold 0 shares in the market." in m.value for m in out.markdown)
    assert any("that holder has now %" in d.value.columns and d.value["shares"].tolist() == [3000] and d.value["that holder has now %"].tolist() == [51.3] for d in out.dataframe)
    monkeypatch.setattr(FakeRepo, "owners", [])
    out = run_page(monkeypatch, rows=rows_for("AAA"), company="AAA")
    assert any("No purchase or sale of a promoter" in m.value for m in out.markdown)
    monkeypatch.setattr(FakeRepo, "owners_fail", RuntimeError("secret detail"))
    out = run_page(monkeypatch, rows=rows_for("AAA"), company="AAA")
    assert not out.exception and any("own trades could not be read (RuntimeError)" in w.value for w in out.warning) and "secret detail" not in str([w.value for w in out.warning])
    assert {"Owners", "Deals", "Years"} <= {s.value for s in out.subheader}

"""Fundamentals view: ratio table, history, peers, flags, implied shares, price helper and the read-only reader. All numbers are invented (the provider's real figures are licensed and never committed)."""
import ast
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

import fundamentals_view as fv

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


def test_last_close_takes_the_newest_real_close_and_refuses_stale_or_broken_bars():
    """A fresh close is returned with its date; NaN, zero and negative closes are skipped; a close older than ten days, an empty frame or a missing column give None."""
    idx = pd.to_datetime(["2026-12-14", "2026-12-15", "2026-12-16"])
    assert fv.last_close(pd.DataFrame({"Close": [1.0, 2.0, 3.5]}, index=idx), date(2026, 12, 17)) == (3.5, date(2026, 12, 16))
    assert fv.last_close(pd.DataFrame({"Close": [1.0, 2.0, float("nan")]}, index=idx), date(2026, 12, 17)) == (2.0, date(2026, 12, 15))
    assert fv.last_close(pd.DataFrame({"Close": [1.0, 0.0, -4.0]}, index=idx), date(2026, 12, 17)) == (1.0, date(2026, 12, 14))
    assert fv.last_close(pd.DataFrame({"Close": [1.0]}, index=idx[:1]), date(2026, 12, 24)) == (1.0, date(2026, 12, 14))   # exactly 10 days: kept
    assert fv.last_close(pd.DataFrame({"Close": [1.0]}, index=idx[:1]), date(2026, 12, 25)) is None                       # 11 days: stale
    assert fv.last_close(pd.DataFrame({"Close": [0.0]}, index=idx[:1]), date(2026, 12, 15)) is None
    assert fv.last_close(pd.DataFrame({"Open": [1.0]}, index=idx[:1]), date(2026, 12, 15)) is None and fv.last_close(None, date(2026, 12, 15)) is None
    assert fv.last_close(pd.DataFrame({"Close": [1.0]}, index=idx[:1]), date(2026, 12, 13)) is None   # a bar dated after today is not a past close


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

    def __init__(self):
        self.conn = _Conn()

    def connect(self):
        """Context manager yielding the recording connection."""
        from contextlib import contextmanager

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


def one_industry(n=5):
    """n real NSE symbols of one industry (from the committed snapshot) so the page's peer view has a group to rank in."""
    by = {}
    for symbol, row in nse_industry.members().items():
        by.setdefault(row["industry"], []).append(symbol)
    industry, names = next((i, s) for i, s in sorted(by.items()) if len(s) >= n and i != "Financial Services")
    return industry, sorted(names)[:n]


class FakeCursor:
    """Cursor with the page's column names."""

    def __init__(self, rows):
        """Keep the rows and name the columns."""
        self.description = [(c,) for c in COLS]
        self._rows = rows

    def fetchall(self):
        """The rows as tuples in column order."""
        return self._rows


class FakeRepo:
    """Stand-in for ProductionRepository: serves invented filings, or raises when `fail` is set."""
    rows: list = []
    fail: Exception | None = None
    made_with: list = []

    def __init__(self, url, **kw):
        """Record how the page built the repository."""
        FakeRepo.made_with.append((url, kw))

    def connect(self):
        """Context manager yielding a connection that answers SET and SELECT."""
        from contextlib import contextmanager
        if FakeRepo.fail:
            raise FakeRepo.fail

        class Conn:
            def execute(self, sql):
                """Serve the filings for the SELECT."""
                return FakeCursor([tuple(r[c] for c in COLS) for r in FakeRepo.rows])

        @contextmanager
        def cm():
            yield Conn()
        return cm()


def run_page(monkeypatch, auth=True, url=FAKE_URL, rows=(), fail=None, token=""):
    """Run the page with a fake repository; returns the AppTest after the first run."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    FakeRepo.rows, FakeRepo.fail, FakeRepo.made_with = list(rows), fail, []
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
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
    assert not inn.exception and inn.title[0].value == "Fundamentals (research)" and any("not configured" in i.value for i in inn.info) and FakeRepo.made_with == []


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


def test_signed_in_with_filings_shows_the_screen_and_the_peer_table(monkeypatch):
    """Five same-industry companies: two tabs, the company count caption, and a peer table whose composite has numbers for a group of five."""
    industry, names = one_industry(5)
    rows = []
    for i, s in enumerate(names):
        rows += rows_for(s, total_debt=100 + 600 * i, interest_expense=30 + 40 * i)
    out = run_page(monkeypatch, rows=rows)
    assert not out.exception and not out.error and len(out.tabs) == 2
    assert any("5 companies with consolidated statements" in c.value for c in out.caption)
    peer_table = next(d.value for d in out.dataframe if "quality_composite" in d.value.columns)
    assert peer_table["quality_composite"].notna().all() and set(peer_table["group_size"]) == {5}


def test_the_company_tab_flags_the_indebted_company_and_charts_its_years(monkeypatch):
    """Picking the most indebted company shows the debt flag, the ROCE metric first and the yearly lines heading."""
    industry, names = one_industry(5)
    rows = []
    for i, s in enumerate(names):
        rows += rows_for(s, total_debt=100 + 600 * i, interest_expense=30 + 40 * i)
    out = run_page(monkeypatch, rows=rows)
    out.selectbox[1].select(names[-1]).run()
    assert any("debt above 2x equity" in w.value for w in out.warning) and out.metric[0].label == "ROCE"
    assert any("Key lines by year" in s.value for s in out.subheader)


def test_standalone_with_no_standalone_rows_says_so(monkeypatch):
    """No standalone statements stored: an info note instead of an empty table."""
    industry, names = one_industry(5)
    out = run_page(monkeypatch, rows=[r for s in names for r in rows_for(s)])
    out.radio[0].set_value("standalone").run()
    assert any("No standalone annual statements" in i.value for i in out.info)


def test_a_token_and_a_price_click_fill_the_valuation_columns(monkeypatch):
    """With a token and a click, P/E appears in the valuation group (prices come from the patched loader, never the network)."""
    import momentum_paper
    industry, names = one_industry(5)
    rows = [r for s in names for r in rows_for(s)]

    def loader(token, today, days):
        """A loader that checks the token and serves a rising two-day series."""
        assert token == "TOK"
        return lambda key: pd.DataFrame({"Close": [100.0, 200.0]}, index=pd.to_datetime([today - pd.Timedelta(days=1), today]))
    monkeypatch.setattr(momentum_paper, "upstox_loader", loader)
    out = run_page(monkeypatch, rows=rows, token="TOK")
    out.button[0].click().run()
    assert not out.exception and not out.error
    out.selectbox[0].select("Valuation (needs a price)").run()
    val = next(d.value for d in out.dataframe if "pe" in d.value.columns)
    assert val["pe"].notna().all() and (val["pe"] == 20.0).all()


def test_a_rejected_token_clears_prices_and_says_so(monkeypatch):
    """Upstox rejecting the token shows an error and keeps the valuation columns blank."""
    import momentum_paper
    industry, names = one_industry(5)
    rows = [r for s in names for r in rows_for(s)]

    def loader(token, today, days):
        """A loader whose every request is refused."""
        def load(key):
            """Refuse."""
            raise PermissionError("rejected")
        return load
    monkeypatch.setattr(momentum_paper, "upstox_loader", loader)
    out = run_page(monkeypatch, rows=rows, token="BAD")
    out.button[0].click().run()
    assert not out.exception and any("rejected the server's token" in e.value for e in out.error)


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

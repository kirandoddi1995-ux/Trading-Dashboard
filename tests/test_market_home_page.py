import ast
from pathlib import Path

import pytest

import market_home as mh

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Market_Home.py"
FAKE_URL = "postgresql://app@marker-db-host/quant"


COLS = ("symbol", "period_end", "period_type", "basis", "statement", "available_at", "lines")


class FilingsCur:
    """Filingscur."""
    description = [(c,) for c in COLS]

    def fetchall(self):
        """Fetchall."""
        return [tuple(r[c] for c in COLS) for r in FakeRepo.filings]


class FakeRepo:
    """A repository stand-in that serves invented rows or raises."""
    filings: list = []
    latest: list = []
    rows: list = []
    fail: Exception | None = None
    made_with: list = []

    def __init__(self, url, **kw):
        """Init."""
        FakeRepo.made_with.append(url)

    def ensure_schema(self):
        """Ensure schema."""
        pass

    def connect(self):
        """Connect."""
        from contextlib import contextmanager
        if FakeRepo.fail:
            raise FakeRepo.fail

        class Cur:
            """A cursor with the given column names and rows."""

            def __init__(self, names, rows):
                """Keep the names and rows."""
                self.description, self._rows = [(n,) for n in names], rows

            def fetchall(self):
                """The rows."""
                return self._rows

        class Conn:
            """Conn."""
            def execute(self, sql, params=None):
                """Execute."""
                if "fundamental_filings" in sql:
                    return FilingsCur()
                if sql == mh.LATEST_RUN_SQL:
                    return Cur(("as_of_date", "run"), [(FakeRepo.rows[0][5], "run-1")] if FakeRepo.rows else FakeRepo.latest)
                if sql == mh.CANDIDATE_SQL:
                    return Cur(("trading_symbol", "score", "entry", "stop", "target"), [r[:5] for r in FakeRepo.rows])
                return Cur((), [])

        @contextmanager
        def cm():
            """Cm."""
            yield Conn()
        return cm()


def run_page(monkeypatch, auth=True, url=FAKE_URL, token="", rows=(), fail=None, strip=None, filings=()):
    """Run page."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    FakeRepo.rows, FakeRepo.fail, FakeRepo.made_with, FakeRepo.filings = list(rows), fail, [], list(filings)
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    monkeypatch.setattr(mh, "fetch_index_strip", strip or (lambda t: {"read_at": 1.0, "error": "NO_TOKEN"}))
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
    """Test the page signs in first and has no order or write code."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth" and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))


def test_signed_out_stops_at_the_gate(monkeypatch):
    """Test signed out stops at the gate."""
    out = run_page(monkeypatch, auth=False)
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title and FakeRepo.made_with == []


def test_no_database_no_token_says_so(monkeypatch):
    """Test no database no token says so."""
    out = run_page(monkeypatch, url="")
    assert not out.exception and out.title[0].value == "Market Home (research)"
    assert any("No Upstox token" in w.value for w in out.warning) and FakeRepo.made_with == []
    assert sum("database is not configured" in i.value for i in out.info) >= 2


def test_live_strip_shows_prices_and_stale_flag(monkeypatch):
    """Test live strip shows prices and stale flag."""
    quotes = {"NIFTY 50": {"last": 25000.0, "prev_close": 24900.0, "change_pct": 0.4}, "BANKNIFTY": {"unavailable": "no usable price"},
              "SENSEX": {"last": 82000.0, "prev_close": None, "change_pct": None}, "India VIX": {"last": 14.2, "prev_close": 14.0, "change_pct": 1.43}}
    out = run_page(monkeypatch, token="T", url="", strip=lambda t: {"read_at": 1.0, "quotes": quotes})
    assert not out.exception
    metrics = {m.label: m.value for m in out.metric}
    assert metrics["NIFTY 50"] == "25,000.00" and metrics["BANKNIFTY"] == "n/a" and metrics["SENSEX"] == "82,000.00"
    assert any("STALE" in c.value for c in out.caption)          # read_at=1.0 is long ago


@pytest.mark.parametrize("code,needle", [("AUTH_REQUIRED", "rejected the token"), ("HTTP_500", "HTTP_500")])
def test_live_strip_error_is_shown_not_hidden(monkeypatch, code, needle):
    """Test live strip error is shown not hidden."""
    out = run_page(monkeypatch, token="T", url="", strip=lambda t: {"read_at": 1.0, "error": code})
    assert not out.exception and any(needle in e.value for e in out.error)


def test_today_tab_shows_top_five_and_flags_wide_stop(monkeypatch):
    """Test today tab shows top five and flags wide stop."""
    rows = [(f"S{i}", 90.0 - i, 100.0, 95.0, 110.0, "2026-12-21") for i in range(7)] + [("WIDE", 99.0, 100.0, 50.0, 150.0, "2026-12-21"), ("BAD", 1.0, 100.0, 120.0, 130.0, "2026-12-21")]
    out = run_page(monkeypatch, rows=rows)
    assert not out.exception
    frames = [d.value for d in out.dataframe]
    top = frames[0]
    assert list(top["symbol"]) == ["WIDE", "S0", "S1", "S2", "S3"] and top.loc[0, "note"] == "wide stop"
    assert any("1 dropped" in c.value for c in out.caption)


def test_today_tab_empty_and_failed_reads(monkeypatch):
    """Test today tab empty and failed reads."""
    assert any("No Stage-2 candidates" in i.value for i in run_page(monkeypatch).info)
    out = run_page(monkeypatch, fail=RuntimeError("secret detail"))
    assert not out.exception and any("could not be read (RuntimeError)" in e.value for e in out.error)
    assert all("secret detail" not in e.value for e in out.error)


def test_long_term_tab_filters_and_never_crashes(monkeypatch):
    """Test long term tab filters and never crashes."""
    from test_fundamentals_view import one_industry, rows_for
    _industry, names = one_industry(5)
    filings = [r for n in names for r in rows_for(n)]
    out = run_page(monkeypatch, filings=filings)
    assert not out.exception and not any("Stored filings could not be read" in e.value for e in out.error)
    assert any(f"of {len(names)} stocks pass" in c.value for c in out.caption)
    out = run_page(monkeypatch, filings=[])
    assert not out.exception and any("No filings are stored" in i.value for i in out.info)


def test_swing_tab_scan_button_shows_top_five_and_failures(monkeypatch):
    """The Swing tab scans on a click, shows at most five fired and five forming rows, and a rejected token leaves no table."""
    import pandas as pd
    import momentum_paper
    import nse_industry
    import swing_setups
    members = {f"S{i}": {"name": f"S{i}", "isin": f"INE{i}", "industry": "X"} for i in range(8)}
    result = {"triggered": [{"symbol": f"T{i}", "state": "TRIGGERED"} for i in range(7)], "forming": [{"symbol": f"F{i}", "distance_pct": float(i)} for i in range(7)],
              "failed": [("Z", "KeyError")], "stale": []}
    monkeypatch.setattr(nse_industry, "members", lambda: members)
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: False)
    monkeypatch.setattr(swing_setups, "radar", lambda m, load, last: dict(result))
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda *a, **k: (lambda key: pd.DataFrame()))
    monkeypatch.setattr(momentum_paper, "nifty_sessions", lambda load, today: [pd.Timestamp("2026-12-18")])
    out = run_page(monkeypatch, token="T", url="")
    out.button[0].click()
    out = out.run()
    assert not out.exception
    frames = [d.value for d in out.dataframe]
    assert len(frames[0]) == 5 and len(frames[1]) == 5 and any("1 unreadable" in w.value for w in out.warning)

    def refuse(*a, **k):
        """Raise the token refusal."""
        raise PermissionError("no")
    monkeypatch.setattr(momentum_paper, "upstox_loader", refuse)
    import streamlit as st
    st.cache_data.clear()
    out.button[0].click()                      # the same session still holds the first scan's tables
    out = out.run()
    assert not out.exception and any("renew it" in e.value for e in out.error) and not out.dataframe   # a failed scan leaves no older table


def test_the_strip_fragment_refreshes_every_five_seconds():
    """The live strip is its own fragment that re-runs every 5 seconds."""
    assert "@st.fragment(run_every=5)" in PAGE.read_text(encoding="utf-8")


def test_swing_tab_without_token_or_during_scan_window(monkeypatch):
    """No token: a warning and no button. During the live scan window: an info note and no button."""
    import swing_setups
    out = run_page(monkeypatch, url="")
    assert not out.exception and not out.button
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: True)
    out = run_page(monkeypatch, token="T", url="")
    assert any("live scan is running" in i.value for i in out.info) and not out.button


def test_strip_reads_with_the_session_flag(monkeypatch):
    """The page tells the shared holder whether the NSE session is open, so it reads every 4 s in session and every 5 minutes outside."""
    import fundamentals_view
    seen = []
    monkeypatch.setattr(mh.StripCache, "get", lambda self, token, *, in_session: seen.append(in_session) or {"read_at": 1.0, "error": "NO_TOKEN"})
    for in_session in (True, False):
        monkeypatch.setattr(fundamentals_view, "in_nse_session", lambda now, v=in_session: v)
        run_page(monkeypatch, token="T", url="")
    assert seen == [True, False]


def test_old_scan_date_is_warned(monkeypatch):
    """A stored scan older than four days is flagged as old; a fresh one is not."""
    old = [("A", 60.0, 100.0, 95.0, 110.0, "2020-01-01")]
    assert any("scanner has not run since" in w.value for w in run_page(monkeypatch, rows=old).warning)
    import datetime as dt
    fresh = [("A", 60.0, 100.0, 95.0, 110.0, dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date().isoformat())]
    assert not any("scanner has not run since" in w.value for w in run_page(monkeypatch, rows=fresh).warning)


def test_empty_state_names_the_dropped_rows(monkeypatch):
    """When every stored row has unusable levels, the empty note says how many were dropped and keeps the scan date."""
    rows = [("A", 60.0, 100.0, 120.0, 130.0, "2026-12-21"), ("B", 60.0, float("nan"), 95.0, 110.0, "2026-12-21")]
    out = run_page(monkeypatch, rows=rows)
    assert not out.exception
    assert any("No passing candidates for 2026-12-21" in i.value and "2 stored rows had unusable levels" in i.value for i in out.info)

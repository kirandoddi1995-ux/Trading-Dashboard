import ast
import time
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
    extra: dict = {}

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

            def fetchone(self):
                """The first row or None."""
                return self._rows[0] if self._rows else None

        class Conn:
            """Conn."""
            def execute(self, sql, params=None):
                """Execute."""
                if "fundamental_filings" in sql:
                    return FilingsCur()
                if sql == mh.LATEST_RUN_SQL:
                    return Cur(("as_of_date", "run"), [(FakeRepo.rows[0][5], "run-1")] if FakeRepo.rows else FakeRepo.latest)
                if sql == mh.CANDIDATE_SQL:
                    return Cur(("trading_symbol", "score", "entry", "stop", "target", "instrument_key"), [(*r[:5], f"NSE_EQ|{r[0]}") for r in FakeRepo.rows])
                if sql in FakeRepo.extra:
                    if isinstance(FakeRepo.extra[sql], Exception):
                        raise FakeRepo.extra[sql]
                    return Cur(*FakeRepo.extra[sql])
                return Cur((), [])

        @contextmanager
        def cm():
            """Cm."""
            yield Conn()
        return cm()


def run_page(monkeypatch, auth=True, url=FAKE_URL, token="", rows=(), fail=None, strip=None, filings=(), extra=None, choose=None, moves=False):
    """Run page. `moves`: let the tab What moves now ask for its prices; it has its own tests, and no other test may reach the network through it."""
    import movers
    import streamlit as st
    if not moves:
        monkeypatch.setattr(movers, "quotes", lambda fetch, keys: {"read_at": 1.0, "quotes": {}})
    from streamlit.testing.v1 import AppTest
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    FakeRepo.rows, FakeRepo.fail, FakeRepo.made_with, FakeRepo.filings, FakeRepo.extra = list(rows), fail, [], list(filings), extra or {}
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    monkeypatch.setattr(mh, "fetch_index_strip", strip or (lambda t, **kw: {"read_at": 1.0, "error": "NO_TOKEN"}))
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if url:
        monkeypatch.setenv("DATABASE_URL", url)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    if choose:
        app.session_state["list_kind"] = choose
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
    assert not out.exception and out.title[0].value == "Market today" and len(out.tabs) == 6
    assert any("No Upstox token" in w.value for w in out.warning) and FakeRepo.made_with == []
    assert sum("database is not configured" in i.value for i in out.info) >= 2


def test_live_strip_shows_prices_and_stale_flag(monkeypatch):
    """Test live strip shows prices and stale flag."""
    quotes = {"NIFTY 50": {"last": 25000.0, "prev_close": 24900.0, "change_pct": 0.4}, "BANKNIFTY": {"unavailable": "no usable price"},
              "SENSEX": {"last": 82000.0, "prev_close": None, "change_pct": None}, "India VIX": {"last": 14.2, "prev_close": 14.0, "change_pct": 1.43}}
    monkeypatch.setattr("fundamentals_view.in_nse_session", lambda now: False)
    closed = run_page(monkeypatch, token="T", url="", strip=lambda t: {"read_at": 1.0, "quotes": quotes})          # closed: the last price stays the last price
    assert not closed.exception and closed.metric[0].value == "25,000.00" and any(c.value.startswith("Read at") for c in closed.caption) and not any("STALE" in c.value for c in closed.caption)
    monkeypatch.setattr("fundamentals_view.in_nse_session", lambda now: True)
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
    assert any("No stocks are stored for the latest scan" in i.value for i in run_page(monkeypatch).info)
    out = run_page(monkeypatch, fail=RuntimeError("secret detail"))
    assert not out.exception and any("could not be read (RuntimeError)" in e.value for e in out.error)
    assert all("secret detail" not in e.value for e in out.error)


def test_long_term_tab_filters_and_never_crashes(monkeypatch):
    """Test long term tab filters and never crashes."""
    from test_fundamentals_view import one_industry, rows_for
    _industry, names = one_industry(5)
    filings = [r for n in names for r in rows_for(n)]
    out = run_page(monkeypatch, filings=filings, choose="Years")
    assert not out.exception and not any("Stored filings could not be read" in e.value for e in out.error)
    assert any(f"of {len(names)} stocks pass" in c.value for c in out.caption)
    out = run_page(monkeypatch, filings=[], choose="Years")
    assert not out.exception and any("No filings are stored" in i.value for i in out.info)


def test_the_strip_fragment_refreshes_every_five_seconds():
    """The live strip is its own fragment that re-runs every 5 seconds."""
    assert "@st.fragment(run_every=5)" in (PAGE.parents[1] / "index_strip.py").read_text(encoding="utf-8")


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
    assert any("No passing stocks for 2026-12-21" in i.value and "2 stored rows had unusable levels" in i.value for i in out.info)


# ---- safety notes, live notes and positions -------------------------------------------------------------------------------------------
import datetime as dt  # noqa: E402

import fo_positioning as fop  # noqa: E402
import safety_filter as sf  # noqa: E402
from tests.test_fo_positioning import rows as holding  # noqa: E402
from tests.test_safety_filter import ban_file  # noqa: E402

FACT_COLS = ("kind", "symbol", "trade_date", "key", "value", "qty", "detail")
TWO = [("AAA", 60.0, 100.0, 95.0, 110.0, "2026-12-21"), ("BBB", 50.0, 40.0, 38.0, 44.0, "2026-12-21")]


def top_table(out):
    """The Today table, one row per symbol."""
    return next(d.value for d in out.dataframe if "after_costs" in d.value.columns).set_index("symbol")


def test_the_notes_label_the_candidates_and_never_drop_or_reorder_one(monkeypatch):
    """AAA is in today's ban file, BBB costs 40: each gets its own note, both stay, in score order, with the gaps named and no raw key column."""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    facts = [tuple(r[c] for c in FACT_COLS) for r in ban_file(today, "AAA")]
    t = top_table(run_page(monkeypatch, rows=TWO, extra={sf.FACTS_SQL: (FACT_COLS, facts)}))
    assert list(t.index) == ["AAA", "BBB"] and t.loc["AAA", "look twice"].startswith("F&O ban") and t.loc["BBB", "look twice"] == "price under 50"
    assert t.loc["AAA", "not checked"] == "surveillance, circuit band, F&O limit, results date, ex-dates, turnover, delivery, company news, last results, ownership" and list(t.columns)[:2] == ["look twice", "not checked"] and "key" not in t.columns and 0 < t.loc["AAA", "after_costs"] < t.loc["AAA", "reward_risk"]


def test_failed_notes_leave_the_candidates_and_say_nothing_was_checked(monkeypatch):
    """The facts read fails: a warning with the class name only, both candidates still listed, no note columns that could look like a clean result."""
    out = run_page(monkeypatch, rows=TWO, extra={sf.FACTS_SQL: RuntimeError("secret detail")})
    t = top_table(out)
    assert not out.exception and list(t.index) == ["AAA", "BBB"] and "look twice" not in t.columns
    assert any("nothing below has been checked" in w.value and "RuntimeError" in w.value for w in out.warning) and all("secret" not in w.value for w in out.warning)


def test_live_prices_are_read_once_for_the_candidates_and_a_failure_is_said(monkeypatch):
    """AAA at 105 is 5% above its entry, BBB has no quote. An error answer leaves the column out and names the code."""
    def strip(token, *, keys=None):
        """Serve the index strip and the candidates apart."""
        if keys is None:
            return {"read_at": 1.0, "error": "X"}
        assert keys == {"AAA": "NSE_EQ|AAA", "BBB": "NSE_EQ|BBB"}
        return {"read_at": 1.0, "quotes": {"AAA": {"last": 105.0}, "BBB": {"unavailable": "no usable price"}}}
    t = top_table(run_page(monkeypatch, token="T", rows=TWO, strip=strip))
    assert t.loc["AAA", "live"] == "+5.0% from the entry: too far to chase" and t.loc["BBB", "live"] == "no live price"
    out = run_page(monkeypatch, token="T", rows=TWO, strip=lambda token, **kw: {"read_at": 1.0, "error": "HTTP_500"})
    assert "live" not in top_table(out).columns and any("could not be read (HTTP_500)" in c.value for c in out.caption)


def test_the_positions_tab_shows_net_contracts_warns_when_old_and_survives_a_failure(monkeypatch):
    """Two stored days in December 2025: the net table, the old-file warning. No rows: a plain note. A failed read: the class name only, the other tabs stay."""
    cols = ("symbol", "trade_date", "key", "value")
    data = [tuple(r[c] for c in cols) for day, long in ((dt.date(2025, 12, 1), 10), (dt.date(2025, 12, 2), 30)) for r in holding(day, "FII", "FUTUREINDEX", long, 90)]
    out = run_page(monkeypatch, rows=TWO, extra={fop.SQL: (cols, data)})
    net = next(d.value for d in out.dataframe if "net_contracts" in d.value.columns)
    assert net["net_contracts"].tolist() == [-60.0] and net["change"].tolist() == [20.0] and any("these positions are old" in w.value for w in out.warning)
    assert any("No participant positions" in i.value for i in run_page(monkeypatch, rows=TWO).info)
    out = run_page(monkeypatch, rows=TWO, extra={fop.SQL: RuntimeError("secret detail")})
    assert not out.exception and any("positions could not be read (RuntimeError)" in e.value for e in out.error) and len(top_table(out)) == 2


def test_the_expiry_line_is_shown_when_there_is_one(monkeypatch):
    """The note function decides; the page only shows it."""
    monkeypatch.setattr(sf, "expiry_note", lambda today: "NIFTY expiry is tomorrow.")
    assert any("expiry is tomorrow" in i.value for i in run_page(monkeypatch).info)
    monkeypatch.setattr(sf, "expiry_note", lambda today: "")
    monkeypatch.setattr(sf, "index_note", lambda today: "MSCI swaps stocks")
    texts = [i.value for i in run_page(monkeypatch).info]
    assert "MSCI swaps stocks" in texts and not any("expiry" in t for t in texts)


def test_the_figures_tab_shows_the_newest_day_with_cash_flows_and_survives_a_failure(monkeypatch):
    """An old day: the table, the old-file warning, the flows. Nothing stored: a note. A failed read: the class name only."""
    day = dt.date(2025, 12, 2)
    extra = {fop.CHAIN_SQL: (("symbol", "trade_date", "detail"), [("NIFTY", day, {"pcr": 1.2, "max_pain": 26000.0})]), fop.CASH_SQL: (("symbol", "trade_date", "value"), [("FII", day, -7), ("DII", day, 5)])}
    out = run_page(monkeypatch, rows=TWO, extra=extra)
    table = next(d.value for d in out.dataframe if "max pain" in d.value.columns)
    assert not out.exception and table["put/call"].tolist() == [1.2] and any("these figures are old" in w.value for w in out.warning) and any("FII" in d.value.columns for d in out.dataframe)
    assert any("No F&O figures are stored" in i.value for i in run_page(monkeypatch, rows=TWO).info)
    out = run_page(monkeypatch, rows=TWO, extra={fop.CHAIN_SQL: RuntimeError("secret detail")})
    assert not out.exception and any("figures could not be read (RuntimeError)" in e.value for e in out.error) and len(top_table(out)) == 2


def test_a_missing_closing_auction_is_said_and_not_explained_as_a_large_move(monkeypatch):
    """Between the F&O file and the auction's row every stock is blank: the page says that it is not stored yet. With the row it explains the blanks."""
    day = dt.date(2026, 12, 30)
    chain = {fop.CHAIN_SQL: (("symbol", "trade_date", "detail"), [("AAA", day, {"future": 101.0, "spot": 99.5})])}
    said = lambda extra: [c.value for c in run_page(monkeypatch, rows=TWO, extra=extra).caption]          # noqa: E731
    assert fop.AUCTION_WAITS in (without := said(chain)) and fop.AUCTION_NOTE not in without
    row = {fop.AUCTION_SQL: (("trade_date", "detail"), [(day, {"AAA": [99.0, 100.0, 99.5, 1.0, 2.0]})])}
    assert fop.AUCTION_NOTE in (stored := said(chain | row)) and fop.AUCTION_WAITS not in stored


def test_the_ranked_tab_says_unproven_warns_when_old_and_survives_a_failure(monkeypatch):
    """One stored swing list from December 2025: its table, the old-list warning, a plain note for another one. A failed read: the class name only."""
    import ranked_lists as rl
    sql = "SELECT * FROM (" + rl.PAGE_SQL + ") q WHERE newest = 1"
    member = {"symbol": "AAA", "side": "long", "rank": 1, "score": 0.99, "price": 100.0}
    extra = {sql: (("lane", "version", "list_date", "members", "ranked", "days"), [("swing", rl.VERSION, dt.date(2025, 12, 2), [member], 180, 3)])}
    out = run_page(monkeypatch, rows=TWO, extra=extra)
    table = next(d.value for d in out.dataframe if "price that day" in d.value.columns)
    assert not out.exception and table["name"].tolist() == ["AAA"] and any("UNPROVEN" in c.value for c in out.caption) and any("125 list days" in c.value for c in out.caption)
    assert any("2025-12-02: it is old" in w.value for w in out.warning) and any("List days stored: 3" in m.value for m in out.markdown)
    assert any("No list is stored yet" in i.value for i in run_page(monkeypatch, rows=TWO, extra=extra, choose="Futures").info)
    out = run_page(monkeypatch, rows=TWO, extra={sql: RuntimeError("secret detail")})
    assert not out.exception and any("ranked lists could not be read (RuntimeError)" in e.value for e in out.error) and len(top_table(out)) == 2


def ranked_rows(*members):
    """The page's answer for one swing list of today, plus a sector list."""
    import ranked_lists as rl
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    named = [{"symbol": s, "side": "long", "rank": i, "score": 0.9, "price": p} for i, (s, p) in enumerate(members, 1)]
    sector = [{"symbol": "Nifty IT", "side": "long", "rank": 1, "score": 0.2, "price": 1.0}]
    return {"SELECT * FROM (" + rl.PAGE_SQL + ") q WHERE newest = 1": (("lane", "version", "list_date", "members", "ranked", "days"), [("swing", rl.version_of("swing"), today, named, 180, 3), ("quality", rl.version_of("quality"), today, [{**m, "price": None} for m in named], 180, 3), ("sectors", rl.version_of("sectors"), today, sector, 13, 3)])}


def test_outside_the_session_no_prices_are_asked_for_the_lists(monkeypatch):
    """At night: notes but no 'today' column, one line that says when it speaks, and only the index strip is read."""
    monkeypatch.setattr(sf, "moves_speak", lambda now: False)

    def strip(token, *, keys=None):
        """Only the strip may ask."""
        assert keys is None
        return {"read_at": 1.0, "error": "X"}
    out = run_page(monkeypatch, token="T", strip=strip, extra=ranked_rows(("INFY", 100.0)))
    swing = next(d.value for d in out.dataframe if "price that day" in d.value.columns)
    assert not out.exception and "today" not in swing.columns and "look twice" in swing.columns and any("flagged here from about 9:10 to 15:30" in c.value for c in out.caption)


def test_ranked_names_carry_their_notes_and_a_large_move_and_keep_their_order(monkeypatch):
    """ZZZ is in today's ban file and 6% up, AAA has no price stored and moved 1%: the order stays, the small move is not told, sectors get no notes, prices are asked for known shares only."""
    import nse_industry
    monkeypatch.setattr(sf, "moves_speak", lambda now: True)
    monkeypatch.setattr(nse_industry, "members", lambda: {"ZZZ": {"isin": "INE9", "industry": "X", "name": "Z"}, "AAA": {"isin": "INE1", "industry": "X", "name": "A"}})
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    facts = [tuple(r[c] for c in FACT_COLS) for r in ban_file(today, "ZZZ")]

    def strip(token, *, keys=None):
        """The index strip fails, the listed shares answer."""
        if keys is None:
            return {"read_at": 1.0, "error": "X"}
        assert keys == {"AAA": "NSE_EQ|INE1", "ZZZ": "NSE_EQ|INE9"}
        return {"read_at": 1.0, "quotes": {"ZZZ": {"last": 106.0, "change_pct": 6.0}, "AAA": {"last": 101.0, "change_pct": 1.0}}}
    extra = {**ranked_rows(("ZZZ", 100.0), ("AAA", None), ("OLD", 40.0)), sf.FACTS_SQL: (FACT_COLS, facts)}
    sector, quality, out = (run_page(monkeypatch, token="T", strip=strip, extra=extra, choose=c) for c in ("Sectors", "Half a year", "Two weeks"))
    assert any("24 monthly lists" in c.value for c in quality.caption) and any("125 list days" in c.value for c in out.caption)
    swing, sector, quality = (next(d.value for d in o.dataframe if "price that day" in d.value.columns) for o in (out, sector, quality))
    assert not out.exception and swing["name"].tolist() == ["ZZZ", "AAA", "OLD"] and swing["look twice"].tolist() == ["F&O ban: no new futures or options", "", "price under 50"]
    assert any("From about 9:10 until 9:15 that is the opening auction" in c.value for c in out.caption)
    assert swing["today"].tolist() == ["+6.0% from the last close: too far to chase, look for news", "", "no live price"] and all("ex-dates" in t for t in swing["not checked"])
    assert list(sector.columns) == ["side", "rank", "name", "score", "price that day"] and quality["look twice"].tolist() == swing["look twice"].tolist()          # the price stored with one list serves the other


def test_failed_list_notes_leave_the_lists_and_are_said(monkeypatch):
    """The facts read fails and the prices answer with an error: both are said, the list stays, with no column that could look like a clean result."""
    monkeypatch.setattr(sf, "moves_speak", lambda now: True)
    out = run_page(monkeypatch, token="T", strip=lambda token, **kw: {"read_at": 1.0, "error": "HTTP_500"}, extra={**ranked_rows(("INFY", 100.0)), sf.FACTS_SQL: RuntimeError("secret detail")})
    swing = next(d.value for d in out.dataframe if "price that day" in d.value.columns)
    assert not out.exception and swing["name"].tolist() == ["INFY"] and not {"look twice", "not checked", "today"} & set(swing.columns)
    assert any("no name below has been checked" in w.value and "RuntimeError" in w.value and "secret" not in w.value for w in out.warning) and any("large moves are not flagged" in c.value for c in out.caption)


def test_the_filings_tab_shows_each_part_and_names_an_empty_one(monkeypatch):
    """A filing and a lending list are stored, the four other parts are not. A failed read: the class name only."""
    import exchange_view as xv
    day = dt.date(2026, 12, 22)
    extra = {xv.ROWS_SQL: (("kind", "symbol", "trade_date", "value", "qty", "detail"), [("holder_filing", "AAA", day, -2.7, None, {"promoter": True, "after": 33.0, "mode": "Open Market"})]),
             xv.LISTS_SQL: (("kind", "trade_date", "detail"), [("lending", day, {"BBB": 7})])}
    out = run_page(monkeypatch, extra=extra)
    frames = [d.value for d in out.dataframe]
    assert not out.exception and any("held after %" in f.columns for f in frames) and any("shares on loan" in f.columns for f in frames) and any("shares on loan: 2026-12-22" in c.value for c in out.caption)
    assert sum(i.value == "Nothing to show: there was none in this time, or the evening load has not brought it yet." for i in out.info) == 4
    out = run_page(monkeypatch, rows=TWO, extra={xv.ROWS_SQL: RuntimeError("secret detail")})
    assert not out.exception and any("filings and deals could not be read (RuntimeError)" in e.value for e in out.error) and len(top_table(out)) == 2


def intraday(monkeypatch, *, answer=None, stored=None, minutes=None, ready=True, stocks=2, over=False):
    """The page with an invented F&O list and quotes of today's session; returns it and the names used."""
    import datetime as dt
    import intraday_view as iv
    import nse_industry
    import opening_range as orb
    import scan_guard
    if (second := dt.datetime.now().second) > 40:          # the page asks once a minute: a test that runs over the turn of the minute sees two requests
        time.sleep(60 - second)
    names = sorted(nse_industry.members())[:stocks]
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    at = str(int(dt.datetime.combine(dt.datetime.now(ist).date(), dt.time(10), ist).timestamp() * 1000))
    def one(i):
        """Stock number i: gap i %, price above VWAP for even i."""
        return {"last_price": 104.0 if i % 2 == 0 else 102.0, "net_change": 4.0 if i % 2 == 0 else 2.0, "average_price": 103.0, "volume": 1000, "last_trade_time": at, "ohlc": {"open": 100.0 + i % 3, "high": 105.0, "low": 99.0}}
    def read(repo, today):
        """The stored names."""
        if isinstance(stored, Exception):
            raise stored
        return {"stocks": ["NIFTY", "NIFTYFPI", *names, "NOTLISTED"], "normal": {n: 1e6 for n in names}} if stored is None else stored
    monkeypatch.setattr(iv, "read_stored", read)
    asked = []
    monkeypatch.setattr(iv, "fetch", lambda t, keys: asked.append(keys) or answer or {"read_at": 1.0, "quotes": {n: one(i) for i, n in enumerate(names)}})
    monkeypatch.setattr(iv, "OPENING_READY", dt.time(0) if ready else dt.time(23, 59, 59))
    monkeypatch.setattr(orb, "CLOSE", dt.time(0) if over else dt.time.max)          # so the tests read the same at any hour
    monkeypatch.setattr(scan_guard, "blocked", lambda now: False)
    monkeypatch.setattr(orb, "fetch_minutes", minutes or (lambda *a, **kw: 1 / 0))
    return run_page(monkeypatch, token="T"), names, asked


def intraday_table(out):
    """The intraday table shown."""
    return next(d.value for d in out.dataframe if "from VWAP %" in d.value.columns)


def test_the_intraday_tab_lists_by_name_filters_and_names_what_is_missing(monkeypatch):
    """One request for every listed stock, indices not asked for. The filter keeps names in order; a stock with no share code is named, indices are not."""
    out, names, asked = intraday(monkeypatch, stocks=4)
    assert not out.exception and list(intraday_table(out)["stock"]) == names and len(asked) == 1 and list(asked[0]) == names
    assert any("Not covered (no share code on file): NOTLISTED." in c.value for c in out.caption) and any("not a ranking or a signal" in c.value for c in out.caption)
    out.selectbox(key="intraday_side").set_value("Below").run()
    assert list(intraday_table(out)["stock"]) == [names[1], names[3]] and any("2 of 4 stocks" in m.value for m in out.markdown) and len(asked) == 1
    out.selectbox(key="intraday_side").set_value("Either").run()
    out.number_input(key="intraday_gap").set_value(2.0).run()
    assert list(intraday_table(out)["stock"]) == [names[2]]


def ten_oclock(monkeypatch, day, names, **kw):
    """The intraday tab with a stored ten o'clock list of `day`, read at 10:02 that day."""
    import datetime as dt
    import intraday_list as ten
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    row = (day, [{"symbol": names[0], "side": "long", "rank": 1, "score": 91.25, "price": 104.0}, {"symbol": names[1], "side": "short", "rank": 1, "score": 8.5, "price": 102.0}],
           [[names[0], 91.25, 2.0], [names[1], 8.5, 1.5]], dt.datetime.combine(day, dt.time(10, 2), ist).astimezone(dt.timezone.utc), 3)
    monkeypatch.setattr(ten, "read_page", lambda repo: dict(zip(("list_date", "members", "universe", "observed_at", "days"), row)))
    return intraday(monkeypatch, **kw)[0]


def test_the_ten_oclock_list_and_its_scores_are_shown_as_unproven(monkeypatch):
    """Today's list: both sides with their safety notes, the minute of its prices, and each stock's stored score in the table by name; a stock without one is blank. No result is shown."""
    import datetime as dt
    import nse_industry
    names = sorted(nse_industry.members())[:3]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    out = ten_oclock(monkeypatch, today, names, stocks=3)
    listed = next(d.value for d in out.dataframe if "price that day" in d.value.columns and "side" in d.value.columns and "buy side" in list(d.value["side"]))
    assert not out.exception and list(listed["name"]) == names[:2] and list(listed["side"]) == ["buy side", "sell side"] and list(listed["score"]) == [91.25, 8.5] and "not checked" in listed.columns
    assert any("UNPROVEN" in e.label for e in out.expander) and any("Prices of 10:02:00 IST, 2 stocks ranked. Days stored: 3." in m.value for m in out.markdown)
    scores = intraday_table(out).set_index("stock")["score at 10"]
    assert scores[names[0]] == 91.25 and scores[names[1]] == 8.5 and scores.isna()[names[2]]


def test_the_ten_oclock_list_shows_without_live_prices(monkeypatch):
    """The quote request fails, or there is no token at all: the stored list is still there."""
    import datetime as dt
    import nse_industry
    names = sorted(nse_industry.members())[:2]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    out = ten_oclock(monkeypatch, today, names, answer={"read_at": 1.0, "error": "HTTP_500"})
    assert not out.exception and any("HTTP_500" in e.value for e in out.error) and any("price that day" in d.value.columns for d in out.dataframe)
    out = run_page(monkeypatch)
    assert not out.exception and any("No Upstox token: prices are unavailable." in w.value for w in out.warning) and any("price that day" in d.value.columns for d in out.dataframe)


def test_an_older_ten_oclock_list_is_not_shown_as_todays(monkeypatch):
    """Yesterday's list: its date is named, neither its names nor its scores are shown. A failed read says so and leaves the table."""
    import datetime as dt
    import intraday_list as ten
    import nse_industry
    names = sorted(nse_industry.members())[:2]
    before = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date() - dt.timedelta(days=1)
    out = ten_oclock(monkeypatch, before, names)
    assert not out.exception and any("There is no list for today" in i.value and f"The last one is of {before}." in i.value for i in out.info)
    assert "score at 10" not in intraday_table(out).columns and not any("price that day" in d.value.columns for d in out.dataframe)
    monkeypatch.setattr(ten, "read_page", lambda repo: 1 / 0)
    out = intraday(monkeypatch)[0]
    assert not out.exception and any("could not be read (ZeroDivisionError)" in w.value for w in out.warning) and len(intraday_table(out)) == 2


def test_the_phone_alerts_of_the_day_are_shown(monkeypatch):
    """Not watched yet, an alert without a start on record, watched without an alert, one alert, and a failed read that leaves the rest of the tab; without a token they show too."""
    import datetime as dt
    import pandas as pd
    import shortlist_alerts as sa
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    none = pd.DataFrame(columns=["time", "stock", "what", "price then", "line", "volume x pace", "on"])
    one = pd.DataFrame([{"time": "11:02", "stock": "ABB", "what": "above VWAP", "price then": 101.0, "line": 100.0, "volume x pace": 2.5, "on": "swing list of 23 Dec"}])
    started = dt.datetime(2026, 12, 24, 9, 31, tzinfo=ist)
    for answer, words, rows in (((none, None), "no watch is on record for today", 0), ((one, None), "the start is not on record. Alerts: 1.", 1), ((none, started), "Watched since 09:31 IST. Alerts: 0.", 0), ((one, started), "Watched since 09:31 IST. Alerts: 1.", 1)):
        monkeypatch.setattr(sa, "read_page", lambda repo, day, answer=answer: answer)
        out = intraday(monkeypatch)[0]
        assert not out.exception and any(words in x.value for x in [*out.info, *out.markdown]) and sum("price then" in d.value.columns for d in out.dataframe) == rows and any("Phone alerts of today" in e.label for e in out.expander) and any("AGAINST the cross" in w.value for w in out.warning)
    out = run_page(monkeypatch)
    assert not out.exception and any("price then" in d.value.columns for d in out.dataframe)
    monkeypatch.setattr(sa, "read_page", lambda repo, day: 1 / 0)
    out = intraday(monkeypatch)[0]
    assert not out.exception and any("phone alerts could not be read (ZeroDivisionError)" in w.value for w in out.warning) and len(intraday_table(out)) == 2


def test_the_intraday_tab_uses_todays_share_codes(monkeypatch):
    """A split stock is asked for under its new code, and a stock outside the NIFTY 500 is covered once the scanner knows it."""
    import nse_industry
    import page_stocks
    first = sorted(nse_industry.members())[0]
    new = nse_industry.members()[first]["isin"][:7] + "09999"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {first: new, "NOTLISTED": "INE551W01018"})
    out, names, asked = intraday(monkeypatch)
    assert not out.exception and asked[0] == {names[0]: "NSE_EQ|" + new, names[1]: "NSE_EQ|" + nse_industry.members()[names[1]]["isin"], "NOTLISTED": "NSE_EQ|INE551W01018"}
    assert not any("Not covered" in c.value for c in out.caption)


def test_the_intraday_tab_says_why_it_is_empty(monkeypatch):
    """A failed price read, a failed database read, nothing stored, and no trade yet today: four different sentences, never an empty table."""
    out, _, _ = intraday(monkeypatch, answer={"read_at": 1.0, "error": "HTTP_500"})
    assert not out.exception and any("Prices could not be read (HTTP_500)" in e.value for e in out.error)
    out, _, asked = intraday(monkeypatch, stored=TimeoutError("x"))
    assert not out.exception and any("F&O stocks could not be read (TimeoutError)" in e.value for e in out.error) and asked == []
    out, _, asked = intraday(monkeypatch, stored={"stocks": [], "normal": {}})
    assert not out.exception and any("No F&O stocks are stored yet" in i.value for i in out.info) and asked == []
    old = {"last_trade_time": "1000"}
    names = sorted(__import__("nse_industry").members())[:2]
    out, _, _ = intraday(monkeypatch, answer={"read_at": 1.0, "quotes": {names[0]: old}})
    assert not out.exception and any("has traded in today's session yet" in i.value and "(not traded: 1; no quote: 1)" in i.value for i in out.info)
    for quotes, why in (({}, "(no quote: 2)"), ({names[0]: old, names[1]: {}}, "(not traded: 1; bad quote: 1)")):          # nothing usable came back: that is not "nobody traded"
        out, _, _ = intraday(monkeypatch, answer={"read_at": 1.0, "quotes": quotes})
        assert not out.exception and any("No usable price came back" in w.value and why in w.value for w in out.warning) and not any("has traded in today" in i.value for i in out.info)


def test_a_page_left_open_asks_each_minute_in_the_session_and_every_ten_outside_it(monkeypatch):
    """Four runs at 10:00, 10:01, 16:01 and 16:09: three requests, the last run reuses the one before."""
    import datetime as dt
    import streamlit as st
    import fundamentals_view as fv
    out, _, asked = intraday(monkeypatch)
    real, times = fv.in_nse_session, iter([(10, 0), (10, 1), (16, 1), (16, 9)])
    asked.clear()
    st.cache_data.clear()          # the first run used the real clock: run at 16:05 it had already filled one of these slots

    class Clock(dt.datetime):
        """A settable clock for the page."""
        moment = (10, 0)

        @classmethod
        def now(cls, tz=None):
            """A Wednesday at the set time."""
            return cls(2026, 12, 23, *cls.moment, tzinfo=tz)

    monkeypatch.setattr(dt, "datetime", Clock)
    counts = []
    for moment in times:
        Clock.moment = moment
        out.run()
        counts.append(len(asked))
    assert not out.exception and real(Clock.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))) is False and counts == [1, 2, 3, 3]


def click_opening(out):
    """Press the opening-range button."""
    next(b for b in out.button if b.key == "intraday_opening").click().run()


def test_opening_ranges_are_read_on_a_click_for_the_stocks_shown_only(monkeypatch):
    """Nothing is read before the click. One stock fails and is named, the other's range shows. The filter narrows what is read."""
    from tests.test_intraday_view import with_volume
    from tests.test_opening_range import UP, day
    asked = []
    def load(client, token, key, when, now):
        """The first stock answers, the second fails."""
        asked.append(key)
        if len(asked) == 2:
            raise ConnectionError("down")
        return with_volume(day(UP, last="10:01"))
    out, names, _ = intraday(monkeypatch, minutes=load)
    assert asked == []
    click_opening(out)
    shown = next(d.value for d in out.dataframe if "state" in d.value.columns)
    assert not out.exception and len(asked) == 2 and list(shown["stock"]) == [names[0]] and shown.iloc[0]["state"] == "broke up" and any(f"Could not be read: {names[1]}. Why: ConnectionError." == w.value for w in out.warning)
    out.selectbox(key="intraday_side").set_value("Above").run()
    assert any("of the 2 stocks shown at" in m.value for m in out.markdown)          # the earlier result says what it covers
    click_opening(out)
    assert any("of the 1 stocks shown at" in m.value for m in out.markdown) and len(asked) == 2          # read less than a minute ago: not asked again
    out.number_input(key="intraday_gap").set_value(20.0).run()
    assert any("of the 1 stocks shown at" in m.value for m in out.markdown) and any("filter to between 1 and 20" in c.value for c in out.caption)


def test_after_the_close_prices_that_stop_early_are_not_known(monkeypatch):
    """The same truncated minutes: 'broke up' while the session runs, not known once it is over."""
    from tests.test_intraday_view import with_volume
    from tests.test_opening_range import UP, day
    out, _, _ = intraday(monkeypatch, minutes=lambda *a, **kw: with_volume(day(UP, last="10:01")), over=True)
    click_opening(out)
    assert not out.exception and all(s.startswith("not known: the day is over") for s in next(d.value for d in out.dataframe if "state" in d.value.columns)["state"])


def test_opening_ranges_wait_for_the_time_a_short_list_and_a_good_token(monkeypatch):
    """Too early, more than 20 stocks, a rejected token and a scan window each say so."""
    out, _, _ = intraday(monkeypatch, ready=False)
    assert any("can be checked from 23:59" in c.value for c in out.caption) and not any(b.key == "intraday_opening" for b in out.button)
    out, _, _ = intraday(monkeypatch, stocks=21)
    assert any("filter to between 1 and 20 stocks" in c.value for c in out.caption) and not any(b.key == "intraday_opening" for b in out.button)
    out.number_input(key="intraday_busy").set_value(5.0).run()          # all 21 are alike, so none is five times as busy as the middle one
    assert any("0 of 21 stocks" in m.value for m in out.markdown) and not any(b.key == "intraday_opening" for b in out.button)
    def reject(*a, **kw):
        """A rejected token."""
        raise PermissionError("x")
    out, _, _ = intraday(monkeypatch, minutes=reject, stocks=20)
    click_opening(out)
    assert not out.exception and any("rejected the token" in e.value for e in out.error)
    import scan_guard
    monkeypatch.setattr(scan_guard, "blocked", lambda now: True)
    click_opening(out)
    assert not out.exception and any("their share of prices" in i.value for i in out.info)


def test_the_intraday_tab_needs_a_token(monkeypatch):
    """No token: said, and the stored list is not read."""
    out = run_page(monkeypatch)
    assert not out.exception and sum("No Upstox token" in w.value for w in out.warning) >= 2


def month_rows(day, *months):
    """The database's answer for the 13-signal list: each month a list of (symbol, company), the newest first."""
    import month_lists
    rows = [("prereg15-sum13", day - dt.timedelta(days=30 * i), [{"symbol": s, "company": c, "rank": n, "score": 1.0, "large": n == 1} for n, (s, c) in enumerate(names, 1)], 500, len(months)) for i, names in enumerate(months)]
    return {month_lists.SQL: (("version", "list_date", "members", "ranked", "months"), rows)}


def test_the_monthly_list_says_what_is_new_and_what_left(monkeypatch):
    """A share that only changed its symbol stays; one that is not on the list any more is named; a first list has no such column; nothing stored says when; an old list is called old; a failed read gives the class name only."""
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    out = run_page(monkeypatch, choose="A month", extra=month_rows(today, [("AAA", "INE1"), ("NEWNAME", "INE2"), ("CCC", "INE3")], [("OLDNAME", "INE2"), ("GONE", "INE9"), ("AAA", "INE1")]))
    table = next(d.value for d in out.dataframe if "size" in d.value.columns)
    assert not out.exception and table["name"].tolist() == ["AAA", "NEWNAME", "CCC"] and table["since last month"].tolist() == ["stays", "stays", "new"] and table["size"].tolist() == ["100 most traded", "smaller", "smaller"] and "look twice" in table.columns
    assert any(c.value == "Left since last month: GONE." for c in out.caption) and not any("it is old" in w.value for w in out.warning) and any("Months stored: 2" in m.value for m in out.markdown)
    out = run_page(monkeypatch, choose="A month", extra=month_rows(dt.date(2025, 1, 31), [("AAA", "INE1")]))
    table = next(d.value for d in out.dataframe if "size" in d.value.columns)
    assert "since last month" not in table.columns and any("2025-01-31: it is old" in w.value for w in out.warning) and not any("Left since" in c.value for c in out.caption)
    assert any("first on 31 December 2026" in i.value for i in run_page(monkeypatch, choose="A month, cheap", extra=month_rows(today, [("AAA", "INE1")])).info)
    import month_lists
    out = run_page(monkeypatch, choose="A month", extra={month_lists.SQL: RuntimeError("secret detail")})
    assert not out.exception and any("monthly lists could not be read (RuntimeError)" in e.value and "secret" not in e.value for e in out.error)


def test_every_list_can_be_chosen(monkeypatch):
    """Each choice opens without a fault when nothing is stored."""
    choices = ast.literal_eval("[" + ", ".join(ast.unparse(k) for n in ast.walk(ast.parse(PAGE.read_text(encoding="utf-8"))) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "LISTS" for k in n.value.keys) + "]")
    assert len(choices) == 8
    for kind in choices:
        out = run_page(monkeypatch, choose=kind)
        assert not out.exception and any(note in i.value for i in out.info for note in ("No list is stored yet", "No filings are stored"))


def test_the_quality_list_of_the_ended_count_is_named_as_such(monkeypatch):
    """Until the new count has a list the old one is shown, without its days, which count toward nothing; a list of the new count shows them."""
    import ranked_lists as rl
    (sql, (cols, rows)), = ranked_rows(("ZZZ", 100.0)).items()
    new = run_page(monkeypatch, extra={sql: (cols, rows)}, choose="Half a year")
    old = run_page(monkeypatch, extra={sql: (cols, [(r[0], rl.VERSION, *r[2:]) for r in rows])}, choose="Half a year")
    said = [" ".join(m.value for m in out.markdown) for out in (new, old)]
    assert not new.exception and not old.exception and "List days stored: 3." in said[0] and "old count" not in said[0] and "old count, which has ended" in said[1] and "List days stored" not in said[1]


def test_a_pause_around_the_expiry_is_named_and_any_other_gap_is_a_warning(monkeypatch):
    """The page says "by its rule" only when `lane_paused` agrees, and only once the list is over 4 days old; otherwise the old-list warning stays."""
    import ranked_lists as rl
    sql = "SELECT * FROM (" + rl.PAGE_SQL + ") q WHERE newest = 1"
    member = {"symbol": "AAA", "side": "long", "rank": 1, "score": 0.99, "price": 100.0}
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()

    def said(paused, days):
        """(the page names the pause, the page warns of an old list) for an options list so many days old."""
        monkeypatch.setattr(sf, "lane_paused", lambda lane, newest, now: paused and (lane, newest, now) == ("options", today - dt.timedelta(days=days), today))
        extra = {sql: (("lane", "version", "list_date", "members", "ranked", "days"), [("options", rl.VERSION, today - dt.timedelta(days=days), [member], 180, 3)])}
        out = run_page(monkeypatch, rows=TWO, extra=extra, choose="Options")
        assert not out.exception
        return any("by its rule none is made" in i.value for i in out.info), any("it is old" in w.value for w in out.warning)

    assert [said(True, 5), said(False, 5), said(True, 4)] == [(True, False), (False, True), (False, False)]


def test_only_sessions_inside_the_pause_excuse_a_missing_list():
    """The real calendar: expiry on Tuesday 29 Dec 2026. Options pause from 23 to 29 December, futures for the five sessions after the 29th."""
    day = lambda text: dt.date.fromisoformat(text)          # noqa: E731
    options = lambda newest, today: sf.lane_paused("options", day(newest), day(today))          # noqa: E731
    futures = lambda newest, today: sf.lane_paused("futures", day(newest), day(today))          # noqa: E731
    assert options("2026-12-22", "2026-12-27") and options("2026-12-22", "2026-12-30")
    assert not options("2026-12-21", "2026-12-27")          # the 22nd is still a week before the expiry: a list was due
    assert not options("2026-12-22", "2026-12-31")          # the 30th belongs to the January expiry: a list was due
    assert not options("2026-12-09", "2026-12-15")          # the middle of the month
    assert futures("2026-12-28", "2027-01-06") and not futures("2026-12-28", "2027-01-07")
    assert not futures("2026-12-22", "2026-12-28")
    assert not sf.lane_paused("swing", day("2026-12-22"), day("2026-12-27")) and not options("2026-12-26", "2026-12-27")
    assert not options("2027-12-22", "2028-01-03")          # no reviewed calendar


def test_on_a_closed_day_the_missing_ten_oclock_list_is_no_fault(monkeypatch):
    """A Sunday or holiday: "the market is closed", not "none was stored". A year the calendar does not know: weekends still count."""
    import nifty_session_calendar as calendar
    import nse_industry
    names = sorted(nse_industry.members())[:2]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    monkeypatch.setattr(calendar, "cash_session", lambda day: {"kind": "CLOSED"})
    out = ten_oclock(monkeypatch, today - dt.timedelta(days=1), names)
    assert any("There is no list for today: the market is closed." in i.value for i in out.info)
    monkeypatch.setattr(calendar, "cash_session", lambda day: {"kind": "REGULAR"})
    out = ten_oclock(monkeypatch, today - dt.timedelta(days=1), names)
    assert not any("the market is closed" in i.value for i in out.info)

    def unknown(day):
        """The calendar's answer for a year nobody has reviewed."""
        raise ValueError("NSE_CASH_CALENDAR_YEAR_UNREVIEWED")
    monkeypatch.setattr(calendar, "cash_session", unknown)
    out = ten_oclock(monkeypatch, today - dt.timedelta(days=1), names)
    assert any("the market is closed" in i.value for i in out.info) == (today.weekday() >= 5)

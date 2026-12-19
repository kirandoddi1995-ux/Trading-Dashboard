"""index_analytics: NSE daily index files -> breadth, valuation context, period returns (invented numbers)."""
from datetime import date

import ast
from pathlib import Path

import index_analytics as ia

HEAD = "Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield\n"


def day(d, rows):
    """A file text for date d (dd-mm-yyyy) from (name, close, change, pe) tuples."""
    return HEAD + "".join(f"{n},{d},-,-,-,{c},0,{ch},-,100.5,{pe},2.5,1.2\n" for n, c, ch, pe in rows)


def test_parse_reads_numbers_and_drops_unusable_rows():
    """'-' cells become None; a row with no finite close, a bad date or no name is dropped; the BOM and thousands separators are handled."""
    text = "\ufeff" + HEAD + 'Nifty 50,22-10-2026,-,-,-,"22,687.65",-1,-.54,-,31230.58,19.13,2.79,1.5\nIndia VIX,22-10-2026,-,-,-,-,-,-,-,-,-,-,-\nBad,xx,-,-,-,5,0,0,-,-,-,-,-\nNaNx,22-10-2026,-,-,-,nan,0,0,-,-,-,-,-\n,22-10-2026,-,-,-,5,0,0,-,-,-,-,-\n'
    rows = ia.parse_close_csv(text)
    assert [r["name"] for r in rows] == ["Nifty 50"] and rows[0]["close"] == 22687.65 and rows[0]["change_pct"] == -0.54 and rows[0]["date"] == date(2026, 10, 22)
    assert ia.parse_close_csv(day("22-10-2026", [("X", 5, "-", "-")]))[0]["change_pct"] is None


def test_merge_keeps_one_row_per_index_and_date_later_file_wins_and_names_are_case_insensitive():
    """Two files with the same index/date keep the later one; 'NIFTY Midcap 100' and 'Nifty Midcap 100' are one index; output is sorted."""
    a = ia.parse_close_csv(day("22-10-2026", [("Nifty Midcap 100", 100, 1, 20)]))
    b = ia.parse_close_csv(day("22-10-2026", [("NIFTY Midcap 100", 105, 2, 21)]) )
    c = ia.parse_close_csv(day("21-10-2026", [("Nifty Midcap 100", 99, 0, 20)]))
    got = ia.merge([a, b, c])
    assert [(r["date"].day, r["close"]) for r in got] == [(21, 99), (22, 105)]


def test_breadth_counts_up_down_flat_and_handles_no_changes():
    """Up, down and flat are counted over indices that have a change; the share up is rounded; no changes gives None."""
    rows = ia.parse_close_csv(day("22-10-2026", [("A", 1, 1, 10), ("B", 1, -1, 10), ("C", 1, 0, 10), ("D", 1, 2, 10), ("E", 1, "-", 10)]))
    assert ia.breadth(rows) == {"indices": 4, "up": 2, "down": 1, "flat": 1, "share_up": 0.5}
    assert ia.breadth([]) == {"indices": 0, "up": 0, "down": 0, "flat": 0, "share_up": None}


def test_valuation_percentile_and_ratio_to_median_skip_missing_or_non_positive_pe():
    """P/E percentile is the share of indices with P/E at or below; the ratio is to the median; indices without a positive P/E are left out."""
    rows = ia.parse_close_csv(day("22-10-2026", [("A", 1, 0, 10), ("B", 1, 0, 20), ("C", 1, 0, 30), ("D", 1, 0, "-"), ("E", 1, 0, -5)]))
    got = {r["name"]: r for r in ia.valuation(rows)}
    assert set(got) == {"A", "B", "C"} and got["A"]["pe_percentile"] == 33.3 and got["C"]["pe_percentile"] == 100.0 and got["B"]["pe_vs_median"] == 1.0 and got["A"]["pe_vs_median"] == 0.5
    assert ia.valuation([]) == []


def test_period_returns_use_first_and_last_close_and_excess_over_nifty50():
    """Return is first-to-last close per index; excess subtracts Nifty 50's return over the same dates; one-date indices are left out; a missing benchmark date gives None."""
    files = [ia.parse_close_csv(day("01-10-2026", [("Nifty 50", 100, 0, 20), ("Nifty Bank", 200, 0, 15), ("Solo", 5, 0, 1)])),
             ia.parse_close_csv(day("08-10-2026", [("Nifty 50", 110, 0, 20), ("Nifty Bank", 242, 0, 15)]))]
    got = {r["name"]: r for r in ia.period_returns(ia.merge(files))}
    assert set(got) == {"Nifty 50", "Nifty Bank"} and got["Nifty Bank"]["return_pct"] == 21.0 and got["Nifty Bank"]["excess_vs_nifty50_pct"] == 11.0 and got["Nifty Bank"]["days"] == 7
    assert ia.period_returns(ia.merge([ia.parse_close_csv(day("01-10-2026", [("Nifty Bank", 200, 0, 1)])), ia.parse_close_csv(day("08-10-2026", [("Nifty Bank", 210, 0, 1)]))]))[0]["excess_vs_nifty50_pct"] is None
    assert [r["name"] for r in ia.period_returns(ia.merge(files))][0] == "Nifty Bank"   # best return first


def test_sector_words_match_whole_words_only_and_latest_day():
    """'Nifty IT' is sector-like, 'Nifty Midcap 100' is not (no 'it' inside 'midcap'); latest_day is the newest date or None."""
    assert ia.sector_like("Nifty IT") and ia.sector_like("Nifty Bank") and ia.sector_like("NIFTY Private Bank") and not ia.sector_like("Nifty Midcap 100")
    assert ia.latest_day(ia.parse_close_csv(day("22-10-2026", [("A", 1, 0, 1)]))) == date(2026, 10, 22) and ia.latest_day([]) is None


def test_kind_separates_volatility_leveraged_debt_usd_and_equity():
    """VIX, leveraged/inverse/futures, G-Sec/bond/rate, USD indices are not equity; ordinary and corporate-group indices are."""
    assert ia.kind("Nifty 50 TR") == "total_return" and ia.kind("Nifty Bank TRI") == "total_return" and ia.kind("Nifty Total Market") == "equity" and ia.kind("Nifty Transportation & Logistics") == "equity"
    got = {n: ia.kind(n) for n in ("India VIX", "Nifty50 TR 2x Leverage", "Nifty50 TR 1x Inverse", "Nifty 50 Futures TR Index", "Nifty 10 yr Benchmark G-Sec", "Nifty BHARAT Bond Index - April 2030", "Nifty 1D Rate Index", "Nifty50 USD", "Nifty Bank", "Nifty India Corporate Group Index - Tata Group")}
    assert list(got.values()) == ["volatility", "leveraged", "leveraged", "leveraged", "debt", "debt", "debt", "usd", "equity", "equity"]
    rows = ia.merge([ia.parse_close_csv(day("01-10-2026", [("India VIX", 10, 0, "-")])), ia.parse_close_csv(day("08-10-2026", [("India VIX", 12, 0, "-")]))])
    assert ia.period_returns(rows)[0]["kind"] == "volatility"


def _files():
    """Two days of invented files: equity, VIX and a G-Sec index."""
    f1 = day("01-10-2026", [("Nifty 50", 100, 1, 20), ("Nifty Bank", 200, 1, 15), ("India VIX", 10, 5, "-")])
    f2 = day("08-10-2026", [("Nifty 50", 110, 1, 21), ("Nifty Bank", 242, -1, 16), ("India VIX", 12, 5, "-"), ("Nifty 10 yr Benchmark G-Sec", 50, 1, "-")])
    return f1, f2


def test_report_uses_equity_indices_only_and_counts_files():
    """Latest-day breadth, valuation and returns exclude VIX and debt indices; a junk file is counted but adds nothing."""
    f1, f2 = _files()
    rep = ia.report([f1, f2, "not a csv"])
    assert rep["files"] == 3 and rep["files_with_rows"] == 2 and rep["latest"] == date(2026, 10, 8) and len(rep["days"]) == 2
    assert rep["breadth"] == {"indices": 2, "up": 1, "down": 1, "flat": 0, "share_up": 0.5}
    assert {r["name"] for r in rep["returns"]} == {"Nifty 50", "Nifty Bank"} and {r["name"] for r in rep["valuation"]} == {"Nifty 50", "Nifty Bank"}


def test_report_with_no_readable_rows_has_no_latest_day():
    """Junk or no files give latest None and no breadth."""
    assert ia.report(["junk"])["latest"] is None and ia.report([])["breadth"] is None


PAGE = Path(__file__).resolve().parents[1] / "pages" / "Index_Analytics.py"


def test_the_page_signs_in_first_and_has_no_order_or_database_code():
    """Same gate as the other pages: streamlit, page config, sign-in gate, then everything else; no app import, orders or database."""
    body = [n for n in ast.parse(PAGE.read_text(encoding="utf-8")).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth" and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    text = PAGE.read_text(encoding="utf-8")
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "psycopg", "DATABASE_URL", "requests"))


def _run(monkeypatch, auth):
    """Run the page signed in or not."""
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(PAGE), default_timeout=30)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    return app.run()


def test_page_stops_at_the_gate_when_not_signed_in_and_asks_for_files_when_signed_in(monkeypatch):
    """Signed out: an authentication error and no title. Signed in with no upload: the title and the upload prompt."""
    out = _run(monkeypatch, auth=False)
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title
    inn = _run(monkeypatch, auth=True)
    assert not inn.exception and inn.title[0].value == "Index analytics" and any("Upload one or more" in i.value for i in inn.info)


def test_total_return_index_is_not_compared_with_the_price_benchmark_and_dropped_rows_are_counted():
    """A TR index uploaded beside price Nifty 50 stays out of the report's returns; rows with a bad date, no close or no name are counted as dropped."""
    f1 = day("01-10-2026", [("Nifty 50", 100, 0, 20), ("Nifty 50 TR", 100, 0, 20)]) + "Bad,xx,-,-,-,5,0,0,-,-,-,-,-\nNoClose,01-10-2026,-,-,-,-,0,0,-,-,-,-,-\n"
    f2 = day("08-10-2026", [("Nifty 50", 105, 0, 20), ("Nifty 50 TR", 110, 0, 20)])
    rep = ia.report([f1, f2])
    assert [r["name"] for r in rep["returns"]] == ["Nifty 50"] and rep["dropped_rows"] == 2 and ia.parse_counted(f1)[1] == 2 and ia.parse_counted("")[1] == 0

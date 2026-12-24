"""mf_metrics: NAV files -> point and rolling returns, risk, benchmark statistics (invented, synthetic series)."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

import mf_metrics as m


def growth(rate=0.10, start="2016-01-01", end="2026-12-18"):
    """A business-day NAV series compounding at `rate` a year."""
    idx = pd.bdate_range(start, end)
    return pd.Series(100 * (1 + rate) ** ((idx - idx[0]).days.values / 365.25), index=idx)


def test_parse_csv_comma_semicolon_json_and_bad_rows():
    """Comma and semicolon CSV, a BOM and the mfapi.in JSON all give the same sorted series; bad date, bad or non-positive value rows are counted as dropped; unknown layouts give an empty series."""
    comma = "\ufeffDate,NAV\n19-12-2026,12.5\n18-12-2026,12.0\nxx,1\n17-12-2026,-3\n16-12-2026,abc\n"
    s, dropped = m.parse_series(comma)
    assert list(s.values) == [12.0, 12.5] and s.index[0] == pd.Timestamp(2026, 12, 18) and dropped == 3
    semi = m.parse_series("Scheme;Date;Net Asset Value\nA;2026-12-18;12.0\nA;2026-12-19;12.5\n")[0]
    js = m.parse_series('{"meta":{},"data":[{"date":"19-12-2026","nav":"12.50"},{"date":"18-12-2026","nav":"12.00"}]}')[0]
    assert list(semi.values) == list(js.values) == [12.0, 12.5]
    assert m.parse_series("")[0].empty and m.parse_series("a,b\n1,2\n")[0].empty and m.parse_series("{broken")[0].empty


def test_parse_bytes_refuses_oversize_uploads_and_survives_bad_encoding():
    """An upload over the limit is refused, not truncated; undecodable bytes drop only their row."""
    raw = b"Date,NAV\n01-01-2026,10\n02-01-2026,11\n03-01-2026,12\n"
    assert len(m.parse_bytes(raw)[0]) == 3
    with pytest.raises(ValueError):
        m.parse_bytes(raw, limit=len(raw) - 1)   # never analyse a prefix
    got, dropped = m.parse_bytes(b"Date,NAV\n01-01-2026,10\n02-01-2026,\xff\n")
    assert list(got.values) == [10.0] and dropped == 1
    assert m.parse_bytes(b"")[0].empty


def test_short_rows_are_counted_as_dropped_and_blank_lines_are_not():
    """A row with a date but no value cell is dropped and counted; a blank line is ignored."""
    s, dropped = m.parse_series("Date,NAV\n01-01-2026,10\n02-01-2026\n\n03-01-2026,12\n")
    assert list(s.values) == [10.0, 12.0] and dropped == 1


def test_quoted_header_commas_and_embedded_newlines_do_not_fool_the_parser():
    """A semicolon file whose NAV header is quoted with a comma still parses as semicolon; a quoted cell with an embedded newline is dropped, not glued into another number; CRLF files parse."""
    s, dropped = m.parse_series('Date;"NAV, Rs"\n01-01-2026;10\n02-01-2026;11\n')
    assert list(s.values) == [10.0, 11.0] and dropped == 0
    s, dropped = m.parse_series('Date,NAV\n01-01-2026,10\n02-01-2026,"1\n2"\n')
    assert list(s.values) == [10.0] and dropped == 1
    assert list(m.parse_series("Date,NAV\r\n01-01-2026,10\r\n02-01-2026,11\r\n")[0].values) == [10.0, 11.0]


def test_duplicate_dates_keep_the_last_value_and_the_series_is_sorted():
    """Two rows for one date keep the later row; output is date-sorted."""
    s, _ = m.parse_series("Date,NAV\n02-01-2026,11\n01-01-2026,10\n02-01-2026,12\n")
    assert list(s.values) == [10.0, 12.0]


def test_point_return_matches_constant_growth_and_is_none_when_history_is_short():
    """10%-a-year growth gives 10.0 for 1, 5 and 10 years; a 12-year window on 11 years of data is None; empty is None."""
    s = growth()
    assert [m.point_return(s, y) for y in (1, 5, 10)] == [10.0, 10.0, 10.0] and m.point_return(s, 12) is None and m.point_return(s[:0], 1) is None


def test_rolling_summary_is_flat_for_constant_growth_and_shows_negative_windows():
    """Constant growth has min = median = max = 10 and no negative windows; a series that ends 20% lower shows negative windows and share_negative above zero."""
    r = m.rolling_summary(growth(), 3)
    assert r["min"] == r["median"] == r["max"] == 10.0 and r["share_negative"] == 0.0 and r["windows"] > 1000
    s = growth(0.0)
    s.iloc[-400:] *= 0.8
    assert m.rolling_summary(s, 1)["share_negative"] > 0 and m.rolling_summary(s, 1)["min"] < 0
    assert m.rolling_summary(growth(end="2017-06-01"), 3) is None
    assert m.rolling_summary(growth(0.0), 1)["share_negative"] == 0.0   # exactly flat is not a loss


def test_risk_volatility_sharpe_and_drawdown():
    """Zero-noise growth has a drawdown of 0 and no peak/trough; a 50% crash and full recovery gives -50 and the right dates; too few points leave everything None; zero volatility gives no Sharpe."""
    flat = pd.Series(100.0, index=pd.bdate_range("2020-01-01", periods=100))
    assert m.risk(flat)["sharpe"] is None and m.risk(flat)["volatility_pct"] == 0.0
    s = growth(0.0, "2020-01-01", "2020-12-31")
    s.loc["2020-06-01":"2020-06-30"] *= 0.5
    got = m.risk(s)
    assert got["max_drawdown_pct"] == -50.0 and got["drawdown_trough"].month == 6 and got["drawdown_peak"] == date(2020, 5, 29)
    assert m.risk(growth()[:10])["volatility_pct"] is None
    assert m.risk(growth())["max_drawdown_pct"] == 0.0 and m.risk(growth())["drawdown_peak"] is None


def test_sharpe_uses_the_risk_free_rate():
    """A higher risk-free rate lowers Sharpe by (rf / volatility)."""
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2020-01-01", periods=500)
    s = pd.Series(100 * np.cumprod(1 + rng.normal(0.0006, 0.01, 500)), index=idx)
    a, b = m.risk(s, 0.0), m.risk(s, 6.0)
    assert abs((a["sharpe"] - b["sharpe"]) - 6.0 / a["volatility_pct"]) < 0.02


def test_benchmark_statistics_for_a_levered_fund():
    """A fund that moves 2x the benchmark every day has beta 2, alpha 0, capture 2 both ways; too few shared dates gives None; a zero-variance benchmark gives no beta or alpha."""
    rng = np.random.default_rng(1)
    idx = pd.bdate_range("2020-01-01", periods=400)
    ret = rng.normal(0.0004, 0.01, 400)
    bench = pd.Series(100 * np.cumprod(1 + ret), index=idx)
    fund = pd.Series(100 * np.cumprod(1 + 2 * ret), index=idx)
    got = m.vs_benchmark(fund, bench)
    assert got["beta"] == 2.0 and got["alpha_pct"] == 0.0 and got["up_capture"] == 2.0 and got["down_capture"] == 2.0 and got["aligned_points"] == 400
    assert m.vs_benchmark(fund[:30], bench[:30]) is None
    flat = m.vs_benchmark(fund, pd.Series(100.0, index=idx))
    assert flat["beta"] is None and flat["alpha_pct"] is None and flat["up_capture"] is None


def test_up_and_down_capture_are_not_swapped_and_a_data_gap_blocks_a_window():
    """A fund taking 1.5x of up days and 0.5x of down days has up capture 1.5 and down 0.5; a month with no NAVs before the cutoff makes the point return None and drops rolling windows."""
    rng = np.random.default_rng(5)
    idx = pd.bdate_range("2020-01-01", periods=400)
    ret = rng.normal(0.0003, 0.01, 400)
    bench = pd.Series(100 * np.cumprod(1 + ret), index=idx)
    fund = pd.Series(100 * np.cumprod(1 + np.where(ret > 0, 1.5 * ret, 0.5 * ret)), index=idx)
    got = m.vs_benchmark(fund, bench)
    assert got["up_capture"] == 1.5 and got["down_capture"] == 0.5
    s = growth()
    holed = s.drop(s["2025-12-01":"2025-12-31"].index)
    assert m.point_return(s, 1) == 10.0 and m.point_return(holed, 1) is None
    assert m.rolling_summary(holed, 1)["windows"] < m.rolling_summary(s, 1)["windows"] - 5


def test_benchmark_uses_only_shared_dates():
    """A benchmark with every other date missing still aligns on the shared dates only."""
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2020-01-01", periods=400)
    fund = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, 400)), index=idx)
    assert m.vs_benchmark(fund, fund.iloc[::2])["aligned_points"] == 200


def test_analyse_collects_everything_and_handles_no_benchmark():
    """analyse returns dates, returns, rolling, risk; benchmark is None without one (or with an empty one)."""
    s = growth()
    out = m.analyse(s)
    assert out["from"] == date(2016, 1, 1) and out["returns"]["3y"] == 10.0 and out["rolling"]["5y"]["median"] == 10.0 and out["benchmark"] is None
    assert m.analyse(s, pd.Series(dtype=float))["benchmark"] is None and m.analyse(s, s)["benchmark"]["beta"] == 1.0


import ast
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Mutual_Fund_Analytics.py"


def test_the_page_signs_in_first_and_has_no_order_or_database_code():
    """Same gate as the other pages: streamlit, page config, sign-in gate, then everything else; no app import, orders, database or network."""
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
    assert not inn.exception and inn.title[0].value == "Mutual fund analytics" and any("Find a fund by its name" in i.value for i in inn.info)


def test_mixed_date_formats_in_one_file_and_hostile_inputs():
    """Rows in different known date formats all parse; a CSV field over the csv module's limit and deeply nested JSON give an empty series instead of an exception; absurd NAVs are dropped; extreme but allowed NAVs never give inf or NaN."""
    mixed, dropped = m.parse_series("Date,NAV\n01-01-2026,10\n2026-01-02,11\n03/01/2026,12\n")
    assert list(mixed.values) == [10.0, 11.0, 12.0] and dropped == 0
    assert m.parse_series("Date,NAV\n01-01-2026," + "9" * 200_000 + "\n")[0].empty
    assert m.parse_series('{"data":' + "[" * 100_000 + "]" * 100_000 + "}")[0].empty
    s, dropped = m.parse_series("Date,NAV\n01-01-2026,1e-300\n02-01-2026,1e300\n03-01-2026,5\n")
    assert list(s.values) == [5.0] and dropped == 2
    idx = pd.bdate_range("2000-01-01", periods=400)
    wild = pd.Series(np.where(np.arange(400) % 2 == 0, 1e-6, 1e9), index=idx)
    risk = m.risk(wild)
    assert all(np.isfinite(v) for v in (risk["volatility_pct"], risk["sharpe"]) if v is not None)
    point = m.point_return(wild, 1)
    assert point is None or np.isfinite(point)
    roll = m.rolling_summary(wild, 1)
    assert roll is None or np.isfinite(roll["max"])


def test_sortino_counts_only_the_shortfall_and_information_ratio_the_steady_lead():
    """Returns alternate +2% and -1%: mean 0.5%, shortfall root-mean-square 1% / root 2, so Sortino = 0.5 x root 2 x root(periods a year). A fund that never falls short has none.
    A fund beating its benchmark by +0.2% and 0% in turn: mean 0.1%, spread 0.1%, so the ratio is about root(periods a year)."""
    idx = pd.bdate_range("2024-01-01", periods=401)
    s = pd.Series(100 * np.cumprod(np.concatenate([[1.0], np.tile([1.02, 0.99], 200)])), index=idx)
    out, year = m.risk(s), m.obs_per_year(s)
    assert out["sortino"] == pytest.approx(0.5 * 2 ** 0.5 * year ** 0.5, abs=0.02) and out["sortino"] > out["sharpe"]
    assert m.risk(pd.Series(100 * 1.001 ** np.arange(401), index=idx))["sortino"] is None
    b = np.tile([0.01, -0.008], 200)
    bench = pd.Series(100 * np.cumprod(np.concatenate([[1.0], 1 + b])), index=idx)
    fund = pd.Series(100 * np.cumprod(np.concatenate([[1.0], 1 + b + np.tile([0.002, 0.0], 200)])), index=idx)
    assert m.vs_benchmark(fund, bench)["information_ratio"] == pytest.approx(year ** 0.5, rel=0.01) and m.vs_benchmark(bench, bench)["information_ratio"] is None


# ---- the page ----
def fund_page(monkeypatch, search=None, history=None):
    """The page, signed in, no files yet; the fund service is down unless answers are given."""
    import fund_nav
    import streamlit as st

    def down(text):
        """No answer."""
        raise fund_nav.FundError("the fund service did not answer (URLError)")
    st.cache_data.clear()
    monkeypatch.setattr(fund_nav, "search", search or down)
    monkeypatch.setattr(fund_nav, "history", history or down)
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "pages" / "Mutual_Fund_Analytics.py"), default_timeout=60)
    app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    return app.run()


def test_the_page_compares_two_holdings_files_without_any_nav_file(monkeypatch):
    """Overlap works on its own; a bad file is named and nothing is compared."""
    out = fund_page(monkeypatch)
    out.file_uploader(key="hold_a").upload("a.csv", b"ISIN,Weight\nINE1,60\nINE2,40\n", "text/csv").run()
    out.file_uploader(key="hold_b").upload("b.csv", b"ISIN,Weight\nINE1,30\nINE3,70\n", "text/csv").run()
    assert not out.exception and [x.value for x in out.metric] == ["30%"]
    out.file_uploader(key="hold_b").upload("bad.csv", b"x\n1\n", "text/csv").run()
    assert not out.exception and any("bad.csv" in e.value for e in out.error) and not out.metric


def test_the_page_shows_a_sip_after_tax_and_the_expense_drag(monkeypatch):
    """Three years of a rising fund: 36 instalments, less kept than it is worth, the drag sentence, the two new columns."""
    idx = pd.date_range("2023-01-02", "2026-01-01", freq="D")
    text = "Date,NAV\n" + "".join(f"{d:%d-%m-%Y},{100 * 1.0004 ** i:.4f}\n" for i, d in enumerate(idx))
    out = fund_page(monkeypatch)
    out.file_uploader[0].upload("fund.csv", text.encode(), "text/csv").run()
    values = {x.label: x.value for x in out.metric}
    assert not out.exception and values["Put in"] == "360,000" and values["Kept if all sold"] != values["Worth at the last NAV"]
    assert any("the expense ratio takes" in x.value for x in out.markdown) and any({"Sortino", "Information ratio"} <= set(d.value.columns) for d in out.dataframe)


def test_two_files_of_one_name_stay_two_funds_and_old_histories_carry_a_warning(monkeypatch):
    """Both appear in the summary and in the SIP list; the February 2018 warning shows only for the fund whose history starts before it."""
    def nav(start, step):
        """Two years of daily NAVs."""
        return ("Date,NAV\n" + "".join(f"{d:%d-%m-%Y},{100 * step ** i:.4f}\n" for i, d in enumerate(pd.date_range(start, periods=730)))).encode()
    out = fund_page(monkeypatch)
    out.file_uploader[0].set_value([("nav.csv", nav("2018-01-31", 1.0004), "text/csv"), ("nav.csv", nav("2018-02-01", 1.0008), "text/csv")]).run()
    box = out.selectbox(key="sip_fund")
    assert not out.exception and box.options == ["nav.csv", "nav.csv (2)"] and list(out.dataframe[0].value["Fund"]) == box.options
    first = {x.label: x.value for x in out.metric}["Worth at the last NAV"]
    assert any("February 2018" in w.value for w in out.warning)
    box.set_value("nav.csv (2)").run()
    assert {x.label: x.value for x in out.metric}["Worth at the last NAV"] != first and not any("February 2018" in w.value for w in out.warning)


def test_a_fund_is_found_by_name_and_compared_with_an_index_fund(monkeypatch):
    """Two searches keep the first pick; the index fund is the benchmark; a fund without a history is named and the other stays; a search that fails says so."""
    import fund_nav
    days = pd.date_range("2023-01-02", "2026-01-01", freq="D")

    def history(code):
        """Rising NAVs for 1 and the index fund, nothing for 2."""
        if code == "2":
            raise fund_nav.FundError("the fund service has no history for this fund")
        step = 1.0006 if code == "1" else 1.0004
        return ("Date,NAV\n" + "".join(f"{d:%d-%m-%Y},{100 * step ** i + (i % 2):.4f}\n" for i, d in enumerate(days))).encode()

    def search(text):
        """Alpha for 'alpha', Beta for 'beta'."""
        if text == "down":
            raise fund_nav.FundError("the fund service answered 502")
        return ({"1": "Alpha Direct Growth"} if text == "alpha" else {"2": "Beta Direct Growth"}), text == "beta"
    out = fund_page(monkeypatch, search, history)
    out.text_input(key="fund_text").set_value("alpha").run()
    out.multiselect(key="fund_picks").set_value(["1"]).run()
    table = out.dataframe[0].value
    assert not out.exception and list(table["Fund"]) == ["Alpha Direct Growth"] and table["Beta"].notna().all() and not out.warning
    out.checkbox(key="fund_against").uncheck().run()
    assert out.dataframe[0].value["Beta"].isna().all()
    out.text_input(key="fund_text").set_value("beta").run()
    out.multiselect(key="fund_picks").set_value(["1", "2"]).run()
    assert not out.exception and list(out.dataframe[0].value["Fund"]) == ["Alpha Direct Growth"] and any("Beta Direct Growth: the fund service has no history" in w.value for w in out.warning) and any("there may be more" in c.value for c in out.caption)
    assert out.multiselect(key="fund_picks").options == ["Alpha Direct Growth", "Beta Direct Growth"]
    out.text_input(key="fund_text").set_value("down").run()
    assert not out.exception and any("answered 502" in w.value for w in out.warning) and list(out.dataframe[0].value["Fund"]) == ["Alpha Direct Growth"]

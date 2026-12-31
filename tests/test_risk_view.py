"""Risk view: position sizing, open-risk heat, portfolio volatility / VaR / drawdown on invented numbers worked out by hand (no network)."""
import ast
import datetime as dt
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import risk_view as rv


def test_size_trade_is_bound_by_the_position_limit_when_the_stop_is_tight():
    """1,000,000 at 1% risk, 20% cap, entry 500, stop 490: risk allows 1000 shares, the cap allows 400, so 400 and the cap is named."""
    r = rv.size_trade(1_000_000, 1.0, 20.0, 500.0, 490.0, reward_multiple=2.0)
    assert (r["qty"], r["qty_by_risk"], r["qty_by_capital"], r["binding"]) == (400, 1000, 400, "position limit")
    assert r["rupees_at_risk"] == pytest.approx(4000.0) and r["risk_pct_of_capital"] == pytest.approx(0.4)
    assert r["position_value"] == pytest.approx(200_000.0) and r["position_pct_of_capital"] == pytest.approx(20.0)
    assert r["target"] == pytest.approx(520.0) and r["risk_reward"] == 2.0 and r["breakeven_win_rate_pct"] == pytest.approx(100 / 3) and r["ok"] and r["message"] == "OK"


def test_size_trade_is_bound_by_the_risk_budget_when_the_stop_is_wide():
    """Entry 100, stop 90: 1% of 1,000,000 buys 1000 shares and the rupees at risk equal the budget exactly."""
    r = rv.size_trade(1_000_000, 1.0, 20.0, 100.0, 90.0)
    assert (r["qty"], r["binding"]) == (1000, "risk budget") and r["rupees_at_risk"] == pytest.approx(10_000.0) and r["risk_pct_of_capital"] == pytest.approx(1.0)


def test_when_risk_and_position_limit_allow_the_same_quantity_the_risk_budget_is_named():
    """Entry 100, stop 95 on the defaults: both limits allow 2000 shares, so the tie is reported as the risk budget."""
    r = rv.size_trade(1_000_000, 1.0, 20.0, 100.0, 95.0)
    assert r["qty_by_risk"] == r["qty_by_capital"] == r["qty"] == 2000 and r["binding"] == "risk budget"


def test_a_short_trade_flips_the_stop_and_target_sides():
    """Short from 100 with the stop at 105 and 2R: the target is 90; a short stop below the entry, or a long stop at or above it, is refused."""
    assert rv.size_trade(1_000_000, 1.0, 50.0, 100.0, 105.0, 2.0, direction="short")["target"] == pytest.approx(90.0)
    with pytest.raises(ValueError, match="short stop must be above"):
        rv.size_trade(1_000_000, 1.0, 20.0, 100.0, 95.0, direction="short")
    for stop in (100.0, 101.0):
        with pytest.raises(ValueError, match="long stop must be below"):
            rv.size_trade(1_000_000, 1.0, 20.0, 100.0, stop)


def test_gap_and_cost_buffers_widen_the_risk_per_unit_and_a_lot_multiplies_it():
    """A 10% gap buffer and a 1 rupee cost take 5 to 6.5 a share; with a lot of 50 the quantity counts lots and the rupees at risk stay on budget."""
    assert rv.size_trade(1_000_000, 1.0, 20.0, 100.0, 95.0, cost_buffer=1.0, gap_buffer_pct=10.0)["risk_per_unit"] == pytest.approx(6.5)
    r = rv.size_trade(1_000_000, 1.0, 20.0, 100.0, 95.0, lot=50)
    assert r["qty"] == 40 and r["rupees_at_risk"] == pytest.approx(10_000.0) and r["position_value"] == pytest.approx(200_000.0)


def test_a_budget_too_small_for_one_unit_says_so_instead_of_returning_a_trade():
    """100 of capital cannot risk 5 rupees a share at 1%: quantity 0, ok False with the engine's message."""
    r = rv.size_trade(100.0, 1.0, 20.0, 100.0, 95.0)
    assert r["qty"] == 0 and not r["ok"] and "Quantity is zero" in r["message"]


def test_size_trade_refuses_bad_inputs_by_name():
    """NaN, inf, bool, text, zero, out-of-range percentages, a bad lot, a bad direction and a target that would be below zero are all ValueError."""
    good = dict(capital=1_000_000, risk_pct=1.0, max_position_pct=20.0, entry=100.0, stop=95.0)
    for field, bad in (("capital", float("nan")), ("capital", float("inf")), ("capital", True), ("capital", "1000"), ("capital", 0), ("risk_pct", 101.0), ("risk_pct", 0),
                       ("max_position_pct", 100.1), ("entry", -1.0), ("stop", 0), ("lot", 0), ("lot", True), ("lot", 1.5), ("direction", "up"),
                       ("reward_multiple", 0), ("cost_buffer", -1.0), ("gap_buffer_pct", float("nan"))):
        with pytest.raises(ValueError):
            rv.size_trade(**{**good, field: bad})
    with pytest.raises(ValueError, match="target would be at or below zero"):
        rv.size_trade(1_000_000, 1.0, 20.0, 10.0, 12.0, reward_multiple=10.0, direction="short")


def flat_bars(n=30, spread=1.0):
    """n daily bars at close 100 with a high-low range of 2 x `spread`, so every true range is exactly that and ATR equals it."""
    idx = pd.bdate_range(end="2026-12-18", periods=n)
    return pd.DataFrame({"High": 100.0 + spread, "Low": 100.0 - spread, "Close": 100.0}, index=idx)


def test_atr_stop_sits_the_multiple_away_on_the_losing_side():
    """Constant true range 2: ATR 2, long stop 1.5 ATRs below (97), short stop 1.5 above (103); too few bars, a zero range and a bad side are refused."""
    long_, short = rv.atr_stop(flat_bars(), 100.0), rv.atr_stop(flat_bars(), 100.0, "short")
    assert long_["atr"] == pytest.approx(2.0) and long_["stop"] == pytest.approx(97.0) and short["stop"] == pytest.approx(103.0)
    with pytest.raises(ValueError, match="at least 15 bars"):
        rv.atr_stop(flat_bars(14), 100.0)
    with pytest.raises(ValueError, match="ATR could not be computed"):
        rv.atr_stop(flat_bars(30, spread=0.0), 100.0)
    with pytest.raises(ValueError):
        rv.atr_stop(flat_bars(), 100.0, "sideways")
    with pytest.raises(ValueError):
        rv.atr_stop(flat_bars(), float("nan"))


def book(*rows):
    """A positions table from (symbol, entry, stop, qty) tuples."""
    return pd.DataFrame(rows, columns=["symbol", "entry", "stop", "qty"])


def test_heat_adds_the_rupees_at_risk_and_flags_the_rule_of_thumb():
    """Two trades each risking 500: 1000 in total is 10% of 10,000 (above the 6% rule of thumb) and 1% of 100,000 (below); shorts count by distance."""
    positions = book(("AAA", 100.0, 95.0, 100), ("BBB", 200.0, 190.0, 50))
    hot = rv.heat(positions, 10_000.0)
    assert hot["total_at_risk"] == pytest.approx(1000.0) and hot["heat_pct"] == pytest.approx(10.0) and hot["above_rule_of_thumb"] and hot["value"] == pytest.approx(20_000.0)
    assert list(hot["table"]["rupees_at_risk"]) == [500.0, 500.0]
    cool = rv.heat(positions, 100_000.0)
    assert cool["heat_pct"] == pytest.approx(1.0) and not cool["above_rule_of_thumb"]
    assert rv.heat(book(("SHORT", 100.0, 105.0, 10)), 10_000.0)["total_at_risk"] == pytest.approx(50.0)
    edge = rv.heat(book(("X", 100.0, 94.0, 100)), 10_000.0)
    assert edge["heat_pct"] == pytest.approx(6.0) and not edge["above_rule_of_thumb"]


def test_heat_names_the_bad_row_and_the_missing_column():
    """A NaN stop in row 2 or a zero quantity refuses the whole table with the row number; a missing column is named; an empty table is zero heat."""
    with pytest.raises(ValueError, match="row 2: stop"):
        rv.heat(book(("A", 100.0, 95.0, 1), ("B", 100.0, float("nan"), 1)), 1000.0)
    with pytest.raises(ValueError, match="row 1: qty"):
        rv.heat(book(("A", 100.0, 95.0, 0)), 1000.0)
    with pytest.raises(ValueError, match="missing columns: qty"):
        rv.heat(book(("A", 1.0, 1.0, 1)).drop(columns=["qty"]), 1000.0)
    with pytest.raises(ValueError):
        rv.heat(book(("A", 100.0, 95.0, 1)), 0.0)
    assert rv.heat(book(), 1000.0)["heat_pct"] == 0


def close_path(returns, start=100.0, end="2026-12-18"):
    """Closes whose day-to-day changes are exactly `returns`, on business days ending at `end` (one extra day at the start for the base close)."""
    values = start * np.concatenate([[1.0], np.cumprod(1.0 + np.asarray(returns))])
    return pd.Series(values, index=pd.bdate_range(end=end, periods=len(values)))


def test_returns_frame_keeps_only_one_session_returns_shared_by_every_stock_and_needs_sixty():
    """Two stocks, one missing a day: that day AND the next are dropped (the next one would span two sessions for one stock and one for the other); 98 clean returns, and a non-positive close and no stocks are refused."""
    a = close_path([0.01] * 100)
    b = close_path([0.02] * 100).drop(a.index[50])
    frame = rv.returns_frame({"A": a, "B": b})
    assert list(frame.columns) == ["A", "B"] and len(frame) == 98 and a.index[50] not in frame.index and a.index[51] not in frame.index
    assert (frame["A"].round(9) == 0.01).all() and (frame["B"].round(9) == 0.02).all()      # no two-session move survives
    assert rv.returns_frame({"A": close_path([0.01] * 60)}).shape == (60, 1)
    with pytest.raises(ValueError, match="only 59 common sessions"):
        rv.returns_frame({"A": close_path([0.01] * 59)})
    with pytest.raises(ValueError, match="positive and finite"):
        rv.returns_frame({"A": a.where(a.index != a.index[5], -1.0)})
    with pytest.raises(ValueError, match="no closes"):
        rv.returns_frame({})


def single(returns):
    """The portfolio_risk result of one stock held alone through the given returns."""
    frame = rv.returns_frame({"A": close_path(returns)})
    return rv.portfolio_risk(frame, {"A": 1000.0})


def test_var_and_expected_shortfall_come_from_the_tail_of_the_history():
    """5 days of -4%, 5 of -2%, 90 of +1%: VaR 95 interpolates to 2.1 and its shortfall is the five -4% days (4.0); VaR 99 is 4.0; volatility matches numpy."""
    returns = [-0.04] * 5 + [-0.02] * 5 + [0.01] * 90
    r = single(returns)
    assert r["var95_pct"] == pytest.approx(2.1) and r["es95_pct"] == pytest.approx(4.0) and r["var99_pct"] == pytest.approx(4.0) and r["es99_pct"] == pytest.approx(4.0)
    assert r["vol_annual_pct"] == pytest.approx(np.std(returns, ddof=1) * math.sqrt(252) * 100.0) and r["sessions"] == 100
    assert r["variance_share_pct"]["A"] == pytest.approx(100.0) and r["diversification_ratio"] == pytest.approx(1.0) and r["weights"]["A"] == pytest.approx(100.0)


def test_a_history_with_no_bad_days_has_zero_var_not_a_negative_loss():
    """100 days of +1%: the 5% tail is a gain, so VaR and shortfall are 0.0 (never a negative loss) and there is no drawdown."""
    r = single([0.01] * 100)
    assert (r["var95_pct"], r["es95_pct"], r["var99_pct"], r["es99_pct"]) == (0.0, 0.0, 0.0, 0.0) and r["max_drawdown_pct"] == 0.0 and r["current_drawdown_pct"] == 0.0


def test_drawdown_counts_a_first_day_loss_and_a_recovery_ends_it():
    """Losses first then gains: the peak is the starting 1.0, max drawdown 1 - 0.96^5 x 0.98^5, and 90 days of +1% bring the current drawdown to 0; losses last leave current equal to max."""
    loss = (1 - 0.96 ** 5 * 0.98 ** 5) * 100.0
    first = single([-0.04] * 5 + [-0.02] * 5 + [0.01] * 90)
    assert first["max_drawdown_pct"] == pytest.approx(loss) and first["current_drawdown_pct"] == 0.0
    last = single([0.01] * 90 + [-0.02] * 5 + [-0.04] * 5)
    assert last["max_drawdown_pct"] == pytest.approx(loss) and last["current_drawdown_pct"] == pytest.approx(loss)
    day_one = single([-0.10] + [0.0] * 99)
    assert day_one["max_drawdown_pct"] == pytest.approx(10.0)


def test_two_stocks_that_cancel_leave_no_volatility_and_nan_shares_not_a_crash():
    """Equal values in opposite alternating +-1% stocks: the portfolio never moves, so volatility, VaR and drawdown are 0, the shares and diversification ratio are NaN, and the correlation is -1."""
    wiggle = [0.01, -0.01] * 50
    frame = rv.returns_frame({"A": close_path(wiggle), "B": close_path([-x for x in wiggle])})
    r = rv.portfolio_risk(frame, {"A": 500.0, "B": 500.0})
    assert r["vol_annual_pct"] == pytest.approx(0.0, abs=1e-9) and r["var95_pct"] == pytest.approx(0.0, abs=1e-9) and r["max_drawdown_pct"] == pytest.approx(0.0, abs=1e-9)
    assert r["variance_share_pct"].isna().all() and math.isnan(r["diversification_ratio"]) and r["correlation"].loc["A", "B"] == pytest.approx(-1.0)


def test_variance_share_follows_the_weights_and_each_stocks_own_volatility():
    """Perfectly correlated stocks, B twice as volatile, equal values: A carries a third of the variance and B two thirds, diversification ratio 1; identical stocks split by value 75/25."""
    base = [0.01, -0.02, 0.015, -0.005] * 25
    frame = rv.returns_frame({"A": close_path(base), "B": close_path([2 * x for x in base])})
    r = rv.portfolio_risk(frame, {"A": 1000.0, "B": 1000.0})
    assert r["variance_share_pct"]["A"] == pytest.approx(100 / 3, rel=0.02) and r["variance_share_pct"]["B"] == pytest.approx(200 / 3, rel=0.02)
    assert r["variance_share_pct"].sum() == pytest.approx(100.0) and r["diversification_ratio"] == pytest.approx(1.0, rel=0.02)
    twin = rv.returns_frame({"A": close_path(base), "B": close_path(base)})
    t = rv.portfolio_risk(twin, {"A": 3000.0, "B": 1000.0})
    assert t["variance_share_pct"]["A"] == pytest.approx(75.0) and t["weights"]["B"] == pytest.approx(25.0)


def test_portfolio_risk_refuses_values_that_do_not_match_the_stocks():
    """A missing, extra, zero, negative or non-finite value is a ValueError that names the stock."""
    frame = rv.returns_frame({"A": close_path([0.01] * 100), "B": close_path([0.02] * 100)})
    for values in ({"A": 1.0}, {"A": 1.0, "B": 1.0, "C": 1.0}):
        with pytest.raises(ValueError, match="exactly the stocks"):
            rv.portfolio_risk(frame, values)
    for bad in (0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="value of B"):
            rv.portfolio_risk(frame, {"A": 1.0, "B": bad})


def test_correlation_pairs_lists_each_pair_once_highest_first():
    """Three stocks: only pairs at or above 0.8, sorted by correlation; the boundary is inclusive; a threshold outside -1..1 is refused."""
    corr = pd.DataFrame([[1.0, 0.9, 0.8], [0.9, 1.0, 0.1], [0.8, 0.1, 1.0]], index=list("ABC"), columns=list("ABC"))
    assert rv.correlation_pairs(corr, 0.8) == [("A", "B", 0.9), ("A", "C", 0.8)]
    assert rv.correlation_pairs(corr, 0.95) == [] and len(rv.correlation_pairs(corr, -1.0)) == 3
    with pytest.raises(ValueError):
        rv.correlation_pairs(corr, 1.5)


def test_module_has_no_streamlit_network_or_database_code():
    """The pure module imports no Streamlit, HTTP client or database driver."""
    tree = ast.parse((Path(__file__).resolve().parents[1] / "risk_view.py").read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"streamlit", "requests", "urllib", "psycopg", "app"}


# ---- the page -------------------------------------------------------------------------------------------------------------------------
import nse_industry  # noqa: E402

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Risk_Management.py"


def stock_bars(returns=None, n=200, end=None, spread=1.0):
    """Invented High / Low / Close bars whose closes move by `returns` (default a gentle wiggle), ending today (or `end`) so the stale check passes."""
    returns = returns if returns is not None else [0.01, -0.006] * (n // 2)
    last_session = pd.Timestamp.now().normalize() if pd.Timestamp.now().weekday() < 5 else pd.Timestamp.now().normalize() - pd.offsets.BDay(1)
    close = close_path(returns, end=end if end is not None else last_session.date())
    return pd.DataFrame({"High": close + spread, "Low": close - spread, "Close": close})


def run_page(monkeypatch, auth=True, token="TOK", loader=None, in_window=False):
    """Run the page signed in or out with a patched price loader (no network); `loader(key)` serves bars or raises. Returns the AppTest with `.calls` (keys requested)."""
    import momentum_paper
    import streamlit as st
    import swing_setups
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    monkeypatch.setattr("scan_guard.MOST", 0)          # the pages have had their share: what happens then is tested here
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: in_window)
    calls, built = [], []
    monkeypatch.setattr(momentum_paper, "upstox_loader", lambda t, today, days, attempts=2, client=None: (built.append(attempts), lambda key: (calls.append(key), loader(key))[1])[1])
    import hedge_prices
    if hedge_prices.read.__module__ == "hedge_prices":          # a test that did not put its own contracts there must not ask the provider
        monkeypatch.setattr(hedge_prices, "read", lambda *a: (_ for _ in ()).throw(LookupError("OFF")))
    app = AppTest.from_file(str(PAGE), default_timeout=90)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    out = app.run()
    out.calls, out.built = calls, built
    return out


def two_symbols():
    """Two real NSE symbols from the committed snapshot."""
    return sorted(nse_industry.members())[:2]


def test_the_page_signs_in_first_and_has_no_order_or_write_code():
    """Gate order as on every page; no app import, orders, database driver or HTTP client in the page (the margin parameters are read through the restricted repository)."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth" and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "psycopg", "INSERT", "UPDATE ", "DELETE", "import requests"))


def test_signed_out_shows_the_sign_in_error_and_nothing_else(monkeypatch):
    """Signed out: authentication error, no title, no price read."""
    out = run_page(monkeypatch, auth=False, loader=lambda k: stock_bars())
    assert not out.exception and any("Authentication is not configured" in e.value for e in out.error) and not out.title and out.calls == []


def test_the_default_trade_is_sized_with_its_costs(monkeypatch):
    """Defaults 1,000,000 / 1% / 20% / entry 100 / stop 95 / 2R, kept overnight: 1,868 shares, so that the loss at the stop with all charges stays within 10,000; ten tabs and no price read. One's own cost of 0: 2,000 shares and no cost line. A short: the charges of the same day."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    assert not out.exception and not out.error and len(out.tabs) == 10 and out.calls == []
    values = {m.label: m.value for m in out.metric}
    assert values["Shares"] == "1,868" and 9_990 < float(values["Rupees at risk"].replace(",", "")) <= 10_000 and values["Position value"] == "186,800" and values["Target"] == "110.00"
    assert any("Size the trade at 1,868" in s.value for s in out.success)
    line = next(m.value for m in out.markdown if m.value.startswith("**What it costs:**"))
    assert "about ₹655 to buy and sell, 0.35% of the position" in line and "₹0.36 your way" in line and "1.80 times the risk" in line and any("charge" in d.value.columns for d in out.dataframe)
    after = next(m.value for m in out.markdown if m.value.startswith("**At the target:**"))
    assert "₹18,680 before costs" in after and "after income tax" in after and "about 36 times in 100" in after
    out.number_input(key="size_gap").set_value(100.0).run()          # the gap allowance is part of the risk: 962 shares, and the reward is less than the risk
    assert {m.label: m.value for m in out.metric}["Shares"] == "962" and "is 0.92 times the risk" in next(m.value for m in out.markdown if m.value.startswith("**What it costs:**"))
    out.number_input(key="size_gap").set_value(0.0).run()
    out.selectbox(key="size_kind_long").select("My own figure").run()
    assert {m.label: m.value for m in out.metric}["Shares"] == "2,000" and not any(m.value.startswith("**What it costs:**") for m in out.markdown)
    out.radio(key="size_dir").set_value("short").run()
    out.number_input(key="size_stop").set_value(105.0).run()
    assert not out.exception and out.selectbox(key="size_kind_short").value == "Same day (intraday)" and 1_868 < int({m.label: m.value for m in out.metric}["Shares"].replace(",", "")) < 2_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No price is asked from a test that does not bring one."""
    monkeypatch.setattr("intraday_view.fetch", lambda token, keys: {"error": "OFF"})


def test_choosing_a_stock_fills_in_its_price_and_a_first_stop(monkeypatch):
    """The price now and 5% away on the right side; a failed read changes nothing and says why; the fields stay free to type in."""
    import intraday_view
    name, answer = lab_name(), {"last_price": 1087.1}
    monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: {"quotes": {name: answer}} if answer else {"error": "HTTP_500"})
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.selectbox(key="size_symbol").select(name).run()
    assert not out.exception and out.number_input(key="size_entry").value == 1087.1 and out.number_input(key="size_stop").value == pytest.approx(1032.74, abs=0.011) and any("only set 5% away" in c.value and "traded a time not given (the market is closed or it has not traded today)" in c.value for c in out.caption)
    out.number_input(key="size_stop").set_value(1060.0).run()
    assert out.number_input(key="size_stop").value == 1060.0 and out.number_input(key="size_entry").value == 1087.1
    answer.clear()
    out.selectbox(key="size_symbol").select(two_symbols()[1]).run()
    assert not out.exception and out.number_input(key="size_entry").value == 1087.1 and any("could not be read (HTTP_500)" in c.value for c in out.caption)
    answer |= {"last_price": 200.0, "last_trade_time": "1798176600000"}          # 25 Dec 2026, 11:00
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.radio(key="size_dir").set_value("short").run()
    out.selectbox(key="size_symbol").select(name).run()
    assert out.number_input(key="size_stop").value == 210.0 and any("traded 25 Dec, 11:00 (the market is closed" in c.value for c in out.caption)


def test_a_stock_handed_over_from_its_own_page_arrives_with_its_price(monkeypatch):
    """Sent here with a stock only: the price is asked once. With a plan of the helper's: its figures stay."""
    import intraday_view
    from streamlit.testing.v1 import AppTest
    name, asked = lab_name(), []
    monkeypatch.setattr("scan_guard._reads", __import__("collections").deque(maxlen=60))
    monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: asked.append(1) or {"quotes": {name: {"last_price": 1087.1}}})
    kept = AppTest.from_file
    monkeypatch.setattr(AppTest, "from_file", staticmethod(lambda *a, **kw: _with(kept(*a, **kw), {"size_symbol": name})))
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    assert not out.exception and out.number_input(key="size_entry").value == 1087.1 and asked == [1]
    out.run()
    assert asked == [1]
    import scan_guard
    assert len(scan_guard._reads) == 1          # it takes from the share the pages have around a scan
    monkeypatch.setattr(AppTest, "from_file", staticmethod(lambda *a, **kw: _with(kept(*a, **kw), {"size_symbol": name, "size_entry": 1500.0, "size_stop": 1450.0})))
    assert run_page(monkeypatch, loader=lambda k: stock_bars()).number_input(key="size_entry").value == 1500.0 and asked == [1]


def test_the_order_book_fills_the_slippage_field(monkeypatch):
    """One press: the measured figure stands in the field and the size follows it. A closed market, an entry far from the price, a scan and a failed answer each leave the field alone and say why."""
    import intraday_view
    import scan_guard
    name = lab_name()
    monkeypatch.setattr(scan_guard, "blocked", lambda at: False)
    monkeypatch.setattr(intraday_view, "trading_now", lambda q, at: q["open"])
    answer = {"open": True, "depth": {"buy": [{"price": 99.8, "quantity": 1000}], "sell": [{"price": 100.2, "quantity": 1000}]}}
    asked = []
    monkeypatch.setattr(intraday_view, "fetch", lambda token, keys: (asked.append((token, dict(keys))), {"quotes": {name: answer}} if answer else {"error": "HTTP_500"})[1])
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.selectbox(key="size_symbol").select(name).run()
    before = {m.label: m.value for m in out.metric}["Shares"]
    out.button(key="size_measure").click().run()
    assert not out.exception and not out.warning and out.number_input(key="size_slip").value == pytest.approx(0.21, abs=0.011) and asked[0][0] == "TOK" and list(asked[0][1]) == [name]
    assert int({m.label: m.value for m in out.metric}["Shares"].replace(",", "")) < int(before.replace(",", "")) and any("0.40% apart" in c.value and "Only" in c.value for c in out.caption)
    kept = out.number_input(key="size_slip").value
    for change, words in (({"open": False}, "no order book now"), ({"open": True, "depth": {"buy": [], "sell": []}}, "nobody waits"), ({"depth": {"buy": [{"price": 999.0, "quantity": 9}], "sell": [{"price": 1000.0, "quantity": 9}]}}, "far from the entry")):
        answer.update(change)
        out.button(key="size_measure").click().run()
        assert not out.exception and out.number_input(key="size_slip").value == kept and any(words in c.value for c in out.caption), words
    out.number_input(key="size_entry").set_value(101.0).run()
    assert any("measure again" in c.value for c in out.caption)
    answer.clear()
    out.button(key="size_measure").click().run()
    assert any("HTTP_500" in c.value for c in out.caption)
    monkeypatch.setattr(scan_guard, "blocked", lambda at: True)
    out.button(key="size_measure").click().run()
    assert any("live scan" in c.value for c in out.caption) and len(asked) == 6          # the first one filled in the price


def lab_name():
    """The first stock of the list."""
    import nse_industry
    return sorted(nse_industry.members())[0]


def test_a_plan_handed_over_by_the_helper_stands_in_the_fields(monkeypatch):
    """Entry, stop and direction set before the page is drawn, also after the ATR way of the stop was used: they are the page's own values, without a warning of Streamlit's."""
    from streamlit.testing.v1 import AppTest
    kept = AppTest.from_file
    monkeypatch.setattr(AppTest, "from_file", staticmethod(lambda *a, **kw: _with(kept(*a, **kw), {"size_mode": "Type it", "size_entry": 1500.0, "size_stop": 1550.0, "size_dir": "short"})))
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    assert not out.exception and not out.warning and out.number_input(key="size_entry").value == 1500.0 and out.number_input(key="size_stop").value == 1550.0 and out.radio(key="size_dir").value == "short"


def _with(app, state):
    """The app with these choices made."""
    for key, value in state.items():
        app.session_state[key] = value
    return app


def test_a_stop_on_the_wrong_side_is_an_error_not_a_trade(monkeypatch):
    """A long with its stop above the entry shows the refusal and no quantity metric."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.number_input(key="size_stop").set_value(105.0).run()
    assert any("long stop must be below" in e.value for e in out.error) and not any(m.label == "Shares" for m in out.metric)


def test_a_budget_too_small_for_one_share_warns(monkeypatch):
    """A 5 rupee-a-share risk on a budget of 0.01% of 10,000 capital: quantity 0 and the engine's message."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.number_input(key="size_capital").set_value(10_000.0).run()
    out.number_input(key="size_risk").set_value(0.01).run()
    assert any("Quantity is zero" in w.value for w in out.warning)


def test_the_atr_stop_comes_from_the_bars_and_resets_when_the_entry_changes(monkeypatch):
    """ATR mode with flat bars of range 2: the stop is 100 - 1.5 x 2 = 97, risk 3 a share, 2000 shares (position limit); changing the entry asks to read again."""
    first = sorted(nse_industry.members())[0]
    out = run_page(monkeypatch, loader=lambda k: stock_bars([0.0] * 60))
    out.radio(key="size_mode").set_value("ATR from daily bars").run()
    out.selectbox(key="atr_symbol").select(first).run()
    out.button[0].click().run()
    assert not out.exception and not out.error and out.calls == ["NSE_EQ|" + nse_industry.members()[first]["isin"]]
    assert any("ATR 14 = 2.00 from bars to" in c.value and "so the stop is 97.00" in c.value for c in out.caption)
    assert {m.label: m.value for m in out.metric}["Shares"] == "2,000"
    out.number_input(key="size_entry").set_value(120.0).run()
    assert any("Read the bars to set the stop" in i.value for i in out.info) and not any(m.label == "Shares" for m in out.metric)


def test_the_atr_stop_needs_a_token_and_survives_a_rejected_one_and_a_broken_read(monkeypatch):
    """No token: a warning and no read; PermissionError: the token message; any other failure: its type name; a short history: the bars message. No traceback in any."""
    def deny(key):
        """Refuse."""
        raise PermissionError("no")

    def broken(key):
        """Fail."""
        raise ConnectionError("down")

    def attempt(**kw):
        """Open ATR mode and press the read button."""
        out = run_page(monkeypatch, **kw)
        out.radio(key="size_mode").set_value("ATR from daily bars").run()
        out.button[0].click().run()
        return out
    out = attempt(token="", loader=lambda k: stock_bars())
    assert any("token is not configured" in w.value for w in out.warning) and out.calls == []
    assert any("rejected the server's token" in e.value for e in attempt(loader=deny).error)
    out = attempt(loader=broken)
    assert any("ConnectionError" in e.value for e in out.error) and not out.exception
    out = attempt(loader=lambda k: stock_bars([0.01] * 5))
    assert any("at least 15 bars" in e.value for e in out.error) and not out.exception
    assert any("their share of prices" in i.value for i in attempt(in_window=True, loader=lambda k: stock_bars()).info)


def test_open_risk_starts_empty_and_asks_for_a_row(monkeypatch):
    """The heat tab with no positions says to add one and shows no metric (the arithmetic itself is covered on the module)."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    assert any("Add a row for each open trade" in i.value for i in out.info) and not any(m.label == "Heat (% of capital)" for m in out.metric)


def pick_two(out):
    """Choose the first two stocks on the portfolio tab and press its read button."""
    a, b = two_symbols()
    out.multiselect[0].select(a).select(b).run()
    next(b for b in out.button if b.label.startswith("Read daily closes")).click().run()
    return a, b


def test_two_stocks_give_volatility_var_drawdown_and_a_correlation_warning(monkeypatch):
    """Two identical wiggling stocks: the metrics appear, the weights table sums to 100, the sessions caption is there and the perfectly correlated pair is warned about."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    a, b = pick_two(out)
    assert not out.exception and not out.error
    labels = {m.label for m in out.metric}
    assert {"Volatility (annual)", "1-day VaR 95 / 99", "1-day shortfall 95 / 99", "Max drawdown (now)"} <= labels
    assert any("common sessions to" in c.value for c in out.caption) and any("Highly correlated pairs" in w.value and f"{a}-{b}" in w.value for w in out.warning)
    weights = next(d.value for d in out.dataframe if "weight_pct" in d.value.columns)
    assert weights["weight_pct"].sum() == pytest.approx(100.0, abs=0.2) and set(weights.index) == {a, b}
    assert set(out.calls) == {"NSE_EQ|" + nse_industry.members()[s]["isin"] for s in (a, b)} | {"NSE_INDEX|Nifty 50"}     # NIFTY is read for the betas of the stress table


def test_one_unreadable_stock_is_named_and_the_rest_still_compute(monkeypatch):
    """The second stock fails with ConnectionError: it is named in a warning and the first alone is still analysed."""
    a, b = two_symbols()
    bad = "NSE_EQ|" + nse_industry.members()[b]["isin"]

    def loader(key):
        """Serve everything but the second stock."""
        if key == bad:
            raise ConnectionError("down")
        return stock_bars()
    out = run_page(monkeypatch, loader=loader)
    pick_two(out)
    assert not out.exception and any(f"{b} (ConnectionError)" in w.value for w in out.warning) and any(m.label == "Volatility (annual)" for m in out.metric)


def test_a_rejected_token_a_short_history_and_a_stale_bar_each_say_so(monkeypatch):
    """PermissionError: the token message and no metrics; 30 bars: the common-session minimum; a bar a month old: the stale warning (the numbers still show)."""
    def deny(key):
        """Refuse."""
        raise PermissionError("no")
    out = run_page(monkeypatch, loader=deny)
    pick_two(out)
    assert any("rejected the server's token" in e.value for e in out.error) and not any(m.label == "Volatility (annual)" for m in out.metric)
    out = run_page(monkeypatch, loader=lambda k: stock_bars([0.01] * 30))
    pick_two(out)
    assert any("common sessions" in e.value and "at least 60" in e.value for e in out.error)
    month_ago = (pd.Timestamp.now().normalize() - pd.Timedelta(days=30)).date()
    while month_ago.weekday() >= 5:      # bars are trading days: a weekend date is never a bar date, so the test failed whenever 30 days back fell on one
        month_ago -= dt.timedelta(days=1)
    out = run_page(monkeypatch, loader=lambda k: stock_bars(end=month_ago))
    pick_two(out)
    assert any("Stale last bar" in w.value for w in out.warning) and any(m.label == "Volatility (annual)" for m in out.metric)


def test_every_stock_failing_ends_in_an_error_not_a_crash(monkeypatch):
    """All reads fail: both are named and the page shows the no-closes error."""
    def broken(key):
        """Fail."""
        raise TimeoutError("slow")
    out = run_page(monkeypatch, loader=broken)
    pick_two(out)
    assert not out.exception and any("TimeoutError" in w.value for w in out.warning) and any("no closes" in e.value for e in out.error)


def test_no_second_kelly_definition_exists_in_the_risk_files():
    """The project keeps one calibration-gated Kelly (`quant_foundation`): neither risk file defines a Kelly function or does Kelly arithmetic, and the page has no Kelly tab."""
    root = Path(__file__).resolve().parents[1]
    for name in ("risk_view.py", "pages/Risk_Management.py"):
        text = (root / name).read_text(encoding="utf-8")
        tree = ast.parse(text)
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and "kelly" in n.name.casefold()]
        assert "kelly_tab" not in text and '"Kelly' not in text


def test_a_scan_window_that_opens_mid_read_stops_the_portfolio_read(monkeypatch):
    """The window is closed at the button's own check, then open before the first request: no price is read, an info note says so, and no metric appears."""
    import itertools
    import swing_setups
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    answers = itertools.chain([False, False], itertools.repeat(True))    # the button's check asks twice (now, and now + the lead); the first request's guard then finds it open
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: next(answers))
    pick_two(out)
    assert not out.exception and any("scan started while prices were being read" in i.value for i in out.info) and out.calls == [] and not any(m.label == "Volatility (annual)" for m in out.metric)


def test_the_risk_page_builds_its_loader_with_one_attempt_and_a_window_opening_inside_the_lead_blocks_a_read(monkeypatch):
    """The loader never retries on its own (the guarded retry does); a scan window 10 minutes away already blocks the portfolio read, though in_scan_window(now) is False."""
    import datetime as dt
    import swing_setups
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    pick_two(out)
    assert out.built and set(out.built) == {1}
    ref = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: now >= ref + dt.timedelta(minutes=10))
    out.calls.clear()
    pick_two(out)
    assert any("their share of prices" in i.value for i in out.info) and out.calls == []


def test_a_scan_window_that_opens_after_the_atr_button_check_stops_the_stop_read(monkeypatch):
    """ATR mode: the button's own check passes (asks twice), the first request's guard finds the window open: no request, an info note, and no stop is set."""
    import itertools
    import swing_setups
    out = run_page(monkeypatch, loader=lambda k: stock_bars([0.0] * 60))
    out.radio(key="size_mode").set_value("ATR from daily bars").run()
    answers = itertools.chain([False, False], itertools.repeat(True))
    monkeypatch.setattr(swing_setups, "in_scan_window", lambda now: next(answers))
    out.button[0].click().run()
    assert not out.exception and not out.error and out.calls == [] and any("their share of prices" in i.value for i in out.info)
    assert "atr_stop" not in out.session_state


def test_expected_shortfall_averages_only_the_stated_tail_fraction():
    """200 flat sessions but one loss of 25%: both VaR cutoffs are 0, ES 95 averages the worst 10 days (25/10 = 2.5) and ES 99 the worst 2 (12.5); a tail covering 2.5 days counts the third in proportion."""
    r = np.zeros(200)
    r[7] = -0.25
    out = rv.portfolio_risk(pd.DataFrame({"A": r}, index=pd.bdate_range("2026-01-01", periods=200)), {"A": 1000.0})
    assert out["var95_pct"] == 0.0 and out["var99_pct"] == 0.0
    assert out["es95_pct"] == pytest.approx(2.5) and out["es99_pct"] == pytest.approx(12.5)
    q = np.zeros(250)
    q[:3] = [-0.10, -0.06, -0.04]                  # 1% of 250 days = 2.5 days: (10 + 6 + 0.5 x 4) / 2.5 = 7.2
    got = rv.portfolio_risk(pd.DataFrame({"A": q}, index=pd.bdate_range("2026-01-01", periods=250)), {"A": 1000.0})
    assert got["es99_pct"] == pytest.approx(7.2)


def test_sizing_keeps_a_unit_that_exactly_fits_the_budget():
    """30 rupees of capital at 1% risk is 0.30; a 0.30 stop distance is one unit (binary rounding made it 0.3000000000000007 and zero units). 11 rupees at a 30% cap is 3.30: three units at 1.10."""
    one = rv.size_trade(capital=30.0, risk_pct=1.0, max_position_pct=100.0, entry=10.0, stop=9.7)
    assert one["qty_by_risk"] == 1 and one["qty"] == 1
    three = rv.size_trade(capital=11.0, risk_pct=100.0, max_position_pct=30.0, entry=1.10, stop=1.0)
    assert three["qty_by_capital"] == 3
    over = rv.size_trade(capital=30.0, risk_pct=1.0, max_position_pct=100.0, entry=10.0, stop=9.69)
    assert over["qty_by_risk"] == 0 and over["ok"] is False          # 0.31 a unit really does exceed the 0.30 budget


def test_changing_the_atr_multiple_invalidates_the_held_stop_and_stale_bars_warn(monkeypatch):
    """Stop set at 1.5 x ATR 2 = 97. Changing the multiple to 3 resets (no quantity from the old stop); setting it again gives 94. Bars a month old warn that the ATR and stop are stale and name the bar date."""
    first = sorted(nse_industry.members())[0]
    out = run_page(monkeypatch, loader=lambda k: stock_bars([0.0] * 60))
    out.radio(key="size_mode").set_value("ATR from daily bars").run()
    out.selectbox(key="atr_symbol").select(first).run()
    out.button[0].click().run()
    assert any("so the stop is 97.00" in c.value for c in out.caption)
    out.number_input(key="atr_multiple").set_value(3.0).run()
    assert any("ATR multiple changes" in i.value for i in out.info) and not any(m.label == "Shares" for m in out.metric)
    out.button[0].click().run()
    assert any("so the stop is 94.00" in c.value for c in out.caption)
    month_ago = (pd.Timestamp.now().normalize() - pd.Timedelta(days=30)).date()
    while month_ago.weekday() >= 5:      # bars are trading days: a weekend date is never a bar date, so the test failed whenever 30 days back fell on one
        month_ago -= dt.timedelta(days=1)
    out = run_page(monkeypatch, loader=lambda k: stock_bars([0.0] * 60, end=month_ago))
    out.radio(key="size_mode").set_value("ATR from daily bars").run()
    out.button[0].click().run()
    assert any("stale" in w.value and str(month_ago) in w.value for w in out.warning)


def test_a_stock_whose_candle_answer_is_empty_is_named_and_the_others_still_compute(monkeypatch):
    """One stock returns no rows at all: it is listed as having no closes, no IndexError, and the other stock alone still gives metrics."""
    a, b = two_symbols()
    isin_b = nse_industry.members()[b]["isin"]
    out = run_page(monkeypatch, loader=lambda k: (pd.DataFrame({"High": [], "Low": [], "Close": []}, index=pd.DatetimeIndex([])) if k.endswith(isin_b) else stock_bars()))
    pick_two(out)
    assert not out.exception and any(f"{b} (no closes returned)" in w.value for w in out.warning)
    assert any(m.label == "Volatility (annual)" for m in out.metric)


def test_trailing_missing_closes_do_not_hide_a_stale_last_real_bar(monkeypatch):
    """Closes that are blank for the last 20 sessions: the stale check uses the last REAL close (about a month old), so the warning appears and the numbers still compute."""
    def loader(key):
        """Valid bars whose final 20 closes are missing."""
        bars = stock_bars(n=200)
        bars.loc[bars.index[-20:], "Close"] = float("nan")
        return bars
    out = run_page(monkeypatch, loader=loader)
    pick_two(out)
    assert not out.exception and any("Stale last bar" in w.value for w in out.warning) and any(m.label == "Volatility (annual)" for m in out.metric)


def margin_page(monkeypatch, stored, url="postgresql://x"):
    """The Option strategy tab with the margin box ticked; `stored` is what the database answers, or an error to raise."""
    import production_repository
    import span_margin
    import streamlit as st

    def read(repo, today):
        """The stored parameters."""
        if isinstance(stored, Exception):
            raise stored
        return stored
    monkeypatch.setattr(production_repository, "ProductionRepository", lambda *a, **k: object())
    monkeypatch.setattr(span_margin, "read", read)
    monkeypatch.setenv("DATABASE_URL", url)
    st.cache_resource.clear()
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    assert not any(m.label == "SPAN margin" for m in out.metric)          # nothing is read until asked
    next(c for c in out.checkbox if c.key == "opt_margin").check()
    return out.run()


def test_the_margin_estimate_is_shown_for_the_typed_legs(monkeypatch):
    """The default call spread on an index listed first; a price far from the stored close gives the day of that close and no figure; a stock without a rate gives the reason. The expiry-day charge is asked for on an index only."""
    import datetime as dt
    day = dt.date.today()
    out = margin_page(monkeypatch, {"scan_day": day, "elm_day": day - dt.timedelta(days=1), "scan": {"AAA": [30.0, 10.0, 100.0], "NIFTY": [9.0, 4.0, 100.0], "ZZZ": [30.0, 10.0, 500.0], "YYY": [30.0, 10.0, 100.0]}, "elm": {"AAA": [3.5, 5.25], "ZZZ": [3.5, 5.25]}})
    values = {m.label: m.value for m in out.metric}
    pick = next(s for s in out.selectbox if s.key == "opt_margin_symbol")
    assert not out.exception and pick.options[0] == "NIFTY" and values["Extreme loss margin"] == "200" and values["Margin to keep (estimate)"] and not any("closed at" in w.value for w in out.warning)
    assert any(f"files of {day} (extreme loss rates of {day - dt.timedelta(days=1)})" in c.value for c in out.caption)
    out = next(c for c in out.checkbox if c.key == "opt_margin_expiry").check().run()
    assert {m.label: m.value for m in out.metric}["Extreme loss margin"] == "400"
    out = next(s for s in out.selectbox if s.key == "opt_margin_symbol").set_value("ZZZ").run()
    assert not any(c.key == "opt_margin_expiry" for c in out.checkbox)
    assert not out.exception and any(f"closed at 500.00 on {day}" in w.value for w in out.warning) and not any(m.label == "SPAN margin" for m in out.metric)
    out = next(s for s in out.selectbox if s.key == "opt_margin_symbol").set_value("YYY").run()
    assert any("no extreme loss margin rate is stored for YYY" in i.value for i in out.info)


@pytest.mark.parametrize("close, shown", [(200.0, True), (300.0, False)])
def test_no_margin_figure_for_strikes_of_another_underlying(monkeypatch, close, shown):
    """The right price but the default strikes 100 and 105: fine at a close of 200, named and refused at 300."""
    import datetime as dt
    day = dt.date.today()
    out = margin_page(monkeypatch, {"scan_day": day, "elm_day": day, "scan": {"NIFTY": [9.0, 4.0, close]}, "elm": {}})
    next(n for n in out.number_input if n.label == "Price of the underlying now").set_value(close)
    out = out.run()
    assert not out.exception and any(m.label == "Margin to keep (estimate)" for m in out.metric) is shown
    assert any("these strikes or traded prices: 100.00, 105.00" in w.value for w in out.warning) is not shown


@pytest.mark.parametrize("stored, url, said", [({}, "postgresql://x", "not stored yet"), (OSError("x"), "postgresql://x", "could not be read (OSError)"), ({}, "", "not configured")])
def test_no_margin_figure_without_the_exchange_files(monkeypatch, stored, url, said):
    """Nothing stored, a failed read, no database: a sentence instead of a number."""
    out = margin_page(monkeypatch, stored, url)
    assert not out.exception and any(said in x.value for x in [*out.info, *out.warning]) and not any(m.label == "SPAN margin" for m in out.metric)


def test_a_day_that_opened_past_the_stop_is_read_minute_by_minute(monkeypatch):
    """The replay finds one such day: its minutes are asked once, through the page's own client, and what waiting would have done is shown."""
    import candle_relay
    import risk_lab
    import opening_range as orb
    asked, day = [], dt.date(2026, 12, 1)
    monkeypatch.setattr(candle_relay, "client", lambda url: "the client")
    monkeypatch.setattr(orb, "fetch_minutes", lambda client, token, key, when, *, now: asked.append((client, when)) or pd.DataFrame())
    monkeypatch.setattr(orb, "gap_wait", lambda bars, stop, opened, *, short: {"what": "kept", "at": "09:30", "price": 95.0, "better_pct": 1.0})
    table = pd.DataFrame({"rules": ["First stop only"], "exit_possible": ["OK"]})
    monkeypatch.setattr(risk_lab, "exit_replay", lambda *a, **k: {"entry": 100.0, "entry_date": day, "stop": 96.0, "entry_fill": "OK", "table": table, "gaps": [("First stop only", day, 96.0, 94.0)], "results": [], "into_results": False})
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    next(b for b in out.button if b.label == "Replay the trade").click().run()
    assert not out.exception and asked == [("the client", day)] and any("what" in d.value.columns and list(d.value["what"]) == ["kept"] for d in out.dataframe)


@pytest.mark.parametrize("known, words", [({}, "No results dates are stored"), (RuntimeError("secret"), "could not be read (RuntimeError)"), ("this stock", "Results dates known here: 15 Oct 2026")])
def test_the_replay_is_told_when_results_were_published(monkeypatch, known, words):
    """The stock's stored dates reach the replay and are named; a stock without any, and a failed read, say so and the replay still runs. A trade over results names the last close before them."""
    import fundamentals_view
    import risk_lab
    seen, day, when = [], dt.date(2026, 10, 15), dt.datetime(2026, 10, 15, 14, 0, tzinfo=dt.timezone.utc)

    def read(repo):
        """The stored dates or a failure."""
        if isinstance(known, Exception):
            raise known
        return {s: [when] for s in nse_industry.members()} if known else {}
    monkeypatch.setattr(fundamentals_view, "read_announced", read)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    table = pd.DataFrame({"rules": ["First stop only"], "exit_possible": ["OK"]})
    monkeypatch.setattr(risk_lab, "exit_replay", lambda *a, announced, **k: seen.append(list(announced)) or {"entry": 100.0, "entry_date": day, "stop": 96.0, "entry_fill": "OK", "table": table, "gaps": [], "results": [day] if announced else [], "into_results": bool(announced)})
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    next(b for b in out.button if b.label == "Replay the trade").click().run()
    assert not out.exception and any(words in c.value for c in out.caption) and seen == [[when] if known == "this stock" else []] and not any("secret" in c.value for c in out.caption)
    assert any("Results came after the close of 15 Oct 2026" in m.value for m in out.markdown) is (known == "this stock") is any("already a bet" in w.value for w in out.warning)


def test_the_calculators_begin_with_the_owners_own_money_and_limits(monkeypatch):
    """Stored: 2 lakh, 2% and 10%. A database that is away gives the usual figures."""
    import equity_positions
    import my_settings
    key = {"positions": {"owner_key": "SYNTHETIC"}}
    monkeypatch.setattr(equity_positions, "owner_of", lambda key: "me")
    for stored, wanted in (({"sb_investment_capital": 200_000.0, "sb_max_risk_pct": 2.0, "sb_max_position_pct": 10.0}, (200_000.0, 2.0, 10.0)), (None, (1_000_000.0, 1.0, 20.0))):
        monkeypatch.setattr(equity_positions.PositionRepository, "choices", lambda self, owner, stored=stored: stored if stored else 1 / 0)
        monkeypatch.setattr("streamlit.secrets", key, raising=False)
        out = run_page(monkeypatch, loader=lambda k: stock_bars())
        assert not out.exception and tuple(out.number_input(key=k).value for k in ("size_capital", "size_risk", "size_cap")) == wanted
        assert out.number_input(key="heat_capital").value == wanted[0] and my_settings.CHOICES["sb_max_risk_pct"][0] == 1.0


RANGES = {"day": dt.date(2026, 12, 24), "price": 200.0, "ends": {1: (196.0, 204.0), 5: (190.0, 212.0), 20: (180.0, 226.0)}}


def test_the_stop_and_the_target_are_held_against_the_usual_moves_from_the_entry():
    """Ranges made from 200 count from an entry of 100: 98 to 102, 95 to 106, 90 to 113. The edge itself is inside."""
    seen = rv.beside_range(RANGES, 100.0, 95.0, 110.0)
    assert seen["usually ends from"].tolist() == pytest.approx([98.0, 95.0, 90.0]) and seen["to"].tolist() == pytest.approx([102.0, 106.0, 113.0])
    assert seen["your stop is"].tolist() == ["outside", "inside", "inside"] and seen["your target is"].tolist() == ["outside", "outside", "inside"]


@pytest.mark.parametrize("found, entry, words, rows", [
    ({**RANGES, "day": dt.datetime.now(dt.timezone.utc).date()}, 200.0, "inside one ordinary day", 3), ({**RANGES, "day": dt.date(2026, 9, 1)}, 200.0, "This range is old", 3), (RANGES, 300.0, "far from the entry", None), (None, 200.0, "No range is stored", None), (RuntimeError("secret"), 200.0, "could not be read (RuntimeError)", None)])
def test_the_calculator_shows_the_range_of_the_chosen_stock(monkeypatch, found, entry, words, rows):
    """Nothing is read before a stock is chosen; then the table and the warning, or why there is nothing to compare."""
    import production_repository
    import streamlit as st
    import stock_ranges
    st.cache_resource.clear()
    asked = []

    class Repo:
        """A database that gives nothing by itself."""

        def __init__(self, *a, **k):
            """Any address."""

        def ensure_schema(self):
            """Nothing to do."""

        def connect(self):
            """Itself as the connection."""
            return self

        def __enter__(self):
            """The connection."""
            return self

        def __exit__(self, *a):
            """Closed."""
            return False

        def execute(self, sql, *a):
            """Only the read-only line comes here."""
            asked.append(sql)

    def one(conn, symbol):
        """The prepared range or failure."""
        asked.append(symbol)
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr(production_repository, "ProductionRepository", Repo)
    monkeypatch.setattr(stock_ranges, "one", one)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x/y")
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    stock = two_symbols()[0]
    assert not out.exception and stock not in asked
    out.number_input(key="size_entry").set_value(entry)
    out.number_input(key="size_stop").set_value(entry - 3.0)
    out.selectbox(key="size_symbol").set_value(stock).run()
    said = [m.value for m in (*out.warning, *out.info)]
    assert not out.exception and any(words in s for s in said) and not any("secret" in s for s in said) and asked[asked.index(stock) - 1] == "SET TRANSACTION READ ONLY"
    assert any("This range is old" in s for s in said) is (words == "This range is old")
    assert any("usually ends from" in d.value.columns and len(d.value) == rows for d in out.dataframe) is (rows is not None)


def test_the_portfolio_part_says_what_moves_it(monkeypatch):
    """The factor model beside the other figures: its sentences and tables; index closes that cannot be read are said and the rest stays."""
    import numpy as np
    import factor_view
    bars = {n: stock_bars(returns=list(np.random.default_rng(n).normal(0, 0.01, 200))) for n in range(2)}
    index = pd.to_datetime(bars[0].index).tz_localize(None).normalize()
    styles = pd.DataFrame(np.random.default_rng(9).normal(0, 1, (len(index), 6)), index=index, columns=list(factor_view.STYLES))
    seen = {}
    monkeypatch.setattr(factor_view, "read", lambda repo, since: styles)
    monkeypatch.setattr("production_repository.ProductionRepository", lambda *a, **k: None)
    out = run_page(monkeypatch, loader=lambda k: bars[seen.setdefault(k, len(seen)) % 2])
    pick_two(out)
    text = " ".join(m.value for m in out.markdown)
    assert not out.exception and "stocks' own news" in text and any("What moves this portfolio" in x.value for x in out.subheader) and any("A factor model on" in c.value for c in out.caption)
    monkeypatch.setattr(factor_view, "read", lambda repo, since: (_ for _ in ()).throw(RuntimeError("postgres://secret")))
    seen.clear()
    out = run_page(monkeypatch, loader=lambda k: bars[seen.setdefault(k, len(seen)) % 2])
    pick_two(out)
    said = " ".join(i.value for i in out.info)
    assert not out.exception and "could not be read (RuntimeError)" in said and "secret" not in said and any(m.label == "Volatility (annual)" for m in out.metric)


def test_the_worst_falls_stand_each_on_its_own():
    """Two falls that came back and one that is still open: -10% on the first day, -20% over two days by one stock, -5% at the end."""
    a = [-0.10, 0.12, -0.20, 0.0, 0.30, -0.05]
    frame = pd.DataFrame({"A": [2 * x for x in a], "B": 0.0}, index=pd.bdate_range("2026-01-01", periods=6))
    out = rv.worst_falls(frame, {"A": 500.0, "B": 500.0})
    assert [round(f["depth_pct"], 6) for f in out["falls"]] == [20.0, 10.0, 5.0] and out["count"] == 3
    deep, first, last = out["falls"]
    assert first["top"] is None and first["lowest"] == frame.index[0].date() and first["back"] == frame.index[1].date() and first["sessions_to_back"] == 2
    assert deep["top"] == frame.index[1].date() and deep["lowest"] == frame.index[2].date() and deep["back"] == frame.index[4].date() and deep["stock"] == "A" and deep["stock_points"] == pytest.approx(20.0)
    assert last["back"] is None and last["sessions_to_back"] is None
    assert out["below_top_pct"] == pytest.approx(4 / 6 * 100) and out["cdar95_pct"] == pytest.approx(20.0)
    assert rv.portfolio_risk(frame, {"A": 500.0, "B": 500.0})["max_drawdown_pct"] == pytest.approx(deep["depth_pct"])


def test_a_portfolio_that_only_rises_has_no_fall_and_the_mean_takes_part_of_a_day():
    """Ten sessions: 5% of them is half a day. Forty: two whole days."""
    up = pd.DataFrame({"A": [0.01] * 10}, index=pd.bdate_range("2026-01-01", periods=10))
    out = rv.worst_falls(up, {"A": 1.0})
    assert out["falls"] == [] and out["cdar95_pct"] == out["below_top_pct"] == 0.0
    forty = pd.DataFrame({"A": [-0.10, 1 / 0.9 - 1, -0.06, 1 / 0.94 - 1] + [0.0] * 36}, index=pd.bdate_range("2026-01-01", periods=40))
    assert rv.worst_falls(forty, {"A": 1.0})["cdar95_pct"] == pytest.approx(8.0)
    with pytest.raises(ValueError, match="exactly the stocks"):
        rv.worst_falls(up, {"B": 1.0})


def test_the_portfolio_tab_shows_the_worst_falls(monkeypatch):
    """The table stands under the figures, in rupees of today's amounts."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    pick_two(out)
    falls = next(d.value for d in out.dataframe if "back at the top" in d.value.columns)
    assert not out.exception and 1 <= len(falls) <= 5 and falls["in rupees"].str.startswith("₹").all() and any("deepest" in m.label for m in out.metric)


def test_gold_and_bonds_can_stand_in_a_portfolio(monkeypatch):
    """A share and the gold fund: read by the fund's own code, in the stress table like the rest, and in the other calculators only shares."""
    asked = []

    def load(key):
        """Remembers what was read."""
        asked.append(key)
        return stock_bars()
    out = run_page(monkeypatch, loader=load)
    picks = next(m for m in out.multiselect if m.label == "Stocks")
    assert picks.options[0] == "Gold (Nippon India ETF): GOLDBEES" and not any("GOLDBEES" in o for box in out.selectbox for o in box.options)
    share = next(o for o in picks.options if not o.endswith(("BEES", "MON100")))
    picks.set_value([share.split(":")[0], "GOLDBEES"]).run()
    next(b for b in out.button if b.label.startswith("Read daily closes")).click().run()
    assert not out.exception and "NSE_EQ|INF204KB17I5" in asked and any("scenarios" in e.value or "scenario" in e.value for e in [*out.warning, *out.success, *out.info])


def test_a_fund_is_not_hit_by_a_crash_of_sectors_or_a_gap_of_one_company():
    """Bonds without a beta lose nothing in any scenario; a gold fund only its beta's part; the share as before."""
    import risk_lab
    book = lambda beta: risk_lab.stress_table({"F": beta}, {"F": "Fund"}, {"F": 100_000.0}, 5.0, ["F"]).set_index("scenario")["change_inr"]
    assert (book(0.0) == 0.0).all()
    gold = book(0.1)
    assert gold["Market falls 20%"] == pytest.approx(-2_000) and gold["Every stock gaps down 10%"] == 0.0 and gold["Market falls 3% and every sector 15% more"] == pytest.approx(-300)
    both = risk_lab.stress_table({"A": 1.0, "F": 0.0}, {"A": "X", "F": "Fund"}, {"A": 100_000.0, "F": 100_000.0}, 5.0, ["F"]).set_index("scenario")["change_inr"]
    assert both["Every stock gaps down 10%"] == pytest.approx(-10_000) and both["Market falls 3% and every sector 15% more"] == pytest.approx(-18_000)

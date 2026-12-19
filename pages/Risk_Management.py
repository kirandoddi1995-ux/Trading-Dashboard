"""Risk management page: position size from a stop, open-risk heat, and portfolio volatility / VaR / drawdown for chosen holdings.
Calculators only: nothing here places an order, reads an account or scores a stock. Every number comes from what is typed or from daily closes read from Upstox on request.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Risk management")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import nse_industry  # noqa: E402
import risk_view as rv  # noqa: E402
import scan_guard as guard  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
HISTORY_DAYS = 900                      # about 3.5 years of sessions for the volatility, VaR and drawdown
MAX_STOCKS = 15
STALE_DAYS = 10


def _token() -> str:
    """The app's server-side Upstox token (same order as app.py); never shown or put in a widget."""
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        value = os.environ.get(name)
        if not value:
            try:
                value = st.secrets.get(name, "")
            except Exception:
                value = ""
        if value:
            return str(value)
    return ""


@st.cache_data(ttl=900, show_spinner=False)
def _bars(key: str, today_iso: str, _token_value: str) -> pd.DataFrame:
    """One instrument's daily bars (High / Low / Close), kept for 15 minutes (the token is left out of the cache key)."""
    import momentum_paper as paper
    return guard.guarded(paper.upstox_loader(_token_value, today=dt.date.fromisoformat(today_iso), days=HISTORY_DAYS, attempts=1), key)


def _ready(token: str, now: dt.datetime) -> bool:
    """True when prices may be read now; otherwise says why on the page (no token, or the live scan holds the shared Upstox quota)."""
    if not token:
        st.warning("The Upstox token is not configured on the server: prices are unavailable.")
        return False
    if guard.blocked(now):
        st.info("The live scan (10:07 / 14:37 IST) shares the Upstox quota, so prices are not read from 15 minutes before it starts until it ends: try again after it.")
        return False
    return True


members = nse_industry.members()
token = _token()
now = dt.datetime.now(IST)
today = now.date().isoformat()
names = {s: f"{s}: {row['name']}" for s, row in sorted(members.items())}

st.title("Risk management (calculators)")
st.caption("Arithmetic on the numbers you enter and on the closes you choose to read. No orders, no account access, no signal. Limits such as 1% risk or 6% heat are common conventions, not validated rules.")
sizing, openrisk, portfolio = st.tabs(["Position size", "Open risk (heat)", "Portfolio risk"])

with sizing:
    c1, c2, c3 = st.columns(3)
    capital = c1.number_input("Capital (INR)", min_value=1.0, value=1_000_000.0, step=50_000.0, key="size_capital")
    risk_pct = c2.number_input("Risk per trade (% of capital)", min_value=0.01, max_value=100.0, value=1.0, step=0.25, key="size_risk")
    cap_pct = c3.number_input("Largest position (% of capital)", min_value=0.1, max_value=100.0, value=20.0, step=1.0, key="size_cap")
    d1, d2, d3, d4 = st.columns(4)
    direction = d1.radio("Direction", ["long", "short"], horizontal=True, key="size_dir")
    entry = d2.number_input("Entry price", min_value=0.01, value=100.0, step=1.0, key="size_entry")
    reward = d3.number_input("Target = this many times the risk", min_value=0.1, value=2.0, step=0.25, key="size_reward")
    lot = d4.number_input("Lot size (1 for cash equity)", min_value=1, value=1, step=1, key="size_lot")
    e1, e2 = st.columns(2)
    cost = e1.number_input("Cost per unit on top of the stop distance (INR)", min_value=0.0, value=0.0, step=0.1, key="size_cost")
    gap = e2.number_input("Gap allowance (% added to the stop distance)", min_value=0.0, value=0.0, step=0.5, key="size_gap")
    mode = st.radio("Stop", ["Type it", "ATR from daily bars"], horizontal=True, key="size_mode")
    stop = None
    if mode == "Type it":
        stop = st.number_input("Stop price", min_value=0.01, value=95.0 if direction == "long" else 105.0, step=1.0, key="size_stop")
    else:
        symbol = st.selectbox("Stock for the ATR", list(names), format_func=names.get, key="atr_symbol")
        multiple = st.number_input("ATR multiple", min_value=0.1, value=1.5, step=0.25, key="atr_multiple")
        if st.button("Read daily bars and set the stop") and _ready(token, now):
            try:
                bars = _bars("NSE_EQ|" + members[symbol]["isin"], today, token)
                found = rv.atr_stop(bars, float(entry), direction, float(multiple))
                st.session_state["atr_stop"] = (symbol, float(entry), direction, float(multiple), found["atr"], found["stop"], pd.Timestamp(bars.index[-1]).date().isoformat())
            except guard.ScanWindowOpen:
                st.info("The live scan is about to start or running, so the read was stopped. Try again after it ends.")
            except PermissionError:
                st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            except ValueError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Daily bars could not be read for {symbol} ({type(exc).__name__}).")
        held = st.session_state.get("atr_stop")
        if held and held[:4] == (symbol, float(entry), direction, float(multiple)):
            stop = held[5]
            st.caption(f"ATR 14 = {held[4]:.2f} from bars to {held[6]}, so the stop is {stop:.2f}.")
            if (dt.date.fromisoformat(today) - dt.date.fromisoformat(held[6])).days > STALE_DAYS:
                st.warning(f"The last bar is from {held[6]}: the stock may be suspended, so this ATR and stop are stale.")
        else:
            st.info("Read the bars to set the stop (it resets when the stock, entry, direction or ATR multiple changes).")
    if stop is not None:
        try:
            r = rv.size_trade(capital, risk_pct, cap_pct, float(entry), float(stop), float(reward), direction, float(cost), float(gap), int(lot))
        except ValueError as exc:
            st.error(str(exc))
        else:
            if r["ok"]:
                st.success(f"Size the trade at {r['qty']:,} lot(s): inside the risk budget and the position limit.")
            else:
                st.warning(r["message"])
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Quantity (lots)", f"{r['qty']:,}", f"limited by the {r['binding']}", delta_color="off")
            m2.metric("Rupees at risk", f"{r['rupees_at_risk']:,.0f}", f"{r['risk_pct_of_capital']:.2f}% of capital", delta_color="off")
            m3.metric("Position value", f"{r['position_value']:,.0f}", f"{r['position_pct_of_capital']:.1f}% of capital", delta_color="off")
            m4.metric("Target", f"{r['target']:,.2f}", f"reward : risk {r['risk_reward']:.2f}", delta_color="off")
            st.caption(f"With a {r['risk_reward']:.1f} reward-to-risk, a strategy breaks even at a {r['breakeven_win_rate_pct']:.0f}% win rate before costs. Quantity is the smaller of what the risk budget and the position limit allow.")

with openrisk:
    st.write("List the open trades: the rupees each puts at risk are the distance to its stop times the quantity.")
    heat_capital = st.number_input("Capital (INR)", min_value=1.0, value=1_000_000.0, step=50_000.0, key="heat_capital")
    blank = pd.DataFrame({"symbol": pd.Series(dtype="object"), "entry": pd.Series(dtype="float64"), "stop": pd.Series(dtype="float64"), "qty": pd.Series(dtype="float64")})
    book = st.data_editor(blank, num_rows="dynamic", width="stretch", key="heat_book")
    if book.empty:
        st.info("Add a row for each open trade.")
    else:
        try:
            h = rv.heat(book, float(heat_capital))
        except ValueError as exc:
            st.error(str(exc))
        else:
            k1, k2, k3 = st.columns(3)
            k1.metric("Rupees at risk", f"{h['total_at_risk']:,.0f}")
            k2.metric("Heat (% of capital)", f"{h['heat_pct']:.2f}%")
            k3.metric("Capital in positions", f"{h['value_pct_of_capital']:.0f}%")
            if h["above_rule_of_thumb"]:
                st.warning(f"Open risk is above {rv.HEAT_RULE_OF_THUMB:.0f}% of capital, the ceiling many risk guides use (a convention, not a validated limit).")
            st.dataframe(h["table"].round(0), hide_index=True, width="stretch")

with portfolio:
    st.write(f"Pick 1 to {MAX_STOCKS} stocks and what you hold in each (INR). Daily closes are read from Upstox when you press the button, and the portfolio is treated as long-only with these weights held fixed.")
    picks = st.multiselect("Stocks", list(names), format_func=names.get, max_selections=MAX_STOCKS)
    amounts = {s: st.number_input(f"Value held in {s} (INR)", min_value=1.0, value=100_000.0, step=10_000.0, key=f"value_{s}") for s in picks}
    if picks and st.button(f"Read daily closes for {len(picks)} stock(s) and compute") and _ready(token, now):
        closes, failed, denied, stopped = {}, [], False, False
        for s in picks:
            try:
                series = pd.to_numeric(_bars("NSE_EQ|" + members[s]["isin"], today, token)["Close"], errors="coerce").dropna()     # the scan guard runs inside, before every attempt
                if series.empty:
                    failed.append(f"{s} (no closes returned)")
                else:
                    closes[s] = series
            except guard.ScanWindowOpen:
                stopped = True
                break
            except PermissionError:
                denied = True
                break
            except Exception as exc:
                failed.append(f"{s} ({type(exc).__name__})")
        if denied:
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
        elif stopped:
            st.info("The live scan started while prices were being read, so the read was stopped and nothing was computed. Try again after it ends.")
        else:
            if failed:
                st.warning("Left out because their closes could not be read: " + ", ".join(failed) + ".")
            old = [s for s, c in closes.items() if (dt.date.fromisoformat(today) - pd.Timestamp(c.index[-1]).date()).days > STALE_DAYS] if closes else []
            if old:
                st.warning("Stale last bar (may be suspended): " + ", ".join(old) + ".")
            try:
                rets = rv.returns_frame(closes)
                out = rv.portfolio_risk(rets, {s: amounts[s] for s in rets.columns})
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.caption(f"{out['sessions']} common sessions to {rets.index[-1].date()}.")
                p1, p2, p3, p4 = st.columns(4)
                p1.metric("Volatility (annual)", f"{out['vol_annual_pct']:.1f}%")
                p2.metric("1-day VaR 95 / 99", f"{out['var95_pct']:.2f}% / {out['var99_pct']:.2f}%")
                p3.metric("1-day shortfall 95 / 99", f"{out['es95_pct']:.2f}% / {out['es99_pct']:.2f}%")
                p4.metric("Max drawdown (now)", f"{out['max_drawdown_pct']:.1f}% ({out['current_drawdown_pct']:.1f}%)")
                st.dataframe(pd.DataFrame({"weight_pct": out["weights"], "stock_vol_annual_pct": out["stock_vol_annual_pct"], "variance_share_pct": out["variance_share_pct"]}).round(1), width="stretch")
                st.caption(f"Diversification ratio {out['diversification_ratio']:.2f} (1 = no benefit from holding several). VaR is the loss the worst 5% (or 1%) of the stored days equalled or exceeded; "
                           "shortfall is the average of those days. They come from this history only and say nothing about a day worse than any in it.")
                pairs = rv.correlation_pairs(out["correlation"])
                if pairs:
                    st.warning("Highly correlated pairs (0.8 or more): " + "; ".join(f"{a}-{b} {c:.2f}" for a, b, c in pairs) + ".")
                st.dataframe(out["correlation"].round(2), width="stretch")

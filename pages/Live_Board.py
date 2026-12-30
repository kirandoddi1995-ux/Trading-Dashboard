"""Live board: every F&O stock on one line (price, the day's range, gap, trading, RSI, pivots, labels), and where the money seems to go.
Research display only: no orders, no Buy label, nothing here is a validated signal.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything.
The database is read through the app's restricted runtime role in READ ONLY transactions; the Upstox token stays on the server and is never shown."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Live board", page_icon=":material/view_list:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import os  # noqa: E402

import app_menu  # noqa: E402
import board  # noqa: E402
import board_view  # noqa: E402
import money_river  # noqa: E402
import page_stocks  # noqa: E402

ALL = "All sectors"


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        value = os.environ.get(name)
        if not value:
            try:
                value = st.secrets.get(name, "")
            except Exception:
                value = ""
        if value:
            return str(value)
    return ""


token, url = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"), _secret("DATABASE_URL")
st.title("Live board")
st.caption("Every stock with futures and options, read again each minute. It says what has happened, not what comes next: no rule here has passed a test.")
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server.")
    st.stop()

@st.fragment(run_every=60)
def _board() -> None:
    """The board, read again each minute; the choices stay."""
    found = board_view.load(url, token, dt.datetime.now(board_view.IST))
    if "error" in found:
        st.error(found["error"])
        return
    table = found["fo"]
    if found["note"]:
        st.warning(found["note"])
    if table.empty:
        st.info("No stock has a price for this session yet: this fills from 9:15 IST.")
        return
    view = st.segmented_control("View", ["Prices", "Levels and labels", "Where the money goes"], default="Prices", key="board_view", label_visibility="collapsed", width="stretch") or "Prices"
    up, down = int((table["change"] > 0).sum()), int((table["change"] < 0).sum())
    st.markdown(f"**{len(table)}** stocks: :green[▲ {up} up], :red[▼ {down} down]. {found['when']}")
    if view == "Where the money goes":
        moving = st.toggle("Moving dots", value=True, key="board_moving")
        st.html(money_river.picture(board.shares(table), moving))
        st.caption(f"The {money_river.SECTORS} strongest sectors on each side, each with the stocks that carry it most. The wider the band, the more money. Every sector stands below.")
        st.html(board.money_picture(board.money(table)))
        how = (f"For every minute up to {(555 + found['until']) // 60}:{(555 + found['until']) % 60:02d} it takes the rupees traded and asks where the minute closed: at its high all of it counts as buying, at its low as selling, in the middle as nothing."
               if board.by_minute(table) else "For each stock it takes the rupees traded today and asks where the price stands: at the day's high all of it counts as buying, at the low as selling, in the middle as nothing.")
        st.caption(f"A rough estimate, not a count: every share that was bought was also sold by somebody. {how} It says who had the upper hand so far; whether that goes on has not been tested here.")
        return
    marked = board.labels(table)
    where, how, name = st.columns([2, 2, 2])
    sector = where.selectbox("Sector", [ALL, *sorted(table["sector"].unique())], key="board_sector")
    by = how.selectbox("Order", list(board.ORDERS), key="board_order")
    typed = name.text_input("Name", placeholder="Letters of the name", key="board_name")
    wanted = st.pills("Labels", list(marked), selection_mode="multi", format_func=lambda x: f"{x} ({int(marked[x].sum())})", key="board_labels", help="Several together: only stocks that carry all of them.")
    keep = table["stock"].str.contains(typed.strip().upper(), regex=False) & ((table["sector"] == sector) | (sector == ALL))
    for label in wanted or ():
        keep &= marked[label]
    shown = board.order(table[keep], by)
    if wanted:
        st.caption(" ".join(board.LABELS[label][0] for label in wanted))
    if shown.empty:
        st.info("No stock fits these choices.")
        return
    st.html(board.prices(shown) if view == "Prices" else board.levels(shown))
    if view == "Prices":
        st.caption(f"{len(shown)} shown. 'Gap filled?': whether the price came back to the last close after a jump at the open; blank under {board.GAP}%. 'Traded' 2.0× = twice as busy as usual for this time of day, measured against the middle F&O stock. "
                   "RSI day is the 14-day one with today's price as its last day; above 70 the stock rose fast, under 30 it fell fast. The RSI of 15 minutes and of 1 hour need some days of stored prices first: they appear by themselves.")
    else:
        st.caption(f"{len(shown)} shown. Pivot, R1, R2 (above) and S1, S2 (below) are worked out from the high, low and close of the session before; many traders watch them, none has passed a test here.")
    if found["left_out"]:
        st.caption("Left out: " + "; ".join(f"{why}: {', '.join(stocks)}" for why, stocks in found["left_out"].items()) + ".")


_board()

names = sorted({*page_stocks.members(url)})
opened, chart, company = st.columns([4, 1, 1], vertical_alignment="bottom")
chosen = opened.selectbox("Look at one stock", names, index=None, placeholder="Choose a stock", key="board_stock")
if chart.button("Chart", icon=":material/show_chart:", disabled=chosen is None, width="stretch"):
    app_menu.go(st, "pages/Technical_Analysis.py", chart_stock=chosen)
if company.button("Company", icon=":material/domain:", disabled=chosen is None, width="stretch"):
    app_menu.go(st, app_menu.COMPANIES, company_stock=chosen, fundamentals_tab="One company")

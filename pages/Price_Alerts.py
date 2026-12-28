"""Price alerts: the owner types a price, the watching job (main: price_alerts.py) sends a Telegram message when the stock reaches it. This page only keeps the list."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Phone alerts", page_icon=":material/notifications:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import app_menu  # noqa: E402
import equity_positions as journal  # noqa: E402
import intraday_view as live  # noqa: E402
import page_stocks  # noqa: E402
import scan_guard as guard  # noqa: E402
import stock_ranges  # noqa: E402
import touch_chance as touch  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("price_alerts_page")
IST = page_stocks.IST
INDICES = {"NIFTY": ("NIFTY 50 (index)", "NSE_INDEX|Nifty 50"), "BANKNIFTY": ("BANKNIFTY (index)", "NSE_INDEX|Nifty Bank")}


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        try:
            if value := os.environ.get(name) or st.secrets.get(name, ""):
                return str(value)
        except Exception:
            LOGGER.debug("no secrets file")
    return ""


url, token = _secret("DATABASE_URL"), _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
members = page_stocks.members(url)
keys = {s: key for s, (_, key) in INDICES.items()} | {s: "NSE_EQ|" + row["isin"] for s, row in members.items()}
names = {s: name for s, (name, _) in INDICES.items()} | {s: f"{s}: {row['name']}" for s, row in members.items()}


@st.cache_data(ttl=60, show_spinner=False)
def _prices(wanted: tuple, _token_value: str) -> dict:
    """{stock: last price}, kept a minute; raises in plain words, so a failure is not kept."""
    found = live.fetch(_token_value, {s: keys[s] for s in wanted})
    if "error" in found:
        raise ValueError(f"The price could not be read ({found['error']})")
    return {s: float(q["last_price"]) for s, q in found["quotes"].items() if isinstance(q.get("last_price"), (int, float)) and q["last_price"] > 0}


def _read_prices(wanted: list) -> dict:
    """The prices now, or {} with the reason said."""
    if not wanted:
        return {}
    if not token:
        st.warning("No Upstox token on this server: there is no price, so no new alert can be set.")
    elif guard.blocked(dt.datetime.now(IST)):
        st.info("The live scan uses Upstox now: prices come again when it has ended.")
    else:
        try:
            return _prices(tuple(sorted(wanted)), token)
        except ValueError as exc:
            st.warning(str(exc) + ".")
    return {}


def _book() -> tuple:
    """(the owner's journal, his id)."""
    if not url.startswith(("postgresql://", "postgres://")):
        raise journal.PositionError("The database is not configured on this server, so no alert can be kept")
    return journal.PositionRepository(ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)), journal.owner_of(st.secrets.get("positions", {}).get("owner_key"))


def _chance(stock: str, last: float, level: float) -> str:
    """How often such a price is touched within a week, in the tested table; nothing when no range is stored."""
    try:
        repo = _book()[0].repository
        repo.ensure_schema()
        with repo.connect() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            found = stock_ranges.one(conn, stock)
        share = touch.chance(found, touch.WEEK, last, level) if found else None
    except Exception as exc:
        LOGGER.warning("no chance of a touch (%s)", type(exc).__name__)
        return ""
    return "" if share is None else f" Of 100 such cases, a price that far away was touched within one week in {touch.in_words(share)}. That says how often, not whether this one will be."


st.title("Phone alerts")
st.caption("Type a price; when the stock reaches it, a message comes to your phone (Telegram). It is watched once a minute from 9:15 to 15:30 on trading days; a new alert is picked up within about 15 minutes. "
           "Each alert speaks once. It buys and sells nothing: it is no stop-loss order. If the app or Telegram fails, no message comes, so put a real stop with your broker where money is at risk.")
try:
    book, owner = _book()
    stored = book.alerts(owner)
except Exception as exc:
    if not isinstance(exc, journal.PositionError):
        LOGGER.exception("alerts not read")
    st.error(str(exc) if isinstance(exc, journal.PositionError) else f"Your alerts could not be read ({type(exc).__name__}). See the server log.")
    st.stop()

if done := st.session_state.pop("alert_done", None):
    st.success(done)
app_menu.arrive(st, "alert_stock", list(names))
stock = st.selectbox("Stock", list(names), index=None, format_func=names.get, placeholder="Type a name, for example Tata Steel", key="alert_stock")
if stock and (last := _read_prices([stock]).get(stock)):
    st.markdown(f"**{stock}** is at **₹{last:,.2f}** now.")
    level = st.number_input("Tell me when it reaches (₹)", min_value=0.05, value=None, step=0.05, format="%.2f", key=f"alert_level_{stock}", placeholder="A higher or a lower price")
    if level:
        st.caption(f"That is {(level / last - 1) * 100:+.1f}% from now: a message when it is at ₹{level:,.2f} or {'higher' if level > last else 'lower'}." + ("" if stock in INDICES else _chance(stock, last, level)))
        if st.button("Set this alert", type="primary", key="alert_set"):
            try:
                added = book.add_alert(owner, stock, level=round(level, 2), last=round(last, 2))
                st.session_state["alert_done"] = f"{stock} at ₹{level:,.2f}: " + ("the alert is set." if added else "that alert waits already.")
                st.rerun()
            except journal.PositionError as exc:
                st.error(str(exc) + ".")
            except Exception as exc:
                LOGGER.exception("alert not kept")
                st.error(f"The alert could not be kept ({type(exc).__name__}). See the server log.")

waiting, told = [a for a in stored if a["told_at"] is None], [a for a in stored if a["told_at"] is not None]
st.subheader(f"Waiting ({len(waiting)})")
if not waiting:
    st.info("No alert waits.")
now = _read_prices(sorted({a["ticker"] for a in waiting if a["ticker"] in keys})) if waiting else {}
for a in waiting:
    left, right = st.columns([5, 1], vertical_alignment="center")
    level, last = float(a["level"]), now.get(a["ticker"])
    left.markdown(f"**{a['ticker']}** at ₹{level:,.2f} or {'higher' if a['above'] else 'lower'}" + (f" · now ₹{last:,.2f}, {(level / last - 1) * 100:+.1f}% to go" if last else ""))
    if right.button("Remove", key=f"alert_off_{a['alert_id']}"):
        try:
            book.remove_alert(owner, a["alert_id"])
            st.session_state["alert_done"] = f"The alert for {a['ticker']} is removed."
            st.rerun()
        except Exception as exc:
            LOGGER.exception("alert not removed")
            st.error(f"It could not be removed ({type(exc).__name__}). See the server log.")
if told:
    st.subheader("Told")
    st.dataframe(pd.DataFrame([{"stock": a["ticker"], "asked for, ₹": float(a["level"]), "price then, ₹": float(a["told_price"]), "told": a["told_at"].astimezone(IST).strftime("%d %b, %H:%M")} for a in told]), hide_index=True, width="stretch")

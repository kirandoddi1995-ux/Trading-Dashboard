"""Market Home: one screen with a live index strip and a tab per segment (Today, Swing, Long term, others).
Research display only: no orders, no Buy label, nothing here is a validated signal. Every table says what its source is.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything.
The database is read through the app's restricted runtime role in READ ONLY transactions; the Upstox token stays on the server and is never shown."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Market Home")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import fundamentals_view as fv  # noqa: E402
import market_home as mh  # noqa: E402
import momentum_paper as paper  # noqa: E402
import nse_industry  # noqa: E402
import swing_setups as setups  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("market_home_page")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
HISTORY_DAYS = 450
UNVALIDATED = "Candidate, unvalidated: no pre-registered result supports these yet."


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


@st.cache_resource(show_spinner=False)
def _repository(url: str) -> ProductionRepository:
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=300, max_entries=8, show_spinner=False)
def _strip(_token_value: str, bucket: int) -> dict:
    """The index strip, one read per `bucket` for every viewer (the token is left out of the cache key)."""
    return mh.fetch_index_strip(_token_value)


@st.cache_data(ttl=300, show_spinner=False)
def _candidates(_repo: ProductionRepository, identity: str) -> tuple:
    return mh.read_candidates(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _filings(_repo: ProductionRepository, identity: str) -> list:
    return fv.read_filings(_repo)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _scan(today_iso: str, _token_value: str) -> dict:
    """The swing radar for one day, cached six hours (same scan as the Swing Radar page)."""
    today = dt.date.fromisoformat(today_iso)
    load = paper.upstox_loader(_token_value, today=today, days=HISTORY_DAYS)
    last = paper.nifty_sessions(load, today)[-1]
    result = setups.radar(nse_industry.members(), load, last)
    result["as_of"] = str(last.date())
    return result


token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
url = _secret("DATABASE_URL")
db_ok = url.startswith(("postgresql://", "postgres://"))
identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16] if db_ok else ""

st.title("Market Home (research)")
st.caption("Live index prices on top; one tab per segment below. Nothing here places an order or is advice.")


@st.fragment(run_every=5)
def _live_strip() -> None:
    """Re-runs alone every 5 seconds; the tabs below do not reload."""
    if not token:
        st.warning("No Upstox token on this server: live prices are unavailable.")
        return
    now = dt.datetime.now(IST)
    # a read every 4 seconds in the NSE session, every 5 minutes outside it: an open page never polls Upstox all night
    data = _strip(token, int(now.timestamp() // (4 if fv.in_nse_session(now) else 300)))
    if "error" in data:
        msg = {"AUTH_REQUIRED": "Upstox rejected the token: renew it. Prices below are not live."}.get(data["error"], f"Prices could not be read ({data['error']}).")
        st.error(msg)
        return
    stale = mh.is_stale(data["read_at"])
    cols = st.columns(len(mh.INDEX_KEYS))
    for col, (label, q) in zip(cols, data["quotes"].items()):
        if "unavailable" in q:
            col.metric(label, "n/a")
        else:
            col.metric(label, f"{q['last']:,.2f}", None if q["change_pct"] is None else f"{q['change_pct']:+.2f}%")
    when = dt.datetime.fromtimestamp(data["read_at"], IST).strftime("%H:%M:%S")
    st.caption(f"Read at {when} IST" + (" (STALE: more than 30 seconds old)" if stale else "") + ". Outside market hours these are the last traded prices.")


_live_strip()

today_tab, swing_tab, long_tab, other_tab = st.tabs(["Today", "Swing (days)", "Long term", "Options / Futures / Funds / Indices"])

with today_tab:
    st.caption("Top 5 from the scanner's latest stored Stage-2 run, ordered by the engine's own score (setup strength). " + UNVALIDATED)
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        try:
            rows, dropped, scan_date = _candidates(_repository(url), identity)
        except Exception as exc:
            LOGGER.exception("candidate read failed")
            st.error(f"Stored candidates could not be read ({type(exc).__name__}). See the server log.")
            rows, dropped, scan_date = [], 0, None
        if not rows:
            st.info("No Stage-2 candidates are stored for the latest scan." if scan_date is None else f"No usable candidates for {scan_date}.")
        else:
            if dt.date.fromisoformat(scan_date) < dt.datetime.now(IST).date() - dt.timedelta(days=4):
                st.warning(f"The latest stored scan is from {scan_date}: the scanner has not run since, so these are old.")
            st.caption(f"Scan date {scan_date}: {len(rows)} candidates" + (f"; {dropped} dropped for unusable levels" if dropped else "") + ".")
            st.dataframe(pd.DataFrame(mh.top_n(rows, 5, by="score")), hide_index=True, use_container_width=True)
            st.caption("'wide stop' means the stop is more than 10% below entry: the position size would have to be small. "
                       "Entry, stop and target are the engine's stored levels.")
            with st.expander("All candidates"):
                st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

with swing_tab:
    st.caption("VCP tightening setups (the market-lab swing setup). " + UNVALIDATED + " Shown nearest its trigger first, not by score.")
    members = nse_industry.members()
    now = dt.datetime.now(IST)
    today = now.date().isoformat()
    if not members:
        st.info("nse_industries.json is not committed yet.")
    elif not token:
        st.warning("No Upstox token: prices are unavailable.")
    elif setups.in_scan_window(now):
        st.info("The live scan is running and shares the Upstox quota: try again after it.")
    elif st.button(f"Scan {len(members)} NIFTY 500 stocks (a few minutes; cached 6 hours)"):
        with st.spinner("Reading daily prices..."):
            try:
                st.session_state["home_swing"] = (today, _scan(today, token))
            except PermissionError:
                st.session_state.pop("home_swing", None)
                st.error("Upstox rejected the token: renew it.")
            except Exception as exc:
                st.session_state.pop("home_swing", None)
                st.error(f"NIFTY's daily prices could not be read or are stale ({type(exc).__name__}): no radar now.")
    kept = st.session_state.get("home_swing")
    result = kept[1] if members and token and kept and kept[0] == today else None
    if result is not None:
        st.caption(f"Prices as of the close of {result['as_of']}.")
        st.subheader(f"Fired at the last close ({len(result['triggered'])})")
        st.dataframe(pd.DataFrame(result["triggered"][:5]), hide_index=True, use_container_width=True)
        st.subheader(f"Forming, nearest its trigger ({len(result['forming'])})")
        st.dataframe(pd.DataFrame(result["forming"][:5]), hide_index=True, use_container_width=True)
        if result["failed"] or result["stale"]:
            st.warning(f"Not scanned: {len(result['failed'])} unreadable, {len(result['stale'])} stale. See the Swing Radar page for the names.")

with long_tab:
    st.caption("A plain filter, not a score or ranking: ROCE 15% or more, debt/equity 0.5 or less, sales and profit both growing, and operating cash flow at least "
               "equal to profit, on the latest filed year. Listed by industry. Financial companies are not filtered. " + UNVALIDATED)
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        try:
            filings = _filings(_repository(url), identity)
            table, _skipped = fv.ratio_table(filings, "consolidated")
        except Exception as exc:
            LOGGER.exception("filings read failed")
            st.error(f"Stored filings could not be read ({type(exc).__name__}). See the server log.")
            table = pd.DataFrame()
        if table.empty:
            st.info("No filings are stored.")
        else:
            passed = mh.quality_filter(table).join(fv.peers(table, nse_industry.members())[["industry"]])
            cols = [c for c in ("industry", "fy_end", "roce", "debt_to_equity", "revenue_growth", "profit_growth", "cash_conversion_cfo_to_profit") if c in passed.columns]
            st.caption(f"{len(passed)} of {len(table)} stocks pass.")
            st.dataframe(passed[cols].sort_values(["industry"], kind="stable", na_position="last").round(2), use_container_width=True)

with other_tab:
    st.caption("These segments need live option chains or fund data that the main Terminal already shows. Top-5 tables for them arrive when each has a stored candidate source.")
    for page, label in (("app.py", "Open the Quant Terminal (Options, Futures, Equities Screener)"), ("pages/Mutual_Fund_Analytics.py", "Mutual funds"),
                        ("pages/Index_Analytics.py", "Indices")):
        try:
            st.page_link(page, label=label)
        except Exception:   # a link that cannot resolve must not break the tab: show the name instead
            st.write(label + " (use the sidebar)")

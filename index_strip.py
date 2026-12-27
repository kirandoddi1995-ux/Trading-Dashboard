"""The live index line, shared by Home and Market today: one read for all pages and viewers."""
from __future__ import annotations

import datetime as dt

import streamlit as st

import fundamentals_view as fv
import market_home as mh

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


@st.cache_resource(show_spinner=False)
def _strip_cache() -> mh.StripCache:
    """The one index-read holder of this server process (it keeps no token)."""
    return mh.StripCache()


def newest(token: str) -> dict:
    """The indices once, from the same shared read."""
    return _strip_cache().get(token, in_session=fv.in_nse_session(dt.datetime.now(IST)))


@st.fragment(run_every=5)
def show(token: str, only: tuple[str, ...] | None = None) -> None:
    """Re-runs alone every 5 seconds; the rest of the page does not reload. `only`: these of the indices."""
    if not token:
        st.warning("No Upstox token on this server: live prices are unavailable.")
        return
    now = dt.datetime.now(IST)
    data = _strip_cache().get(token, in_session=fv.in_nse_session(now))   # at most one Upstox read per 4 s in the NSE session, per 5 min outside it
    if "error" in data:
        msg = {"AUTH_REQUIRED": "Upstox rejected the token: renew it. Prices below are not live."}.get(data["error"], f"Prices could not be read ({data['error']}).")
        st.error(msg)
        return
    stale = fv.in_nse_session(now) and mh.is_stale(data["read_at"])          # when the market is closed the price does not get older
    line = st.container(horizontal=True)          # four in a row, two by two on a phone
    for label, q in data["quotes"].items():
        if only is not None and label not in only:
            continue
        if "unavailable" in q:
            line.metric(label, "n/a", border=True)
        else:
            line.metric(label, f"{q['last']:,.2f}", None if q["change_pct"] is None else f"{q['change_pct']:+.2f}%", border=True)
    when = dt.datetime.fromtimestamp(data["read_at"], IST).strftime("%H:%M:%S")
    st.caption(f"Read at {when} IST" + (" (STALE: more than 30 seconds old)" if stale else "") + ". Outside market hours these are the last traded prices.")

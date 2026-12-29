"""Swing radar: NIFTY 500 stocks whose VCP setup (swing_setups.py) is forming or fired at the last close.
Research display only: no orders, no Buy label, no database. The setup is NOT validated: the pre-registered
replay (SWING_SETUP_PREREG_2026-12-06.md, swing-setup-replay workflow) did not show an edge on 7 Dec 2026.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's
own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Swing radar")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import company_news  # noqa: E402
import momentum_paper as paper  # noqa: E402
import nse_industry  # noqa: E402
import page_stocks  # noqa: E402
import scan_guard as guard  # noqa: E402
import swing_setups as setups  # noqa: E402
from daily_candles import NIFTY_KEY  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
HISTORY_DAYS = 450                       # > 252 sessions for the 52-week high and the 200-day average


def _secret(*names: str) -> str:
    """The first configured server-side value (same order as app.py); never shown or put in a widget."""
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


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _scan(today_iso: str, session_iso: str, stocks: dict, _token_value: str, _url: str) -> dict:
    """The whole radar after one finished session, cached for six hours for these `stocks`, so a new share code or a new close starts a new scan (the token is left out of the cache key)."""
    today = dt.date.fromisoformat(today_iso)
    load = page_stocks.daily([NIFTY_KEY, *(f"NSE_EQ|{row['isin']}" for row in stocks.values())], _token_value, _url, HISTORY_DAYS, today, guarded=False)
    nifty = load(NIFTY_KEY)          # once: its newest session is made from its minutes
    last = paper.nifty_sessions(lambda _: nifty, today)[-1]        # refused (RuntimeError) when NIFTY's bars are stale
    result = setups.radar(stocks, lambda key: load(key).loc[:last], last)          # NIFTY's newest session may be missing when the stocks' is there: all stand at the same close
    result["market_up"] = bool(setups.market_up(nifty.loc[:last]).iloc[-1])
    result["as_of"] = str(last.date())
    return result


@st.cache_data(ttl=900, show_spinner=False)
def _news(symbol: str, company: str, quarter_hour: str) -> dict:
    """One stock's tagged headlines, cached for 15 minutes."""
    import requests
    return company_news.headlines(requests.Session(), company, symbol, dt.datetime.now(dt.timezone.utc))


st.title("Swing radar (research)")
st.caption("VCP tightening break (market-lab's swing setup, pre-registered 6 Dec 2026). NOT validated. Our replay of "
           "7 Dec 2026 over 3,000 days (4,563 entries) did not show an edge: the typical entry ended 1.6% behind the market after costs, 46% ended ahead of it, "
           "and the average rests on a few large winners. Research display only: no orders, no Buy label.")

members = nse_industry.members()
token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
now = dt.datetime.now(IST)
today, session = now.date().isoformat(), page_stocks.last_session(now).isoformat()
if not members:
    st.info("nse_industries.json is not committed yet: run the 'NSE industries' workflow and commit its file.")
elif not token:
    st.warning("The Upstox token is not configured on the server: prices are unavailable.")
elif setups.in_scan_window(now):
    st.info("The live scan is running (10:07 / 14:37 IST) and shares the Upstox quota: try again after it.")
elif st.button(f"Scan {len(members)} NIFTY 500 stocks (about {len(members)} price requests, a few minutes; "
               "cached for 6 hours)"):
    with st.spinner("Reading daily prices..."):
        try:
            # only this button reads prices: a widget rerun shows the kept tables and never starts a scan
            st.session_state["radar"] = ((today, session), _scan(today, session, page_stocks.members(_secret("DATABASE_URL")), token, _secret("DATABASE_URL")))
            if st.session_state["radar"][1]["as_of"] < session and not setups.closed_day(dt.date.fromisoformat(session)):
                _scan.clear()          # the newest session could not be read: the next press tries again
        except PermissionError:
            st.session_state.pop("radar", None)   # a failed scan leaves no older tables behind
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            st.stop()
        except Exception as exc:  # NIFTY unreadable or stale: no setup can be dated, so none is shown
            st.session_state.pop("radar", None)   # a failed scan leaves no older tables behind
            st.error(f"NIFTY's daily prices could not be read or are stale ({guard.reason(exc)}): no radar now.")
            st.stop()
kept = st.session_state.get("radar")
result = kept[1] if members and token and kept and kept[0] == (today, session) else None
if kept and result is None and members and token and not setups.in_scan_window(now):
    st.info(f"Your last scan stood at the close of {kept[1]['as_of']}. Scan again for the newest.")
if result is not None:
    st.caption(f"Prices as of the close of {result['as_of']} (NIFTY's last session).")
    if result["as_of"] < session and not setups.closed_day(dt.date.fromisoformat(session)):
        st.warning(f"The session of {session} could not be read yet: this is the one before. Scan again in a few minutes.")
    st.metric("NIFTY above its 200-day average", "Yes" if result["market_up"] else "No",
              help="The gated variant takes no signal while NIFTY closes below its 200-day average.")
    st.subheader(f"Fired at the last close ({len(result['triggered'])})")
    st.caption("Entry would be the next session's open; stop and 3R target shown from the close.")
    st.dataframe(pd.DataFrame(result["triggered"]), hide_index=True, use_container_width=True)
    st.subheader(f"Forming ({len(result['forming'])}), nearest its trigger first")
    st.caption("Triggers on a close above `trigger` with volume above `volume_needed`. Levels are estimates at "
               "today's ATR.")
    st.dataframe(pd.DataFrame(result["forming"]), hide_index=True, use_container_width=True)
    if result["stale"]:
        st.warning(f"Not scanned, last price not from {result['as_of']} (suspended or stale) for "
                   f"{len(result['stale'])} stocks: " + ", ".join(f"{s} ({d})" for s, d in result["stale"][:20]))
    if result["failed"]:
        st.warning(f"Prices could not be read for {len(result['failed'])} stocks: "
                   + ", ".join(f"{s} ({e})" for s, e in result["failed"][:20]))
    picks = [r["symbol"] for r in result["triggered"] + result["forming"]]
    if picks:
        st.subheader("Headlines: reasons not to enter")
        st.caption("Google News, last 30 days, tagged by keywords (they miss and mislabel some). A results or "
                   "policy headline in the last 3 days is flagged: the price may still be settling. Coming "
                   "results, filings and the last quarter are on the company's own page (Companies and my notes).")
        pick = st.selectbox("Stock", picks)
        news = _news(pick, members[pick]["name"], now.strftime("%Y-%m-%d %H") + str(now.minute // 15))
        if "unavailable" in news:
            st.warning(f"Headlines are unavailable right now ({news['unavailable']}): no flag can be shown.")
        else:
            if news["flags"]:
                st.warning("Flags: " + ", ".join(news["flags"]))
            tone = news.get("sentiment")
            if tone and tone["status"] != "NO_HEADLINES":
                st.caption(f"Headline tone (word-list score, shown only, never a signal): {tone['label']} "
                           f"({tone['score']:+.2f}, {tone['used']} headlines" +
                           (", few headlines" if tone["status"] == "LOW_COVERAGE" else "") + ")")
            st.dataframe(pd.DataFrame(news["items"]), hide_index=True, use_container_width=True)

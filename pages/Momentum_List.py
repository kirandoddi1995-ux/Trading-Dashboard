"""Momentum list page: the PREREG4 list in force and its paper portfolio. Research display only: no orders,
no Buy label; the database gives only a split stock's new share code. The list is shown only while the latest checked review passed its F1 check against
NSE's list (DECISION 4 Dec 2026; PREREG4 v1.2: from NSE's announcement on); the paper portfolio's history stays
visible after that.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's
own gate, before reading anything (a page without it would be open to anyone with the link)."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Momentum list")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import momentum_list as ml  # noqa: E402
import momentum_paper as paper  # noqa: E402
import page_charts  # noqa: E402
import page_stocks  # noqa: E402
import share_codes  # noqa: E402
import trade_cost as costs  # noqa: E402

LOGGER = logging.getLogger("momentum_page")
NOTES = {
    "not_bought": "{symbol} had no price on {date} and was not bought; its share stays in cash.",
    "not_rebalanced": "{symbol} had no price on {date}, so it was kept as it was (not re-weighted).",
    "too_expensive": "{symbol} costs ₹{price:,.0f}, more than its equal share of ₹{share:,.0f} on {date}: "
                     "no shares (raise the capital to include it).",
    "sold_at_old_close": "{symbol} had no price on {date}; it was sold at its last close of {close_date}.",
}


def _confirmation(report: dict, today: dt.date) -> str:
    """How an announcement-based check stands against NSE's own file (PREREG4 v1.2)."""
    if report.get("official", {}).get("basis") != "announcement":
        return ""
    if report.get("f1_confirmed", {}).get("same_list"):
        return f"; confirmed by NSE's file on {report['f1_confirmed']['run']}"
    due = dt.date.fromisoformat(report["cutoff"]) + dt.timedelta(days=ml.F1_WAIT_DAYS)
    return (f"; not yet confirmed by NSE's file (due from {due})" if today >= due
            else f"; NSE's file switches around {due}, then it is confirmed")


def _secret(*names: str) -> str:
    """The first configured server-side value among `names`; never shown or put in a widget."""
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


@st.cache_data(ttl=3600, show_spinner=False)
def _reports(today_iso: str) -> list:
    """The frozen reports committed on main (the live app runs from `release`), cached for an hour."""
    return paper.published_reports(dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=3600, show_spinner=False)
def _bars(key: str, days: int, today_iso: str, session_iso: str, _keys: list, _token_value: str, _url: str) -> pd.DataFrame:
    """One key's daily bars up to the last finished session, cached for an hour (the token is left out of the cache key). `_keys`: all stocks the page asks for, so one request brings the newest session of all."""
    return page_stocks.daily(_keys, _token_value, _url, days, dt.date.fromisoformat(today_iso), guarded=False)(key)


st.title("Momentum list (research)")
st.caption("NSE's Nifty200 Momentum 30 method, rebuilt at each NSE review. Research display only: "
           "no orders, no Buy label. The paper portfolio uses pretend money.")

today = ml._today()
try:
    reports = _reports(today.isoformat())
    reviews = paper.review_events(reports, today)   # inside: a malformed report fails closed too
except Exception as exc:
    LOGGER.warning("momentum page: frozen lists unreadable (%s)", type(exc).__name__)
    st.error(f"The frozen lists on the repository's main branch could not be read or failed a check "
             f"({type(exc).__name__}).")
    st.stop()
for frozen in reports:   # by cut-off: a replaced PASS may now be a FAIL (or the only review)
    if frozen.get("f1_history") or frozen.get("f1_confirmed", {}).get("same_list") is False:
        st.warning(f"The {frozen['cutoff']} review's check was redone on {frozen.get('f1_run')} with a different "
                   "NSE list (the earlier result is kept in its record): the paper portfolio's history from the "
                   "first check on was recomputed.")
if not any(r["report"] for r in reviews):
    reason = (f"the {reviews[-1]['review']} review: {reviews[-1]['reason']}" if reviews
              else f"the first NSE review is {ml.FIRST_REVIEW}")
    st.info("Nothing to show yet: " + reason + ". The list and the paper portfolio appear once a list passes "
            "its check against NSE's own list (at least 24 of 30 the same).")
    st.stop()

latest = next(r for r in reversed(reviews) if r["status"] != "pending")   # a passed review exists
if reviews[-1]["status"] == "pending":
    st.info(f"The {reviews[-1]['review']} review: {reviews[-1]['reason']}. Until then the "
            f"{latest['review']} review stays in force and the paper portfolio keeps what it holds.")
if latest["report"] is None:
    st.warning(f"The {latest['review']} review {latest['reason']}. The list is not shown; the paper portfolio "
               f"holds cash from the first close after {latest['after']}.")
else:
    report = latest["report"]
    f1 = report["variant_A"]["f1"]
    source = " from NSE's announcement" if report.get("official", {}).get("basis") == "announcement" else ""
    st.subheader(f"List of the {report['cutoff']} review")
    st.caption(f"Matches NSE's list on {f1['overlap']} of 30 (pass = 24 or more), checked {latest['checked']}"
               f"{source}{_confirmation(report, today)}. Ranked {report['ranked']} eligible stocks; left out by the "
               f"jump guard: {', '.join(report['jump_guarded']) or 'none'}.")
    rows = pd.DataFrame(report["variant_A"]["rows"][:ml.TOP])
    rows.insert(0, "rank", range(1, len(rows) + 1))
    st.dataframe(rows.rename(columns={"r6": "6-month return", "r12": "12-month return", "sigma": "volatility"})
                 [["rank", "symbol", "score", "6-month return", "12-month return", "volatility"]],
                 hide_index=True, width="stretch")

st.subheader("Paper portfolio (buy at each review, hold)")
c1, c2, c3, c4 = st.columns(4)
capital = c1.number_input("Pretend capital (rupees)", min_value=500_000, max_value=100_000_000,
                          value=int(paper.DEFAULT_CAPITAL), step=100_000)
brokerage = c2.number_input("Brokerage per order (rupees)", min_value=0.0, max_value=100.0,
                            value=paper.DEFAULT_BROKERAGE, step=5.0)
slippage = c3.number_input("Slippage per side (%)", min_value=0.0, max_value=1.0,
                           value=paper.DEFAULT_SLIPPAGE * 100, step=0.01) / 100
dp_charge = c4.number_input("Demat (DP) charge per sell (rupees)", min_value=0.0, max_value=100.0,
                            value=paper.DEFAULT_DP, step=1.0)
token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")          # same order as app.py
if not token:
    st.warning("The Upstox token is not configured on the server: prices are unavailable.")
    st.stop()
days = paper.load_days(today)
needed_from = paper.needed_from(reviews)
frames, failed, codes = {}, None, page_stocks.codes(_secret("DATABASE_URL"))
held = {key: share_codes.key_now(key, symbol, codes) for key, symbol in paper.needed_keys(reviews).items()}          # Bosch, 23 Dec 2026: a split gave it a new code and the old one is refused
url, session = _secret("DATABASE_URL"), page_stocks.last_session(dt.datetime.now(page_stocks.IST)).isoformat()


def read(key: str, more: int = 0) -> pd.DataFrame:
    """One key's bars, `more` days longer when asked."""
    return _bars(key, days + more, today.isoformat(), session, list(held.values()), token, url)


with st.spinner("Loading daily prices..."):
    for key, symbol in paper.needed_keys(reviews).items():   # stop at the first failure: the page fails closed
        try:
            frame = read(held[key])
        except PermissionError:
            LOGGER.warning("momentum page: Upstox rejected the token")
            st.error("Upstox rejected the server's token: prices are unavailable until it is renewed.")
            st.stop()
        except Exception as exc:     # the type only: a provider message could echo request details
            failed = (symbol, type(exc).__name__)
        else:
            closes = frame["Close"].dropna() if "Close" in frame else frame
            if closes.empty:                                   # an empty answer would rewrite history
                failed = (symbol, "no data")
            elif closes.index[0] > pd.Timestamp(needed_from[key]):   # so would a truncated one
                failed = (symbol, f"history starts {closes.index[0].date()}, needed from {needed_from[key]}")
            frames[key] = frame
        if failed:
            LOGGER.warning("momentum page: history for %s failed (%s)", *failed)
            break
if failed:
    st.error(f"Prices could not be loaded for {failed[0]} ({failed[1]}). The paper portfolio needs every "
             "stock's prices; reload the page later. If this stock's ISIN was retired, stored history is needed "
             "(see momentum_paper.py, known limit).")
    st.stop()
try:
    load = lambda key: frames[key] if key in frames else read(key)  # noqa: E731
    result = paper.simulate(reviews, load, paper.nifty_sessions(load, today), capital=float(capital),
                            brokerage=float(brokerage), slippage=float(slippage), dp_charge=float(dp_charge))
except Exception as exc:
    LOGGER.warning("momentum page: paper portfolio failed (%s)", type(exc).__name__)
    st.error(f"The paper portfolio could not be computed ({type(exc).__name__}).")
    st.stop()
if result["status"] != "RUNNING":
    st.info(result["reason"])
    st.stop()
try:   # the comparison line (pre-registered 6 Dec 2026): descriptive only, its failure hides only itself
    longer = lambda key: read(key, paper.REGIME_DAYS)  # noqa: E731
    gated = paper.simulate(reviews, load, paper.nifty_sessions(load, today), capital=float(capital),
                           brokerage=float(brokerage), slippage=float(slippage), dp_charge=float(dp_charge),
                           regime=paper.nifty_regime(longer))
except Exception as exc:
    LOGGER.warning("momentum page: comparison line failed (%s)", type(exc).__name__)
    gated = None

for switch in result["next_switches"]:     # two only when one close settles both (the later review wins)
    target = f"the {switch['list']} list" if switch["list"] else "cash"
    st.info(f"The paper portfolio switches to {target} at the first close after {switch['after']}.")
nav = pd.DataFrame(result["nav"]).set_index("date")
nav.index = pd.to_datetime(nav.index)
if gated is not None:     # NOT_STARTED: it has held cash throughout
    gated_nav = (pd.Series({pd.Timestamp(r["date"]): r["portfolio"] for r in gated["nav"]})
                 if gated["status"] == "RUNNING" else pd.Series(float(capital), index=nav.index))
    nav["gated"] = gated_nav.reindex(nav.index).ffill().fillna(float(capital))
last = nav.iloc[-1]
a, b, c, d = st.columns(4)
a.metric("Value", f"₹{result['value']:,.0f}", f"{result['value'] / capital - 1:+.2%}")
for column, name, label in ((b, "nifty200", "Nifty 200 (same money)"),
                            (c, "official_index", "NSE momentum index (same money)")):
    if pd.notna(last[name]):
        column.metric(label, f"₹{last[name]:,.0f}", f"{last[name] / capital - 1:+.2%}")
    else:
        column.caption(f"{label}: unavailable")
d.metric("Costs paid", f"₹{result['costs']:,.0f}")
st.caption(f"Bought at the close of {result['start_session']}; last price {result['last_session']}; cash "
           f"₹{result['cash']:,.0f}. Buys each new list at the first close after its check against NSE's list "
           "(which can come from NSE's announcement, about three weeks before NSE's index switches) and holds it "
           "until the next one. Price returns (no dividends), like "
           "both benchmarks; before income tax on gains"
           + (f" (sold today, about ₹{(result['value'] - capital) * costs.SHORT_GAIN / 100:,.0f} of this gain would go to it: 20% and 4% cess on shares held up to 12 months)" if result["value"] > capital else "") + ". "
           "The official monthly record (PREREG4 F2) re-weights "
           "every month, so its numbers differ. A share split that changes the ISIN is booked as a sale and a "
           "purchase at the next review (small extra cost). Prices from before a split are shown in today's "
           "shares, so the number of shares bought then is counted in today's shares too.")
if gated is None:
    st.caption("Comparison line unavailable: it could not be computed now (the paper portfolio above is not "
               "affected).")
else:
    st.caption(f"Comparison (pre-registered 6 Dec 2026, not the PREREG4 measure): the same lists held only while "
               f"NIFTY 50 closes above its 200-day average, checked at each switch and each month's first close: "
               f"₹{nav['gated'].iloc[-1]:,.0f} ({nav['gated'].iloc[-1] / capital - 1:+.2%}).")
page_charts.line(st, nav.rename(columns={"portfolio": "Paper portfolio", "nifty200": "Nifty 200",
                                  "official_index": "NSE momentum index",
                                  "gated": "Same lists, only while NIFTY > 200-day average"}), "rupees")
last_trade = max((t["date"] for t in result["trades"]), default="")
for item in result["notes"]:
    if item["date"] >= last_trade:       # the latest trade day's notes; older ones are in the expander below
        st.warning(NOTES[item["kind"]].format(**item))
for flag in result["jumps"]:
    st.warning(f"{flag['symbol']} moved {flag['move']:+.0%} on {flag['date']}: possibly an unadjusted corporate "
               "action, so its paper value may be wrong.")
stale = [p["symbol"] for p in result["positions"] if p["stale"]]
if stale:
    st.warning("No price on the last day for " + ", ".join(stale) + ": valued at their last close.")
st.dataframe(pd.DataFrame(result["positions"]), hide_index=True, width="stretch")
with st.expander("Trades"):
    st.dataframe(pd.DataFrame(result["trades"]), hide_index=True, width="stretch")
if result["notes"]:
    with st.expander("All trade-day notes"):
        for item in result["notes"]:
            st.write(f"{item['date']}: " + NOTES[item["kind"]].format(**item))
with st.expander("Reviews"):
    st.dataframe(pd.DataFrame(result["reviews"]), hide_index=True, width="stretch")

"""The program's live trades: pretend trades made while the market is open, at the waiting orders of that minute (PREREG27, `live_paper.py`). Reads only; no order, no advice."""
import streamlit as st

st.set_page_config(layout="wide", page_title="The program trades live", page_icon=":material/bolt:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import app_menu  # noqa: E402
import careful_model  # noqa: E402
import intraday_view as live  # noqa: E402
import live_paper as lp  # noqa: E402
import live_paper_view as view  # noqa: E402
import page_stocks  # noqa: E402
import paper_models as pm  # noqa: E402
import scan_guard  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("live_trades_page")
IST = page_stocks.IST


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


@st.cache_data(ttl=50, show_spinner=False)
def _stored(day_iso: str, chosen_iso: str, _url: str) -> tuple:
    """(the days with trades, the newest first; the chosen day or else the newest; its {model: trades}; when it was last written; every finished day). `day_iso` is today. Kept for less than a minute."""
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        traded = [tuple(r)[0] for r in conn.execute(view.DAYS_SQL).fetchall()]
        day = next((d for d in traded if d.isoformat() == chosen_iso), traded[0] if traded else None)
        rows = [tuple(r) for r in conn.execute(view.LIVE_SQL, (day,)).fetchall()] if day else []
        days = [tuple(r) for r in conn.execute(pm.PAGE_SQL, (lp.LANE, lp.VERSION)).fetchall()]
    return traded, day, {m: t for m, t, _ in rows}, max((at for _, _, at in rows), default=None), days


@st.cache_data(ttl=55, show_spinner=False)
def _quotes(wanted: tuple, _token: str) -> dict:
    """The order books of the open trades' stocks, at most once a minute for all visitors."""
    now = dt.datetime.now(IST)
    if scan_guard.blocked(now):
        return {"error": scan_guard.SAID}
    scan_guard.note(now)
    return live.fetch(_token, dict(wanted))


st.title("The program trades live")
st.caption("While the market is open the program follows thirteen models and a coin toss on every F&O stock. Each trade is made with pretend money at the real waiting orders of that minute, ₹2,00,000 each, with all taxes and charges. No order is ever sent. "
           "Nothing here is advice: the models have not passed any test.")


@st.fragment(run_every=60)
def _day() -> None:
    """Today's trades, read again each minute."""
    now = dt.datetime.now(IST)
    if not url.startswith(("postgresql://", "postgres://")):
        st.info("The database is not configured: the trades cannot be shown.")
        return
    try:
        traded, day, trades, written, finished = _stored(now.date().isoformat(), str(st.session_state.get("live_day") or ""), url)
    except Exception as exc:
        LOGGER.warning("live trades not read (%s)", type(exc).__name__)
        st.error(f"The trades could not be read ({type(exc).__name__}). It is tried again in a minute.")
        return
    if day is None:
        st.info("No live trade has been made yet. The program begins at 9:15 on trading days; the first trades can come at 9:46.")
        return
    minute, today = lp.minute_of(now), day == now.date()
    if len(traded) > 1:
        st.selectbox("Day", ["", *(d.isoformat() for d in traded)], key="live_day", format_func=lambda d: f"{dt.date.fromisoformat(d):%A %d %B %Y}" if d else "the newest")
    if not today and traded[0] != now.date():
        st.info(f"Today has no trades yet. These are of {day:%A %d %B}.")
    elif not today:
        st.info(f"These are the trades of {day:%A %d %B}.")
    elif minute < lp.LAST_SIGNAL and now - written > dt.timedelta(minutes=12):
        st.warning(f"The program last wrote at {written.astimezone(IST):%H:%M}. It may be starting again; open trades are taken over when it does.")
    else:
        st.success(f"Trading. Last written at {written.astimezone(IST):%H:%M} IST." if minute < lp.OUT else "The day is over: everything was left from 15:10 on.")
    if day < lp.START:
        st.caption("28 December is a trial. It does not count.")
    counts, verdict = view.counted(day, next((stats[0] for d, _, stats in finished if d == day and stats), None))
    if verdict:
        (st.caption if counts else st.warning)(verdict)
    quotes, wanted = {}, sorted({*view.needed(trades), *view.careful(trades.get(careful_model.MODEL), {})[1]})
    if today and wanted and token:
        members = page_stocks.members(url)
        answer = _quotes(tuple((s, f"NSE_EQ|{members[s]['isin']}") for s in wanted if s in members), token)
        if "error" in answer:
            st.warning(f"The prices of the open trades could not be read ({answer['error']}).")
        quotes = answer.get("quotes", {})
    rows = view.standing(trades, quotes)
    st.markdown(view.words(rows, "today" if today else f"on {day:%d %B}"))
    over = not today or minute >= lp.OUT
    if over and (seen := view.observation(rows, next((stats[0].get("market") for d, _, stats in finished if d == day and stats), None))):
        with st.container(border=True):
            st.subheader("What the program saw " + ("today" if today else f"on {day:%d %B}"))
            st.markdown("\n".join(f"- {point}" for point in seen))
            st.caption("This is one day, and on one day some model always wins by luck. Whether anything really works is judged once, after 120 days.")
    elif today and not over:
        st.caption("After 15:10 the program writes here what it saw: how the market moved, which models earned or lost, and what worked.")
    figures = {"result %": st.column_config.NumberColumn(format="%+.2f"), "average result %": st.column_config.NumberColumn(format="%+.2f"), "rupees": st.column_config.NumberColumn(format="localized"), "price in": st.column_config.NumberColumn(format="%.2f"), "price out or now": st.column_config.NumberColumn(format="%.2f")}
    st.subheader("Each model today" if today else f"Each model on {day:%d %B}")
    st.dataframe(view.models(rows).round({"rupees": 0}), hide_index=True, width="stretch", column_config=figures)
    st.caption("After all costs; open trades as if left now. A trade begins a little below zero, because its costs are paid first. Somebody is always first on one day: compare with the coin toss in the last row.")
    st.subheader("Each trade, the newest first")
    if rows.empty:
        st.info("None yet.")
    else:
        only = st.selectbox("Show", ["all models", *view.models(rows).query("trades > 0")["model"]], key="live_model")
        shown = rows if only == "all models" else rows[rows["model"] == only]
        st.dataframe(shown.drop(columns=view.HIDDEN).round({"price out or now": 2, "rupees": 0}), hide_index=True, width="stretch", column_config=figures)
    st.subheader("The careful model")
    st.write("Six guards in one pretend account of ₹10,00,000: a break of the first 15 minutes that the next candle and the sector confirm, a stop made from how far this stock usually moves, costs that are small beside that, 0.25% of the account at risk in a trade, at most four trades at once, and an end for the day after a loss of 0.75%.")
    if careful_model.MODEL not in trades:
        st.caption("It was not running on this day. It begins on 4 January 2027 as a trial and is counted from 5 January.")
    else:
        table, _, made = view.careful(trades[careful_model.MODEL], quotes)
        if table.empty:
            st.info("No trade: nothing passed all six guards. That is normal, it is meant to trade seldom.")
        else:
            st.markdown(f"**{len(table)}** trades. The finished ones made **{made:+.2f}%** of the account ({'-' if made < 0 else ''}₹{abs(made) / 100 * careful_model.CAPITAL:,.0f}) after all costs.")
            st.dataframe(table.round({"rupees": 0}), hide_index=True, width="stretch", column_config=figures | {"stop": st.column_config.NumberColumn(format="%.2f")})
    st.caption("The guards make losses smaller and more even; they cannot make a losing idea win, and on 2022 and 2023 this model lost 93% of its pretend account: a trade made 0.03%, its cost was 0.20%. It runs only to be watched. Judged once, on 30 June 2027 (PREREG39).")
    st.subheader("The account that changes itself")
    share, learnt = view.tomorrow(finished, now.date() + dt.timedelta(days=1) if finished and finished[-1][0] == now.date() else now.date())
    if learnt:
        st.write(f"It has learnt from {learnt} whole days. Its money moves to the ways that did better and leaves the ones that lost. When all lose, it rests as cash.")
        st.dataframe(view.money(share), hide_index=True, width="stretch", column_config={"share of the money %": st.column_config.ProgressColumn(format="%.1f", min_value=0.0, max_value=100.0)})
    else:
        st.write(f"It starts with its money in {len(share)} equal parts: 13 models, each in 4 ways, and cash. After each whole day it moves money by itself to the ways that did better and away from the ones that lost. No day has counted yet.")
    st.caption("Its rule was fixed on 28 December 2026 and nobody changes it by hand. Only this account is judged, once, after 120 days (PREREG27).")
    if finished:
        st.subheader("Finished days")
        st.dataframe(view.past_days(finished).round(3), hide_index=True, width="stretch")


_day()
if st.button("The same models traded after the close, and what past years say", icon=":material/science:"):
    app_menu.go(st, "pages/Paper_Trading.py")

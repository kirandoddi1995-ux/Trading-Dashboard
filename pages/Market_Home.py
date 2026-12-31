"""Market Home: one screen with a live index strip and five tabs (today's stocks, intraday, the lists, F&O, filings and deals).
Research display only: no orders, no Buy label, nothing here is a validated signal. Every table says what its source is.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything.
The database is read through the app's restricted runtime role in READ ONLY transactions; the Upstox token stays on the server and is never shown."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Market today")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import exchange_view as xv  # noqa: E402
import fo_positioning as fop  # noqa: E402
import fundamentals_view as fv  # noqa: E402
import index_strip  # noqa: E402
import intraday_list as ten  # noqa: E402
import shortlist_alerts as alerts  # noqa: E402
import intraday_view as iv  # noqa: E402
import market_home as mh  # noqa: E402
import month_lists  # noqa: E402
import movers  # noqa: E402
import nse_industry  # noqa: E402
from nifty_session_calendar import cash_session  # noqa: E402
import opening_range as orb  # noqa: E402
import page_charts  # noqa: E402
import page_stocks  # noqa: E402
import ranked_lists as ranked  # noqa: E402
import safety_filter as safety  # noqa: E402
import candle_relay  # noqa: E402
import scan_guard as guard  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("market_home_page")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UNVALIDATED = "Unproven: no test supports these yet."
CAREFUL = "'look twice' lists reasons to be careful; it never removes or reorders a name. An empty box with something under 'not checked' does not mean safe."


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


@st.cache_data(ttl=300, show_spinner=False)
def _candidates(_repo: ProductionRepository, identity: str) -> tuple:
    return mh.read_candidates(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _facts(_repo: ProductionRepository, identity: str, symbols: tuple, keys: tuple, today_iso: str) -> dict:
    """The stored exchange facts behind the safety notes, kept 15 minutes."""
    return safety.read_facts(_repo, symbols, keys, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _positions(_repo: ProductionRepository, identity: str, today_iso: str) -> list:
    """The stored participant positions, kept 15 minutes."""
    return fop.read_rows(_repo, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _chain(_repo: ProductionRepository, identity: str, today_iso: str) -> dict:
    """The stored F&O figures and cash flows, kept 15 minutes."""
    return fop.read_chain(_repo, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _lists(_repo: ProductionRepository, identity: str) -> dict:
    """The newest stored ranked list of every segment, kept 15 minutes."""
    return ranked.read_page(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _months(_repo: ProductionRepository, identity: str) -> dict:
    """The two monthly lists, kept 15 minutes."""
    return month_lists.read_page(_repo)


@st.cache_data(ttl=900, show_spinner=False)
def _exchange(_repo: ProductionRepository, identity: str, today_iso: str) -> dict:
    """The stored filings, deals, stock lists and macro series, kept 15 minutes."""
    return xv.read(_repo, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=60, show_spinner=False)
def _live(keys: tuple, _token_value: str) -> dict:
    """One live read of the shown stocks, kept a minute (failures too, so an outage is not hammered)."""
    return mh.fetch_index_strip(_token_value, keys=dict(keys))


@st.cache_data(ttl=900, show_spinner=False)
def _fo_stocks(_repo: ProductionRepository, identity: str, today_iso: str) -> dict:
    """The stored F&O names and each stock's normal day, kept 15 minutes."""
    return iv.read_stored(_repo, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=120, show_spinner=False)
def _ten_oclock(_repo: ProductionRepository, identity: str) -> dict | None:
    """The newest stored ten o'clock list, kept two minutes."""
    return ten.read_page(_repo)


@st.cache_data(ttl=60, show_spinner=False)
def _alerts(_repo: ProductionRepository, identity: str, today_iso: str) -> tuple:
    """Today's phone alerts and when the watch started, kept a minute."""
    return alerts.read_page(_repo, dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _for_moves(_repo: ProductionRepository, identity: str, today_iso: str, since_iso: str) -> dict:
    """What the list of moves needs from the store: usual turnover, usual daily moves, and what is on file."""
    today, since = dt.date.fromisoformat(today_iso), dt.date.fromisoformat(since_iso)
    week = today - dt.timedelta(days=7)
    read = fop._read(_repo, {"filed": (movers.FILED_SQL, (since,)), "dates": (movers.DATES_SQL, (week,)), "sizes": (movers.SIZES_SQL, (movers.stock_ranges.LANE, movers.stock_ranges.VERSION, week))})
    return {"normal": iv.read_stored(_repo, today)["normal"], "sizes": {r["symbol"]: r["size"] for r in read["sizes"]}, "known": movers.on_file(read["filed"], {r["kind"]: r["detail"] or {} for r in read["dates"]}, since, today)}


@st.cache_data(ttl=600, show_spinner=False, max_entries=6)
def _quotes(keys: tuple, slot: str, _token_value: str) -> dict:
    """One full-quote read of these stocks for every viewer in this `slot` of the clock (failures too)."""
    return iv.fetch(_token_value, dict(keys))


@st.cache_data(ttl=60, show_spinner=False)
def _minutes(key: str, day_iso: str, _token_value: str) -> pd.DataFrame:
    """One stock's minute bars of today, kept a minute for every viewer; read within the share of `scan_guard`."""
    return guard.guarded(lambda k: orb.fetch_minutes(candle_relay.client(_secret("DATABASE_URL")), _token_value, k, dt.date.fromisoformat(day_iso), now=dt.datetime.now(IST)), key, attempts=1)


def _closed(day: dt.date) -> bool:
    """Whether the exchange has no session that day; a year without a reviewed calendar knows its weekends only."""
    try:
        return cash_session(day)["kind"] == "CLOSED"
    except ValueError:
        return day.weekday() >= 5


def _with_notes(rows: list, today: dt.date) -> list:
    """The candidates in the same order with safety notes, reward to risk after costs and where the live price stands. A part that fails is said and left out; no candidate is ever dropped."""
    out = [{**r, "after_costs": round(safety.after_costs(r["entry"], r["stop"], r["target"]), 2)} for r in rows]
    try:
        stored = _facts(_repository(url), identity, tuple(sorted(r["symbol"] for r in rows)), tuple(sorted(r["key"] for r in rows if r["key"])), today.isoformat())
        out = [{**r, **safety.check(r, stored, today)} for r in out]
    except Exception as exc:
        LOGGER.exception("safety notes failed")
        st.warning(f"The safety notes could not be made ({type(exc).__name__}): nothing below has been checked. See the server log.")
    keys = tuple(sorted((r["symbol"], r["key"]) for r in rows if r["key"]))
    if token and keys:
        live = _live(keys, token)
        if "error" in live:
            st.caption(f"Live prices for these stocks could not be read ({live['error']}).")
        else:
            out = [{**r, "live": safety.live_note(r, live["quotes"].get(r["symbol"]))} for r in out]
            st.caption(f"Live prices read at {dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M:%S} IST.")
    return out


def _list_notes(stored_lists: dict, today: dt.date) -> dict:
    """{stock: its safety notes and, with a token, a flag for a large move today} for every stock on a ranked list. A part that fails is said and left out."""
    prices: dict = {}
    for lane, newest in stored_lists.items():
        for m in newest["members"] if lane != "sectors" else ():
            prices[m["symbol"]] = m.get("price") or prices.get(m["symbol"])
    if not prices:
        return {}
    known = page_stocks.members(url)
    rows = [{"symbol": s, "key": f"NSE_EQ|{known[s]['isin']}" if s in known else "", "entry": p} for s, p in sorted(prices.items())]
    keys = tuple((r["symbol"], r["key"]) for r in rows if r["key"])
    notes: dict = {s: {} for s in prices}
    try:
        stored = _facts(_repository(url), identity, tuple(sorted(prices)), tuple(sorted(k for _, k in keys)), today.isoformat())
        notes = {r["symbol"]: safety.check(r, stored, today) for r in rows}
    except Exception as exc:
        LOGGER.exception("safety notes for the lists failed")
        st.warning(f"The safety notes for the lists could not be made ({type(exc).__name__}): no name below has been checked. See the server log.")
    if token and keys and safety.moves_speak(dt.datetime.now(IST)):
        live = _live(keys, token)
        if "error" in live:
            st.caption(f"Live prices for the listed stocks could not be read ({live['error']}): large moves are not flagged.")
        else:
            notes = {s: {"today": safety.move_note(live["quotes"].get(s)), **n} for s, n in notes.items()}
            st.caption(f"'today' speaks only when a stock is {safety.MOVED_PCT}% or more from its last close; read at {dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M:%S} IST. "
                       "From about 9:10 until 9:15 that is the opening auction's price.")          # checked 23 Dec 2026: Upstox carried NSE's auction price for 199 of 199 stocks from 9:10:30, for none at 9:08:45
    elif token:
        st.caption(f"Moves of {safety.MOVED_PCT}% or more are flagged here from about 9:10 to 15:30 IST on trading days.")
    return notes


@st.cache_data(ttl=900, show_spinner=False)
def _filings(_repo: ProductionRepository, identity: str) -> list:
    return fv.read_filings(_repo)


token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
url = _secret("DATABASE_URL")
db_ok = url.startswith(("postgresql://", "postgres://"))
identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16] if db_ok else ""

st.title("Market today")
st.caption("For study: nothing here places an order or is advice.")
index_strip.show(token)

for note in (safety.expiry_note(dt.datetime.now(IST).date()), safety.index_note(dt.datetime.now(IST).date())):
    if note:
        st.info(note)

moves_tab, today_tab, intraday_tab, lists_tab, fo_tab, filings_tab = st.tabs(["What moves now", "Today's stocks", "Intraday", "Lists", "F&O", "Filings and deals"])



@st.fragment(run_every=60)
def _moves() -> None:
    """The biggest rises and falls of the NIFTY 500, read again each minute of the session."""
    now = dt.datetime.now(IST)
    today, clock = now.date(), now.strftime("%H:%M")
    members = page_stocks.members(url)
    if not token or not members:
        st.info("No Upstox token on this server: there are no live prices." if not token else "The list of NIFTY 500 stocks could not be read.")
        return
    slot = clock if fv.in_nse_session(now) else f"{clock[:-1]}x"
    live = movers.quotes(lambda part: _quotes(tuple(sorted(part.items())), slot, token), {s: f"NSE_EQ|{row['isin']}" for s, row in members.items()})
    if "error" in live:
        st.error(f"Prices could not be read ({live['error']}).")
        return
    stored: dict = {"normal": {}, "sizes": {}, "known": {}}
    unread = not db_ok
    if db_ok:
        since = next((d for d in (today - dt.timedelta(days=n) for n in range(1, 15)) if not _closed(d)), today - dt.timedelta(days=1))
        try:
            stored = _for_moves(_repository(url), identity, today.isoformat(), since.isoformat())
        except Exception as exc:
            LOGGER.exception("facts for the moves not read")
            unread = True
            st.warning(f"The stored filings and usual moves could not be read ({type(exc).__name__}): only prices are shown.")
    rows, left_out = movers.table(live["quotes"], list(members), stored["normal"], stored["sizes"], stored["known"], today)
    if rows.empty:
        if _closed(today):
            st.info("The market is closed today.")
        elif set(left_out) == {"not traded"} or now.time() < orb.OPEN:
            st.info("No stock has traded yet today: this fills from 9:15 IST.")
        else:
            st.warning(f"No usable price came back ({'; '.join(f'{why}: {n}' for why, n in left_out.items())}). It is asked again in a minute.")
        return
    st.markdown(movers.words(rows) + f" Read at {dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M} IST" + ("." if now.time() < orb.CLOSE else ": the session is over."))
    drawn = {"change %": st.column_config.NumberColumn(format="%+.2f"), "price": st.column_config.NumberColumn(format="localized"), "busy": st.column_config.NumberColumn(format="%.1f")}
    hidden = rows.columns[rows.isin([None, ""]).all() | rows.isna().all()]
    shown = rows.drop(columns=hidden)
    for title, part in (("Biggest rises", shown[shown["change %"] > 0].head(movers.SHOWN)), ("Biggest falls", shown[shown["change %"] < 0].tail(movers.SHOWN).iloc[::-1])):
        st.subheader(title)
        if part.empty:
            st.info("None.")
        else:
            st.dataframe(part, hide_index=True, width="stretch", column_config=drawn)
    st.caption("This says what has happened, not what comes next: no rule here that follows or fights a big move has passed a test. 'busy' 2 = twice as much traded for this time of day as the middle stock, each against its own normal day. "
               "'beyond its usual day' = the price is outside the range that holds 4 days of 5 for this stock. The last column names filings loaded a few times a day; an empty box does not mean there is no news."
               + (" Filings and usual moves are missing now." if unread else "") + (f" Left out: {'; '.join(f'{why} {n}' for why, n in left_out.items())}." if left_out else ""))
    st.subheader("Sectors: the middle stock of each, change in %")
    page_charts.bars(st, movers.sectors(rows, {s: row["industry"] for s, row in members.items()}))
    with st.expander(f"All {len(shown)} stocks"):
        st.dataframe(shown, hide_index=True, width="stretch", column_config=drawn)


with moves_tab:
    _moves()

with today_tab:
    st.caption("The five best stocks of the scanner's newest run, by its own score. " + UNVALIDATED)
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
            st.info("No stocks are stored for the latest scan." if scan_date is None else f"No passing stocks for {scan_date}."
                    + (f" {dropped} stored rows had unusable levels and were dropped." if dropped else ""))
        else:
            if dt.date.fromisoformat(scan_date) < dt.datetime.now(IST).date() - dt.timedelta(days=4):
                st.warning(f"The latest stored scan is from {scan_date}: the scanner has not run since, so these are old.")
            st.caption(f"Scan date {scan_date}: {len(rows)} stocks" + (f"; {dropped} dropped for unusable levels" if dropped else "") + ".")
            rows = _with_notes(mh.top_n(rows, len(rows), by="score"), dt.datetime.now(IST).date())
            shown = pd.DataFrame(mh.rounded(rows)).drop(columns=["key"])
            first = [c for c in ("symbol", "look twice", "not checked", "live") if c in shown]          # the warnings sit beside the name, not off the right edge of a phone
            shown = shown[first + [c for c in shown if c not in first]]
            st.dataframe(shown.head(5), hide_index=True, use_container_width=True)
            st.caption("'look twice' lists reasons to be careful; it never removes or reorders a stock. An empty box with something under 'not checked' does not mean safe: delivery is stored for NIFTY 500 stocks only. "
                       "Results dates are the ones companies have announced so far. 'after_costs' is reward to risk once charges, tax and slippage on an order of about 1 lakh are taken off.")
            st.caption("'wide stop' means the stop is more than 10% below entry: the position size would have to be small. "
                       "Entry, stop and target are the engine's stored levels.")
            with st.expander("All of them"):
                st.dataframe(shown, hide_index=True, use_container_width=True)



@st.fragment(run_every=60)
def _intraday() -> None:
    """Re-runs alone each minute; the other tabs do not reload. Prices are asked for once a minute in the session and once in ten minutes outside it, so a page left open neither misses the open nor keeps asking after the close."""
    now = dt.datetime.now(IST)
    today = now.date()
    scores = _todays_list(now)          # first: it is stored, so it shows even when no price can be read
    _todays_alerts(now)
    try:
        stored = _fo_stocks(_repository(url), identity, today.isoformat())
    except Exception as exc:
        LOGGER.exception("F&O stock list read failed")
        st.error(f"The stored F&O stocks could not be read ({type(exc).__name__}). See the server log.")
        return
    known = {**page_stocks.codes(url), **{s: row["isin"] for s, row in page_stocks.members(url).items()}}
    keys = {s: f"NSE_EQ|{known[s]}" for s in stored["stocks"] if s in known}
    if not keys:
        st.info("No F&O stocks are stored yet.")
        return
    clock = now.strftime("%H:%M")
    live = _quotes(tuple(sorted(keys.items())), clock if fv.in_nse_session(now) else f"{clock[:-1]}x", token)
    if "error" in live:
        st.error(f"Prices could not be read ({live['error']}).")
        return
    rows, left_out = iv.table(live["quotes"], list(keys), stored["normal"], today)
    if rows.empty:
        counts = "; ".join(f"{why}: {len(names)}" for why, names in left_out.items())
        if "not traded" in left_out and set(left_out) <= {"not traded", "no quote"}:
            st.info(f"No F&O stock has traded in today's session yet: this fills from 9:15 IST on trading days ({counts}).")
        else:
            st.warning(f"No usable price came back for any F&O stock ({counts}).")
        return
    c1, c2, c3 = st.columns(3)
    gap = c1.number_input("Gap at the open of at least (%, either way)", min_value=0.0, max_value=20.0, value=0.0, step=0.5, key="intraday_gap")
    side = c2.selectbox("Side of VWAP", ["Either", "Above", "Below"], key="intraday_side")
    busy = c3.number_input("At least this busy", min_value=0.0, max_value=20.0, value=0.0, step=0.5, key="intraday_busy", help="1 = as busy for this time of day as the middle F&O stock is right now, each against its own normal day.")
    shown = iv.keep(rows, gap=float(gap), side=side, busy=float(busy))
    st.write(f"{len(shown)} of {len(rows)} stocks, read at {dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M:%S} IST" + ("." if now.time() < orb.CLOSE else ": the session is over."))
    if scores:
        shown = shown.assign(**{"score at 10": shown["stock"].map(scores)})
    st.dataframe(shown.round(2), hide_index=True, use_container_width=True)
    st.caption("Listed by name: a description, not a ranking or a signal. VWAP is the average price paid today. 'price in range' is 0 at the day's low and 100 at its high. "
               "'busy' compares rupees traded so far with the stock's own normal day, then with the middle F&O stock at this moment: on a day when everything is busy, 1 is busy too.")
    if left_out:
        st.caption("Left out: " + "; ".join(f"{why}: {', '.join(names)}" for why, names in left_out.items()) + ".")
    if missing := sorted(s for s in stored["stocks"] if s not in known and not s.startswith(("NIFTY", *fop.INDICES))):
        st.caption("Not covered (no share code on file): " + ", ".join(missing) + ".")
    _opening_ranges(list(shown["stock"]), keys, stored["normal"], now)


def _todays_list(now: dt.datetime) -> dict:
    """Show today's ten o'clock list, or when it comes, and return {stock: its score}; {} without one."""
    try:
        newest = _ten_oclock(_repository(url), identity)
    except Exception as exc:
        LOGGER.exception("ten o'clock list read failed")
        st.warning(f"The ten o'clock list could not be read ({type(exc).__name__}). See the server log.")
        return {}
    with st.expander("Ten o'clock list and score (UNPROVEN, under a forward test)", expanded=True):
        st.caption(f"{ten.RULE} The first look is after {ten.DESCRIBE} days and the verdict after {ten.LOOK}; until then no average result is worked out, here or anywhere.")
        if newest is None or newest["list_date"] != now.date():
            st.info("There is no list for today" + (": the market is closed." if _closed(now.date()) else ": it is made between 10:01 and 10:15 IST on trading days." if now.time() < ten.END else ": none was stored between 10:00 and 10:15.")
                    + (f" The last one is of {newest['list_date']}." if newest else ""))
            return {}
        st.write(f"Prices of {newest['observed_at'].astimezone(IST):%H:%M:%S} IST, {len(newest['universe'])} stocks ranked. Days stored: {newest['days']}.")
        st.dataframe(ranked.table(newest["members"], _list_notes({"intraday": newest}, now.date())), hide_index=True, use_container_width=True)
        st.caption("'look twice' lists reasons to be careful; it never removes or reorders a name. The score is not worked out again later in the day: only the ten o'clock one is tested.")
    return {s: score for s, score, _ in newest["universe"]}


def _todays_alerts(now: dt.datetime) -> None:
    """What was sent to the phone today, or why there is nothing."""
    with st.expander("Phone alerts of today (Telegram; the lists are UNPROVEN)", expanded=True):
        st.caption(f"{alerts.RULE} {alerts.NOTE}")
        st.warning(alerts.TESTED)
        try:
            sent, started = _alerts(_repository(url), identity, now.date().isoformat())
        except Exception as exc:
            LOGGER.exception("phone alerts read failed")
            st.warning(f"The phone alerts could not be read ({type(exc).__name__}). See the server log.")
            return
        if started is None and sent.empty:
            st.info(f"The lists are watched from {alerts.FROM:%H:%M} to {alerts.UNTIL:%H:%M} IST on trading days; no watch is on record for today" + (" yet." if now.time() < alerts.UNTIL else "."))
        else:
            st.write((f"Watched since {started:%H:%M} IST." if started else "Watched today; the start is not on record.") + f" Alerts: {len(sent)}.")
        if not sent.empty:
            st.dataframe(sent.round(2), hide_index=True, use_container_width=True)


def _opening_ranges(picked: list, keys: dict, normal: dict, now: dt.datetime) -> None:
    """The first 15 minutes of the shown stocks, one request each, only on a click."""
    if now.time() < iv.OPENING_READY:
        st.caption(f"Opening ranges can be checked from {iv.OPENING_READY:%H:%M}.")
        return
    if not 0 < len(picked) <= iv.MAX_OPENING:
        st.caption(f"To check opening ranges, filter to between 1 and {iv.MAX_OPENING} stocks.")
    elif st.button("Check the first 15 minutes of the stocks shown", key="intraday_opening"):
        st.session_state.pop("intraday_ranges", None)
        found, failed, why = [], [], set()
        for name in picked:
            try:
                bars = _minutes(keys[name], now.date().isoformat(), token)
            except guard.ScanWindowOpen:
                st.info(guard.SAID)
                return
            except PermissionError:
                st.error("Upstox rejected the token: renew it.")
                return
            except Exception as exc:
                LOGGER.warning("minute bars failed for %s (%s)", name, guard.reason(exc))
                failed.append(name)
                why.add(guard.reason(exc))
                continue
            found.append(iv.opening(name, bars, normal.get(name), over=now.time() >= orb.CLOSE))
        st.session_state["intraday_ranges"] = (now, found, failed, sorted(why))
    kept = st.session_state.get("intraday_ranges")
    if kept and kept[0].date() == now.date():          # stays while the table above refreshes; says when it was read
        st.write(f"First 15 minutes and after, of the {len(kept[1]) + len(kept[2])} stocks shown at {kept[0]:%H:%M:%S} IST; the table above may have changed since.")
        if kept[1]:
            st.dataframe(pd.DataFrame(kept[1]).round(2), hide_index=True, use_container_width=True)
        if kept[2]:
            st.warning(f"Could not be read: {', '.join(kept[2])}. Why: {'; '.join(kept[3])}.")
        st.caption("A breakout is a minute that closes outside the range by 14:30; the stop is the other side, and 'over' means that stop or the 15:10 exit has come. Unproven, before costs. "
                   "The Technical Analysis page replays one stock's day in full.")


with intraday_tab:
    if not db_ok:
        st.info("The database is not configured on this server.")
    elif not token:
        _todays_list(dt.datetime.now(IST))
        _todays_alerts(dt.datetime.now(IST))
        st.warning("No Upstox token: prices are unavailable.")
    else:
        _intraday()

def _show_daily(lane: str) -> None:
    """The newest stored list of one segment."""
    title, rule = ranked.TITLES[lane]
    st.subheader(title)
    st.caption(rule)
    try:
        stored_lists = _lists(_repository(url), identity)
    except Exception as exc:
        LOGGER.exception("ranked lists read failed")
        st.error(f"Stored ranked lists could not be read ({type(exc).__name__}). See the server log.")
        return
    newest = stored_lists.get(lane)
    if newest is None:
        st.info("No list is stored yet.")
        return
    today = dt.datetime.now(IST).date()
    age = (today - newest["list_date"]).days
    if age > 4 and safety.lane_paused(lane, newest["list_date"], today):
        st.info(f"The newest list is from {newest['list_date']}. That is right: by its rule none is made in these days around the monthly expiry.")
    elif lane != "quality" and age > 4:
        st.warning(f"The newest list is from {newest['list_date']}: it is old.")
    if newest["version"] == ranked.version_of(lane):
        st.write(f"List of {newest['list_date']}, from {newest['ranked']} ranked. List days stored: {newest['days']}.")
    else:
        st.write(f"List of {newest['list_date']}, from {newest['ranked']} ranked. It is from the old count, which has ended; the new count has no list yet.")
    notes = _list_notes(stored_lists, today) if lane != "sectors" else {}
    st.dataframe(ranked.table(newest["members"], notes), hide_index=True, use_container_width=True)
    if notes:
        st.caption(CAREFUL)
    look = f"{ranked.QUALITY_LOOK} monthly lists" if lane == "quality" else f"{ranked.LOOKS[0]} list days"
    st.caption(f"One fixed rule, stored before the next session opens and never changed afterwards. The first look comes after {look} with a finished holding period; until then no average result is worked out, here or anywhere.")


def _show_monthly(version: str) -> None:
    """The newest of one of the two monthly lists, what is new and what left."""
    title, rule = month_lists.TITLES[version]
    st.subheader(title)
    st.caption(rule)
    try:
        newest = _months(_repository(url), identity).get(version)
    except Exception as exc:
        LOGGER.exception("monthly lists read failed")
        st.error(f"The monthly lists could not be read ({type(exc).__name__}). See the server log.")
        return
    if newest is None:
        st.info("No list is stored yet: one is made on the evening of the last trading day of each month, the first on 31 December 2026.")
        return
    today = dt.datetime.now(IST).date()
    if newest["list_date"] < today - dt.timedelta(days=35):
        st.warning(f"The newest list is from {newest['list_date']}: it is old.")
    st.write(f"List of {newest['list_date']}, from {newest['ranked']} ranked. Months stored: {newest['months']}.")
    shown, left = month_lists.table(newest, _list_notes({"month": newest}, today))
    st.dataframe(shown, hide_index=True, use_container_width=True)
    if left:
        st.caption(f"Left since last month: {', '.join(left)}.")
    st.caption(CAREFUL)
    st.caption("No result is shown before its registered look: PREREG15 says when.")


def _show_filter() -> None:
    """The plain long-term filter on the filed accounts."""
    st.subheader("Long term: sound companies")
    st.caption("A plain filter, not a score or ranking: return on capital 15% or more, debt at most half of equity, sales and profit both growing, and cash from the business at least equal to profit, on the latest filed year. "
               "Listed by industry. Financial companies are not filtered. " + UNVALIDATED)
    try:
        table, _skipped = fv.ratio_table(_filings(_repository(url), identity), "consolidated")
    except Exception as exc:
        LOGGER.exception("filings read failed")
        st.error(f"Stored filings could not be read ({type(exc).__name__}). See the server log.")
        return
    if table.empty:
        st.info("No filings are stored.")
        return
    passed = mh.quality_filter(table).join(fv.peers(table, nse_industry.members())[["industry"]])
    cols = [c for c in ("industry", "fy_end", "roce", "debt_to_equity", "revenue_growth", "profit_growth", "cash_conversion_cfo_to_profit") if c in passed.columns]
    st.caption(f"{len(passed)} of {len(table)} stocks pass.")
    st.dataframe(passed[cols].sort_values(["industry"], kind="stable", na_position="last").round(2), use_container_width=True)


LISTS = {"Two weeks": (_show_daily, ("swing",)), "A month": (_show_monthly, ("prereg15-sum13",)), "A month, cheap": (_show_monthly, ("prereg15-sum14",)), "Half a year": (_show_daily, ("quality",)), "Years": (_show_filter, ()),
         "Futures": (_show_daily, ("futures",)), "Options": (_show_daily, ("options",)), "Sectors": (_show_daily, ("sectors",))}
with lists_tab:
    st.caption("All lists are UNPROVEN: they are being counted forward, to find out whether they are worth anything. Swing setups (stocks tightening before a move) have their own page in the menu.")
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        kind = st.pills("By how long you hold, or by what you trade", list(LISTS), default="Two weeks", key="list_kind") or "Two weeks"
        show, what = LISTS[kind]
        show(*what)

with fo_tab:
    st.subheader("Each stock and index at the close")
    st.caption("One row per F&O underlying from the exchange's end-of-day file, nearest live expiry for options. A description, not a signal or a ranking.")
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        try:
            stored_chain = _chain(_repository(url), identity, dt.datetime.now(IST).date().isoformat())
            figures, chain_day = fop.chain_table(stored_chain)
            cash = fop.cash_table(stored_chain)
        except Exception as exc:
            LOGGER.exception("F&O figures read failed")
            st.error(f"Stored F&O figures could not be read ({type(exc).__name__}). See the server log.")
        else:
            if chain_day is None:
                st.info("No F&O figures are stored yet.")
            else:
                if chain_day < dt.datetime.now(IST).date() - dt.timedelta(days=4):
                    st.warning(f"The newest stored file is from {chain_day}: these figures are old.")
                st.write(f"{len(figures)} underlyings at the close of {chain_day}.")
                st.dataframe(figures.round(2), hide_index=True, use_container_width=True)
                if figures["futures"].isna().all():
                    st.caption(fop.EXPIRY_NOTE)
                st.caption(fop.AUCTION_NOTE if figures["closing auction %"].notna().any() else fop.AUCTION_WAITS)
                st.caption("Max pain is the price at which all open options would be worth least at expiry. Dealer gamma assumes dealers hold the calls and are short the puts: nobody publishes who holds what, so its sign can be wrong. "
                           f"Volatility rank is the share of stored earlier days with a lower reading; it stays None until {fop.MIN_IV_DAYS} days are stored. "
                           "Likely low and high: how far the options' own volatility lets the price go until the nearest expiry. If the options are right, about two of three expiries end inside. It says how big a move may be, not which way.")
            if not cash.empty:
                st.write("FII and DII net buying in the cash market (crore)")
                st.dataframe(cash.sort_index(ascending=False), use_container_width=True)

with fo_tab:
    st.subheader("Who holds what")
    st.caption("Open futures and options contracts by group, from the exchange's daily file. A description, not a signal: every long has a short on the other side. Counts of contracts, not rupees.")
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        try:
            positions = fop.net(_positions(_repository(url), identity, dt.datetime.now(IST).date().isoformat()))
            table, day, before = fop.latest(positions)
        except Exception as exc:
            LOGGER.exception("positions read failed")
            st.error(f"Stored positions could not be read ({type(exc).__name__}). See the server log.")
        else:
            if day is None:
                st.info("No participant positions are stored yet.")
            else:
                if day < dt.datetime.now(IST).date() - dt.timedelta(days=4):
                    st.warning(f"The newest stored file is from {day}: these positions are old.")
                st.write(f"Net contracts (long minus short) on {day}" + (f", and the change since {before}." if before else "."))
                st.dataframe(table, hide_index=True, use_container_width=True)
                share = fop.index_long_share(positions)
                if len(share) > 1:
                    st.write("Index futures: share of each group's contracts that are long (%)")
                    page_charts.line(st, share, "% long", decimals=0)

with filings_tab:
    st.caption("What the exchange published and companies filed. A description, not a signal: stocks are listed by name, click a column to sort it.")
    if not db_ok:
        st.info("The database is not configured on this server.")
    else:
        try:
            published = _exchange(_repository(url), identity, dt.datetime.now(IST).date().isoformat())
            holders, changes, deals = xv.holder_table(published["rows"]), xv.index_table(published["rows"]), xv.deals_table(published["deals"])
            (per_stock, list_days), macro = xv.stock_table(published["lists"]), xv.macro_table(published["macro"])
            news = xv.news_table(published["news"])
        except Exception as exc:
            LOGGER.exception("filings and deals read failed")
            st.error(f"Stored filings and deals could not be read ({type(exc).__name__}). See the server log.")
        else:
            for title, part, about in (
                    ("Company news to look at twice", news, f"The last {xv.NEWS_BACK} days, every NSE stock: auditor or top manager leaves, a missed payment, fraud, insolvency, a changed rating, work stopped. The kind is the exchange's own; read the filing before you judge."),
                    ("Large holders", holders, f"Filings by holders of 5% or more in the last {xv.DAYS_BACK} days, in % of the company's shares; a sale is negative. Off-market transfers count too: see 'how'."),
                    ("Bulk and block deals", deals, "As printed by the exchange: the newest day with bulk deals and the newest with block deals, which can differ (see 'day')."),
                    ("NIFTY 500 changes", changes, f"Seen in the last {xv.DAYS_BACK} days. Index funds must buy what joins and sell what leaves."),
                    ("Short sales, lending and opening auction", per_stock, "; ".join(f"{name}: {day}" for name, day in list_days.items()) + ". None means the exchange's list does not name the stock."),
                    ("Rupee, crude, yields, S&P 500 and the dollar", macro, "Background, not a morning signal: from the US Federal Reserve's free service, which posts them days (India's yield: months) late.")):
                st.subheader(title)
                if part.empty:
                    st.info("Nothing to show: there was none in this time, or the evening load has not brought it yet.")
                else:
                    st.caption(about)
                    st.dataframe(part, hide_index=True, use_container_width=True, column_config={"filing": st.column_config.LinkColumn(display_text="open")})

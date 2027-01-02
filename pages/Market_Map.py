"""Heatmap and lists: every F&O stock coloured by its move, and the day's lists of the NIFTY 500 (new highs and lows, breaks, gaps, much trading, RSI), each with "did it hold?", and how the breakouts of the last weeks did.
Research display only: no orders, no Buy label, nothing here is a validated signal.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything.
The database is read through the app's restricted runtime role in READ ONLY transactions; the Upstox token stays on the server and is never shown."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Heatmap and lists")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import app_menu  # noqa: E402
import board_view  # noqa: E402
import breakouts  # noqa: E402
import breakouts_view  # noqa: E402
import day_lists  # noqa: E402
import fo_positioning as fop  # noqa: E402
import heatmap as hm  # noqa: E402
import intraday_view as iv  # noqa: E402
import movers  # noqa: E402
import opening_range as orb  # noqa: E402
import page_stocks  # noqa: E402
import scan_guard as guard  # noqa: E402
import swing_setups as setups  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("market_map_page")
NEAR = "This list itself was not tested, only a similar rule: "
TESTED = {          # what our own tests said (PREREG31 and 35: about 500 stocks, 2016 to January 2025, against the average stock, after costs)
    "high": "Tested: bought and held for 20 days, new one-year highs were 0.3% a month behind the average stock.", "up": NEAR + "the Turtle rules, which buy a new 20-day high, add while it rises and leave at a new low, made less than the average large stock.",
    "gap_up": NEAR + "jumps of more than 2% that closed above their open, bought the next morning and held for 5 days, were 1.1% a month behind the average stock.", "hot": NEAR + "RSI above 75, held for 20 days, was 0.15% a month behind the average stock.",
    "cold": NEAR + "RSI below 35 in stocks above their 200-day average, held for 20 days, was 0.3% a month behind the average stock."}
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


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
    """The database behind the app's own checks."""
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=900, show_spinner=False)
def _stored(_repo: ProductionRepository, identity: str, today_iso: str) -> dict:
    """The F&O names, each stock's normal day and the futures groups of the newest file, kept 15 minutes."""
    today = dt.date.fromisoformat(today_iso)
    figures, day = fop.chain_table(fop.read_chain(_repo, today))
    return {**iv.read_stored(_repo, today), "groups": dict(zip(figures["underlying"], figures["futures"], strict=True)) if day else {}, "day": day}


@st.cache_data(ttl=900, show_spinner=False)
def _lists(_repo: ProductionRepository, identity: str) -> list:
    """The stored days' lists, kept 15 minutes."""
    _repo.ensure_schema()
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return day_lists.read(conn)


@st.cache_data(ttl=900, show_spinner=False)
def _breakouts(_repo: ProductionRepository, identity: str) -> list:
    """How the breakouts judged on the last sessions did, kept 15 minutes."""
    _repo.ensure_schema()
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return breakouts.read(conn)


@st.cache_data(ttl=600, show_spinner=False, max_entries=6)
def _quotes(keys: tuple, slot: str, _token_value: str) -> dict:
    """One full-quote read of these stocks for every viewer in this `slot` of the clock (failures too); it counts in the pages' share around a scan."""
    guard.note(dt.datetime.now(IST))
    return iv.fetch(_token_value, dict(keys))


def _prices(stocks: set, now: dt.datetime) -> dict:
    """{"read_at", "quotes"} of these stocks, or {"error"}; asked once a minute in a session and once in ten minutes outside it."""
    known = {**page_stocks.codes(url), **{s: row["isin"] for s, row in members.items()}}
    keys = {s: f"NSE_EQ|{known[s]}" for s in stocks if s in known}
    if not token:
        return {"error": "no Upstox token on this server"}
    if not keys:
        return {"error": "no share codes on file"}
    clock = now.strftime("%H:%M")
    return movers.quotes(lambda part: _quotes(tuple(sorted(part.items())), clock if not setups.closed_day(now.date()) and orb.OPEN <= now.time() < orb.CLOSE else f"{clock[:-1]}x", token), keys)


def _when(live: dict, now: dt.datetime, day: dt.date) -> str:
    """What moment the prices show, in words."""
    read = f"{dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M} IST"
    return f"Read at {read}." if day == now.date() and now.time() < orb.CLOSE else f"Prices at the close of {day:%A, %d %B}."


token = _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
url = _secret("DATABASE_URL")
db_ok = url.startswith(("postgresql://", "postgres://"))
identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16] if db_ok else ""
members = page_stocks.members(url)
industry = {s: row["industry"] for s, row in members.items()}

st.title("Heatmap and lists")
st.caption("The whole market at one look. It says what has happened, not what comes next: no rule here has passed a test.")
if not db_ok:
    st.info("The database is not configured on this server.")
    st.stop()

opened, look = st.columns([4, 1], vertical_alignment="bottom")
chosen = opened.selectbox("Look at one stock", sorted(members), index=None, placeholder="Choose a stock", key="map_stock")
if look.button("Open", disabled=chosen is None, width="stretch"):
    app_menu.go(st, app_menu.COMPANIES, company_stock=chosen, fundamentals_tab="One company")

map_tab, lists_tab, breakouts_tab = st.tabs(["Heatmap", "Lists of the day", "Did breakouts work?"])


@st.fragment(run_every=60)
def _map() -> None:
    """The heatmap, read again each minute of a session."""
    now = dt.datetime.now(IST)
    day = board_view.session_day(now)
    try:
        stored = _stored(_repository(url), identity, now.date().isoformat())
    except Exception as exc:
        LOGGER.exception("F&O names not read")
        st.error(f"The stored F&O stocks could not be read ({type(exc).__name__}). See the server log.")
        return
    stocks = [s for s in stored["stocks"] if not s.startswith(("NIFTY", *fop.INDICES))]
    live = _prices(set(stocks), now)
    if "error" in live:
        st.error(f"Prices could not be read ({live['error']}).")
        return
    rows, left_out = iv.table(live["quotes"], [s for s in stocks if s in live["quotes"]], stored["normal"], day)
    if rows.empty:
        st.info("No stock has a price for this session yet: this fills from 9:15 IST.")
        return
    view = st.pills("Show", hm.VIEWS, default=hm.VIEWS[0], key="map_view") or hm.VIEWS[0]
    c1, c2, c3 = st.columns([1, 1.3, 1.7], vertical_alignment="center")
    by_sector = c1.toggle("By sector", value=True, key="map_sector")
    from_open = c2.toggle("From the open", key="map_open", help="Leaves out the jump at 9:15: how far each stock has moved since its opening price of the day.")
    typed = c3.text_input("Find by name", key="map_name", placeholder="Find by name", label_visibility="collapsed", max_chars=20)
    found = hm.moves(rows, industry, stored["groups"], stored["normal"], from_open=from_open)
    shown = hm.pick(found, view, typed or "")
    up, down = int((shown["move"] > 0).sum()), int((shown["move"] < 0).sum())
    st.markdown(f"**{up}** up, **{down}** down of {len(shown)} stocks. {_when(live, now, day)}")
    if view.lower() in hm.GROUPS:
        if stored["day"] and not any(stored["groups"].get(s) for s in stocks):
            st.info(f"No futures groups for {stored['day']:%d %B}. {fop.EXPIRY_NOTE}")
        elif stored["day"]:
            st.caption(f"{view}: {hm.MEANS[view.lower()]}. Groups at the close of {stored['day']:%d %B}, from the exchange's file; the colours show the prices above.")
    if len(shown):
        st.html(hm.draw(shown, by_sector))
    elif not view.lower() in hm.GROUPS or any(stored["groups"].get(s) for s in stocks):
        st.info("No stock fits.")
    st.caption(f"The colour is full from {hm.FULL:g}% on." + (f" Left out: {'; '.join(f'{why}: {', '.join(names)}' for why, names in left_out.items())}." if left_out else "")
               + (f" No price came for: {', '.join(gone)}." if (gone := sorted(set(stocks) - set(live["quotes"]))) else ""))


def _show_lists() -> None:
    """One list of one day, with the price now beside it."""
    now = dt.datetime.now(IST)
    try:
        days = _lists(_repository(url), identity)
    except Exception as exc:
        LOGGER.exception("lists of the day not read")
        st.error(f"The stored lists could not be read ({type(exc).__name__}). See the server log.")
        return
    if not days:
        st.info("No list is stored yet: they are made each trading morning before the market opens, from the closes of the day before.")
        return
    c1, c2 = st.columns([1, 3])
    picked = c1.selectbox("Day", range(len(days)), format_func=lambda n: f"{days[n][0]:%a, %d %b}", key="map_day")
    day, named, looked = days[picked]
    counts = {k: sum(k in m["l"] for m in named) for k in day_lists.LISTS}
    which = c2.selectbox("List", list(day_lists.LISTS), format_func=lambda k: f"{day_lists.LISTS[k][0]} ({counts[k]})", key="map_list")
    st.markdown(f"{day_lists.LISTS[which][1]} **{counts[which]}** of {looked} large and middle-sized stocks (NIFTY 500) at the close of {day:%A, %d %B}.")
    session = board_view.session_day(now)
    if picked == 0 and (session - day).days > 4:
        st.warning(f"The newest stored day is {day:%d %B}: these lists are old.")
    if not counts[which]:
        st.info("None on that day.")
        return
    newest, prices, live = day >= session, {}, {}
    if not newest:
        live = _prices(set(members), now)
        if "error" in live:
            st.warning(f"The prices of now could not be read ({live['error']}): what came after is missing.")
        else:
            now_rows, _ = iv.table(live["quotes"], [s for s in members if s in live["quotes"]], {}, session)
            prices = dict(zip(now_rows["stock"], now_rows["price"], strict=True))
    shown = day_lists.table(named, which, prices, industry, newest)
    shown = shown[[c for c in shown if c != "sector"] + ["sector"]].rename(columns={"close that day": "close", "change that day %": "change %"})          # the sector is long and matters least: last
    number = st.column_config.NumberColumn
    st.dataframe(shown, hide_index=True, width="stretch", column_config={"close": number("close that day", format="localized"), "change %": number(format="%+.2f"), "level": number(format="localized"), "times a usual day": number(format="%.1f"), "RSI": number(format="%.0f"),
                                                                       "since then %": number(format="%+.2f")})
    if newest:
        st.caption("Nothing has been traded since: 'since then' and 'did it hold?' come with the next session, and for earlier days they are here already.")
    else:
        side = day_lists.LISTS[which][2]
        st.caption((_when(live, now, session) + " " if prices else "") + (f"'did it hold?' is yes while the price is still {'above' if side > 0 else 'below'} the level. " if side else "") + "Listed by name, not by quality. A blank means that no price came or a split lies between.")
    st.caption(TESTED.get(which, "Buying or selling such a list was not tested by us.") + " All tests stand under 'What is proven'.")


with map_tab:
    _map()
with lists_tab:
    _show_lists()
with breakouts_tab:
    try:
        judged = _breakouts(_repository(url), identity)
    except Exception as exc:
        LOGGER.exception("breakout counts not read")
        st.error(f"The stored counts could not be read ({type(exc).__name__}). See the server log.")
    else:
        breakouts_view.show(st, judged, board_view.session_day(dt.datetime.now(IST)))

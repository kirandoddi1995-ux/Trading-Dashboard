"""Replay a day: a past session once more, step by step, with what came later hidden (`replay.py`). Shares only: the index minutes since 2025 are sealed for a later study (`opening_range.py`). Practice only; no order, nothing here is a signal."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Replay a day", page_icon=":material/replay:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402

import pandas as pd  # noqa: E402

import board_view  # noqa: E402
import heatmap  # noqa: E402
import page_stocks  # noqa: E402
import replay  # noqa: E402
import scan_guard as guard  # noqa: E402
import stock_facts  # noqa: E402
import swing_setups as setups  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("replay_page")
IST = page_stocks.IST
BACK, FIRST, STEPS = 365, 30, {"5 minutes": 5, "15 minutes": 15, "30 minutes": 30}          # how many days back; the minutes shown at the start


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        try:
            if value := os.environ.get(name) or st.secrets.get(name, ""):
                return str(value)
        except Exception:
            LOGGER.debug("no secrets file")
    return ""


@st.cache_resource(show_spinner=False)
def _repository(url: str) -> ProductionRepository:
    """The database behind the app's own checks."""
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=900, show_spinner=False)
def _days(_repo: ProductionRepository, identity: str) -> list:
    """The stored sessions, kept 15 minutes."""
    _repo.ensure_schema()
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return replay.days(conn)


@st.cache_data(ttl=900, show_spinner=False, max_entries=6)
def _market(_repo: ProductionRepository, identity: str, day: dt.date) -> tuple:
    """One stored session and the one before it."""
    with _repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return replay.read(conn, day, board_view.before(day))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def _minutes(key: str, day: dt.date, _token: str, _url: str) -> pd.DataFrame:
    """The minutes of one past session; a failure raises and is not kept."""
    return page_stocks.minutes(key, day, _token, _url)


def _close_before(key: str, day: dt.date, opened: float) -> float | None:
    """The close of the session before, or None when it is not known or a split lies between."""
    try:
        bars = page_stocks.bars(key, dt.datetime.now(IST).date().isoformat(), token, url)
        found = bars["Close"][[d.date() < day for d in pd.to_datetime(bars.index)]]
        return float(found.iloc[-1]) if len(found) and stock_facts.JUMP[0] < opened / float(found.iloc[-1]) < stock_facts.JUMP[1] else None
    except Exception as exc:          # an extra: the day itself can be shown without it
        LOGGER.warning("no close before the replayed day (%s)", type(exc).__name__)
        return None


url, token = _secret("DATABASE_URL"), _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
now = dt.datetime.now(IST)
members = page_stocks.members(url)
identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
state = st.session_state

st.title("Replay a day")
st.caption("Look at a past day as it was then: what came later stays hidden until you go on. It trains the eye. It is no proof that a pattern works.")
one_tab, market_tab = st.tabs(["One stock", "The whole market"])


def _begin(stock: str, day: dt.date) -> None:
    """A new day: from its first half hour, without the last guess."""
    state["replay_now"], state["replay_until"], state["replay_said"] = (stock, day), FIRST, None


def _surprise() -> None:
    """A stock and a day by chance."""
    day = now.date() - dt.timedelta(days=random.randint(5, BACK - 5))
    while setups.closed_day(day):
        day -= dt.timedelta(days=1)
    state["replay_stock"], state["replay_day"] = random.choice(sorted(members)), day
    _begin(state["replay_stock"], day)


def _on(minutes: int) -> None:
    """So many minutes further."""
    state["replay_until"], state["replay_said"] = min(state["replay_until"] + minutes, replay.LENGTH), None


def _guess(rise: bool, move: float) -> None:
    """Hold a guess against what came; a day on which nothing moved counts for nobody."""
    if move:
        right = (move > 0) == rise
        state.setdefault("replay_guesses", []).append(right)
        state["replay_said"] = f"{'Right' if right else 'Wrong'}: it {'rose' if move > 0 else 'fell'} {abs(move):.2f}% in the next {replay.AHEAD} minutes."
    else:
        state["replay_said"] = "It did not move: this guess is not counted."
    state["replay_until"] = min(state["replay_until"] + replay.AHEAD, replay.LENGTH)


with one_tab:
    last = page_stocks.last_session(now)
    names = sorted(members)
    a, b, c, d = st.columns([3, 2, 1, 2], vertical_alignment="bottom")
    stock = a.selectbox("Stock", names, key="replay_stock")
    day = b.date_input("Day", value=last, min_value=now.date() - dt.timedelta(days=BACK), max_value=last, format="DD/MM/YYYY", key="replay_day")
    if c.button("Start", type="primary", width="stretch"):
        _begin(stock, day)
    d.button("Surprise me", icon=":material/casino:", width="stretch", on_click=_surprise, disabled=not members, help="A stock and a day by chance, so that you do not remember what happened.")
    st.caption("Shares only: the minutes of NIFTY since 2025 stay unread, they are kept for a later test.")
    running = state.get("replay_now")
    if not token:
        st.warning("The Upstox token is not configured on the server: there are no prices.")
    elif running is None:
        st.info("Choose a stock and a day and press Start, or let chance choose.")
    elif running != (stock, day):
        st.info("Press Start to replay this one.")
    else:
        key = f"NSE_EQ|{members[stock]['isin']}"
        bars = None
        try:
            bars = _minutes(key, day, token, url)
        except guard.ScanWindowOpen:
            st.info(guard.SAID)
        except Exception as exc:
            st.error(f"That day could not be read ({guard.reason(exc)}).")
        if bars is not None and bars.empty:
            st.info(f"No prices for {stock} on {day:%A, %d %B %Y}: a holiday, or the share was not traded under today's code.")
        elif bars is not None:
            until = state["replay_until"]
            known = replay.seen(bars, until)
            if known.empty:
                st.info("Nothing was traded in the first minutes. Go on.")
            else:
                before = _close_before(key, day, float(bars["Open"].iloc[0]))
                price = float(known["Close"].iloc[-1])
                w, x, y, z = st.columns(4)
                w.metric("Time", replay.clock(until))
                x.metric("Price", f"{price:,.2f}", f"{(price / before - 1) * 100:+.2f}%" if before else None)
                y.metric("Highest so far", f"{known['High'].max():,.2f}")
                z.metric("Lowest so far", f"{known['Low'].min():,.2f}")
                size = STEPS[st.segmented_control("One candle is", list(STEPS), default="5 minutes", key="replay_size") or "5 minutes"]
                st.plotly_chart(replay.figure(known, size, before), width="stretch", key="replay_chart")
            if said := state.get("replay_said"):
                st.markdown(said)
            move = replay.after(bars, until)
            steps = st.container(horizontal=True)
            for words, minutes in STEPS.items():
                steps.button(f"{words} on", key=f"replay_on_{minutes}", on_click=_on, args=(minutes,), disabled=until >= replay.LENGTH)
            if move is not None:
                steps.button(f"I think it rises in the next {replay.AHEAD} minutes", icon=":material/arrow_upward:", key="replay_up", on_click=_guess, args=(True, move))
                steps.button("I think it falls", icon=":material/arrow_downward:", key="replay_down", on_click=_guess, args=(False, move))
            elif until >= replay.LENGTH:
                st.success("The day is over.")
    if guesses := state.get("replay_guesses"):
        st.markdown(replay.score(guesses))
        st.caption("The guesses of this visit; they are not stored. Costs are not in them: a day trade needs about 0.1% of movement in your favour only to pay its charges.")


def _show_market() -> None:
    """The heatmap of a stored day at a quarter hour."""
    if not url.startswith(("postgresql://", "postgres://")):
        st.info("The database is not configured on this server.")
        return
    try:
        stored_days = _days(_repository(url), identity)
        if not stored_days:
            st.info("No day is stored yet.")
            return
        a, b = st.columns([1, 3], vertical_alignment="bottom")
        when = a.selectbox("Day", stored_days, format_func=lambda d: f"{d:%a, %d %b %Y}", key="replay_market_day")
        stored, earlier = _market(_repository(url), identity, when)
    except Exception as exc:
        LOGGER.exception("stored quarters not read")
        st.error(f"The stored days could not be read ({type(exc).__name__}). See the server log.")
        return
    most = replay.quarters(stored)
    if most < 2:
        st.info("This day has only begun.")
        return
    until = b.select_slider("Time", range(1, most + 1), format_func=lambda n: replay.clock(n * replay.QUARTER), key=f"replay_market_{when}")
    rows, whole = replay.market(stored, earlier, {s: m["industry"] for s, m in members.items()}, until)
    up, down = int((rows["move"] > 0).sum()), int((rows["move"] < 0).sum())
    st.markdown(f"**{replay.clock(until * replay.QUARTER)}**: **{up}** up, **{down}** down of {len(rows)} stocks, " + ("against the close of the day before." if whole else "since 9:30 of that day (the day before is not stored whole)."))
    st.html(heatmap.draw(rows, True))
    st.caption("Every F&O stock at the end of that quarter hour. The app keeps these prices since 30 December 2026, so the list of days grows by one each trading day.")


with market_tab:
    _show_market()

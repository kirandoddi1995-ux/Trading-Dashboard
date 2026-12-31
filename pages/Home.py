"""Home: the first screen after the sign-in. The market in one line, one stock looked up, what waits for the owner, and a door to every other screen in plain words.
Shows and links only: no orders, no signal. Read quickly on purpose; the heavy tables stay on their own pages."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Home", page_icon=":material/home:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import ai_view  # noqa: E402
import app_menu  # noqa: E402
import board_view  # noqa: E402
import equity_positions as journal  # noqa: E402
import fundamentals_view as fv  # noqa: E402
import index_strip  # noqa: E402
import loss_limit  # noqa: E402
import not_today  # noqa: E402
import page_stocks  # noqa: E402
import safety_filter as safety  # noqa: E402
import shortlist_alerts as alerts  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("home_page")
IST = page_stocks.IST
NAMED = 8          # stocks named on this page; the others stand on the AI's own page
COMPANIES, CHARTS, RISK, TODAY = "pages/Fundamentals.py", "pages/Technical_Analysis.py", "pages/Risk_Management.py", "pages/Market_Home.py"
# (label, icon, what it answers, page, choices made there)
DOORS = (
    ("Market today", "today", "What rises and falls now, the scanner's stocks, lists by how long you hold, F&O figures.", TODAY, {}),
    ("My stocks", "edit_note", "Why I hold a stock, and what would make me sell.", COMPANIES, {"fundamentals_tab": "My stocks and reasons"}),
    ("How many shares?", "shield", "Position size from the money I am ready to lose.", RISK, {}),
    ("Swing setups", "radar", "Stocks that calm down before a possible move.", "pages/Swing_Radar.py", {}),
    ("Strong companies", "domain", "Filter by profit, debt and growth from the filings.", COMPANIES, {"fundamentals_tab": "Screen"}),
    ("Phone alerts", "notifications", "A message when a stock reaches the price I type.", "pages/Price_Alerts.py", {}),
    ("Practise", "sports_score", "Trade with pretend money at real prices, with all costs.", "pages/My_Practice.py", {}),
    ("Try your own rule", "experiment", "Would your idea have worked on a stock's last ten years?", "pages/Try_A_Rule.py", {}),
    ("The program trades live", "bolt", "See what the models buy and sell with pretend money right now.", "pages/Live_Trades.py", {}),
)
MORE = (
    ("Options", "Today's Picks", "Options & Derivatives Chain"), ("Futures", "Today's Picks", "Futures & Derivatives"), ("Equity screener", "Today's Picks", "Equities Screener & Risk"),
    ("Commodities", "Research", "Commodities (MCX)"), ("Best funds by kind", "Research", "Mutual Funds"),
)


def _secret(*names: str) -> str:
    """The first configured server-side value among `names` (environment first, then Streamlit secrets); never shown."""
    for name in names:
        try:
            if value := os.environ.get(name) or st.secrets.get(name, ""):
                return str(value)
        except Exception:
            LOGGER.debug("no secrets file")
    return ""


@st.cache_data(ttl=60, show_spinner=False)
def _waiting(day_iso: str, _url: str) -> dict:
    """{notes due, stocks held without a reason, phone alerts sent today}, each None when it could not be read. Kept a minute."""
    day, out = dt.date.fromisoformat(day_iso), {"due": None, "missing": None, "alerts": None}
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    try:
        book, owner = journal.PositionRepository(repo), journal.owner_of(st.secrets.get("positions", {}).get("owner_key"))
        notes, held = book.notes(owner), {str(p["ticker"]) for p in book.list_open(owner)}
        out["due"], out["missing"] = sorted(s for s, n in notes.items() if n[0]["look_again"] <= day), sorted(held - set(notes))
    except Exception as exc:
        LOGGER.warning("notes not read (%s)", type(exc).__name__)
    try:
        out["alerts"] = len(alerts.read_page(repo, day)[0])
    except Exception as exc:
        LOGGER.warning("alerts not read (%s)", type(exc).__name__)
    return out


def _show_waiting(url: str, day: dt.date) -> None:
    """What waits for the owner, or that nothing does. What could not be read is said, never shown as 'nothing'."""
    if not url.startswith(("postgresql://", "postgres://")):
        st.info("The database is not configured on this server: your notes and alerts are not shown.")
        return
    found = _waiting(day.isoformat(), url)
    lines = []
    if found["due"]:
        lines.append(f":material/event_repeat: **Look again:** {', '.join(found['due'])}. Is what you wrote still true?")
    if found["missing"]:
        lines.append(f":material/edit_note: **No reason written yet:** {', '.join(found['missing'])}")
    if found["alerts"]:
        lines.append(f":material/notifications: **Phone alerts today:** {found['alerts']} (unproven lists; see Market today)")
    lines += [f":material/calendar_month: {note}" for note in (safety.expiry_note(day), safety.index_note(day)) if note]
    unread = [name for name, key in (("your notes", "due"), ("today's alerts", "alerts")) if found[key] is None]
    if unread:
        lines.append(f":material/error: Could not be read just now: {' and '.join(unread)}.")
    st.markdown("\n\n".join(lines) or ":material/check_circle: Nothing waits for you.")


@st.cache_data(ttl=300, show_spinner=False)
def _weak(_url: str) -> tuple | None:
    """The newest list of large stocks that may be weak. Kept five minutes."""
    return not_today.newest(ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True))


def _show_weak(url: str, moment: dt.datetime) -> None:
    """The ten names, what they are worth, and that they are unproven. A failed read says so and stops nothing else."""
    st.subheader("Large stocks that may be weak", anchor=False)
    try:
        line, names = not_today.shown(_weak(url), moment)
    except Exception as exc:
        LOGGER.exception("list of weak stocks not read")
        st.caption(f"Could not be read just now ({type(exc).__name__}).")
        return
    st.markdown(line)
    if names:
        st.markdown(" ".join(f":orange-badge[{name}]" for name in names))
    st.caption(not_today.ABOUT)


@st.cache_data(ttl=300, show_spinner=False)
def _ai_said(_url: str) -> list:
    """The newest mornings of the AI that reads the news. Kept five minutes."""
    return ai_view.read_said(ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True))


def _show_ai(url: str, day: dt.date) -> None:
    """Whom the AI named this morning, and that nobody knows whether it is right. A failed read says so and stops nothing else."""
    st.subheader("The AI that reads the news", anchor=False)
    try:
        line, up, down = ai_view.morning(_ai_said(url), day)
    except Exception as exc:
        LOGGER.exception("the AI's morning not read")
        st.caption(f"Could not be read just now ({type(exc).__name__}).")
        return
    st.markdown(line)
    for words, color, stocks in (("Better than the average large stock over five sessions", "green", up), ("Worse", "orange", down)):
        if stocks:
            st.markdown(f"{words}: " + " ".join(f":{color}-badge[{s}]" for s in stocks[:NAMED]) + (f" and {len(stocks) - NAMED} more" if len(stocks) > NAMED else ""))
    st.caption("UNPROVEN guesses of Google's Gemini from the companies' own filings, being counted until June 2027. No reason to buy or sell.")
    if st.button("Read why", icon=":material/arrow_forward:", type="tertiary", key="home_ai"):
        app_menu.go(st, "pages/AI_Reader.py")


def _show_finder(url: str) -> None:
    """One stock by name, then where to look at it."""
    names = {s: f"{s}: {row['name']}" for s, row in sorted(page_stocks.members(url).items())}
    stock = st.selectbox("Look up a stock", list(names), index=None, label_visibility="collapsed", format_func=names.get, placeholder="Type a name, for example Reliance", key="home_stock")
    row = st.container(horizontal=True)
    if row.button("Chart", icon=":material/show_chart:", disabled=stock is None):
        app_menu.go(st, CHARTS, chart_stock=stock)
    if row.button("Company", icon=":material/domain:", disabled=stock is None):
        app_menu.go(st, COMPANIES, company_stock=stock, fundamentals_tab="One company")
    if row.button("My note", icon=":material/edit_note:", disabled=stock is None):
        app_menu.go(st, COMPANIES, note_company=stock, fundamentals_tab="My stocks and reasons")


@st.fragment(run_every=60)
def _show_market(url: str, token: str) -> None:
    """The market in boxes, read again each minute."""
    try:
        picture, line = board_view.front(url, token, dt.datetime.now(IST))
    except Exception as exc:
        LOGGER.exception("the market's boxes not made")
        picture, line = "", f"The market could not be shown just now ({type(exc).__name__})."
    if picture:
        st.html(picture)
    st.caption(line)


now = dt.datetime.now(IST)
database = _secret("DATABASE_URL")
head, state = st.columns([2, 1], vertical_alignment="bottom")
head.title("Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening")
state.markdown(f"{now:%a %d %b} · " + (":green-badge[Market open]" if fv.in_nse_session(now) else ":gray-badge[Market closed]"))
index_strip.show(_secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"))

if database.startswith(("postgresql://", "postgres://")):
    loss_limit.line(st, database, _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"), now, quiet=True)
    _show_market(database, _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"))
    bigger = st.container(horizontal=True)
    for name, sign, screen, places in (("Every stock on one line", "view_list", "pages/Live_Board.py", {"board_view": "Prices"}), ("Where the money goes", "water", "pages/Live_Board.py", {"board_view": "Where the money goes"}), ("Heatmap", "grid_view", "pages/Market_Map.py", {}), ("News behind the moves", "today", TODAY, {})):
        if bigger.button(name, icon=f":material/{sign}:", key=f"market_{name}"):
            app_menu.go(st, screen, **places)

with st.container(border=True):
    st.subheader("Ask the app", anchor=False)
    if question := st.chat_input("For example: how many shares of TCS with ₹10,000 at risk?", key="home_question", max_chars=1000):
        app_menu.go(st, app_menu.HELPER, **{app_menu.ASKED: question})
    starters = st.container(horizontal=True)
    for words in ("What matters today?", "What has passed its test here?", "Which stocks may be weak tomorrow?"):
        if starters.button(words, key=f"ask_{words}", type="tertiary", icon=":material/forum:"):
            app_menu.go(st, app_menu.HELPER, **{app_menu.ASKED: words})

left, right = st.columns(2, gap="medium")
with left.container(border=True, height="stretch"):
    st.subheader("Look up a stock", anchor=False)
    _show_finder(database)
with right.container(border=True, height="stretch"):
    st.subheader("Waiting for you", anchor=False)
    _show_waiting(database, now.date())

if database.startswith(("postgresql://", "postgres://")):
    weak, said = st.columns(2, gap="medium")
    with weak.container(border=True, height="stretch"):
        _show_weak(database, now)
    with said.container(border=True, height="stretch"):
        _show_ai(database, now.date())

st.subheader("What do you want to do?", anchor=False)
for start in range(0, len(DOORS), 3):
    for col, (label, icon, about, page, places) in zip(st.columns(3, gap="medium"), DOORS[start:start + 3]):
        with col.container(border=True, height="stretch", gap="xsmall"):
            if st.button(f":primary[:material/{icon}:]  **{label}**", key=f"door_{label}", type="tertiary"):
                app_menu.go(st, page, **places)
            st.caption(about)

st.caption("Trade by segment")
segments = st.container(horizontal=True)
for label, section, view in MORE:
    if segments.button(label, key=f"more_{label}"):
        app_menu.go(st, app_menu.TERMINAL, **{"primary_section": section, f"subpage_{section}": view})

st.caption(":material/info: Two forecasts here have passed their tests: how far a stock moves, and how often a price is touched within a week (both on each company's page). No list or signal that says which way has passed. Use it to study and to protect your money, not as advice to buy or sell.")

"""Ask the app: a question in plain words, answered with the app's own cards and, unless switched off, a few words by Google's Gemini. Google gets the question and what the app is, never a price, a note or a card (`ai_helper.py`). No orders, nothing stored."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Ask the app", page_icon=":material/forum:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import ai_cards as cards  # noqa: E402
import ai_helper as helper  # noqa: E402
import app_menu  # noqa: E402
import equity_positions as journal  # noqa: E402
import intraday_view as live  # noqa: E402
import my_settings  # noqa: E402
import page_stocks  # noqa: E402
import scan_guard as guard  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("ai_helper_page")
IST = page_stocks.IST
TALK, LAST = "helper_talk", "helper_stock"          # [{question, words, why, cards, choose}], and the stock spoken of last
STARTERS = ("What matters today?", "What has passed its test here?", "Which stocks may be weak tomorrow?", "Tell me about RELIANCE", "How many shares of TCS with ₹10,000 at risk?", "What does slippage mean?")
MOST = 30          # questions kept in one visit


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
def _quota() -> helper.Quota:
    """At most eight questions a minute go to Google."""
    return helper.Quota()


url, token = _secret("DATABASE_URL"), _secret("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN")
members = page_stocks.members(url)
names = {s: row["name"] for s, row in members.items()}


def _repository() -> ProductionRepository:
    """The database through the app's restricted role; ValueError in plain words without one."""
    if not url.startswith(("postgresql://", "postgres://")):
        raise ValueError("The database is not configured on this server")
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


def _owner() -> tuple:
    """(the owner's journal, his id)."""
    return journal.PositionRepository(_repository()), journal.owner_of(st.secrets.get("positions", {}).get("owner_key"))


def _notes() -> dict:
    """The owner's notes."""
    book, owner = _owner()
    return book.notes(owner)


def _choices() -> dict:
    """The stored settings."""
    book, owner = _owner()
    return book.choices(owner)


def _price(stock: str) -> dict:
    """One quote from Upstox, or ValueError in plain words."""
    if not token:
        raise ValueError("No Upstox token on this server: there is no price")
    if guard.blocked(dt.datetime.now(IST)):
        raise ValueError("The live scan uses Upstox now: ask for prices again when it has ended")
    found = live.fetch(token, {stock: "NSE_EQ|" + members[stock]["isin"]})
    if stock not in found.get("quotes", {}):
        raise ValueError(f"The price could not be read ({found.get('error', 'no answer for this stock')})")
    return found["quotes"][stock]


class _NoDatabase:
    """Stands in when there is no database: every card that needs one says so."""

    def __getattr__(self, name: str):
        raise ValueError("The database is not configured on this server")


def _desk() -> cards.Desk:
    """What the cards read from, at this moment."""
    try:
        repo = _repository()
    except ValueError:
        repo = _NoDatabase()
    return cards.Desk(repo, members, dt.datetime.now(IST), my_settings.current(st.session_state, _choices), _price, _notes)


def _answer(question: str, alone: bool) -> dict:
    """Words and cards for one question. The app's own reading of it stands in when Google is not asked or does not answer."""
    state, talk = st.session_state, st.session_state[TALK]
    last = state.get(LAST)
    found = helper.meant(question, names)
    if len(found) > 1:
        return {"question": question, "words": "Several companies fit. Which one do you mean?", "why": "", "cards": [], "choose": found[:8]}
    if found:
        state[LAST] = last = found[0]
    own = helper.route(question, names, last)
    words, wanted, why = helper.explain(question), own, "Answered by the app alone."
    if not alone:
        key = _secret("GEMINI_API_KEY")
        try:
            if key and not _quota().allow():
                raise helper.Unanswered("eight questions a minute are the most")
            words, picked = helper.ask(key, question, names, [(t["question"], t["words"]) for t in talk if t["words"] and not t["choose"]], last)
            wanted, why = (picked or own), "Words by Google's Gemini; it can be wrong. The figures are the app's own."
            state[LAST] = next((c["stock"] for c in wanted if "stock" in c), last)
        except helper.Unanswered as exc:
            why = f"Answered by the app alone: {exc}."
    desk = _desk()
    made = [cards.make(c, desk) for c in wanted]
    if not words and not made:
        words = "I did not understand that. Name a stock, or ask what a word means, how many shares, or what is proven."
    return {"question": question, "words": words, "why": why, "cards": made, "choose": []}


def _draw(card: cards.Card, name: str) -> None:
    """One card. `text` holds words of others and is shown without formatting."""
    with st.container(border=True):
        st.subheader(card.title, anchor=False)
        for line in card.lines:
            st.markdown(line)
        for line in card.text:
            st.text(f"• {line}")
        if card.table is not None:
            st.dataframe(card.table, hide_index=True, width="stretch", column_config={"filing": st.column_config.LinkColumn(display_text="open")} if "filing" in card.table else None)
        if card.go:
            label, page, places = card.go
            if st.button(label, key=name, icon=":material/arrow_forward:", type="tertiary"):
                app_menu.go(st, page, **places)


st.title("Ask the app", anchor=False)
st.caption("Ask in your own words. The app works out the figures itself. Google's Gemini adds the words: it gets your question and a description of this app, never a price, a note or your settings. "
           "Google may read questions to improve its products, so type nothing private. Nothing here is advice to buy or sell.")
st.session_state.setdefault(TALK, [])
top = st.container(horizontal=True, vertical_alignment="center")
alone = top.toggle("Without Google", key="helper_alone", help="The app answers by itself from the words of your question. Nothing leaves this server.")
if st.session_state[TALK] and top.button("Start again", icon=":material/delete_sweep:", key="helper_clear"):
    st.session_state[TALK], st.session_state[LAST] = [], None
    st.rerun()

asked = st.chat_input("For example: why is INFY on a list?", key="helper_question", max_chars=helper.LONGEST) or st.session_state.pop(app_menu.ASKED, None)
if not st.session_state[TALK] and not asked:
    st.write("**Try one of these**")
    row = st.container(horizontal=True)
    for i, words in enumerate(STARTERS):
        if row.button(words, key=f"helper_start_{i}"):
            asked = words
if asked:
    with st.spinner("Looking it up"):
        st.session_state[TALK] = [*st.session_state[TALK], _answer(asked.strip()[:helper.LONGEST], alone)][-MOST:]

for n, turn in reversed(list(enumerate(st.session_state[TALK]))):          # the newest on top: no scrolling to the answer
    with st.chat_message("user"):
        st.text(turn["question"])
    with st.chat_message("assistant", avatar=":material/forum:"):
        if turn["words"]:
            st.write(turn["words"])
        if turn["choose"]:
            row = st.container(horizontal=True)
            for stock in turn["choose"]:
                if row.button(f"{stock}: {names[stock]}", key=f"helper_{n}_{stock}"):
                    st.session_state[app_menu.ASKED] = f"{turn['question']} ({stock})"
                    st.rerun()
        for i, card in enumerate(turn["cards"]):
            _draw(card, f"helper_{n}_{i}")
        if turn["why"]:
            st.caption(turn["why"])

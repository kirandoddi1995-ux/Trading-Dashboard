"""The menu in the sidebar of every page, and the way from the home page to a certain place in the app.

Drawn by `deployment_security.require_streamlit_auth`, so only after the sign-in and without a line in any page.
Failure model (written before the code):
- A page that is renamed must not take every page down: a link that does not resolve is left out.
- A page added later must not be forgotten: a test compares this list with the files in `pages`.
- A place opened from the home page must not stick: it is handed over once (`arrive`) and then belongs to the page.
- A stock chosen in the search box must not open again on every click: the box is emptied in the same step, before anything is drawn.
- The stock list cannot be read: the menu stands without the box.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

LOGGER = logging.getLogger("app_menu")
HOME, TERMINAL, COMPANIES, HELPER = "pages/Home.py", "app.py", "pages/Fundamentals.py", "pages/AI_Helper.py"
ASKED, QUESTION, QUESTION_SENT = "helper_asked", "menu_question", "menu_question_sent"          # a question on its way to the helper; the box in the menu
BOX, CHOSEN = "menu_stock", "menu_stock_chosen"
SEEN = "menu_seen"                                    # set once any page was shown in this visit: the main file then no longer sends the visitor home
GROUPS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("", ((HOME, "Home", "home"), (HELPER, "Ask the app (AI)", "forum"))),
    ("Today", (("pages/Top_Three.py", "Top 3", "target"), ("pages/Before_Results.py", "Before the results", "event_upcoming"), ("pages/Market_Home.py", "Market today", "today"), ("pages/Live_Board.py", "Live board", "view_list"), ("pages/Market_Map.py", "Heatmap and lists", "grid_view"), (TERMINAL, "Options, futures, screener", "candlestick_chart"))),
    ("Find stocks", ((COMPANIES, "Companies and my notes", "domain"), ("pages/Technical_Analysis.py", "Charts", "show_chart"), ("pages/Swing_Radar.py", "Swing setups", "radar"),
                     ("pages/Momentum_List.py", "Momentum list", "trending_up"))),
    ("Protect money", (("pages/Risk_Management.py", "Risk calculators", "shield"), ("pages/Price_Alerts.py", "Phone alerts", "notifications"))),
    ("Funds and indices", (("pages/ETF_IPO_Currency.py", "ETF, IPO, currency", "currency_exchange"), ("pages/Mutual_Fund_Analytics.py", "Mutual funds", "savings"), ("pages/Index_Analytics.py", "Indices", "leaderboard"))),
    ("Practise", (("pages/My_Practice.py", "My practice trades", "sports_score"), ("pages/Replay_A_Day.py", "Replay a day", "replay"), ("pages/Try_A_Rule.py", "Try your own rule", "experiment"))),
    ("What is being tested", (("pages/Brain.py", "The brain", "neurology"), ("pages/Live_Trades.py", "The program trades live", "bolt"), ("pages/Paper_Trading.py", "The program's trades after the close", "science"), ("pages/Reasons.py", "Reasons and guesses", "psychology"), ("pages/AI_Reader.py", "AI reads the news", "smart_toy"))),
)


def look(st: Any) -> None:
    """What Streamlit has no setting for: dark words on the marigold buttons (it writes white, which is hard to read), less empty space beside the page, card titles that start on the left."""
    st.html("""<style>
        [data-testid^='stBaseButton-primary'] {color: #17120A !important}
        [data-testid='stMainBlockContainer'] {padding-left: clamp(1rem, 3vw, 4rem); padding-right: clamp(1rem, 3vw, 4rem)}
        [data-testid='stBaseButton-tertiary'], [data-testid='stBaseButton-tertiary'] div {justify-content: flex-start; text-align: left}
    </style>""")


def _hand_over(state: Any) -> None:
    """The box was used: keep the stock for this one run and empty the box."""
    state[CHOSEN], state[BOX] = state[BOX], None


def _search(st: Any) -> None:
    """Any NIFTY 500 stock by name or symbol, from every page, opened on its own page."""
    try:
        import nse_industry
        names = {s: f"{s}: {row['name']}" for s, row in sorted(nse_industry.members().items())}
    except Exception as exc:
        LOGGER.warning("no stock search (%s)", type(exc).__name__)
        return
    if not names:          # the list answers an unreadable file with nothing
        LOGGER.warning("no stock search (empty list)")
        return
    st.sidebar.selectbox("Find a stock", list(names), index=None, format_func=names.get, placeholder="Find a stock", label_visibility="collapsed", key=BOX, on_change=_hand_over, args=(st.session_state,))
    if stock := st.session_state.pop(CHOSEN, None):
        go(st, COMPANIES, company_stock=stock, fundamentals_tab="One company")


def _send(state: Any) -> None:
    """A question was typed into the menu: keep it for this one run and empty the box."""
    state[QUESTION_SENT], state[QUESTION] = state[QUESTION], ""


def _question(st: Any) -> None:
    """A question to the helper from every page."""
    st.sidebar.text_input("Ask the app", placeholder="Ask the app a question", label_visibility="collapsed", key=QUESTION, max_chars=1000, on_change=_send, args=(st.session_state,))
    if asked := (st.session_state.pop(QUESTION_SENT, None) or "").strip():
        go(st, HELPER, **{ASKED: asked})


def show(st: Any) -> None:
    """The two boxes and the grouped links."""
    st.session_state[SEEN] = True
    _search(st)
    _question(st)
    for title, links in GROUPS:
        if title:
            st.sidebar.caption(title)
        for page, label, icon in links:
            try:
                st.sidebar.page_link(page, label=label, icon=f":material/{icon}:", width="stretch")
            except Exception as exc:          # one page run alone (tests) knows no other page
                LOGGER.debug("no link to %s (%s)", page, type(exc).__name__)
    st.sidebar.divider()


def first_visit(state: Any) -> bool:
    """True when the main file is opened straight after the sign-in: nothing was shown yet and no part of it was asked for. A plain import of that file (the release checks) is no visit."""
    from streamlit import runtime
    return runtime.exists() and SEEN not in state and "primary_section" not in state


def go(st: Any, page: str, **places: Any) -> None:
    """Open a page with some of its choices already made ({widget key or tab key: value})."""
    for key, value in places.items():
        st.session_state[key] = value
    st.switch_page(page)


def arrive(st: Any, key: str, options: Sequence[Any]) -> None:
    """Forget a handed-over choice this page does not offer (a stock without figures, for example); the page's own first one is shown then."""
    if st.session_state.get(key) is not None and st.session_state[key] not in options:          # None: a box where nothing is chosen yet
        st.session_state.pop(key)
        st.info("That stock has no figures here. Another one is shown.")

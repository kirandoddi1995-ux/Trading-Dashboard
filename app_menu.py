"""The menu in the sidebar of every page, and the way from the home page to a certain place in the app.

Drawn by `deployment_security.require_streamlit_auth`, so only after the sign-in and without a line in any page.
Failure model (written before the code):
- A page that is renamed must not take every page down: a link that does not resolve is left out.
- A page added later must not be forgotten: a test compares this list with the files in `pages`.
- A place opened from the home page must not stick: it is handed over once (`arrive`) and then belongs to the page.
"""
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

LOGGER = logging.getLogger("app_menu")
HOME, TERMINAL = "pages/Home.py", "app.py"
SEEN = "menu_seen"                                    # set once any page was shown in this visit: the main file then no longer sends the visitor home
GROUPS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("", ((HOME, "Home", "home"),)),
    ("Today", (("pages/Market_Home.py", "Market today", "today"), (TERMINAL, "Options, futures, screener", "candlestick_chart"))),
    ("Find stocks", (("pages/Fundamentals.py", "Companies and my notes", "domain"), ("pages/Technical_Analysis.py", "Charts", "show_chart"), ("pages/Swing_Radar.py", "Swing setups", "radar"),
                     ("pages/Momentum_List.py", "Momentum list", "trending_up"))),
    ("Protect money", (("pages/Risk_Management.py", "Risk calculators", "shield"),)),
    ("Funds and indices", (("pages/ETF_IPO_Currency.py", "ETF, IPO, currency", "currency_exchange"), ("pages/Mutual_Fund_Analytics.py", "Mutual funds", "savings"), ("pages/Index_Analytics.py", "Indices", "leaderboard"))),
    ("What is being tested", (("pages/Paper_Trading.py", "Practice trades", "science"), ("pages/Reasons.py", "Reasons and guesses", "psychology"))),
)


def look(st: Any) -> None:
    """What Streamlit has no setting for: dark words on the marigold buttons (it writes white, which is hard to read), less empty space beside the page, card titles that start on the left."""
    st.html("""<style>
        [data-testid^='stBaseButton-primary'] {color: #17120A !important}
        [data-testid='stMainBlockContainer'] {padding-left: clamp(1rem, 3vw, 4rem); padding-right: clamp(1rem, 3vw, 4rem)}
        [data-testid='stBaseButton-tertiary'], [data-testid='stBaseButton-tertiary'] div {justify-content: flex-start; text-align: left}
    </style>""")


def show(st: Any) -> None:
    """The grouped links."""
    st.session_state[SEEN] = True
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
    if key in st.session_state and st.session_state[key] not in options:
        st.session_state.pop(key)
        st.info("That stock has no figures here. Another one is shown.")

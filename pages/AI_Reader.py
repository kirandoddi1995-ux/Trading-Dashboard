"""AI reader page: what a language model makes of the filings of the morning (PREREG18, `ai_news.py`). Shows what was stored before the open: no orders, no advice, nothing written.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="AI reads the news")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import ai_view as view  # noqa: E402
import nse_industry  # noqa: E402

LOGGER = logging.getLogger("ai_reader_page")


def _secret(name: str) -> str:
    """A server-side value (environment first, then Streamlit secrets); never shown."""
    try:
        return str(os.environ.get(name) or st.secrets.get(name, "") or "")
    except Exception:
        return ""


@st.cache_data(ttl=600, show_spinner=False)
def _mornings(_url: str, identity: str) -> tuple[list, int]:
    """(the newest stored mornings: day, guesses; how many count). `identity` (a one-way tag of the database URL) is the cache key; a failure raises and is not cached."""
    from production_repository import ProductionRepository
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        days = [tuple(r) for r in conn.execute(view.DAYS_SQL, (view.LANE, view.VERSION)).fetchall()]
        return days, int(conn.execute(view.COUNT_SQL, (view.LANE, view.VERSION, view.START, view.END)).fetchall()[0][0])


st.title("AI reads the news (unproven)")
st.write("Every trading morning before 9:00 Google's Gemini reads what NIFTY 500 companies filed since the last close and says whether a stock should do better or worse than the average large stock over the next five sessions.")
st.warning("Nobody knows yet whether it is right. The guesses are stored before the market opens and never changed. Do not trade on them.")

url = _secret("DATABASE_URL")
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured: stored guesses cannot be shown.")
    st.stop()
try:
    mornings, counted = _mornings(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except Exception as exc:
    LOGGER.warning("the stored guesses could not be read (%s)", type(exc).__name__)
    st.error(f"The stored guesses could not be read ({type(exc).__name__}).")
    st.stop()
if not mornings:
    st.info("Nothing is stored yet. The AI reads at about 7:30, before each session.")
    st.stop()

by_day = dict(mornings)
day = st.selectbox("Filings since the close of", list(by_day), format_func=lambda d: f"{d:%a %d %b %Y}" + (" (trial, not counted)" if d < view.START else ""))
members = by_day[day]
names = nse_industry.members()
up, down = view.side(members, "up", names), view.side(members, "down", names)
silent = view.unread(members)
for slot, (label, value) in zip(st.columns(4), (("Stocks with filings", len(members)), ("Better", len(up)), ("Worse", len(down)), ("No view", len(members) - len(up) - len(down)))):
    slot.metric(label, value)
if silent:
    st.caption(f"{silent} of them were not answered and stand as 'no view'.")
link = {"filing": st.column_config.LinkColumn("filing", display_text="open")}
for title, icon, table in (("Should do better", ":material/trending_up:", up), ("Should do worse", ":material/trending_down:", down)):
    st.subheader(f"{icon} {title}")
    if table.empty:
        st.caption("None.")
    else:
        st.dataframe(table, hide_index=True, width="stretch", column_config=link)
st.caption(f"The newest 20 mornings can be opened here. Counted mornings so far: {min(counted, view.LOOK)} of {view.LOOK}. Only guesses with 3 or more count, from the first session of 2027. The result is worked out once, after {view.LOOK} mornings or on 30 June 2027, and not before: a good week proves nothing. "
           "The AI can misread a filing; open it before you believe it.")

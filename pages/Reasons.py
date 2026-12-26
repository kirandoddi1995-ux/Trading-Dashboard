"""Reasons page: do the reasons behind a move let us guess the next one? (PREREG9, `reason_guesses.py`). Shows guesses stored before the open and how earlier ones did: no orders, no advice, nothing written.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Reasons and guesses")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import reason_guesses as rg  # noqa: E402
import reason_view as view  # noqa: E402

LOGGER = logging.getLogger("reasons_page")


def _secret(name: str) -> str:
    """A server-side value (environment first, then Streamlit secrets); never shown."""
    try:
        return str(os.environ.get(name) or st.secrets.get(name, "") or "")
    except Exception:
        return ""


@st.cache_data(ttl=600, show_spinner=False)
def _days(_url: str, identity: str) -> list:
    """Every stored session (date, guesses and scores), oldest first, kept ten minutes. `identity` (a one-way tag of the database URL) is the cache key; a failure raises and is not cached."""
    from production_repository import ProductionRepository
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return [tuple(r) for r in conn.execute(rg.STORED_SQL, (rg.LANE, rg.VERSION)).fetchall()]


@st.cache_data(ttl=600, show_spinner=False)
def _verdicts(days: list) -> dict:
    """The forward count or verdict of these stored sessions, worked out once and not at every click."""
    return rg.forward(days)


st.title("Reasons and guesses (unproven)")
st.caption("Before the market opens, each reason says which F&O stocks should do better or worse than the average one over the next five sessions. Five sessions later the program checks. The market's own direction is not guessed. No order is placed. Nothing here is advice.")
with st.expander("The reasons in words"):
    st.dataframe(view.reasons_table(), hide_index=True, width="stretch")
    st.caption("In at the next open, out at the close five sessions later, against the average stock; 0.40% costs. Rules: PREREG9_REASONS_2026-12-25.md.")

st.header("What past years say")
old = view.past_look()
if old is None:
    st.info("The test on past years has not been run yet.")
else:
    st.dataframe(view.look_table({**old["look"], "results": old["results"]}).round(2), hide_index=True, width="stretch")
    st.caption(f"{old['stocks']} stocks, {old['period']}; good results: {old['results_period']}. 50% right is luck. 'At worst' and 'at best' is the range the average gain may lie in: a reason counts only when 'at worst' is above zero.")

url = _secret("DATABASE_URL")
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured: stored guesses cannot be shown.")
    st.stop()
try:
    stored = _days(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except Exception as exc:
    LOGGER.warning("the stored guesses could not be read (%s)", type(exc).__name__)
    st.error(f"The stored guesses could not be read ({type(exc).__name__}).")
    st.stop()
if not stored:
    st.info("No guess is stored yet. The program guesses at about 07:30 IST, before each session.")
    st.stop()

when, members = stored[-1]
st.header(f"Newest guesses, made after {when:%a %d %b %Y}" + (" (trial, not counted)" if when < rg.START else ""))
st.dataframe(view.guess_table(members), hide_index=True, width="stretch")
st.header("Were earlier guesses right?")
scores = view.scored_days(stored)
if not scores:
    st.info("No guess is five sessions old yet.")
    st.stop()
chosen = st.selectbox("Guesses made after", list(scores))
st.dataframe(view.score_table(scores[chosen]).round(2), hide_index=True, width="stretch")
st.subheader("So far")
st.dataframe(view.progress_table(_verdicts(stored)).round(2), hide_index=True, width="stretch")
st.caption(f"50% right is luck, and a good week proves nothing. The verdict of a reason is about its average gain and is worked out once, at {rg.LOOK} counted days.")

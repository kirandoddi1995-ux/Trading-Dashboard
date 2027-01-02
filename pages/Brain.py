"""The brain: what the nightly checks found, what was mended, which ideas were tested (`brain_view.py`). Research display only: no orders, no signal.

Security: signs the user in itself before reading anything; the database is read through the app's restricted role in a READ ONLY transaction."""
import streamlit as st

st.set_page_config(layout="wide", page_title="The brain")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import brain_view as view  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("brain_page")


def _url() -> str:
    """The database's address from the server's settings; never shown."""
    try:
        return str(os.environ.get("DATABASE_URL") or st.secrets.get("DATABASE_URL", ""))
    except Exception:
        return ""


@st.cache_data(ttl=300, show_spinner=False)
def _read(_address: str) -> dict:
    """Everything the page shows, kept five minutes; a failure raises, so it is never kept."""
    repo = ProductionRepository(_address, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return view.read(conn)


st.title("The brain")
st.caption("It works every night, whether the app is open or closed: it checks the whole app, tests ideas, and hands what is wrong or missing to the builder (Claude).")
url = _url()
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server.")
    st.stop()
try:
    found = _read(url)
except Exception as exc:
    LOGGER.exception("the brain's book was not read")
    st.error(f"The brain's book could not be read ({type(exc).__name__}). See the server log.")
    st.stop()
view.show(st, found, dt.datetime.now(view.IST).date())

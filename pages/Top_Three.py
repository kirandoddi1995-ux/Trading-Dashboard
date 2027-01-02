"""Top 3: up to three stocks a day with a direction, and whether the earlier ones were right (`top_three_view.py`, PREREG45 unproven). Research display only: no orders, no advice.

Security: signs the user in itself before reading anything; the database is read through the app's restricted role in a READ ONLY transaction."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Top 3", page_icon=":material/target:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import app_menu  # noqa: E402
import nse_industry  # noqa: E402
import page_stocks  # noqa: E402
import ranked_lists  # noqa: E402
import top_three_view as view  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("top_three_page")


def _url() -> str:
    """The database's address from the server's settings; never shown."""
    try:
        return str(os.environ.get("DATABASE_URL") or st.secrets.get("DATABASE_URL", ""))
    except Exception:
        return ""


@st.cache_data(ttl=300, show_spinner=False)
def _read(_address: str) -> list:
    """All stored days, kept five minutes; a failure raises, so it is never kept."""
    repo = ProductionRepository(_address, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return view.read(conn)


st.title("Top 3")
st.caption("Up to three stocks a day that may do better or worse than the market in the next five sessions, and whether the earlier ones were right.")
url = _url()
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server.")
    st.stop()
try:
    books = _read(url)
except Exception as exc:
    LOGGER.exception("the three were not read")
    st.error(f"The calls could not be read ({type(exc).__name__}). See the server log.")
    st.stop()
view.show(st, books, dt.datetime.now(page_stocks.IST).date(), {s: row["name"] for s, row in nse_industry.members().items()},
          lambda stock: app_menu.go(st, app_menu.COMPANIES, company_stock=stock, fundamentals_tab="One company"), ranked_lists.interval)

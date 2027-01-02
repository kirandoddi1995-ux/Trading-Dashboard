"""Before the results: large stocks whose results come in the next days, whether they fell before them, and what came of the earlier ones (`results_rebound_view.py`, PREREG46 unproven). Research display only: no orders, no advice.

Security: signs the user in itself before reading anything; the database is read through the app's restricted role in a READ ONLY transaction."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Before the results", page_icon=":material/event_upcoming:")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import app_menu  # noqa: E402
import nse_industry  # noqa: E402
import page_stocks  # noqa: E402
import ranked_lists  # noqa: E402
import results_rebound_view as view  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("before_results_page")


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


st.title("Before the results")
st.caption("Large companies that tell their quarterly results in the next days: did the stock fall or rise before, and did it come back?")
url = _url()
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server.")
    st.stop()
try:
    stored = _read(url)
except Exception as exc:
    LOGGER.exception("the results list was not read")
    st.error(f"The list could not be read ({type(exc).__name__}). See the server log.")
    st.stop()
view.show(st, stored, dt.datetime.now(page_stocks.IST).date(), {s: row["name"] for s, row in nse_industry.members().items()},
          lambda stock: app_menu.go(st, app_menu.COMPANIES, company_stock=stock, fundamentals_tab="One company"), ranked_lists.interval)

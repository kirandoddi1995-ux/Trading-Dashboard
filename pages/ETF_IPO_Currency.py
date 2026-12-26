"""ETF, IPO and currency page: what the evening load stored from NSE's own lists.
Research display only: no orders, no Buy label, nothing scored or ranked.

Security: this page signs the user in itself, with the app's own gate, before reading anything, and reads through the restricted runtime role in a READ ONLY transaction."""
import streamlit as st

st.set_page_config(layout="wide", page_title="ETF, IPO and currency")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import page_charts  # noqa: E402
import segments_view as sv  # noqa: E402
from production_repository import ProductionRepository  # noqa: E402

LOGGER = logging.getLogger("segments_page")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OLD_DAYS = 4


def _database() -> str:
    """The database address from the environment or the server's secrets; never shown."""
    try:
        return str(os.environ.get("DATABASE_URL") or st.secrets.get("DATABASE_URL", ""))
    except Exception:
        return ""


@st.cache_resource(show_spinner=False)
def _repository(url: str) -> ProductionRepository:
    """One repository for the process, restricted-role and schema checks on."""
    return ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)


@st.cache_data(ttl=1800, show_spinner=False)
def _stored(_repo: ProductionRepository, identity: str, today: str) -> dict:
    """The stored rows, kept for half an hour: they change once an evening."""
    return sv.read(_repo, dt.date.fromisoformat(today))


def _dated(day: dt.date | None, today: dt.date, what: str) -> bool:
    """Say how old a table is, or that there is none; True when there is something to show."""
    if day is None:
        st.info(f"No {what} are stored yet. The evening load brings them.")
        return False
    if day < today - dt.timedelta(days=OLD_DAYS):
        st.warning(f"The newest stored day is {day:%d %b %Y}: these figures are old.")
    return True


st.title("ETF, IPO and currency (research)")
st.caption("From NSE's own free lists, read every evening. A description, not a signal: nothing here is scored, ranked or a forecast. No orders, no Buy label.")
url = _database()
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured on this server, so nothing stored can be read.")
    st.stop()
today = dt.datetime.now(IST).date()
try:
    stored = _stored(_repository(url), hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], today.isoformat())
except Exception as exc:
    LOGGER.exception("segments read failed")
    st.error(f"The stored lists could not be read ({type(exc).__name__}). See the server log.")
    st.stop()

fund_tab, issue_tab, currency_tab = st.tabs(["ETFs", "IPO", "Currency"])
with fund_tab:
    table, day = sv.funds(stored["funds"])
    if _dated(day, today, "ETFs"):
        words = st.text_input("Find (name, or what it follows: gold, silver, bank, nasdaq)").strip().casefold()
        only = st.checkbox("Only funds with a reason to look twice")
        shown = table[table["fund"].str.casefold().str.contains(words, regex=False) | table["follows"].str.casefold().str.contains(words, regex=False)]
        shown = shown[shown["look twice"] != ""] if only else shown
        st.write(f"{len(shown)} of {len(table)} funds at the close of {day:%d %b %Y}.")
        st.dataframe(shown.round(2), hide_index=True, width="stretch")
        st.caption(f"'price above worth': an ETF holds shares, gold or bonds of a known worth. When its price is far above that, you pay for nothing, and the extra can vanish. Marked from {sv.TOO_DEAR:g}%. "
                   "The worth is published a day late, so it is compared with the price of the same day. For funds that hold foreign shares the two are set at different hours, so a few % can be the clock. "
                   "The changes are NSE's own; it is not said whether they count a split, so check a large fall.")
with issue_tab:
    st.subheader("Coming and open")
    table, day = sv.coming(stored["issues"], stored["bids"], today)
    if _dated(day, today, "IPO lists"):
        if table.empty:
            st.info(f"No coming issue was listed on {day:%d %b %Y}.")
        else:
            st.dataframe(table, hide_index=True, width="stretch")
        st.caption("'SME' are small companies: large lots and few buyers later, so harder to sell.")
    st.subheader("Finished in the last six months")
    table, day = sv.past(stored["issues"], stored["bids"])
    if _dated(day, today, "finished issues"):
        for size, f in sv.past_facts(table).items():
            st.write(f"**{size}**: {f['listed']} listed companies have both prices; {f['above %']:.0f}% of them are now above their issue price; the middle one is at {f['middle %']:+.1f}%.")
        st.dataframe(table.round(2), hide_index=True, width="stretch")
        st.caption("What happened, no forecast: buyers often get no shares in the issues that rise and all they ask for in those that fall, so nobody earned the middle figure. 'times': how often a group asked for the shares kept for it; "
                   "stored from 25 Dec 2026 on. Prices are not corrected for a bonus or split after the listing.")
with currency_tab:
    table, rate, day = sv.currency(stored["currency"])
    if _dated(day, today, "currency rates"):
        st.write(f"At the close of {day:%d %b %Y}.")
        st.dataframe(table.round(4), hide_index=True, width="stretch")
        if pairs := [p for p in sv.PAIR_NAMES if p in rate.columns]:
            pair = st.selectbox("Rate by day", pairs, format_func=sv.PAIR_NAMES.get)
            page_charts.line(st, rate[[pair]].dropna(), sv.PAIR_NAMES[pair], decimals=4)
        st.caption("'rate' is the reference rate in the exchange's own file. A higher dollar rate means a weaker rupee: it helps companies that sell abroad (IT, medicines) and hurts those that buy abroad (oil, airlines). "
                   "In India currency futures are meant for covering a real need in foreign money.")

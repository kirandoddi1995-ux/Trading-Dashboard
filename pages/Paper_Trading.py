"""Paper trading page: what thirteen simple intraday models and a coin toss would have made each session (PREREG8, `paper_models.py`). Pretend money: no orders, no advice, nothing written.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Paper trading")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import page_charts  # noqa: E402
import paper_models as pm  # noqa: E402
import paper_models_view as view  # noqa: E402

LOGGER = logging.getLogger("paper_page")


def _secret(name: str) -> str:
    """A server-side value (environment first, then Streamlit secrets); never shown."""
    try:
        return str(os.environ.get(name) or st.secrets.get(name, "") or "")
    except Exception:
        return ""


@st.cache_data(ttl=600, show_spinner=False)
def _days(_url: str, identity: str) -> list:
    """Every stored day (date, models, [stocks traded, stocks]), oldest first, kept ten minutes. `identity` (a one-way tag of the database URL) is the cache key; a failure raises and is not cached."""
    from production_repository import ProductionRepository
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return [tuple(r) for r in conn.execute(pm.PAGE_SQL, (pm.LANE, pm.VERSION)).fetchall()]


st.title("Paper trading (pretend money)")
st.caption("The program trades thirteen simple models and a coin toss on every F&O stock, each session, after the close. No order is placed. Nothing here is advice.")

old = view.past_look()
st.header("What two past years say")
if old is None:
    st.info("The test on 2024 and 2025 has not been run yet.")
else:
    good = [view.NAMES[m][0] for m, r in old["look"].items() if r["status"] == "CANDIDATE"]
    if good:
        st.success("Paid after costs and beat the coin: " + ", ".join(good) + ". Next: one check on 2026, which was kept aside.")
    else:
        st.warning("No model passed: none was shown to pay after costs and to beat the coin. The table says how each did.")
    st.dataframe(view.look_table(old["look"], old["described"]).round(3), hide_index=True, width="stretch")
    st.caption(f"{old['days']:,} stock-days, {old['period']}, 0.20% costs a trade. 'At worst' and 'at best' is the range the average may lie in. A model is only useful when 'at worst' is above zero.")

gap = view.gap_look()
if gap:
    st.subheader("The last intraday idea: gaps without news")
    st.write(gap[0])
    st.dataframe(gap[1].round(3), hide_index=True, width="stretch")
    st.caption("2022 and 2023, 0.20% costs a trade. A stock opens 1% or more away from yesterday's price; the bet is that it comes back the same day. News means any announcement of the company at the exchange since the last close; few traders means less than 1.2 times the usual volume in the first 15 minutes. Only the first row was tested; the others are for comparison.")

held = view.hold_look()
if held:
    st.subheader("Holding a month after company results")
    st.write(held[0])
    st.dataframe(held[1].round(3), hide_index=True, width="stretch")
    st.caption("2016 to February 2025, 0.50% costs a trade. A stock that jumps or falls clearly on its results is held for 20 sessions in the same direction, against the average stock. Only the first row was tested; the others are described. An average is one of days, so a day with one guess weighs as much as a day with twenty.")

st.header("Every session from now on")
url = _secret("DATABASE_URL")
if not url.startswith(("postgresql://", "postgres://")):
    st.info("The database is not configured: stored days cannot be shown.")
    st.stop()
try:
    stored = _days(url, hashlib.sha256(url.encode("utf-8")).hexdigest()[:16])
except Exception as exc:
    LOGGER.warning("the stored days could not be read (%s)", type(exc).__name__)
    st.error(f"The stored days could not be read ({type(exc).__name__}).")
    st.stop()
if not stored:
    st.info("No session is stored yet. The program trades after the close, at about 19:30 IST.")
    st.stop()
days = [(d, members) for d, members, _ in stored]
chosen = st.selectbox("Day", [d for d, _ in reversed(days)], format_func=lambda d: f"{d:%a %d %b %Y}" + (" (trial, not counted)" if d < pm.START else ""))
members, universe = next((m, u) for d, m, u in stored if d == chosen)
st.dataframe(view.day_table(members).round(2), hide_index=True, width="stretch")
st.caption(f"{universe[0]} of {universe[1]} stocks traded. Averages are over every signal of the day; the account takes only a model's first five signals, 2,00,000 rupees each, after costs. One day is mostly luck: compare with the coin.")
model = st.selectbox("Show the account's trades of", pm.MODELS, format_func=lambda m: view.NAMES[m][0])
trades = view.account_table(members, model)
if trades.empty:
    st.write("No signal that day.")
else:
    st.dataframe(trades, hide_index=True, width="stretch")

progress = view.forward_look(days)
if progress["days"]:
    st.subheader("Running account of each model, rupees")
    page_charts.line(st, view.running(days), "rupees", decimals=0)
if progress["status"] == "COUNTING":
    st.caption(f"{progress['days']} of {progress['needed']} counted days. Until then a leading model is probably only lucky; the verdict is worked out once, at {progress['needed']}.")
else:
    st.dataframe(view.look_table(progress["look"]).round(3), hide_index=True, width="stretch")
with st.expander("The models in words"):
    st.dataframe(view.models_table(), hide_index=True, width="stretch")
    st.caption("Five-minute candles. In one minute after the candle closes; the stop follows the size of the day's candles (0.4% to 1.5%), the target is twice as far, everything is out at 15:10. Rules: PREREG8_PAPER_MODELS_2026-12-24.md.")

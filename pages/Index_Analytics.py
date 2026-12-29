"""Index analytics page: breadth, valuation context and period returns from the NSE index closes stored every evening, and from `ind_close_all` files the user uploads.
Research display only: descriptive, nothing scored, no orders; the database is read in a READ ONLY transaction, uploaded files are read in memory and dropped.

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Index analytics")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402

import pandas as pd  # noqa: E402

import index_analytics as ia  # noqa: E402
import page_charts  # noqa: E402

LOGGER = logging.getLogger("index_page")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAYS_BACK = 400                 # calendar days: a year of sessions and a margin
STALE_DAYS = 5
MAX_FILES = 60
MAX_BYTES = 2_000_000


def _database_url() -> str:
    """The configured address (environment first, then Streamlit secrets), or an empty text."""
    value = os.environ.get("DATABASE_URL", "")
    if not value:
        try:
            value = st.secrets.get("DATABASE_URL", "")
        except Exception:
            value = ""
    return str(value) if str(value).startswith(("postgresql://", "postgres://")) else ""


@st.cache_data(ttl=1800, show_spinner=False)
def _stored(identity: str, today_iso: str, _url: str) -> list:
    """The stored closes of the last year, kept half an hour; a failure raises, so it is never kept."""
    from production_repository import ProductionRepository
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    return ia.stored_rows(ia.read(repo, dt.date.fromisoformat(today_iso) - dt.timedelta(days=DAYS_BACK)))


def _show_rotation(rows: list) -> None:
    """The sectors beside the Nifty 50 as a map, each with its last weeks, and the same in words."""
    found = pd.DataFrame(ia.rotation(rows))
    if found.empty:
        return
    import altair as alt
    st.subheader("Sector rotation: who leads, who catches up")
    last = found.groupby("sector", sort=False).tail(1)
    last = last.assign(short=last["sector"].replace({"Consumer Durables": "Durables"}))
    most = [max(float(found[c].abs().max()) * 1.15, 1.0) for c in ("ahead", "turning")]
    x, y = alt.X("ahead:Q", title="ahead of the Nifty 50, %", scale=alt.Scale(domain=[-most[0], most[0]])), alt.Y("turning:Q", title="change of that in two weeks, points", scale=alt.Scale(domain=[-most[1], most[1]]))
    colors = alt.Color("place:N", title=None, scale=alt.Scale(domain=list(ia.PLACES.values()), range=["#22c55e", "#f59e0b", "#ef4444", "#38bdf8"]), legend=alt.Legend(orient="bottom", labelLimit=0, columns=2))
    tips = [alt.Tooltip("sector:N"), alt.Tooltip("day:T"), alt.Tooltip("ahead:Q", format="+.1f"), alt.Tooltip("turning:Q", format="+.1f"), alt.Tooltip("place:N")]
    cross = [alt.Chart(pd.DataFrame({"v": [0]})).mark_rule(color="#475569").encode(**{axis: "v:Q"}) for axis in ("x", "y")]
    found = found.assign(day=pd.to_datetime(found["day"]))
    trail = alt.Chart(found).mark_line(color="#64748b", opacity=0.6, strokeWidth=1.2).encode(x=x, y=y, detail="sector:N", order="day:T")
    dots = alt.Chart(last.assign(day=pd.to_datetime(last["day"]))).mark_circle(size=130).encode(x=x, y=y, color=colors, tooltip=tips)
    st.altair_chart(alt.layer(*cross, trail, dots, dots.mark_text(dy=-13, fontSize=11, color="#cbd5e1").encode(text="short:N", color=alt.value("#cbd5e1"))).properties(height=460), width="stretch")
    for place in ia.PLACES.values():
        there = last[last["place"] == place].sort_values("ahead", ascending=False)["sector"]
        if len(there):
            st.markdown(f"- **{place[0].upper() + place[1:]}:** {', '.join(there)}")
    st.caption(f"Ahead: the sector's price measured in Nifty 50s, against its own average of {ia.USUAL} sessions. The grey line is the way of the last {ia.TRAIL} weeks. It says what was: whether leading sectors go on leading has not been tested here, so it is no signal.")


def _show_stored() -> bool:
    """The tables from the stored closes; False when there is nothing to show."""
    url, today = _database_url(), dt.datetime.now(IST).date()
    if not url:
        return False
    try:
        rows = _stored(hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], today.isoformat(), url)
    except Exception as exc:
        LOGGER.exception("stored index closes could not be read")
        st.warning(f"The stored index closes could not be read ({type(exc).__name__}). See the server log.")
        return False
    table = pd.DataFrame(ia.trends(rows))
    if table.empty:
        return False
    day = ia.latest_day(rows)
    equity = [r for r in rows if r["date"] == day and ia.kind(r["name"]) == "equity"]
    b = ia.breadth(equity)
    st.subheader(f"{day:%d %b %Y}: {b['up']} of {b['indices']} indices up")
    if (today - day).days > STALE_DAYS:
        st.warning(f"The newest stored day is {(today - day).days} days old: the evening load may have stopped.")
    if st.checkbox("Stored closes: sector-like names only", value=True, key="stored_sectors"):
        table = table[table["index"].map(ia.sector_like)]
    st.dataframe(table, hide_index=True, width="stretch")
    st.caption(f"By name, not a ranking; click a column to sort. Price indices, so dividends are left out. {len({r['date'] for r in rows})} days are stored; a longer return is blank until enough are. "
               f"'P/E place in its own days': 100 = its highest P/E of the stored days, at least {ia.MIN_PE_DAYS} of them. Cheap can stay cheap.")
    _show_rotation(rows)
    names = sorted({r["name"] for r in equity})
    chosen = st.multiselect("Compare over the stored days (first shared day = 100)", names, default=[n for n in names if ia.key(n) in (ia.BENCHMARK, "nifty bank", "nifty it")], key="stored_lines")
    lines = pd.DataFrame({n: {r["date"]: r["close"] for r in rows if r["name"] == n} for n in chosen}).sort_index().dropna()
    if len(lines) > 1:
        page_charts.line(st, lines / lines.iloc[0] * 100.0, "first day = 100")
    return True


st.title("Index analytics")
st.caption("Descriptive only: NSE's own index closes, read every evening. Not a signal: a hypothesis must be pre-registered first.")
if not _show_stored():
    st.info("No stored index closes to show; the files below still work.")
st.subheader("Files of your own")
st.caption("For older days: NSE's daily files named ind_close_all_<ddmmyyyy>.csv (niftyindices.com > Reports). Nothing of them is stored.")
uploads = st.file_uploader("Daily index files (CSV)", type=["csv"], accept_multiple_files=True)
if not uploads:
    st.info("Upload one or more daily files to see the latest day and the returns across the days you upload.")
    st.stop()
if len(uploads) > MAX_FILES:
    st.error(f"At most {MAX_FILES} files at a time.")
    st.stop()
texts = [u.getvalue()[:MAX_BYTES].decode("utf-8", errors="replace") for u in uploads]
rep = ia.report(texts)
if rep["latest"] is None:
    st.warning("No readable index rows in these files. Expected NSE's ind_close_all layout (Index Name, Index Date, Closing Index Value, ...).")
    st.stop()
if rep["files_with_rows"] < rep["files"]:
    st.warning(f"{rep['files'] - rep['files_with_rows']} of {rep['files']} files had no readable rows and were skipped.")

if rep["dropped_rows"]:
    st.caption(f"{rep['dropped_rows']} unreadable row(s) were skipped.")
b = rep["breadth"]
st.subheader(f"Latest day: {rep['latest']:%d %b %Y} ({len(rep['days'])} day(s) uploaded)")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Up", f"{b['up']} of {b['indices']} with a change")
c2.metric("Down", b["down"])
c3.metric("Flat", b["flat"])
c4.metric("Share up", "n/a" if b["share_up"] is None else f"{b['share_up']:.0%}")

st.subheader("Valuation context (latest day)")
st.caption("P/E percentile = share of indices with a P/E at or below this one. Cheap can stay cheap; this is context, not a call.")
val = pd.DataFrame(rep["valuation"])
if not val.empty:
    sector_only = st.checkbox("Uploaded files: sector-like names only", value=False)
    if sector_only:
        val = val[val["name"].map(ia.sector_like)]
    st.dataframe(val, hide_index=True, width="stretch")

st.subheader("Return over the uploaded days")
ret = pd.DataFrame(rep["returns"])
if ret.empty:
    st.info("Upload files from at least two different days to see returns.")
else:
    st.caption("First to last close in your files, no adjustment; excess = return minus Nifty 50 over the same dates.")
    st.dataframe(ret.drop(columns=["kind"]), hide_index=True, width="stretch")

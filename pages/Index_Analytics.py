"""Index analytics page: breadth, valuation context and period returns from NSE `ind_close_all` daily files the user uploads.
Research display only: descriptive, nothing scored, no orders, no database, nothing stored (files are read in memory and dropped).

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Index analytics")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import pandas as pd  # noqa: E402

import index_analytics as ia  # noqa: E402

MAX_FILES = 60
MAX_BYTES = 2_000_000

st.title("Index analytics")
st.caption("Descriptive only. Upload NSE daily files named ind_close_all_<ddmmyyyy>.csv (niftyindices.com > Reports). Nothing is stored. Not a signal: a hypothesis must be pre-registered first.")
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
    sector_only = st.checkbox("Sector-like names only", value=False)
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

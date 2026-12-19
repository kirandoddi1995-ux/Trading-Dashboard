"""Mutual-fund analytics page: returns, rolling returns, risk and benchmark statistics from NAV files the user uploads.
Research display only: descriptive, nothing ranked or scored, no orders, no database, nothing stored (files are read in memory and dropped).

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Mutual fund analytics")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import pandas as pd  # noqa: E402

import mf_metrics as mf  # noqa: E402

MAX_FILES = 20
MAX_BYTES = 5_000_000

st.title("Mutual fund analytics")
st.caption("Descriptive only. Upload NAV history per fund (CSV with Date and NAV columns, or the mfapi.in JSON). Use the growth option and compare funds of one SEBI category only. Nothing is stored or ranked; a hypothesis must be pre-registered before any of this is read as a signal.")
funds = st.file_uploader("Fund NAV files", type=["csv", "json", "txt"], accept_multiple_files=True)
bench_file = st.file_uploader("Benchmark file (optional, Date and Close columns)", type=["csv", "json", "txt"])
st.caption("SEBI benchmarks funds against total-return indices; a price index overstates alpha by about the dividend yield.")
rf = st.number_input("Risk-free rate, % a year", min_value=0.0, max_value=20.0, value=6.5, step=0.25)
if not funds:
    st.info("Upload one or more fund NAV files to see returns and risk.")
    st.stop()
if len(funds) > MAX_FILES:
    st.error(f"At most {MAX_FILES} fund files at a time.")
    st.stop()


bench = None
if bench_file:
    try:
        bench, bench_dropped = mf.parse_bytes(bench_file.getvalue(), MAX_BYTES)
    except ValueError:
        bench, bench_dropped = pd.Series(dtype=float), 0
    if bench.empty:
        st.warning("The benchmark file was too large or had no readable rows; showing funds without it.")
    elif bench_dropped:
        st.warning(f"{bench_dropped} unreadable benchmark row(s) were skipped.")
rows, skipped = [], []
for up in funds:
    try:
        series, dropped = mf.parse_bytes(up.getvalue(), MAX_BYTES)
    except ValueError:
        series, dropped = pd.Series(dtype=float), 0
    if len(series) < 2:
        skipped.append(up.name)
        continue
    out = mf.analyse(series, bench, rf)
    b = out["benchmark"] or {}
    rows.append({"Fund file": up.name, "From": out["from"], "To": out["to"], "Points": out["points"],
                 **{f"{k} %/yr": v for k, v in out["returns"].items()},
                 "Volatility %": out["risk"]["volatility_pct"], "Sharpe": out["risk"]["sharpe"], "Max drawdown %": out["risk"]["max_drawdown_pct"],
                 "Beta": b.get("beta"), "Alpha %": b.get("alpha_pct"), "Tracking error %": b.get("tracking_error_pct"), "Up capture": b.get("up_capture"), "Down capture": b.get("down_capture"),
                 "Rows skipped": dropped, "_rolling": out["rolling"]})
if skipped:
    st.warning("Too large (over 5 MB) or no readable NAV rows in: " + ", ".join(skipped))
if not rows:
    st.stop()

st.subheader("Summary")
st.caption("Point returns run from the last date back 1, 3, 5, 10 years (blank when the history is shorter). Volatility, Sharpe and drawdown need 30 returns; benchmark columns need 60 shared dates.")
table = pd.DataFrame(rows)
st.dataframe(table.drop(columns=["_rolling"]), hide_index=True, width="stretch")

st.subheader("Rolling returns")
st.caption("Annualised return over every window of that length: how much the answer depends on when you started.")
roll = [{"Fund file": r["Fund file"], "Window": w, "Windows": s["windows"], "Min %/yr": s["min"], "Median %/yr": s["median"], "Max %/yr": s["max"],
         "Windows below 0, %": round(100 * s["share_negative"], 1)}
        for r in rows for w, s in r["_rolling"].items() if s]
if roll:
    st.dataframe(pd.DataFrame(roll), hide_index=True, width="stretch")
else:
    st.info("Not enough history for a 1-year rolling window.")

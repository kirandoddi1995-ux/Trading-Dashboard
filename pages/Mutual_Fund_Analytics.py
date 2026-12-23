"""Mutual-fund analytics page: returns, rolling returns, risk and benchmark statistics, a SIP after exit load and tax, and the overlap of two funds, from files the user uploads.
Research display only: descriptive, nothing ranked or scored, no orders, no database, nothing stored (files are read in memory and dropped).

Security: Streamlit runs each page as its own script, so this page signs the user in itself, with the app's own gate, before reading anything."""
import streamlit as st

st.set_page_config(layout="wide", page_title="Mutual fund analytics")

from deployment_security import require_streamlit_auth  # noqa: E402

require_streamlit_auth(st)

import pandas as pd  # noqa: E402

import fund_costs as fc  # noqa: E402
import mf_metrics as mf  # noqa: E402

MAX_FILES = 20
MAX_BYTES = 5_000_000


def _overlap() -> None:
    """Two holdings files side by side; works without any NAV file."""
    st.subheader("Do two funds hold the same things?")
    left, right = st.columns(2)
    files = [left.file_uploader("First fund's holdings (CSV)", type=["csv"], key="hold_a"), right.file_uploader("Second fund's holdings (CSV)", type=["csv"], key="hold_b")]
    st.caption("Each file needs an ISIN (or name) column and a weight % column: fund houses publish these every month. With names, both files must spell them the same way.")
    if not all(files):
        return
    held = []
    for f in files:
        try:
            if f.size > MAX_BYTES:
                raise ValueError("the file is over 5 MB")
            held.append(fc.parse_holdings(f.getvalue().decode("utf-8-sig", errors="replace")))
        except ValueError as exc:
            st.error(f"{f.name}: {exc}.")
    if len(held) == 2:
        share, table = fc.overlap(*held)
        st.metric("Same money in the same holdings", f"{share:.0f}%", f"{len(table)} shared of {len(held[0])} and {len(held[1])}", delta_color="off")
        st.dataframe(table.round(2), hide_index=True, width="stretch")

st.title("Mutual fund analytics")
st.caption("Descriptive only. Upload NAV history per fund (CSV with Date and NAV columns, or the mfapi.in JSON). Use the growth option and compare funds of one SEBI category only. Nothing is stored or ranked; a hypothesis must be pre-registered before any of this is read as a signal.")
funds = st.file_uploader("Fund NAV files", type=["csv", "json", "txt"], accept_multiple_files=True)
bench_file = st.file_uploader("Benchmark file (optional, Date and Close columns)", type=["csv", "json", "txt"])
st.caption("SEBI benchmarks funds against total-return indices; a price index overstates alpha by about the dividend yield.")
rf = st.number_input("Risk-free rate, % a year", min_value=0.0, max_value=20.0, value=6.5, step=0.25)
if not funds:
    st.info("Upload one or more fund NAV files to see returns and risk.")
    _overlap()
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
rows, skipped, navs = [], [], {}
for up in funds:
    try:
        series, dropped = mf.parse_bytes(up.getvalue(), MAX_BYTES)
    except ValueError:
        series, dropped = pd.Series(dtype=float), 0
    if len(series) < 2:
        skipped.append(up.name)
        continue
    label = next(n for n in (up.name, *(f"{up.name} ({i})" for i in range(2, MAX_FILES + 2))) if n not in navs)          # two files may share a name
    navs[label] = series
    out = mf.analyse(series, bench, rf)
    b = out["benchmark"] or {}
    rows.append({"Fund file": label, "From": out["from"], "To": out["to"], "Points": out["points"],
                 **{f"{k} %/yr": v for k, v in out["returns"].items()},
                 "Volatility %": out["risk"]["volatility_pct"], "Sharpe": out["risk"]["sharpe"], "Sortino": out["risk"]["sortino"], "Max drawdown %": out["risk"]["max_drawdown_pct"],
                 "Beta": b.get("beta"), "Alpha %": b.get("alpha_pct"), "Tracking error %": b.get("tracking_error_pct"), "Information ratio": b.get("information_ratio"), "Up capture": b.get("up_capture"), "Down capture": b.get("down_capture"),
                 "Rows skipped": dropped, "_rolling": out["rolling"]})
if skipped:
    st.warning("Too large (over 5 MB) or no readable NAV rows in: " + ", ".join(skipped))
if not rows:
    _overlap()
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

st.subheader("A monthly SIP, after exit load and tax")
s1, s2, s3, s4 = st.columns(4)
chosen = s1.selectbox("Fund", list(navs), key="sip_fund")
monthly = float(s2.number_input("Every month (INR)", min_value=100.0, value=10_000.0, step=500.0, key="sip_amount"))
load_pct = float(s3.number_input("Exit load (%)", min_value=0.0, max_value=10.0, value=1.0, step=0.25, key="sip_load"))
load_days = int(s4.number_input("on units held under (days)", min_value=0, max_value=1500, value=365, step=5, key="sip_days"))
try:
    plan = fc.sip(navs[chosen], monthly, load_pct=load_pct, load_days=load_days)
except ValueError as exc:
    st.info(f"No SIP result: {exc}.")
else:
    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Put in", f"{plan['invested']:,.0f}", f"{plan['instalments']} months", delta_color="off")
    p2.metric("Worth at the last NAV", f"{plan['value']:,.0f}", "n/a" if plan["xirr_before"] is None else f"{plan['xirr_before']:.1f}% a year (XIRR)", delta_color="off")
    p3.metric("Exit load and tax", f"{plan['load'] + plan['tax']:,.0f}")
    p4.metric("Kept if all sold", f"{plan['kept']:,.0f}", "n/a" if plan["xirr_after"] is None else f"{plan['xirr_after']:.1f}% a year (XIRR)", delta_color="off")
    st.caption("Tax as for a resident selling an equity fund in FY 2026-27: 20% on units held up to 12 months, 12.5% on longer gains above Rs 1.25 lakh in the year, plus 4% cess. Not for debt, gold or international funds; "
               "surcharge and your other gains this year are not counted. A calculation, not tax advice.")
    if navs[chosen].index[0] < fc.OLD_UNITS_BEFORE:
        st.warning("This history starts before February 2018. Units bought then may use the NAV of 31 January 2018 as their cost, which is not done here: the tax shown can be too high.")

st.subheader("What the expense ratio costs")
e1, e2, e3, e4 = st.columns(4)
drag = fc.expense_drag(float(e1.number_input("Amount (INR)", min_value=1.0, value=1_000_000.0, step=50_000.0, key="ter_amount")), float(e2.number_input("Years", min_value=1, max_value=50, value=15, key="ter_years")),
                       float(e3.number_input("Return before expenses (% a year)", min_value=-50.0, max_value=50.0, value=12.0, step=0.5, key="ter_gross")), float(e4.number_input("Expense ratio (%)", min_value=0.0, max_value=5.0, value=1.5, step=0.05, key="ter_pct")))
st.write(f"It grows to {drag['with']:,.0f} instead of {drag['without']:,.0f}: the expense ratio takes {drag['lost']:,.0f}. Published NAVs already have it taken off.")

_overlap()

"""The page "Before the results": stocks whose quarterly results come in the next days, whether they fell or rose before them, and what came of the earlier ones (PREREG46, `results_rebound.py`). Made each morning on main; only read here.

Failure model (written before the code):
- A list read as advice: the word "trial" stands above it until the registered day, and no stock is called a purchase.
- Yesterday's list looks like today's when a morning failed: the day it was made from is named, and an old one warns.
- A few cases prove nothing: what luck alone gives stands beside the count.
- A case without a price at its end is shown as such, never left out.
- No results on a day is no fault: it is said in words.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import results_rebound as rr

OLD, SHOWN = 5, 60          # calendar days after which the newest list is old; ended cases listed
SIDES = {1: "fell", -1: "rose", 0: "neither"}
GROUPS = ((1, "fell before"), (0, "neither"), (-1, "rose before"))


def read(conn: Any) -> list[tuple[dt.date, Any, Any]]:
    """[(day, cases, book)], the oldest first."""
    return rr.rows(conn)


def move(case: Mapping[str, Any]) -> float:
    """What the stock did against the average one in the three sessions before, in %: its usual swings times their size."""
    return 100.0 * case["z"] * case["w"]


def lines(cases: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> pd.DataFrame:
    """The cases that wait for their results, the deepest fall first."""
    return pd.DataFrame([{"stock": c["s"], "company": names.get(c["s"], ""), "results on": f"{dt.date.fromisoformat(c['on']):%a %d %b}", "last 3 days against the market": f"{move(c):+.1f}%", "before its results it": SIDES[c["side"]]}
                         for c in sorted(cases, key=lambda c: c["z"])])


def waiting(stored: Sequence[tuple[dt.date, Any, Any]]) -> list[Mapping[str, Any]]:
    """The cases of all days that are not over, those of the newest day first."""
    over = {d for _, _, book in stored for d in book["over"]}
    return [c for day, cases, _ in reversed(stored) if day.isoformat() not in over for c in cases]


def ended(stored: Sequence[tuple[dt.date, Any, Any]]) -> list[Mapping[str, Any]]:
    """Every case that is over, the newest first."""
    return sorted((c for _, _, book in stored for c in book["done"]), key=lambda c: c["day"], reverse=True)


def groups(done: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """Fell, neither, rose: how many, how many beat the market, by how much on average, and what luck gives 9 times in 10."""
    out = []
    for side, words in GROUPS:
        lead = [c["lead"] for c in done if c["side"] == side and c["lead"] is not None]
        n = len(lead)
        swing = 100.0 * 1.645 * 0.5 / n ** 0.5 if n else 0.0
        out.append({"before its results the stock": words, "cases": str(n), "beat the market": f"{100 * sum(x > 0 for x in lead) / n:.0f} in 100" if n else "", "on average against the market": f"{sum(lead) / n:+.1f}%" if n else "",
                    "luck alone gives": f"{max(50 - swing, 0):.0f} to {min(50 + swing, 100):.0f} in 100" if n else ""})
    return pd.DataFrame(out)


def ended_lines(done: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """What came of them."""
    sign = lambda v: "no price" if v is None else f"{v:+.1f}%"          # noqa: E731
    return pd.DataFrame([{"stock": c["s"], "results on": f"{dt.date.fromisoformat(c['on']):%d %b}", "before its results it": SIDES[c["side"]], "over the results days": sign(c["made"]), "against the market": sign(c["lead"])} for c in done[:SHOWN]])


def show(st: Any, stored: Sequence[tuple[dt.date, Any, Any]], today: dt.date, names: Mapping[str, str], open_stock: Any, interval: Any) -> None:
    """The page under its title."""
    if not stored:
        st.info("The first list is made before the market opens on Monday 4 January 2027.")
        return
    day = stored[-1][0]
    if today > rr.END:
        st.info("The trial ended on 30 June 2027. No new lists are made.")
    else:
        if (today - day).days > OLD:
            st.warning(f"The newest list is from the close of {day:%d %B}: the morning job did not run.")
        st.caption("A trial, not proven. A published strategy for large American stocks buys those that fell just before their results and holds them over the results days. Whether that works in India is counted here, on new days only. "
                   "Counted from the opening price of the day before the results to the close of the day after them.")
    coming = waiting(stored)
    st.subheader("Results around these days")
    if coming:
        st.dataframe(lines(coming, names), hide_index=True, width="stretch")
        st.caption("Only large stocks (NIFTY 500) with enough trade. \"Fell\" and \"rose\" mean clearly more than this stock's usual three days.")
        which, button = st.columns([3, 1], vertical_alignment="bottom")
        chosen = which.selectbox("Look at one company", sorted({c["s"] for c in coming}), index=None, placeholder="Choose a stock", key="results_stock")
        if button.button("Company", icon=":material/domain:", disabled=chosen is None, width="stretch", key="results_open"):
            open_stock(chosen)
    else:
        st.write("No large company has results two trading days from the last list. The busy weeks are mid-January to mid-February and mid-April to end of May.")
    done = ended(stored)
    st.subheader("Did they come back?")
    if done:
        st.dataframe(groups(done), hide_index=True, width="stretch")
        if blank := sum(c["lead"] is None for c in done):
            st.caption(f"{blank} ended without a price (a split or no trade) and {'is' if blank == 1 else 'are'} not in the table above.")
        with st.expander(f"Each case ({len(done)})"):
            if len(done) > SHOWN:
                st.caption(f"The newest {SHOWN}.")
            st.dataframe(ended_lines(done), hide_index=True, width="stretch")
    else:
        st.write("No case is over yet: each runs for three sessions.")
    said = rr.verdict([b for d, _, b in stored if d <= rr.END], today, interval)
    if said["calls"] == "COUNTING":
        st.caption(f"Judged once, on 30 June 2027. Counted so far: {said['cases']} of at least {rr.CASES} cases, {said['fell']} of at least {rr.CALLS} that fell.")
    else:
        word = {"PASSED": "passed", "NOT SHOWN": "not shown", "TOO FEW": "too few cases to say"}
        st.markdown(f"**The verdict of 30 June 2027.** Buying the ones that fell: {word[said['calls']]}. The order of all of them: {word[said['order']]}.")

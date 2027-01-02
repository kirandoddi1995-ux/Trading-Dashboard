"""The page "Top 3": the day's up to three stocks with a direction, what came of the earlier ones, and how much each reason counts by now (PREREG45, `top_three.py`). Made each morning on main; only read here.

Failure model (written before the code):
- A call read as proven: the chance is shown as it is (near 50 at the start), and the word "trial" stands above the calls until the registered day.
- Yesterday's calls look like today's when a morning failed: the day they were made from is named, and an old one warns.
- "Right" can mean two things: that the stock went that way, and that it did better than the average one; both are counted, calls without a figure apart.
- A few calls prove nothing: what luck alone gives stands beside the count.
- Company names and reasons are our own words; nothing from a filing is shown.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import top_three as three

OLD, SHOWN = 5, 30          # calendar days after which the newest day is old; ended calls listed


def read(conn: Any) -> list[tuple[dt.date, Mapping[str, Any]]]:
    """[(day, book)], the oldest first."""
    return [(day, three._held(book)[0]) for day, book in conn.execute(three.PAGE_SQL, (three.LANE, three.VERSION)).fetchall()]


def ended(books: Sequence[tuple[dt.date, Mapping[str, Any]]]) -> list[Mapping[str, Any]]:
    """Every call that is over, the newest first."""
    return sorted((c for _, b in books for c in b["done"]), key=lambda c: c["day"], reverse=True)


def running(books: Sequence[tuple[dt.date, Mapping[str, Any]]]) -> list[tuple[dt.date, Mapping[str, Any]]]:
    """The calls of earlier days that are not over, the newest first."""
    over = {(c["day"], c["s"]) for c in ended(books)}
    return [(day, c) for day, b in reversed(books[:-1]) for c in b["calls"] if (day.isoformat(), c["s"]) not in over]


def score(done: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """{"n", "went", "better", "lead", "blank", "luck": (low, high)}: of the calls with a figure, how many went the way they said, how many did better than the average stock in it, by how much; and the share that luck alone gives 9 times in 10."""
    known = [c for c in done if c["lead"] is not None]
    n = len(known)
    swing = 100.0 * 1.645 * 0.5 / n ** 0.5 if n else 0.0
    return {"n": n, "blank": len(done) - n, "went": sum(c["side"] * c["made"] > 0 for c in known), "better": sum(c["side"] * c["lead"] > 0 for c in known),
            "lead": sum(c["side"] * c["lead"] for c in known) / n if n else None, "luck": (max(50.0 - swing, 0.0), min(50.0 + swing, 100.0))}


def why(call: Mapping[str, Any]) -> list[str]:
    """The call's reasons in words, the strongest first."""
    return [high if value > 0 else low for name, _, value in call["why"] for _, high, low in (three.REASONS[name],)]


def _way(side: int) -> str:
    """Up or down."""
    return "up" if side > 0 else "down"


def ended_lines(done: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """What came of the calls."""
    sign = lambda v: "no price" if v is None else f"{v:+.1f}%"          # noqa: E731
    return pd.DataFrame([{"stock": c["s"], "called": f"{dt.date.fromisoformat(c['day']):%d %b}", "said": _way(c["side"]), "the stock": sign(c["made"]), "against the average stock": sign(c["lead"]),
                          "right?": "" if c["lead"] is None else "yes" if c["side"] * c["lead"] > 0 else "no"} for c in done[:SHOWN]])


def weight_lines(weights: Mapping[str, float]) -> pd.DataFrame:
    """How much each reason counts now and did at the start, in hundredths of a stock's usual week."""
    rows = [{"reason": high if high == low else f"{high} (or {low})", "at the start": f"{100 * start:+.1f}", "now": f"{100 * weights[name]:+.1f}"} for name, (start, high, low) in three.REASONS.items()]
    return pd.DataFrame(rows)


def _card(st: Any, call: Mapping[str, Any], names: Mapping[str, str], open_stock: Any) -> None:
    """One call."""
    up = call["side"] > 0
    with st.container(border=True):
        st.markdown(f"#### :{'green' if up else 'red'}[:material/{'trending_up' if up else 'trending_down'}:] {call['s']}")
        st.caption(names.get(call["s"], ""))
        st.markdown(f"**May go {_way(call['side'])}** against the market in the next 5 sessions")
        st.metric("Chance", f"{call['chance']:.0f} in 100", help="How often it should do " + ("better" if up else "worse") + " than the average stock, if the weights below are right. 50 is a coin toss.")
        if "low" in call:
            st.markdown(f"Last close ₹{call['p']:,.2f}. Usual range in a week: **₹{call['low']:,.0f} to ₹{call['high']:,.0f}**")
        else:
            st.markdown(f"Last close ₹{call['p']:,.2f}")
        for line in why(call):
            st.markdown("- " + line)
        if st.button(f"Open {call['s']}", key=f"three_{call['s']}", width="stretch"):
            open_stock(call["s"])


def show(st: Any, books: Sequence[tuple[dt.date, Mapping[str, Any]]], today: dt.date, names: Mapping[str, str], open_stock: Any, interval: Any) -> None:
    """The page under its title."""
    if not books:
        st.info("The first three are made before the market opens on Monday 4 January 2027.")
        return
    day, book = books[-1]
    if today > three.END:
        st.info("The trial ended on 30 June 2027. No new calls are made.")
    elif (today - day).days > OLD:
        st.warning(f"The newest calls are from the close of {day:%d %B}: the morning job did not run.")
    if today <= three.END:
        st.caption("A trial, not proven. Each morning about 500 stocks are weighed by company facts: what their promoters bought, profits, orders, trouble, results, big deals, delivery and strength. It starts almost at a coin toss and learns from every finished day.")
        st.subheader(f"After the close of {day:%A %d %B}")
        if book["calls"]:
            for place, call in zip(st.columns(three.CALLS), book["calls"], strict=False):          # three places, often fewer calls
                with place:
                    _card(st, call, names, open_stock)
        else:
            st.info("None today: no stock had two reasons that agree and were strong enough together.")
    done = ended(books)
    found = score(done)
    st.subheader("Was it right?")
    if found["n"]:
        a, b, c = st.columns(3)
        a.metric("Calls that are over", found["n"], f"{found['blank']} without a price" if found["blank"] else None, delta_color="off", delta_arrow="off")
        b.metric("Went the way it said", f"{100 * found['went'] / found['n']:.0f} in 100")
        c.metric("Beat the average stock", f"{100 * found['better'] / found['n']:.0f} in 100", f"{found['lead']:+.1f}% a call", delta_color="off", delta_arrow="off")
        st.caption(f"With {found['n']} calls, luck alone gives {found['luck'][0]:.0f} to {found['luck'][1]:.0f} in 100. \"Beat\" means better than the average stock for an up call, worse for a down call.")
        st.dataframe(ended_lines(done), hide_index=True, width="stretch")
    else:
        st.write("No call is over yet: each runs for five sessions.")
    if still := running(books):
        st.markdown("**Still running:** " + ", ".join(f"{c['s']} ({_way(c['side'])}, {d:%d %b})" for d, c in still))
    said = three.verdict([b for d, b in books if d <= three.END], today, interval)
    if said["calls"] == "COUNTING":
        st.caption(f"Judged once, on 30 June 2027. Days counted so far: {said['days']}.")
    else:
        st.markdown(f"**The verdict of 30 June 2027.** The three calls: {'passed' if said['calls'] == 'PASSED' else 'not shown'}. The order of all stocks: {'passed' if said['order'] == 'PASSED' else 'not shown'}.")
    with st.expander("How much each reason counts"):
        st.caption(f"Learnt from {book['learned']} finished days. Above 0 speaks for the stock, below 0 against it; the unit is a hundredth of the stock's usual move in a week. Nobody changes these by hand.")
        st.dataframe(weight_lines(book["weights"]), hide_index=True, width="stretch")

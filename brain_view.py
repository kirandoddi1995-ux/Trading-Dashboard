"""The page "The brain": what the nightly checks found, what the builder mended, and which ideas were tested. Written by `brain.py`, `idea_lab.py` (main) and the builder (Claude); only read here. Tables in sql/brain.sql.

Failure model (written before the code):
- A brain that stopped nights ago would look busy for ever: the last night is named, and an old one warns.
- "Nothing found" after a check that could not be made is no good news: such a check is a line of the list, and the count of checks made stands beside it.
- A passed idea read as a signal: the words under the table say what a pass is, and that luck passes now and then.
- An answer given to an earlier time of the same fault stands beside one that went by itself later: it is shown only for what was mended or left.
- The list's words come partly from errors: they are shown as plain text, never as marked-up text.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import still_needed

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OLD, SHOWN = 2, 14          # nights after which the brain counts as asleep; how many nights of ideas are listed
ITEMS_SQL = "SELECT item, kind, words, state, answer, first_seen, last_seen, closed_at FROM quant_app.brain_items WHERE state = 'open' OR closed_at > now() - interval '30 days' ORDER BY (state = 'open') DESC, coalesce(closed_at, last_seen) DESC LIMIT 500"
NIGHTS_SQL = "SELECT night, part, said FROM quant_app.brain_nights ORDER BY night DESC, part LIMIT 90"
SUM_SQL = "SELECT count(*), coalesce(sum((said->>'tested')::int), 0), count(*) FILTER (WHERE said->>'status' = 'PASSED') FROM quant_app.brain_nights WHERE part = 'ideas' AND said ? 'tested'"
KINDS = {"fault": "fault", "missing": "missing", "idea": "idea"}
STATES = {"mended": "mended", "gone": "over by itself", "left": "left on purpose"}
FIELDS = ("item", "kind", "words", "state", "answer", "first_seen", "last_seen", "closed_at")


def read(conn: Any) -> dict[str, Any]:
    """{"items", "nights": {(night, part): said}, "sum": (nights, ideas, passed), "counts": stored days of the running counts}."""
    return {"items": [dict(zip(FIELDS, r, strict=True)) for r in conn.execute(ITEMS_SQL).fetchall()], "nights": {(n, p): s for n, p, s in conn.execute(NIGHTS_SQL).fetchall()}, "sum": tuple(conn.execute(SUM_SQL).fetchone()), "counts": still_needed.read(conn)}


def _day(moment: dt.datetime) -> str:
    """The Indian day of a stored time."""
    return moment.astimezone(IST).strftime("%d %b")


def last(nights: Mapping[tuple[dt.date, str], Any], part: str) -> tuple[dt.date, Mapping[str, Any]] | None:
    """The newest night of one part."""
    found = [(n, s) for (n, p), s in nights.items() if p == part]
    return max(found, key=lambda x: x[0]) if found else None


def open_lines(items: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """What is still to be done, the oldest first."""
    rows = sorted((i for i in items if i["state"] == "open"), key=lambda i: i["first_seen"])
    return pd.DataFrame([{"what": i["words"], "kind": KINDS[i["kind"]], "since": _day(i["first_seen"])} for i in rows])


def done_lines(items: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """What was closed lately, the newest first."""
    return pd.DataFrame([{"what": i["words"], "how it ended": STATES[i["state"]] + (f": {i['answer']}" if i["answer"] and i["state"] != "gone" else ""), "on": _day(i["closed_at"])} for i in items if i["state"] != "open"])


def ideas(nights: Mapping[tuple[dt.date, str], Any]) -> pd.DataFrame:
    """One line a night: the single idea that was judged."""
    rows = [{"night": f"{n:%d %b}", "the best idea of the night": s.get("words") or "none was good enough to be judged", "in other years": "passed" if s["status"] == "PASSED" else "not shown" if s["status"] == "NOT SHOWN" else "",
             "a month there": f"{s['judged']['lead']:+.2f}%" if "judged" in s else ""} for (n, p), s in sorted(nights.items(), reverse=True) if p == "ideas"]
    return pd.DataFrame(rows[:SHOWN])


def table(st: Any, rows: pd.DataFrame, first: str) -> None:
    """A table whose lines wrap; no marked-up text."""
    st.table(rows.map(lambda x: x if not isinstance(x, str) else x.replace("*", "").replace("[", "(").replace("]", ")").replace("`", "'").replace("$", "")).set_index(first))


def show(st: Any, found: Mapping[str, Any], today: dt.date) -> None:
    """The page under its title."""
    nights, items = found["nights"], found["items"]
    checked, built = last(nights, "health"), last(nights, "builder")
    if not nights:
        st.info("The brain has not had its first night yet: it begins after 01:45 IST.")
        return
    newest = max(n for n, _ in nights)
    if (today - newest).days >= OLD:
        st.warning(f"The last night was {newest:%d %B}: the brain is not running.")
    waiting = open_lines(items)
    many, tested, passed = found["sum"]
    a, b, c, d = st.columns(4)
    made = [v for v in checked[1]["checks"].values() if isinstance(v, int)] if checked else []
    a.metric("Checks last night", f"{len(made)} of {len(checked[1]['checks'])}" if checked else "none", f"{checked[0]:%d %b}" if checked else None, delta_color="off", delta_arrow="off")
    b.metric("To be done", len(waiting))
    c.metric("Ideas tested", f"{tested:,}", f"{many} nights", delta_color="off", delta_arrow="off")
    d.metric("Ideas that passed", passed)
    st.subheader("To be done")
    if len(waiting):
        table(st, waiting, "what")
    else:
        st.write("Nothing is open.")
    st.subheader("What the builder did last")
    if built:
        st.caption(f"Night of {built[0]:%d %B}")
        for line in built[1].get("did", []):
            st.text("• " + str(line))
        if built[1].get("words"):
            st.text(str(built[1]["words"]))
    else:
        st.write("The builder has not run yet.")
    st.subheader("Ideas")
    if len(lines := ideas(nights)):
        table(st, lines, "night")
    st.caption("Each night 5,000 mixes of averages, RSI, new highs, strength, candles, volume, calm and market mood are tried on 2014 to 2019. Only the best one is then looked at in 2020 to January 2025, where it must lead clearly, in both halves, at twice the cost and a day later. "
               "The best of 5,000 always looks splendid in its own years; that says nothing. Luck alone passes about one night in 1,000, and companies that vanished are missing. So a pass is no signal: it only opens a count on new days with pretend money.")
    st.subheader("How long until we know?")
    table(st, still_needed.table(found["counts"], today), "what is counted")
    st.caption("Each test needs a fixed number of trading days before it may be judged, written down before it began. A good or bad week before that day says almost nothing. The dates are the earliest ones, if no day is missed. Results are not used here. "
               "Monthly lists, the momentum portfolios and the closing auction are judged by their own dates and are not in this table.")
    if len(over := done_lines(items)):
        with st.expander(f"Closed in the last 30 days ({len(over)})"):
            table(st, over, "what")

"""How many days each running count has, and when its verdict can come at the earliest. Read by the page "The brain". Counts of stored days only: no result of any of them is read or shown.

Failure model (written before the code):
- A figure computed from a running result would be a look before its time: the query reads dates and the day's "counts" mark, nothing else.
- A quiet day without any case looks like progress: a row whose only member is empty is not read.
- A day that did not count (read late, half followed) looks like progress: where the program marks its days, only marked ones are counted.
- A day whose outcome is still open is not finished: each count says how many sessions its cases run, and those last days are left out.
- A date promised as sure: it is the earliest one, if no morning is missed; a count that can no longer reach its least number says so.
- A rule changed here would differ from the registered one: the numbers stand in the PREREG files named beside them, and a test holds the list to the programs.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any, NamedTuple

import pandas as pd

from swing_setups import closed_day

JUNE = dt.date(2027, 6, 30)


class Count(NamedTuple):
    """One count: words, PREREG number, lane, version, first day that counts, days for the verdict (None: on `last` whatever there is), the least for any verdict, the last possible day, sessions a case runs, only marked days."""
    words: str
    rules: int
    lane: str
    version: str
    first: dt.date
    look: int | None
    least: int
    last: dt.date | None
    runs: int = 0
    marked: bool = False


COUNTS = (
    Count("Top 3", 45, "models", "prereg45-v1", dt.date(2027, 1, 1), None, 60, JUNE, 5),
    Count("Stocks that fell before their results", 46, "models", "prereg46-v1", dt.date(2027, 1, 1), None, 25, JUNE, 3),
    Count("The program trades live (13 models)", 27, "models", "live-paper-v1", dt.date(2026, 12, 29), 120, 100, JUNE, 0, True),
    Count("The careful model, live", 39, "models", "prereg39-v1", dt.date(2027, 1, 5), None, 80, JUNE, 0, True),
    Count("The 13 models after the close", 8, "models", "prereg8-v2", dt.date(2026, 12, 28), 125, 125, None),
    Count("Order book just after the open", 26, "models", "book-open-v1", dt.date(2026, 12, 29), 120, 100, JUNE),
    Count("AI reads the news", 18, "models", "prereg18-v1", dt.date(2026, 12, 31), 100, 60, JUNE, 5),
    Count("Ten that may be weak today", 23, "models", "prereg23-v1", dt.date(2026, 12, 28), None, 90, dt.date(2027, 6, 26), 1),
    Count("Reasons why a stock moves on", 9, "models", "prereg9-v1", dt.date(2026, 12, 28), 125, 125, None, 5),
    Count("Evening swing list", 5, "swing", "prereg5-v1", dt.date(2026, 12, 22), 125, 125, None, 10),
    Count("Evening futures list", 5, "futures", "prereg5-v1", dt.date(2026, 12, 22), 125, 125, None, 5),
    Count("Ten o'clock list", 6, "intraday", "prereg6-v1", dt.date(2026, 12, 24), 250, 250, None),
)
SQL = "SELECT lane, version, list_date, universe->0->>'counts' FROM quant_app.ranked_lists WHERE lane || ' ' || version = ANY(%s) AND members->0 <> '{}'::jsonb ORDER BY list_date"


def read(conn: Any) -> list[tuple]:
    """[(lane, version, day, the day's mark)] of the counts above."""
    return list(conn.execute(SQL, ([f"{c.lane} {c.version}" for c in COUNTS],)).fetchall())


def ahead(day: dt.date, sessions: int) -> dt.date:
    """The day so many sessions after `day`."""
    while sessions > 0:
        day += dt.timedelta(days=1)
        sessions -= not closed_day(day)
    return day


def between(day: dt.date, last: dt.date) -> int:
    """Sessions after `day` up to `last`."""
    return sum(not closed_day(day + dt.timedelta(days=n)) for n in range(1, (last - day).days + 1))


def line(count: Count, days: Iterable[tuple[dt.date, Any]], today: dt.date) -> dict[str, str]:
    """One line of the table. `days`: (stored day, its mark)."""
    have = sorted({d for d, mark in days if d >= count.first and (mark == "true" or not count.marked)})
    done = sum(between(d, today - dt.timedelta(days=1)) >= count.runs for d in have)          # today's session may still run
    more = max((count.look or count.least) - done, 0)
    if count.last is not None and today > count.last:
        when = "due now"
    elif count.last is not None and done + between(today - dt.timedelta(days=1), count.last) < count.least:
        when = f"{count.last:%d %b %Y}: too few days by then"
    elif count.look is None:
        when = f"{count.last:%d %b %Y}"
    elif not more:
        when = "due now"
    else:          # the days still running are finished sooner than new ones can begin
        early = ahead(today - dt.timedelta(days=1), max(more - (len(have) - done), 0) + count.runs)
        when = f"{min(early, count.last) if count.last else early:%d %b %Y}"
    return {"what is counted": count.words, "days so far": str(done), "needed": str(count.look or f"at least {count.least}"), "still needed": str(more) if more else "enough", "verdict at the earliest": when, "rules": f"PREREG{count.rules}"}


def table(rows: Iterable[tuple], today: dt.date) -> pd.DataFrame:
    """Every running count."""
    held: dict[tuple[str, str], list[tuple[dt.date, Any]]] = {}
    for lane, version, day, mark in rows:
        held.setdefault((lane, version), []).append((day, mark))
    return pd.DataFrame([line(c, held.get((c.lane, c.version), []), today) for c in COUNTS])

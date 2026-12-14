"""Official dated events for `research_features.parse_official_calendar` (data only, offline, describes, never trades).

RBI_POLICY rows: the Monetary Policy Committee meeting schedule for 2026-27 that the RBI published on 23 Mar 2026
(https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=62422). The decision day is the last day of each meeting; the
decision time of 10:00 IST is a convention of this file (the RBI announces in the morning), so only day-level distances mean anything.

Not here on purpose (nothing official is published yet; do not invent dates): the Union Budget 2027-28 (only reported as expected on
1 Feb 2027), the 2027-28 MPC schedule, MACRO_RELEASE dates, and the NSE 2027 holiday list. Add each only with an official source and
its publication date, in a reviewed change. Rows are plain dicts so the pipeline's lineage checks (published before available, source
present) still decide whether a row is usable at a given time.
"""
from __future__ import annotations

import datetime as dt

_IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_SOURCE = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=62422"
_PUBLISHED = dt.datetime(2026, 3, 23, 23, 59, tzinfo=_IST)  # release time unknown: end of day, never earlier
# (meeting first day, decision day) for 2026-27, as published by the RBI.
_MPC_2026_27 = (
    ((2026, 4, 6), (2026, 4, 8)), ((2026, 6, 3), (2026, 6, 5)), ((2026, 8, 3), (2026, 8, 5)),
    ((2026, 10, 5), (2026, 10, 7)), ((2026, 12, 2), (2026, 12, 4)), ((2027, 2, 3), (2027, 2, 5)),
)


def official_calendar_rows() -> list[dict]:
    """Rows for `parse_official_calendar`: one RBI_POLICY event per MPC decision day (10:00 IST), oldest first."""
    rows = []
    for first, last in _MPC_2026_27:
        decided = dt.datetime(*last, 10, 0, tzinfo=_IST)
        rows.append({"event_id": f"RBI_MPC_{decided:%Y%m%d}", "category": "RBI_POLICY", "event_at": decided,
                     "published_at": _PUBLISHED, "available_at": _PUBLISHED, "source": _SOURCE,
                     "meeting_start": dt.date(*first).isoformat()})
    return rows

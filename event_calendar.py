"""Event calendar beyond the RBI dates: NSE Nifty expiry days and company results dates.

Research-only, offline, not wired into any decision. Builds on `research_features.CalendarEvent`; the three
categories the parser already knows (RBI_POLICY, UNION_BUDGET, MACRO_RELEASE) stay in `official_event_dates`.

NSE_INDEX_EXPIRY: the Nifty weekly expiry is the Tuesday of the week, and the monthly one the last Tuesday of the month, for
expiries on/after 1 Sep 2025 (NSE circular NSE/FAOP/68747 of 25 Jun 2025). A Tuesday that is not a regular cash session moves
to the previous trading day (rule stated in the same circular series and by NSE's contract lists). The expiry settles at the
15:30 IST close. Rows stop at 31 Dec 2027, the last day of the reviewed NSE holiday lists: later expiries cannot be placed
without guessing (`nifty_session_calendar` raises for an unreviewed year and this module lets that error through).

RESULTS_DATE: converts a snapshot of a results-calendar provider (rows with `ticker` and `result_date`) into events. The date
carries no time, so the event is placed at 00:00 IST of that day. The snapshot's own collection time is the publication time:
a date is only "known" from the moment it was collected, never earlier. Provider data is licensed: it is never committed here.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping

from nifty_session_calendar import cash_session
from research_features import CalendarEvent, _aware

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
EXPIRY_SOURCE = "https://nsearchives.nseindia.com/web/sites/default/files/inline-files/FAOP68747.pdf"
EXPIRY_PUBLISHED = dt.datetime(2025, 6, 25, 23, 59, tzinfo=IST)  # circular date; time of day unknown -> end of day
FIRST_TUESDAY_EXPIRY = dt.date(2025, 9, 2)
LAST_SUPPORTED_DAY = dt.date(2027, 12, 31)
EXPIRY, RESULTS = "NSE_INDEX_EXPIRY", "RESULTS_DATE"
# Circular that moved one expiry, by new expiry date: NSE/FAOP/71876 of 18 Dec 2025 (time of day unknown -> end of day).
# Moved expiries without a verified circular stay at the conservative 1 Jan of their year.
MOVED_EXPIRY_PUBLISHED = {dt.date(2026, 3, 30): dt.datetime(2025, 12, 18, 23, 59, tzinfo=IST)}
CATEGORIES = ("RBI_POLICY", "UNION_BUDGET", "MACRO_RELEASE", EXPIRY, RESULTS)


def _is_last_tuesday(day: dt.date) -> bool:
    return (day + dt.timedelta(days=7)).month != day.month


def _trading_day_on_or_before(day: dt.date) -> dt.date:
    """Walk back to the nearest regular cash session (raises for an unreviewed year)."""
    while cash_session(day)["kind"] != "REGULAR":
        day -= dt.timedelta(days=1)
    return day


def nifty_expiry_events(last: dt.date = LAST_SUPPORTED_DAY) -> list[CalendarEvent]:
    """Nifty expiry events from 2 Sep 2025 up to `last` (at most 31 Dec 2027), oldest first; id says WEEKLY or MONTHLY."""
    if last > LAST_SUPPORTED_DAY:
        raise ValueError("EXPIRY_CALENDAR_BEYOND_REVIEWED_HOLIDAYS")
    events, tuesday = [], FIRST_TUESDAY_EXPIRY
    while tuesday <= LAST_SUPPORTED_DAY:  # a later Tuesday needs a holiday list that is not reviewed yet
        day = _trading_day_on_or_before(tuesday)
        if day > last:
            break
        kind = "MONTHLY" if _is_last_tuesday(tuesday) else "WEEKLY"
        at = dt.datetime.combine(day, dt.time(15, 30), IST)
        known = EXPIRY_PUBLISHED
        if day != tuesday:  # a holiday moved it: knowable only once that year's holiday list is out (bounded by 1 Jan)
            known = max(known, MOVED_EXPIRY_PUBLISHED.get(day, dt.datetime(tuesday.year, 1, 1, tzinfo=IST)))
        events.append(CalendarEvent(f"NIFTY_{kind}_EXPIRY_{day:%Y%m%d}", EXPIRY, _aware(at), _aware(known),
                                    _aware(known), EXPIRY_SOURCE))
        tuesday += dt.timedelta(days=7)
    return events


def results_events(snapshot, *, collected_at, source: str) -> list[CalendarEvent]:
    """Events from provider rows [{ticker, result_date}]; ids are RESULTS_<TICKER>_<YYYYMMDD>. Bad rows raise ValueError."""
    stamp = _aware(collected_at, "collected_at")
    if not str(source or "").strip():
        raise ValueError("Results snapshot needs a source")
    events = []
    for row in snapshot or ():
        if not isinstance(row, Mapping):
            raise ValueError("Results row needs ticker and an ISO result_date")
        ticker = str(row.get("ticker") or "").strip().upper()
        try:
            raw = str(row["result_date"]).strip()
            if len(raw) > 10:  # a timestamp must parse in full, so "2027-01-22T99:99:99Z" and trailing junk are rejected
                dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            day = dt.date.fromisoformat(raw[:10])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Results row needs ticker and an ISO result_date") from exc
        if not ticker:
            raise ValueError("Results row needs ticker and an ISO result_date")
        at = _aware(dt.datetime.combine(day, dt.time(0, 0), IST))
        events.append(CalendarEvent(f"RESULTS_{ticker}_{day:%Y%m%d}", RESULTS, at, stamp, stamp, source.strip()))
    return events


def distance_features(decision_at, events, *, id_contains: str = "") -> dict[str, dict]:
    """Per category: minutes since / to the nearest event KNOWN at `decision_at` (None when there is none).

    `id_contains` narrows to one ticker, e.g. "RESULTS_TCS_". Same point-in-time rule as research_features.
    """
    decision = _aware(decision_at, "decision_at")
    known = [e for e in events if e.category in CATEGORIES and id_contains in e.event_id
             and e.available_at <= decision and e.published_at <= decision]
    return {category: _nearest(decision, [e for e in known if e.category == category]) for category in CATEGORIES}


def _nearest(decision: dt.datetime, group: list[CalendarEvent]) -> dict:
    """Minutes since the latest event at/before `decision` and to the earliest after it."""
    before = [e.event_at for e in group if e.event_at <= decision]
    after = [e.event_at for e in group if e.event_at > decision]
    return {"minutes_since_known_event": (decision - max(before)).total_seconds() / 60 if before else None,
            "minutes_to_known_event": (min(after) - decision).total_seconds() / 60 if after else None,
            "known_event_ids": [e.event_id for e in group]}

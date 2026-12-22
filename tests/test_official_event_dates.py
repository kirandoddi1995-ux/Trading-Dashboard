import datetime as dt

from official_event_dates import official_calendar_rows
from research_features import calendar_distance_features, parse_official_calendar

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def test_rows_are_the_six_published_rbi_decision_days():
    """Six decisions on the last day of each published meeting, oldest first, all RBI_POLICY with an official source."""
    rows = official_calendar_rows()
    days = [r["event_at"].date().isoformat() for r in rows]
    assert days == ["2026-04-08", "2026-06-05", "2026-08-05", "2026-10-07", "2026-12-04", "2027-02-05"]
    assert all(r["category"] == "RBI_POLICY" and r["source"].startswith("https://www.rbi.org.in/") for r in rows)
    assert all((r["event_at"].date() - dt.date.fromisoformat(r["meeting_start"])).days == 2 for r in rows)
    assert len({r["event_id"] for r in rows}) == 6


def test_rows_pass_the_existing_lineage_checks_and_feed_the_distance_features():
    """The rows parse with the pipeline's own parser; a decision on 14 Dec 2026 sees the 4 Dec decision behind and 5 Feb ahead."""
    events = parse_official_calendar(official_calendar_rows(), collected_at=dt.datetime(2026, 12, 14, 12, 0, tzinfo=IST))
    out = calendar_distance_features(dt.datetime(2026, 12, 14, 12, 0, tzinfo=IST), events)["RBI_POLICY"]
    assert round(out["minutes_since_known_event"] / 1440) == 10 and round(out["minutes_to_known_event"] / 1440) == 53 and out["known_event_ids"] == ["RBI_MPC_20260408", "RBI_MPC_20260605", "RBI_MPC_20260805", "RBI_MPC_20261007", "RBI_MPC_20261204", "RBI_MPC_20270205"]


def test_a_row_is_not_known_before_its_publication():
    """Before the 23 Mar 2026 publication no meeting is known, so no distance can be computed from the schedule."""
    events = parse_official_calendar(official_calendar_rows(), collected_at=dt.datetime(2026, 12, 14, tzinfo=IST))
    out = calendar_distance_features(dt.datetime(2026, 3, 1, tzinfo=IST), events)["RBI_POLICY"]
    assert out["known_event_ids"] == []
    assert out["minutes_to_known_event"] is None and out["minutes_since_known_event"] is None


def test_publication_boundary_is_exact_and_published_fields_are_set():
    """A decision at the publication instant knows the schedule; one minute earlier does not."""
    rows = official_calendar_rows()
    assert all(r["published_at"] == r["available_at"] == dt.datetime(2026, 3, 23, 23, 59, tzinfo=IST) for r in rows)
    events = parse_official_calendar(rows, collected_at=dt.datetime(2026, 12, 14, tzinfo=IST))
    at = dt.datetime(2026, 3, 23, 23, 59, tzinfo=IST)
    assert len(calendar_distance_features(at, events)["RBI_POLICY"]["known_event_ids"]) == 6
    assert calendar_distance_features(at - dt.timedelta(minutes=1), events)["RBI_POLICY"]["known_event_ids"] == []


def test_decision_exactly_at_an_event_is_zero_minutes_since():
    """A decision exactly at an event time is 0 minutes since it (boundary is inclusive)."""
    events = parse_official_calendar(official_calendar_rows(), collected_at=dt.datetime(2026, 12, 14, tzinfo=IST))
    out = calendar_distance_features(dt.datetime(2026, 12, 4, 10, 0, tzinfo=IST), events)["RBI_POLICY"]
    assert out["minutes_since_known_event"] == 0

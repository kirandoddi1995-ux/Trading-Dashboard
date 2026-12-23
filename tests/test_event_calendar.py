import datetime as dt

import pytest

import event_calendar as ec
from nifty_session_calendar import cash_session
from official_event_dates import official_calendar_rows
from research_features import parse_official_calendar

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ids = lambda events: [e.event_id for e in events]  # noqa: E731


def test_expiry_series_is_one_weekly_row_per_week_from_2_sep_2025_to_28_dec_2027():
    """122 rows, strictly increasing, unique ids, every one on a regular cash session at 15:30 IST, lineage from the 25 Jun 2025 circular."""
    events = ec.nifty_expiry_events()
    days = [e.event_at.astimezone(IST).date() for e in events]
    assert len(events) == 122 and days[0] == dt.date(2025, 9, 2) and days[-1] == dt.date(2027, 12, 28)
    assert days == sorted(set(days)) and len(set(ids(events))) == 122
    assert all(cash_session(d)["kind"] == "REGULAR" for d in days)
    assert all(e.event_at.astimezone(IST).time() == dt.time(15, 30) and e.category == "NSE_INDEX_EXPIRY" for e in events)
    plain = [e for e in events if e.event_at.astimezone(IST).weekday() == 1]
    assert len(plain) == 114 and all(e.published_at == e.available_at == dt.datetime(2025, 6, 25, 23, 59, tzinfo=IST) for e in plain)
    assert all("FAOP68747" in e.source for e in events)


def test_a_tuesday_holiday_moves_the_expiry_to_the_previous_trading_day():
    """Tuesday holidays (21 Oct 2025, 3 Mar, 31 Mar, 14 Apr, 20 Oct, 10 Nov and 24 Nov 2026, 26 Jan 2027) move back to the previous trading day."""
    got = {e.event_at.astimezone(IST).date().isoformat() for e in ec.nifty_expiry_events()}
    assert {"2025-10-20", "2026-03-02", "2026-03-30", "2026-04-13", "2026-10-19", "2026-11-09", "2026-11-23", "2027-01-25"} <= got
    assert not got & {"2025-10-21", "2026-03-03", "2026-03-31", "2026-04-14", "2026-10-20", "2026-11-10", "2026-11-24", "2027-01-26"}


def test_the_last_tuesday_of_a_month_is_monthly_even_when_it_moves():
    """Monthly rows: 30 Sep, 28 Oct, 25 Nov 2025 and 30 Mar (moved from 31 Mar), 29 Dec 2026, 25 Jan 2027 (moved from 26 Jan); the rest are weekly."""
    monthly = {e.event_id[-8:] for e in ec.nifty_expiry_events() if "_MONTHLY_" in e.event_id}
    assert {"20250930", "20251028", "20251125", "20260330", "20261229", "20270125", "20271228"} <= monthly
    assert len(monthly) == 28
    assert "NIFTY_WEEKLY_EXPIRY_20261222" in ids(ec.nifty_expiry_events())


def test_a_shorter_range_and_the_unreviewed_year_limit():
    """`last` trims the series; asking past 31 Dec 2027 raises instead of guessing the 2028 holidays."""
    assert [e.event_id[-8:] for e in ec.nifty_expiry_events(dt.date(2025, 9, 16))] == ["20250902", "20250909", "20250916"]
    with pytest.raises(ValueError, match="BEYOND_REVIEWED_HOLIDAYS"):
        ec.nifty_expiry_events(dt.date(2028, 1, 4))


def test_results_rows_become_events_known_only_from_collection_time():
    """The result date sits at 00:00 IST; before the snapshot was collected the date is unknown to a decision."""
    collected = dt.datetime(2026, 12, 14, 18, 0, tzinfo=IST)
    snap = [{"ticker": "coforge", "result_date": "2027-01-22T00:00:00.000Z"}, {"ticker": "ULTRATECHCEMENT", "result_date": "2027-01-18"}]
    events = ec.results_events(snap, collected_at=collected, source="provider results calendar")
    assert ids(events) == ["RESULTS_COFORGE_20270122", "RESULTS_ULTRATECHCEMENT_20270118"]
    assert events[0].event_at == dt.datetime(2027, 1, 22, 0, 0, tzinfo=IST)
    before = ec.distance_features(collected - dt.timedelta(minutes=1), events)["RESULTS_DATE"]
    after = ec.distance_features(collected, events, id_contains="RESULTS_COFORGE_")["RESULTS_DATE"]
    assert before["known_event_ids"] == [] and before["minutes_to_known_event"] is None
    assert after["known_event_ids"] == ["RESULTS_COFORGE_20270122"] and round(after["minutes_to_known_event"] / 1440) == 38


@pytest.mark.parametrize("snap,source", [([{"result_date": "2027-01-22"}], "s"), ([{"ticker": "X"}], "s"),
                                         ([{"ticker": "X", "result_date": "soon"}], "s"),
                                         ([{"ticker": "X", "result_date": "2027-01-22T99:99:99Z"}], "s"), ([{"ticker": "X", "result_date": "2027-01-22garbage"}], "s"), ([{"ticker": "X", "result_date": "2027-01-22"}], " ")])
def test_bad_results_rows_or_missing_source_are_refused(snap, source):
    """A row without a ticker or a real date, or a snapshot without a source, raises ValueError and yields nothing."""
    with pytest.raises(ValueError):
        ec.results_events(snap, collected_at=dt.datetime(2026, 12, 14, tzinfo=IST), source=source)


def test_naive_collection_time_is_refused_and_empty_snapshot_is_empty():
    """Timezone-naive times raise; no rows is a valid empty calendar."""
    with pytest.raises(ValueError):
        ec.results_events([], collected_at=dt.datetime(2026, 12, 14), source="s")
    assert ec.results_events([], collected_at=dt.datetime(2026, 12, 14, tzinfo=IST), source="s") == []
    assert ec.results_events(None, collected_at=dt.datetime(2026, 12, 14, tzinfo=IST), source="s") == []


def test_all_categories_combine_and_a_decision_sees_each_nearest_known_event():
    """RBI, expiry and results events together: on 14 Dec 2026 12:00 IST the next expiry is 15 Dec 15:30 (27.5 h) and RBI is 10 days behind."""
    decision = dt.datetime(2026, 12, 14, 12, 0, tzinfo=IST)
    events = (parse_official_calendar(official_calendar_rows(), collected_at=decision) + ec.nifty_expiry_events()
              + ec.results_events([{"ticker": "IKOMA", "result_date": "2026-12-15"}], collected_at=decision, source="s"))
    out = ec.distance_features(decision, events)
    assert out["NSE_INDEX_EXPIRY"]["minutes_to_known_event"] == 27.5 * 60
    assert out["NSE_INDEX_EXPIRY"]["minutes_since_known_event"] == 8430  # 8 Dec 15:30 -> 14 Dec 12:00
    assert round(out["RBI_POLICY"]["minutes_since_known_event"] / 1440) == 10
    assert out["RESULTS_DATE"]["known_event_ids"] == ["RESULTS_IKOMA_20261215"]
    assert out["UNION_BUDGET"] == {"minutes_since_known_event": None, "minutes_to_known_event": None, "known_event_ids": []}


def test_decision_exactly_at_an_expiry_is_zero_minutes_since_and_unknown_categories_are_ignored():
    """The boundary is inclusive; a foreign category in the list is ignored, not an error."""
    from research_features import CalendarEvent
    at = dt.datetime(2026, 12, 22, 15, 30, tzinfo=IST)
    foreign = CalendarEvent("X", "OTHER", at, at, at, "s")
    events = ec.nifty_expiry_events() + [foreign]
    assert ec.distance_features(at, events)["NSE_INDEX_EXPIRY"]["minutes_since_known_event"] == 0
    assert "X" not in ec.distance_features(at, events)["NSE_INDEX_EXPIRY"]["known_event_ids"]
    assert all("X" not in v["known_event_ids"] for v in ec.distance_features(at, events).values())


def test_the_supported_range_ends_exactly_on_31_dec_2027_and_publication_gates_too():
    """31 Dec 2027 is accepted, 1 Jan 2028 is not; an event published after a decision stays unknown even if marked available."""
    from research_features import CalendarEvent
    assert ec.nifty_expiry_events(dt.date(2027, 12, 31))[-1].event_id.endswith("20271228")
    with pytest.raises(ValueError):
        ec.nifty_expiry_events(dt.date(2028, 1, 1))
    t = dt.datetime(2026, 12, 1, tzinfo=IST)
    late = CalendarEvent("L", "NSE_INDEX_EXPIRY", t + dt.timedelta(days=5), t + dt.timedelta(days=1), t, "s")
    assert ec.distance_features(t, [late])["NSE_INDEX_EXPIRY"]["known_event_ids"] == []


def test_a_holiday_moved_expiry_is_unknown_before_its_year_and_partial_ranges_include_it():
    """The 30 Mar 2026 row (moved by the 31 Mar holiday) is unknown on 1 Jul 2025 but plain rows are known; `last` keeps moved rows."""
    events = ec.nifty_expiry_events()
    mid = ec.distance_features(dt.datetime(2025, 7, 1, 12, 0, tzinfo=IST), events)["NSE_INDEX_EXPIRY"]["known_event_ids"]
    assert "NIFTY_MONTHLY_EXPIRY_20260330" not in mid and "NIFTY_WEEKLY_EXPIRY_20260106" in mid
    jan = ec.distance_features(dt.datetime(2026, 1, 1, 0, 0, tzinfo=IST), events)["NSE_INDEX_EXPIRY"]["known_event_ids"]
    assert "NIFTY_MONTHLY_EXPIRY_20260330" in jan
    for last, tail in [(dt.date(2026, 11, 9), "20261109"), (dt.date(2026, 3, 30), "20260330"), (dt.date(2026, 3, 2), "20260302"),
                       (dt.date(2025, 10, 20), "20251020")]:
        assert ec.nifty_expiry_events(last)[-1].event_id.endswith(tail)


def test_a_row_that_is_not_a_mapping_raises_value_error():
    """A bare string in the snapshot is a bad row (ValueError), not an AttributeError."""
    with pytest.raises(ValueError):
        ec.results_events(["TCS"], collected_at=dt.datetime(2026, 12, 14, tzinfo=IST), source="s")


def test_march_2026_expiry_moved_by_circular_is_known_from_its_publication_not_1_jan():
    """NSE/FAOP/71876 (18 Dec 2025) moved the 31 Mar 2026 expiry to 30 Mar, so it is knowable on 30 Dec 2025."""
    decision = dt.datetime(2025, 12, 30, 12, 0, tzinfo=ec.IST)
    out = ec.distance_features(decision, ec.nifty_expiry_events(), id_contains="NIFTY_MONTHLY_EXPIRY_20260330")
    assert out[ec.EXPIRY]["minutes_to_known_event"] == 129810
    before = dt.datetime(2025, 12, 17, 12, 0, tzinfo=ec.IST)
    assert ec.distance_features(before, ec.nifty_expiry_events(), id_contains="NIFTY_MONTHLY_EXPIRY_20260330")[ec.EXPIRY]["known_event_ids"] == []

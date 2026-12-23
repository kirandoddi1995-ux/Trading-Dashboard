"""Index minute archive: NIFTY 50 / India VIX months, verified Drive batches, manifest last, counts-only output."""
from datetime import date, datetime, timedelta
import io
import json
from pathlib import Path

import pandas as pd
import pytest

import index_minute_archive as archive
from download_nifty_history import HistoryError
from drive_archive import ArchiveError
from nifty_session_calendar import cash_session
from test_expired_nifty_archive import FakeDrive, Response

PRICE = 123.45   # a sentinel price that must never reach any printed line
NIFTY, VIX = (entry[:2] for entry in archive.INDICES)   # (key, slug)
DEV, SEALED = date(2024, 1, 1), date(2025, 3, 1)


@pytest.fixture(autouse=True)
def fake_lookup(monkeypatch):
    """run() asks Drive through option capture's lookup; route it to the fake's find."""
    monkeypatch.setattr(archive, 'lookup', lambda drive, batch_id, kind: drive.find(batch_id, kind))


def regular_days(month):
    """NSE's regular cash sessions of one month."""
    end = archive.next_month(month)
    return [month + timedelta(days=i) for i in range((end - month).days)
            if cash_session(month + timedelta(days=i))['kind'] == 'REGULAR']


def bar(day, minute=0, flags=0, price=PRICE):
    """One validated reader row: [time, open, high, low, close, volume, oi, quality_flags], minute after 09:15."""
    stamp = datetime(day.year, day.month, day.day, 9, 15, tzinfo=archive.IST) + timedelta(minutes=minute)
    return [stamp.isoformat(), price, price + 1, price - 1, price, 0.0, 0.0, flags]


def month_rows(month, per_day=1, skip=0):
    """`per_day` bars on every regular session of the month except the first `skip` of them."""
    return [bar(d, m) for d in regular_days(month)[skip:] for m in range(per_day)]


class FakeReader:
    """Duck-typed IndexReader: answers from a function of (key, first month day), counts calls."""

    def __init__(self, answer):
        self.answer, self.calls, self.asked = answer, 0, []

    def month(self, key, first, last):
        """One whole month asked; answers, or raises, what `answer` gives."""
        self.calls += 1
        self.asked.append((key, first, last))
        assert last == archive.next_month(first) - timedelta(days=1)
        result = self.answer(key, first)
        if isinstance(result, Exception):
            raise result
        return result


def manifests(drive):
    """Stored manifests by (slug, month)."""
    out = {}
    for f in drive.files.values():
        if f['name'].endswith('.manifest.json'):
            m = json.loads(f['data'])
            out[(m['slug'], m['month'])] = m
    return out


def test_month_saved_as_one_verified_file_then_its_manifest_without_prices():
    """One Parquet file per index-month, the manifest written last; no price in any printed line."""
    drive, reader = FakeDrive(), FakeReader(lambda key, first: month_rows(first, per_day=375))
    manifest = archive.archive_month(reader, drive, *NIFTY, DEV)
    names = [f['name'] for f in drive.files.values()]
    assert names[-1] == 'dev-index-nifty50-2024-01.manifest.json' and len(names) == 2
    assert names[0].startswith('dev-index-nifty50-2024-01-') and names[0].endswith('.parquet')
    data = pd.read_parquet(io.BytesIO(drive.files[manifest['file']['drive_file_id']]['data']))
    assert list(data.columns) == archive.COLUMNS and set(data['instrument_key']) == {'NSE_INDEX|Nifty 50'}
    assert len(data) == manifest['rows'] == manifest['file']['rows'] == 375 * len(regular_days(DEV))
    assert manifest['stage'] == 'dev' and not manifest['sealed'] and manifest['open_rule'] == 'DEVELOPMENT_DATA'
    assert (manifest['missing_sessions'], manifest['short_days'], manifest['long_days']) == (0, 0, 0)
    assert manifest['earliest_minute_ist'] == '09:15' and manifest['latest_minute_ist'] == '15:29'
    assert manifest['calls'] == 1 and manifest['prices_printed'] is False
    printed = json.dumps(archive.summary(manifest)) + drive.files[manifest['drive_manifest_id']]['data'].decode()
    assert str(PRICE) not in printed and '124.45' not in printed


def test_sealed_months_are_named_and_marked_sealed():
    """2025+ months carry the sealed prefix and open rule; the split is at 2025-01."""
    drive = FakeDrive()
    manifest = archive.archive_month(FakeReader(lambda k, f: month_rows(f)), drive, *VIX, SEALED)
    assert manifest['stage'] == 'sealed' and manifest['sealed'] and manifest['open_rule'] == 'PRE_REGISTERED_STUDY_ONLY'
    assert all(f['name'].startswith('sealed-index-indiavix-2025-03') for f in drive.files.values())
    assert archive.stage(date(2024, 12, 1)) == 'dev' and archive.stage(date(2025, 1, 1)) == 'sealed'


def test_counts_follow_nse_calendar_and_keep_odd_bars():
    """Missing, short, long and non-regular days are counted against NSE's calendar; odd bars are kept and flagged."""
    days = regular_days(DEV)
    saturday = date(2024, 1, 20)   # NSE held a special Saturday session; the calendar does not call it regular
    rows = ([bar(days[1], m) for m in range(375)] + [bar(days[2], m) for m in range(10)]
            + [bar(days[3], m) for m in range(376)] + [bar(saturday, 0, flags=1)]
            + [bar(d, m) for d in days[4:] for m in range(375)])
    manifest = archive.archive_month(FakeReader(lambda k, f: rows), FakeDrive(), *NIFTY, DEV)
    assert manifest['expected_sessions'] == len(days) and manifest['missing_sessions'] == 1   # days[0]
    assert (manifest['short_days'], manifest['long_days'], manifest['other_days_with_bars']) == (1, 1, 1)
    assert (manifest['fewest_bars_regular_day'], manifest['most_bars_per_day']) == (10, 376)
    assert manifest['outside_session'] == 1 and manifest['latest_minute_ist'] == '15:30'
    assert manifest['flagged_rows']['NON_POSITIVE_PRICE'] == 1 and manifest['days_with_bars'] == len(days)


def test_mostly_empty_month_is_refused_with_counts_unless_history_begins_there():
    """More than half the regular sessions empty = SPARSE_MONTH with counts; exactly half passes; a first month passes."""
    half = len(regular_days(DEV)) // 2 + 1
    reader = FakeReader(lambda k, f: month_rows(f, skip=half))
    with pytest.raises(HistoryError, match=f'^SPARSE_MONTH_{half}_OF_{len(regular_days(DEV))}$'):
        archive.archive_month(reader, FakeDrive(), *NIFTY, DEV)
    manifest = archive.archive_month(reader, FakeDrive(), *NIFTY, DEV, first=True)
    assert manifest['first_month_of_history'] and manifest['missing_sessions'] == half
    even = next(m for m in archive.due_months(date(2025, 1, 1)) if len(regular_days(m)) % 2 == 0)
    exactly_half = len(regular_days(even)) // 2   # missing == half the sessions: still stored
    assert archive.archive_month(FakeReader(lambda k, f: month_rows(f, skip=exactly_half)), FakeDrive(),
                                 *NIFTY, even)['missing_sessions'] == exactly_half


def test_a_month_mixing_stamp_precision_is_counted_like_any_other():
    """'09:15:00' and '09:16:00.000' in one month are both bar starts: counts as for a uniform month."""
    rows = month_rows(DEV, per_day=375)
    for row in rows[1::2]:
        row[0] = row[0].replace(':00+05:30', ':00.000+05:30')
    manifest = archive.archive_month(FakeReader(lambda k, f: rows), FakeDrive(), *NIFTY, DEV)
    assert (manifest['missing_sessions'], manifest['short_days'], manifest['outside_session']) == (0, 0, 0)
    assert manifest['earliest_minute_ist'] == '09:15' and manifest['latest_minute_ist'] == '15:29'


def test_empty_month_is_never_stored():
    """An empty answer writes nothing."""
    drive = FakeDrive()
    with pytest.raises(HistoryError, match='^NO_DATA_FOR_MONTH$'):
        archive.archive_month(FakeReader(lambda k, f: []), drive, *NIFTY, DEV)
    assert drive.files == {}


@pytest.mark.parametrize('today,last', [(date(2026, 12, 5), date(2026, 11, 1)), (date(2026, 12, 4), date(2026, 10, 1)),
                                        (date(2022, 2, 5), date(2022, 1, 1))])
def test_due_months_start_january_2022_and_end_five_days_after_a_month_ends(today, last):
    """Due = every month from January 2022 whose last day is at least 5 days back (the provider loads it first)."""
    months = archive.due_months(today)
    assert months[0] == date(2022, 1, 1) and months[-1] == last and months == sorted(set(months))
    assert archive.due_months(date(2022, 2, 4)) == []


def wall(day):
    """A fixed evening clock (18:30 IST) on `day`."""
    return lambda: datetime(day.year, day.month, day.day, 18, 30, tzinfo=archive.IST)


def test_run_stores_every_due_month_then_a_rerun_only_rechecks(capsys):
    """First run stores all 118 index-months; a rerun calls nothing; a new month adds two."""
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2026, 12, 10)), emit=lambda line: None)
    assert result['status'] == 'COMPLETE' and result['archived_now'] == 2 * 59 and reader.calls == 2 * 59
    assert len(manifests(drive)) == 118 and result['prices_printed'] is False
    again = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2026, 12, 10)), emit=lambda line: None)
    assert again['status'] == 'COMPLETE' and again['already_done'] == 118 and reader.calls == 118
    later = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2027, 1, 5)), emit=lambda line: None)
    assert later['archived_now'] == 2 and reader.asked[-1][1] == date(2026, 12, 1)


def test_months_before_an_index_history_begins_are_counted_not_failed():
    """Leading empty months are counted (asked again next run), not failed; the first data month is marked."""
    start = date(2025, 6, 1)   # India VIX history might start later than January 2022
    reader = FakeReader(lambda k, f: month_rows(f) if k == 'NSE_INDEX|Nifty 50' or f >= start else [])
    drive = FakeDrive()
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2025, 9, 10)), emit=lambda line: None)
    assert result['status'] == 'COMPLETE' and result['failed'] == [] and result['no_history'] == []
    assert result['before_history'] == {'nifty50': 0, 'indiavix': 41}
    assert manifests(drive)[('indiavix', '2025-06')]['first_month_of_history'] is True
    assert manifests(drive)[('indiavix', '2025-07')]['first_month_of_history'] is False
    again = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2025, 9, 10)), emit=lambda line: None)
    assert again['before_history']['indiavix'] == 41 and again['archived_now'] == 0   # asked again, still empty


def test_an_empty_month_after_data_is_failed_marked_held_and_retried_on_request(capsys):
    """A gap after data fails and is marked; later runs hold it; retry_failed fetches it again."""
    gap = date(2023, 5, 1)
    answers = {'gap': []}
    reader = FakeReader(lambda k, f: answers['gap'] if (k, f) == ('NSE_INDEX|Nifty 50', gap) else month_rows(f))
    drive, lines = FakeDrive(), []
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2024, 1, 5)), emit=lines.append)
    assert result['status'] == 'INCOMPLETE' and result['failed'] == [
        dict(index='nifty50', month='2023-05', code='NO_DATA_FOR_MONTH')]
    assert ('nifty50', '2023-06') in manifests(drive)   # later months still stored
    assert any('MONTH_FAILED' in line for line in lines)
    held = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2024, 1, 5)), emit=lambda line: None)
    assert held['held_failed'] == ['nifty50 2023-05'] and held['failed'] == [] and held['status'] == 'INCOMPLETE'
    answers['gap'] = month_rows(gap)
    calls = reader.calls
    fixed = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2024, 1, 5)), emit=lambda line: None, retry_failed=True)
    assert fixed['status'] == 'COMPLETE' and fixed['archived_now'] == 1 and reader.calls == calls + 1


def test_index_without_data_in_any_month_is_never_complete(monkeypatch):
    """An index that is empty in every due month is listed in no_history and keeps the run incomplete."""
    monkeypatch.delitem(archive.ANNUAL, 2027)          # a year whose holiday list is not loaded
    reader = FakeReader(lambda k, f: [] if k == 'NSE_INDEX|India VIX' else month_rows(f))
    result = archive.run(reader, FakeDrive(), 'sealed', 15, wall=wall(date(2022, 4, 5)), emit=lambda line: None)
    assert result['no_history'] == ['indiavix'] and result['status'] == 'INCOMPLETE'
    assert archive.run(FakeReader(lambda k, f: []), FakeDrive(), 'sealed', 15, wall=wall(date(2022, 1, 20)),
                       emit=lambda line: None)['status'] == 'COMPLETE'   # nothing due yet is not "no history"
    waits = FakeReader(lambda k, f: [] if k == 'NSE_INDEX|India VIX' else month_rows(f))
    late = archive.run(waits, FakeDrive(), 'sealed', 15, wall=wall(date(2027, 2, 6)), emit=lambda line: None)
    assert late['no_history'] == ['indiavix'] and late['waiting_calendar'] == ['nifty50 2027-01', 'indiavix 2027-01']


def test_changed_or_missing_stored_file_is_reported_not_refetched():
    """A trashed or deleted data file or an unreadable manifest is MANIFEST_UNVERIFIED, never silently refetched."""
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 3, 5)), emit=lambda line: None)
    data_id = next(i for i, f in drive.files.items() if f['name'].startswith('dev-index-nifty50-2022-01-'))
    drive.files[data_id]['trashed'] = True
    calls = reader.calls
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 3, 5)), emit=lambda line: None)
    assert result['failed'] == [dict(index='nifty50', month='2022-01', code='MANIFEST_UNVERIFIED')]
    assert reader.calls == calls and result['status'] == 'INCOMPLETE'
    del drive.files[data_id]
    assert archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 3, 5)),
                       emit=lambda line: None)['failed'][0]['code'] == 'MANIFEST_UNVERIFIED'
    drive.files[next(i for i, f in drive.files.items() if f['name'] == 'dev-index-nifty50-2022-02.manifest.json')][
        'data'] = b'{not json'
    assert [f['month'] for f in archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 3, 5)),
                                            emit=lambda line: None)['failed']] == ['2022-01', '2022-02']


@pytest.mark.parametrize('field,value', [('format', 'index-minute-archive-v0'), ('slug', 'indiavix'),
                                         ('month', '2022-02'), ('stage', 'sealed')])
def test_manifest_for_another_index_month_or_stage_is_unverified(field, value):
    """A readable manifest that names another format, index, month or stage never counts as this month done."""
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    stored = next(f for f in drive.files.values() if f['name'] == 'dev-index-nifty50-2022-01.manifest.json')
    stored['data'] = json.dumps({**json.loads(stored['data']), field: value}).encode()
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    assert result['failed'] == [dict(index='nifty50', month='2022-01', code='MANIFEST_UNVERIFIED')]


def test_an_empty_month_after_stored_or_held_months_fails_not_before_history():
    """Months stored or held by earlier runs count as data: a later empty month is a gap, never history start."""
    answers = {(NIFTY[0], date(2022, 4, 1)): [], (VIX[0], date(2022, 1, 1)): HistoryError('INVALID_CANDLE_SHAPE'),
               (VIX[0], date(2022, 2, 1)): []}
    reader = FakeReader(lambda k, f: answers.get((k, f), month_rows(f)))
    drive = FakeDrive()
    first = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    assert first['failed'] == [dict(index='indiavix', month='2022-01', code='INVALID_CANDLE_SHAPE')]
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 4, 5)), emit=lambda line: None)
    later = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 5, 5)), emit=lambda line: None)
    assert dict(index='nifty50', month='2022-04', code='NO_DATA_FOR_MONTH') in later['failed']
    assert later['before_history'] == {'nifty50': 0, 'indiavix': 0} and 'indiavix 2022-01' in later['held_failed']
    assert manifests(drive)[('nifty50', '2022-03')]['first_month_of_history'] is False


def test_drive_without_checksum_is_hashed_and_drive_errors_stop_the_run():
    """No Drive checksum = hash the bytes; a Drive failure other than 404 stops the run."""
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    drive.no_checksum = True
    assert archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)['already_done'] == 2
    drive.no_checksum, drive.drive_error = False, 'DRIVE_HTTP_500'
    with pytest.raises(ArchiveError, match='DRIVE_HTTP_500'):
        archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)


def test_year_outside_nse_calendar_waits_unfetched(monkeypatch):
    """A month of a year NSE's calendar does not cover yet waits without a call."""
    monkeypatch.delitem(archive.ANNUAL, 2027)          # a year whose holiday list is not loaded
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f) if f.year < 2027 else AssertionError())
    result = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2027, 2, 6)), emit=lambda line: None)
    assert result['waiting_calendar'] == ['nifty50 2027-01', 'indiavix 2027-01'] and result['status'] == 'INCOMPLETE'
    assert all(asked[1].year < 2027 for asked in reader.asked)


@pytest.mark.parametrize('code', ['AUTH_OR_PLUS_ENTITLEMENT_REQUIRED', 'TRANSPORT_FAILED', 'RETRIES_EXHAUSTED'])
def test_errors_that_hit_every_month_stop_the_run(code):
    """Auth and transport failures stop the run and mark nothing."""
    drive = FakeDrive()
    with pytest.raises(HistoryError, match=code):
        archive.run(FakeReader(lambda k, f: HistoryError(code)), drive, 'sealed', 15, wall=wall(date(2022, 3, 5)),
                    emit=lambda line: None)
    assert drive.files == {}   # nothing marked failed


def test_dev2024_stage_never_writes_a_sealed_month():
    """Stage dev2024 (the default until the dev counts are reviewed) stores only months up to 2024-12."""
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    result = archive.run(reader, drive, 'dev2024', 15, wall=wall(date(2025, 3, 10)), emit=lambda line: None)
    assert result['status'] == 'COMPLETE' and result['stage'] == 'dev2024' and result['archived_now'] == 72
    assert all(m['stage'] == 'dev' for m in manifests(drive).values()) and max(a[1] for a in reader.asked) < date(2025, 1, 1)
    sealed = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2025, 3, 10)), emit=lambda line: None)
    assert sealed['already_done'] == 72 and sealed['archived_now'] == 4
    with pytest.raises(HistoryError, match='INVALID_STAGE'):
        archive.run(reader, drive, 'all', 15, wall=wall(date(2025, 3, 10)), emit=lambda line: None)


def test_nifty_history_is_known_so_its_first_month_is_checked_like_any_other():
    """NIFTY 50 has data from January 2022: an empty or mostly empty first month is a failure, not history start."""
    empty = FakeReader(lambda k, f: [] if k == 'NSE_INDEX|Nifty 50' else month_rows(f))
    result = archive.run(empty, FakeDrive(), 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    assert result['failed'] == [dict(index='nifty50', month='2022-01', code='NO_DATA_FOR_MONTH')]
    assert result['before_history']['nifty50'] == 0
    n = len(regular_days(date(2022, 1, 1)))
    sparse = FakeReader(lambda k, f: month_rows(f, skip=n // 2 + 1))
    result = archive.run(sparse, FakeDrive(), 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    assert result['failed'][0]['code'].startswith('SPARSE_MONTH_') and result['failed'][0]['index'] == 'nifty50'


def test_retried_month_that_comes_back_empty_stays_a_failure():
    """A month with a failure record counts as data: a retried empty answer is a gap, never history start."""
    answers = {'vix': HistoryError('INVALID_CANDLE_TIME')}
    reader = FakeReader(lambda k, f: answers['vix'] if (k, f) == (VIX[0], date(2022, 1, 1)) else month_rows(f))
    drive = FakeDrive()
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    answers['vix'] = []
    retried = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None,
                          retry_failed=True)
    assert retried['failed'] == [dict(index='indiavix', month='2022-01', code='NO_DATA_FOR_MONTH')]
    assert retried['before_history']['indiavix'] == 0 and retried['status'] == 'INCOMPLETE'


def test_retried_first_month_of_history_keeps_its_part_month_exception():
    """A failed first VIX month retried with a late-starting answer is stored as the start of history, as a fresh
    run would store it (only an EMPTY retried answer is a failure)."""
    late = month_rows(date(2022, 1, 1), skip=len(regular_days(date(2022, 1, 1))) // 2 + 2)   # sparse: history starts late
    answers = {'vix': HistoryError('INVALID_CANDLE_TIME')}
    reader = FakeReader(lambda k, f: answers['vix'] if (k, f) == (VIX[0], date(2022, 1, 1)) else month_rows(f))
    drive = FakeDrive()
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    answers['vix'] = late
    retried = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None,
                          retry_failed=True)
    assert retried['failed'] == [] and retried['archived_now'] == 1
    assert manifests(drive)[('indiavix', '2022-01')]['first_month_of_history'] is True


def test_vix_month_stored_by_an_earlier_run_makes_a_later_empty_month_a_failure():
    """Once a run has stored an India VIX month, an empty later month is a gap, not the start of its history."""
    answers = {'feb': month_rows(date(2022, 2, 1))}
    reader = FakeReader(lambda k, f: answers['feb'] if (k, f) == (VIX[0], date(2022, 2, 1)) else month_rows(f))
    drive = FakeDrive()
    archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 2, 5)), emit=lambda line: None)
    answers['feb'] = []
    later = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 3, 5)), emit=lambda line: None)
    assert later['failed'] == [dict(index='indiavix', month='2022-02', code='NO_DATA_FOR_MONTH')]
    assert later['before_history']['indiavix'] == 0


def test_time_up_or_market_hours_stop_cleanly_and_the_rerun_resumes():
    """Time up or weekday market hours stop between months; the next run finishes the rest."""
    ticks = iter(range(0, 10_000, 30))
    drive, reader = FakeDrive(), FakeReader(lambda k, f: month_rows(f))
    result = archive.run(reader, drive, 'sealed', 1, clock=lambda: next(ticks), wall=wall(date(2022, 6, 6)),
                         emit=lambda line: None)
    # deadline = 60: months start at clock 30 and 60 (exactly at the deadline still starts), not at 90
    assert result['status'] == 'BUDGET_REACHED' and result['archived_now'] == 2
    busy = lambda: datetime(2022, 6, 6, 9, 0, tzinfo=archive.IST)   # Monday 09:00 IST
    assert archive.run(reader, drive, 'sealed', 15, wall=busy, emit=lambda line: None)['status'] == 'BUDGET_REACHED'
    done = archive.run(reader, drive, 'sealed', 15, wall=wall(date(2022, 6, 6)), emit=lambda line: None)
    assert done['status'] == 'COMPLETE' and len(manifests(drive)) == 10


class Session:
    """A session answering one body; records the URLs asked."""

    def __init__(self, body):
        self.body, self.urls = body, []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return Response(self.body)


def test_reader_asks_the_v3_minute_api_paced_and_validates():
    """The reader asks the V3 1-minute URL with the encoded key, waits on the pace and validates the range."""
    waits = []
    pace = type('P', (), {'wait': lambda self: waits.append(1)})()
    stamp = '2024-01-02T09:15:00+05:30'
    session = Session({'status': 'success', 'data': {'candles': [[stamp, PRICE, PRICE, PRICE, PRICE, 0, 0]]}})
    reader = archive.IndexReader('token', session, pace)
    rows = reader.month('NSE_INDEX|India VIX', date(2024, 1, 1), date(2024, 1, 31))
    assert len(rows) == 1 and rows[0][7] == 0 and reader.calls == 1 and waits == [1]
    assert session.urls == ['https://api.upstox.com/v3/historical-candle/NSE_INDEX%7CIndia%20VIX/minutes/1/'
                            '2024-01-31/2024-01-01']
    with pytest.raises(HistoryError, match='CANDLE_OUTSIDE_RANGE'):
        reader.month('NSE_INDEX|Nifty 50', date(2024, 2, 1), date(2024, 2, 29))


def test_run_lets_the_paced_session_stop_a_rate_limit_wait():
    """run() hands its stop check to the paced session, so a 429 wait also ends at the deadline or market hours."""
    reader = archive.IndexReader('token', Session({}), type('P', (), {'wait': lambda self: None})())
    archive.run(reader, FakeDrive(), 'sealed', 15, wall=lambda: datetime(2022, 1, 20, 9, 0, tzinfo=archive.IST),
                emit=lambda line: None)
    assert reader.session.over() is True   # Thursday 09:00 IST: market hours


@pytest.mark.parametrize('base', ['https://example.com/v3', 'http://api.upstox.com/v3', 'https://api.upstox.com@x.io',
                                  'https://user@api.upstox.com/v3',
                                  'https://api.upstox.com:8443/v3', 'https://api.upstox.com.evil.io/v3'])
def test_bearer_token_goes_only_to_upstox(base):
    """Whatever base a subclass sets, the token is never sent anywhere but https://api.upstox.com."""
    session = Session({'status': 'success', 'data': {'candles': []}})
    reader = type('R', (archive.IndexReader,), {'base': base})('token', session, type('P', (), {'wait': lambda s: 0})())
    with pytest.raises(HistoryError, match='^BASE_NOT_ALLOWED$'):
        reader.month('NSE_INDEX|Nifty 50', date(2024, 1, 1), date(2024, 1, 31))
    assert session.urls == []


def test_index_reader_refuses_the_expired_instrument_calls():
    """Expired-instrument calls would build wrong V3 URLs: they fail loudly instead."""
    reader = archive.IndexReader('token', Session({}), type('P', (), {'wait': lambda s: 0})())
    for call in (reader.expiries, reader.contracts, reader.bar_count, reader.candles):
        with pytest.raises(HistoryError, match='NOT_AN_EXPIRED_INSTRUMENTS_READER'):
            call('x', date(2024, 1, 1))
    assert reader.session.session.urls == []


def test_expired_reader_keeps_its_own_api():
    """The base hook leaves the expired archive on the expired-instruments API."""
    import expired_nifty_archive
    from nifty_futures_history import BASE, Reader
    assert Reader.base == BASE == 'https://api.upstox.com/v2/expired-instruments'
    assert expired_nifty_archive.ArchiveReader.base == BASE and archive.IndexReader.base != BASE


@pytest.mark.parametrize('env,code', [
    ({}, 'CONFIRMATION_REQUIRED'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'all', 'INDEX_ARCHIVE_MINUTES': '15'}, 'INVALID_STAGE'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': 'x'}, 'INVALID_MINUTES'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '0'}, 'INVALID_MINUTES'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '61'}, 'INVALID_MINUTES')])
def test_settings_refuse_unconfirmed_or_out_of_range(env, code, capsys):
    """Unconfirmed runs and minutes outside 1-60 are refused with a code."""
    assert archive.main(env) == 1
    assert json.loads(capsys.readouterr().out) == {'status': 'BLOCKED', 'code': code}


def test_settings_accept_the_workflow_values():
    """The workflow's values are accepted."""
    assert archive.settings({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'dev2024',
                             'INDEX_ARCHIVE_MINUTES': '15'}) == ('dev2024', 15, False)
    assert archive.settings({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '60',
                             'ARCHIVE_RETRY_FAILED': 'true'}) == ('sealed', 60, True)


def test_main_refuses_market_hours(monkeypatch, capsys):
    """Started inside weekday market hours, the job refuses before any call."""
    monkeypatch.setattr(archive, 'reserved', lambda now: True)
    assert archive.main({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '15'}) == 1
    assert json.loads(capsys.readouterr().out)['code'] == 'MARKET_HOURS_RESERVED'


@pytest.mark.parametrize('trigger,code', [('schedule', 0), ('workflow_dispatch', 1)])
def test_late_scheduled_start_skips_cleanly_but_a_daytime_dispatch_is_refused(monkeypatch, capsys, trigger, code):
    """A nightly trigger delivered in market hours skips before any call (exit 0); a daytime dispatch is refused."""
    monkeypatch.setattr(archive, 'reserved', lambda now: True)
    monkeypatch.setattr(archive, 'DriveArchive', lambda *a: pytest.fail('no Drive before the hours check'))
    assert archive.main({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '15',
                         'ARCHIVE_TRIGGER': trigger}) == code
    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[-1])['status'] == ('SKIPPED_MARKET_HOURS' if code == 0 else 'BLOCKED')
    assert lines[0].startswith('::warning::') == (code == 0)   # skips stay visible in the run list


def test_unexpected_error_prints_its_class_only(monkeypatch, capsys):
    """An unexpected error prints its class, never its text."""
    monkeypatch.setattr(archive, 'reserved', lambda now: False)
    monkeypatch.setattr(archive, 'DriveArchive', lambda *a: (_ for _ in ()).throw(RuntimeError('secret text')))
    monkeypatch.setattr(archive, 'credentials', lambda value: value)
    assert archive.main({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '15'}) == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {'status': 'BLOCKED', 'code': 'UNEXPECTED_RuntimeError'} and 'secret' not in out


@pytest.mark.parametrize('result,code', [
    (dict(failed=[], held_failed=[], waiting_calendar=[], no_history=[]), 0),
    (dict(failed=[1], held_failed=[], waiting_calendar=[], no_history=[]), 1),
    (dict(failed=[], held_failed=[1], waiting_calendar=[], no_history=[]), 1),
    (dict(failed=[], held_failed=[], waiting_calendar=[1], no_history=[]), 1),
    (dict(failed=[], held_failed=[], waiting_calendar=[], no_history=['indiavix']), 1)])
def test_exit_code_alerts_on_every_kind_of_gap(monkeypatch, capsys, result, code):
    """Failed, held, calendar-waiting or no-history results exit 1 so the phone alert fires."""
    class Drive:
        def __init__(self, *a):
            pass

        def check_folder(self):
            pass

        def close(self):
            pass
    monkeypatch.setattr(archive, 'reserved', lambda now: False)
    monkeypatch.setattr(archive, 'DriveArchive', Drive)
    monkeypatch.setattr(archive, 'credentials', lambda value: value)
    monkeypatch.setattr(archive, 'run', lambda *a, **k: dict(status='X', **result))
    assert archive.main({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'INDEX_ARCHIVE_MINUTES': '15',
                         'UPSTOX_ANALYTICS_TOKEN': 'token'}) == code


def test_workflow_runs_the_index_step_first_and_the_expired_step_after_its_failure():
    """Index step first with its own cap; the expired step still runs when it fails."""
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/expired-nifty-archive.yml').read_text()
    index_step, expired_step = text.index('run: python index_minute_archive.py'), text.index(
        'run: python expired_nifty_archive.py')
    assert index_step < expired_step and "INDEX_ARCHIVE_MINUTES: '15'" in text and 'id: index' in text
    assert ("if: ${{ !cancelled() && (success() || steps.index.outcome == 'failure') }}"
            in text[index_step:expired_step])
    assert text[:index_step].count('secrets.UPSTOX_ANALYTICS_TOKEN') == 1
    assert ("ARCHIVE_STAGE: ${{ vars.INDEX_ARCHIVE_SEALED == 'true' && (github.event_name == 'schedule' || "
            "inputs.stage == 'sealed') && 'sealed' || 'dev2024' }}") in text[:index_step]

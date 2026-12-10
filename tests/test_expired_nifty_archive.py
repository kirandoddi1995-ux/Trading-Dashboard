"""Expired NIFTY archive: paced reads, every contract, verified Drive parts, manifest last, counts-only output."""
from datetime import date, datetime
import io
import itertools
import json
from pathlib import Path
import re

import pandas as pd
import pyarrow.parquet as pq
import pytest

import expired_nifty_archive as archive
from download_nifty_history import HistoryError
from drive_archive import ArchiveError, digest

KEY = 'NSE_INDEX|Nifty 50'
EXPIRY = date(2024, 10, 3)
PRICE = 123.45   # a sentinel price that must never reach any printed line


def contract(token, kind, strike=None, expiry=EXPIRY):
    """One provider-shaped expired contract."""
    return dict(instrument_key=f'NSE_FO|{token}|{expiry:%d-%m-%Y}', underlying_key=KEY, expiry=str(expiry),
                instrument_type=kind, strike_price=strike, segment='NSE_FO', lot_size=75)


def raw(stamp, price=PRICE):
    """One candle as the provider sends it: [time, open, high, low, close, volume, oi]."""
    return [stamp, price, price + 1, price - 1, price, 10, 100]


def bar(stamp, price=PRICE, flags=0):
    """One candle as the archive reader returns it: the provider's row plus its flag bits."""
    return [*raw(stamp, price), flags]


class FakeReader:
    """Duck-typed reader: contracts per expiry, daily bars in Sep/Oct 2024, minute bars on two days."""

    def __init__(self, contracts=None, futures=(), daily=None, minute=None, expiries=(EXPIRY,)):
        """Three option contracts (one never traded) unless told otherwise."""
        self.options = [contract('1', 'CE', 25000), contract('2', 'PE', 25000), contract('3', 'CE', 26000)] \
            if contracts is None else contracts
        self.futures, self.days, self.calls, self.requests = list(futures), list(expiries), 0, []
        self.daily = daily if daily is not None else {
            'NSE_FO|1|03-10-2024': [bar('2024-09-30T00:00:00+05:30'), bar('2024-10-03T00:00:00+05:30')],
            'NSE_FO|2|03-10-2024': [bar('2024-10-01T00:00:00+05:30')]}
        self.minute = minute if minute is not None else {
            ('NSE_FO|1|03-10-2024', date(2024, 9, 1)): [bar('2024-09-30T09:15:00+05:30'), bar('2024-09-30T15:29:00+05:30')],
            ('NSE_FO|1|03-10-2024', date(2024, 10, 1)): [bar('2024-10-03T09:08:00+05:30'), bar('2024-10-03T09:15:00+05:30')],
            ('NSE_FO|2|03-10-2024', date(2024, 10, 1)): [bar('2024-10-01T10:00:00+05:30')]}

    def expiries(self):
        self.calls += 1
        return self.days

    def contracts(self, kind, expiry):
        """Copies of the option or future list."""
        self.calls += 1
        return [dict(c) for c in (self.options if kind == 'option' else self.futures)]

    def candles(self, key, interval, start, end):
        """Daily bars by key; minute bars by (key, month start)."""
        self.calls += 1
        self.requests.append((key, interval, start, end))
        return list(self.daily.get(key, [])) if interval == 'day' else list(self.minute.get((key, start), []))


class FakeDrive:
    """In-memory Drive with the archive's identity contract (find/put/download)."""

    def __init__(self, tamper=False):
        self.files, self.tamper = {}, tamper   # tamper: a name fragment whose files come back changed
        self.drive_error = None   # set to make metadata fail like Drive does
        self.no_checksum = False

    def find(self, batch_id, kind):
        """File id of one batch identity and kind, or None."""
        return next((i for i, f in self.files.items() if f['batch'] == batch_id and f['kind'] == kind), None)

    def put(self, name, data, batch_id, kind, mime):
        """Idempotent by batch identity, like DriveArchive.put."""
        found = self.find(batch_id, kind)
        if found:
            return found
        file_id = f'f{len(self.files)}'
        self.files[file_id] = dict(name=name, data=data, batch=batch_id, kind=kind, mime=mime)
        return file_id

    def download(self, file_id):
        """Stored bytes, one byte longer for files whose name holds the tamper fragment; gone = 404."""
        if file_id not in self.files:
            raise ArchiveError('DRIVE_HTTP_404')
        changed = self.tamper and self.tamper in self.files[file_id]['name']
        return self.files[file_id]['data'] + (b'x' if changed else b'')

    def metadata(self, file_id):
        """Drive's own sha256 and trashed flag; a deleted file is a 404, as DriveArchive raises it."""
        if self.drive_error:
            raise ArchiveError(self.drive_error)
        if file_id not in self.files:
            raise ArchiveError('DRIVE_HTTP_404')
        f = self.files[file_id]
        info = {'sha256Checksum': digest(f['data']), 'trashed': f.get('trashed', False)}
        if self.no_checksum:   # Drive gives sha256Checksum only "if available"
            del info['sha256Checksum']
        return info


@pytest.fixture(autouse=True)
def fake_lookup(monkeypatch):
    """run() asks Drive through option capture's lookup; route it to the fake's find."""
    monkeypatch.setattr(archive, 'lookup', lambda drive, batch_id, kind: drive.find(batch_id, kind))


def parts(drive):
    """The stored candle parts as DataFrames (the contract list file excluded)."""
    return [pd.read_parquet(io.BytesIO(f['data'])) for f in drive.files.values()
            if f['kind'] == 'data' and not f['name'].endswith('-contracts.parquet')]


def test_every_contract_saved_with_day_and_minute_bars_manifest_last():
    """Every contract, its daily and traded-month minute bars, counts and times; manifest after the part."""
    reader, drive = FakeReader(), FakeDrive()
    reader.calls = 100   # calls of earlier expiries are not this expiry's
    manifest = archive.archive_expiry(reader, drive, EXPIRY, 'dev2024')
    names = [f['name'] for f in drive.files.values()]
    assert names[0] == 'dev-expired-nifty-2024-10-03-contracts.parquet' and names[2].endswith('.manifest.json')
    assert re.fullmatch(r'dev-expired-nifty-2024-10-03-part000-[0-9a-f]{12}\.parquet', names[1])   # manifest last
    table = parts(drive)[0]
    assert list(table.columns) == archive.COLUMNS
    assert len(table) == 3 + 5 and set(table.interval) == {'day', '1minute'}
    assert manifest['contracts'] == {'CE': 2, 'PE': 1, 'FUT': 0} and manifest['empty_contracts'] == 1
    assert manifest['day_rows'] == 3 and manifest['minute_rows'] == 5 and manifest['months'] == 3
    assert manifest['outside_session'] == 1 and manifest['earliest_minute_ist'] == '09:08'
    assert manifest['latest_minute_ist'] == '15:29' and manifest['most_per_day'] == 2
    assert manifest['sealed'] is False and manifest['open_rule'] == 'DEVELOPMENT_DATA'
    assert manifest['parts'][0]['sha256'] == digest(list(drive.files.values())[1]['data'])
    listing = pd.read_parquet(io.BytesIO(list(drive.files.values())[0]['data']))
    assert manifest['contracts_file']['rows'] == len(listing) == 3
    assert json.loads(listing.provider_contract[0])['lot_size'] == 75   # full provider metadata kept
    # The no-trade contract costs one daily call and no minute call.
    assert [r for r in reader.requests if r[0] == 'NSE_FO|3|03-10-2024'] == [
        ('NSE_FO|3|03-10-2024', 'day', date(2023, 10, 3), EXPIRY)]
    # Minute months follow the daily bars, the last one cut at expiry.
    assert ('NSE_FO|1|03-10-2024', '1minute', date(2024, 9, 1), date(2024, 9, 30)) in reader.requests
    assert ('NSE_FO|1|03-10-2024', '1minute', date(2024, 10, 1), EXPIRY) in reader.requests
    assert manifest['calls'] == reader.calls - 100 == 8


def test_sealed_stage_flags_files_and_summary_has_no_price():
    """Sealed files are flagged and no printed or manifest byte carries a price."""
    reader, drive = FakeReader(), FakeDrive()
    manifest = archive.archive_expiry(reader, drive, EXPIRY, 'sealed')
    assert manifest['sealed'] is True and manifest['open_rule'] == 'PRE_REGISTERED_STUDY_ONLY'
    assert all(f['name'].startswith('sealed-') for f in drive.files.values())
    line = json.dumps(archive.summary(manifest))
    assert str(PRICE) not in line and str(PRICE + 1) not in line and str(PRICE - 1) not in line
    manifest_bytes = next(f['data'] for f in drive.files.values() if f['kind'] == 'manifest')
    assert str(PRICE).encode() not in manifest_bytes
    assert b'25000' not in manifest_bytes and b'26000' not in manifest_bytes   # strikes show where NIFTY traded
    for f in drive.files.values():
        if f['kind'] == 'data':   # no footer min/max statistics that would reveal sealed prices
            meta = pq.ParquetFile(io.BytesIO(f['data'])).metadata
            assert all(meta.row_group(g).column(c).statistics is None
                       for g in range(meta.num_row_groups) for c in range(meta.num_columns))


def test_futures_are_archived_and_parts_split_by_whole_contracts(monkeypatch):
    """Futures join the options; parts close between contracts."""
    monkeypatch.setattr(archive, 'ROWS_PER_PART', 3)
    future = contract('9', 'FUT')
    reader = FakeReader(futures=[future])
    reader.daily[future['instrument_key']] = [bar('2024-10-02T00:00:00+05:30')]
    drive = FakeDrive()
    manifest = archive.archive_expiry(reader, drive, EXPIRY, 'dev2024')
    assert manifest['contracts']['FUT'] == 1
    assert manifest['empty_contracts'] == 1   # the future traded (daily bar) though no minute bar came back
    tables = parts(drive)
    # Sorted CE 25000 (6 rows), CE 26000 (none), FUT (1), PE (2): the 6-row contract fills part 0 alone.
    assert len(tables) == len(manifest['parts']) == 2
    assert sum(len(t) for t in tables) == sum(p['rows'] for p in manifest['parts']) == 9
    keys = [set(t.instrument_key) for t in tables]
    assert not keys[0] & keys[1]   # a contract is never split across parts
    assert list(tables[1].instrument_type.unique()) == ['FUT', 'PE']
    assert pd.isna(tables[1][tables[1].instrument_type == 'FUT'].strike).all()


def test_expiry_without_any_bar_is_never_marked_done():
    """An all-empty answer (as a wrong interval gave) stops without a manifest, so a rerun tries again."""
    drive = FakeDrive()
    with pytest.raises(HistoryError, match='NO_DATA_FOR_EXPIRY'):
        archive.archive_expiry(FakeReader(daily={}, minute={}), drive, EXPIRY, 'dev2024')
    assert 'manifest' not in [f['kind'] for f in drive.files.values()]


@pytest.mark.parametrize('contracts', [[], [contract('1', 'CE', 1), contract('1', 'CE', 1)]])
def test_empty_or_duplicated_contract_list_stops(contracts):
    with pytest.raises(HistoryError, match='CONTRACTS_EMPTY_OR_DUPLICATED'):
        archive.archive_expiry(FakeReader(contracts=contracts), FakeDrive(), EXPIRY, 'dev2024')


@pytest.mark.parametrize('interval,code', [('day', 'HTTP_REJECTED_ON_DAY_RANGE'),
                                           ('1minute', 'HTTP_REJECTED_ON_1MINUTE_MONTH')])
def test_failure_names_the_rejected_request_shape(interval, code):
    reader = FakeReader()
    plain = reader.candles

    def candles(key, kind, start, end):
        """Reject one interval, answer the other."""
        if kind == interval:
            raise HistoryError('HTTP_REJECTED')
        return plain(key, kind, start, end)

    reader.candles = candles
    with pytest.raises(HistoryError, match=f'^{code}$'):
        archive.archive_expiry(reader, FakeDrive(), EXPIRY, 'dev2024')


def test_drive_copy_that_differs_stops_before_the_manifest():
    """A Drive copy that differs from the bytes sent stops the expiry before its manifest."""
    for fragment in ('-contracts', '-part'):   # each kind of data file is checked on its own
        drive = FakeDrive(tamper=fragment)
        with pytest.raises(ArchiveError, match='DRIVE_COPY_DIFFERS'):
            archive.archive_expiry(FakeReader(), drive, EXPIRY, 'dev2024')
        assert all(f['kind'] == 'data' for f in drive.files.values())


def test_rerun_reuses_identical_parts_and_a_changed_answer_writes_new_parts(monkeypatch):
    """Same answer: no new files. A changed answer after a stop (several parts uploaded, no manifest) writes new
    parts under new identities; the manifest names only the new ones, the old ones are harmless leftovers."""
    monkeypatch.setattr(archive, 'ROWS_PER_PART', 3)
    drive = FakeDrive()
    archive.archive_expiry(FakeReader(), drive, EXPIRY, 'dev2024')
    archive.archive_expiry(FakeReader(), drive, EXPIRY, 'dev2024')
    first = {i: f for i, f in drive.files.items() if f['kind'] == 'data'}
    assert len(drive.files) == len(first) + 1 and len(first) >= 3   # contracts + 2 parts, then the manifest
    drive.files = dict(first)   # crash before the manifest
    changed = FakeReader()
    changed.daily['NSE_FO|2|03-10-2024'] = [bar('2024-10-01T00:00:00+05:30', 99.0)]
    changed.options[0]['lot_size'] = 65   # the provider's contract record changed too
    manifest = archive.archive_expiry(changed, drive, EXPIRY, 'dev2024')
    assert manifest['contracts_file']['drive_file_id'] not in first
    named = {p['drive_file_id'] for p in manifest['parts']}
    assert len(named) == 2 and named - set(first)   # the changed part is a new file
    assert all(digest(drive.files[i]['data']) == p['sha256'] for p in manifest['parts'] for i in [p['drive_file_id']])


def test_expiry_day_minute_gaps_are_counted_not_hidden():
    """A contract with a daily bar on expiry day but no minute bar that day is counted in the manifest."""
    reader = FakeReader()
    reader.daily['NSE_FO|2|03-10-2024'] = [bar('2024-10-03T00:00:00+05:30')]   # traded on expiry day...
    manifest = archive.archive_expiry(reader, FakeDrive(), EXPIRY, 'dev2024')   # ...but its minute bar is 1 Oct
    assert manifest['expiry_day_minute_gaps'] == 1
    assert archive.archive_expiry(FakeReader(), FakeDrive(), EXPIRY, 'dev2024')['expiry_day_minute_gaps'] == 0


def test_stage_split_at_2025_oldest_first_and_only_settled_expiries():
    """dev2024 ends at 2024-12-31; sealed starts at 2025-01-01; oldest first; an expiry waits MIN_AGE_DAYS."""
    days = [date(2025, 1, 2), date(2024, 12, 31), date(2025, 1, 1), date(2024, 10, 3), date(2026, 12, 1),
            date(2026, 12, 3), date(2026, 12, 4)]
    today = date(2026, 12, 8)
    assert archive.stage_expiries(days, 'dev2024', today) == [date(2024, 10, 3), date(2024, 12, 31)]
    assert archive.stage_expiries(days, 'sealed', today) == [date(2025, 1, 1), date(2025, 1, 2), date(2026, 12, 1),
                                                             date(2026, 12, 3)]   # 4 Dec is only 4 days old
    with pytest.raises(HistoryError, match='INVALID_STAGE'):
        archive.stage_expiries(days, 'all', today)


def test_trading_months_cover_month_ends_and_cut_at_expiry():
    """Whole months (leap February included), the expiry month cut at expiry."""
    rows = [bar('2024-02-05T00:00:00+05:30'), bar('2024-02-29T00:00:00+05:30'), bar('2024-12-02T00:00:00+05:30')]
    assert archive.trading_months(rows, date(2024, 12, 26)) == [
        (date(2024, 2, 1), date(2024, 2, 29)), (date(2024, 12, 1), date(2024, 12, 26))]
    assert archive.trading_months([], EXPIRY) == []


class DayReader(FakeReader):
    """Any key trades on each asked range's last day (so every expiry has expiry-day bars); one future listed."""

    def __init__(self, **kwargs):
        """The three options plus one future (a monthly expiry must have one)."""
        super().__init__(futures=[contract('9', 'FUT')], **kwargs)

    def candles(self, key, interval, start, end):
        """One daily bar, or one 09:15 bar, on the range's last day."""
        self.calls += 1
        return [bar(f'{end}T00:00:00+05:30' if interval == 'day' else f'{end}T09:15:00+05:30')]


NIGHT = lambda: datetime(2026, 12, 8, 22, 0, tzinfo=archive.IST)   # a Tuesday evening, outside market hours
OCTOBER = [date(2024, 10, 3), date(2024, 10, 10), date(2024, 10, 17), date(2025, 1, 2)]


def test_run_skips_finished_expiries_and_stops_at_the_budget():
    """Finished expiries are skipped; no new expiry starts after the budget; output has no price."""
    drive, lines, now = FakeDrive(), [], [0]
    archive.archive_expiry(DayReader(), drive, date(2024, 10, 3), 'dev2024')   # 3 Oct finished on an earlier night

    def emit(line):
        lines.append(line)
        now[0] = 61   # the 1-minute budget is spent after the first archived expiry

    result = archive.run(DayReader(expiries=OCTOBER), drive, 'dev2024', 1, clock=lambda: now[0], emit=emit, wall=NIGHT)
    assert result['status'] == 'BUDGET_REACHED' and result['archived_now'] == 1 and result['already_done'] == 1
    assert result['expiries'] == 3 and len(lines) == 1 and json.loads(lines[0])['expiry'] == '2024-10-10'
    assert json.loads(lines[0])['expiry_day_bars'] == 4   # one 09:15 bar per contract, the future included
    done = archive.run(DayReader(expiries=OCTOBER), drive, 'dev2024', 1, clock=lambda: 0, emit=lines.append, wall=NIGHT)
    assert done['status'] == 'STAGE_COMPLETE' and done['archived_now'] == 1 and done['already_done'] == 2
    assert str(PRICE) not in json.dumps(done) and all(str(PRICE) not in line for line in lines)


def test_exactly_at_the_deadline_work_still_starts():
    """The budget is spent only after the deadline, not at it."""
    ticks = itertools.chain([0], itertools.repeat(60))
    result = archive.run(DayReader(expiries=OCTOBER), FakeDrive(), 'dev2024', 1, clock=lambda: next(ticks),
                         emit=print, wall=NIGHT)
    assert result['status'] == 'STAGE_COMPLETE' and result['archived_now'] == 3


def test_budget_inside_an_expiry_stops_between_contracts_and_the_rerun_reuses_parts(monkeypatch):
    """Time up mid-expiry: no manifest; the rerun finishes it with the same part files, none duplicated."""
    monkeypatch.setattr(archive, 'ROWS_PER_PART', 2)
    drive, now, seen = FakeDrive(), [0], []
    reader = DayReader(expiries=OCTOBER[:1])
    plain = reader.candles

    def candles(key, interval, start, end):
        """Spend the budget after the first contract's minute bars."""
        seen.append(key)
        if interval == '1minute':
            now[0] = 61
        return plain(key, interval, start, end)

    reader.candles = candles
    result = archive.run(reader, drive, 'dev2024', 1, clock=lambda: now[0], emit=print, wall=NIGHT)
    assert result['status'] == 'BUDGET_REACHED' and 'manifest' not in [f['kind'] for f in drive.files.values()]
    assert len(set(seen)) == 1
    before = len(drive.files)
    done = archive.run(DayReader(expiries=OCTOBER[:1]), drive, 'dev2024', 1, clock=lambda: 0, emit=print, wall=NIGHT)
    assert done['status'] == 'STAGE_COMPLETE' and done['archived_now'] == 1
    assert len(drive.files) > before and len({f['batch'] for f in drive.files.values()}) == len(drive.files)


def test_failed_expiry_is_reported_and_later_ones_still_archived(capsys):
    """One bad expiry does not block the next ones; the run ends STAGE_INCOMPLETE naming it."""
    reader, lines = DayReader(expiries=OCTOBER), []
    plain = reader.contracts

    def contracts(kind, expiry):
        """10 Oct lists no contract at all."""
        return [] if expiry == date(2024, 10, 10) else plain(kind, expiry)

    reader.contracts = contracts
    drive = FakeDrive()
    result = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=lines.append, wall=NIGHT)
    assert result['status'] == 'STAGE_INCOMPLETE' and result['archived_now'] == 2
    assert result['failed'] == [{'expiry': '2024-10-10', 'code': 'CONTRACTS_EMPTY_OR_DUPLICATED'}]
    assert json.loads(lines[1]) == {'expiry': '2024-10-10', 'status': 'EXPIRY_FAILED',
                                    'code': 'CONTRACTS_EMPTY_OR_DUPLICATED'}
    marker = next(f for f in drive.files.values() if f['name'].endswith('.failed.json'))
    assert json.loads(marker['data'])['code'] == 'CONTRACTS_EMPTY_OR_DUPLICATED'
    # The next run holds the marked expiry instead of re-spending its calls...
    reader.calls = 0
    held = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=lines.append, wall=NIGHT)
    assert held['status'] == 'STAGE_INCOMPLETE' and held['held_failed'] == ['2024-10-10']
    assert held['failed'] == [] and held['calls'] == 1   # the expiry list only
    # ...unless asked to retry: here the provider now lists contracts, so it is archived.
    retried = archive.run(DayReader(expiries=OCTOBER), drive, 'dev2024', 60, clock=lambda: 0, emit=lines.append,
                          wall=NIGHT, retry_failed=True)
    assert retried['status'] == 'STAGE_COMPLETE' and retried['archived_now'] == 1
    after = archive.run(DayReader(expiries=OCTOBER), drive, 'dev2024', 60, clock=lambda: 0, emit=lines.append, wall=NIGHT)
    assert after['status'] == 'STAGE_COMPLETE' and after['held_failed'] == [] and after['already_done'] == 3


@pytest.mark.parametrize('code', ['AUTH_OR_PLUS_ENTITLEMENT_REQUIRED', 'RETRIES_EXHAUSTED_ON_DAY_RANGE',
                                  'TRANSPORT_FAILED_ON_1MINUTE_MONTH', 'DRIVE_HTTP_500',
                                  'DUPLICATE_DRIVE_BATCH_REVIEW_REQUIRED'])
def test_errors_that_hit_every_expiry_stop_the_run(code):
    """Auth, transport, rate and Drive failures would fail every expiry alike: stop, do not churn."""
    reader = DayReader(expiries=OCTOBER)

    def candles(*args):
        """Always the same global failure."""
        raise (ArchiveError if code.startswith('DRIVE') else HistoryError)(code)

    reader.candles = candles
    drive = FakeDrive()
    with pytest.raises((HistoryError, ArchiveError), match=code):
        archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=print, wall=NIGHT)
    assert not any(f['name'].endswith('.failed.json') for f in drive.files.values())   # never marked


def test_market_hours_stop_the_run_between_contracts():
    """Weekday 09:00-17:15 IST belongs to option capture: nothing starts, no contract is fetched."""
    reader = DayReader(expiries=OCTOBER)
    morning = lambda: datetime(2026, 12, 9, 9, 0, tzinfo=archive.IST)
    result = archive.run(reader, FakeDrive(), 'dev2024', 60, clock=lambda: 0, emit=print, wall=morning)
    assert result['status'] == 'BUDGET_REACHED' and reader.calls == 1   # the expiry list only


def test_market_hours_beginning_mid_expiry_stop_between_contracts():
    """09:00 IST arriving after the first contract stops before the second; no manifest is written."""
    reader, drive = DayReader(expiries=OCTOBER[:1]), FakeDrive()
    clock = iter([datetime(2026, 12, 9, 8, 59, tzinfo=archive.IST)] * 3)   # expiry list, expiry start, contract 1
    wall = lambda: next(clock, datetime(2026, 12, 9, 9, 0, tzinfo=archive.IST))
    result = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=print, wall=wall)
    assert result['status'] == 'BUDGET_REACHED' and 'manifest' not in [f['kind'] for f in drive.files.values()]
    assert reader.calls == 1 + 2 + 2   # expiry list, two contract lists, the first contract's day + minute calls


def test_minimum_age_uses_the_ist_date_with_a_utc_clock():
    """19:00 UTC on 8 Dec is 00:30 IST on 9 Dec: the 4 Dec expiry is then 5 days old and is taken."""
    utc = lambda: datetime.fromisoformat('2026-12-08T19:00:00+00:00')
    result = archive.run(DayReader(expiries=[date(2026, 12, 4)]), FakeDrive(), 'sealed', 60, clock=lambda: 0,
                         emit=print, wall=utc)
    assert result['expiries'] == 1 and result['archived_now'] == 1


@pytest.mark.parametrize('stamp,busy', [('2026-12-09 08:59', False), ('2026-12-09 09:00', True),
                                        ('2026-12-09 17:14', True), ('2026-12-09 17:15', False),
                                        ('2026-12-12 11:00', False), ('2026-12-09 05:00+00:00', True)])
def test_reserved_hours_are_weekday_market_hours_in_ist(stamp, busy):
    """Saturday is free; a UTC time is judged in IST (05:00 UTC = 10:30 IST)."""
    when = datetime.fromisoformat(stamp)
    when = when if when.tzinfo else when.replace(tzinfo=archive.IST)
    assert archive.reserved(when) is busy


def test_expiry_without_expiry_day_bars_is_not_sealed():
    """No contract traded on expiry day: the provider has not finished loading; no manifest."""
    reader = FakeReader()
    reader.minute = {k: v for k, v in reader.minute.items() if k[1] != date(2024, 10, 1)}
    drive = FakeDrive()
    with pytest.raises(HistoryError, match='NO_EXPIRY_DAY_BARS'):
        archive.archive_expiry(reader, drive, EXPIRY, 'dev2024')
    assert 'manifest' not in [f['kind'] for f in drive.files.values()]


def test_workflow_name_and_label_pass_the_phone_alert_check():
    """The alert refuses odd characters; this workflow's name and label must pass or failures go unseen."""
    import run_failure_alert as alert
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/expired-nifty-archive.yml').read_text()
    workflow = re.search(r'^name: (.+)$', text, re.MULTILINE)[1].strip()
    env = dict(GITHUB_WORKFLOW=workflow, GITHUB_REPOSITORY='o/r', GITHUB_RUN_ID='1',
               GITHUB_SERVER_URL='https://github.com', JOB_STATUS='failure')
    assert workflow in alert.message(env, 'expired-archive', datetime(2026, 12, 8, tzinfo=archive.IST))
    assert 'ALERT_LABEL: expired-archive' in text


def test_pace_keeps_every_window_under_its_cap():
    """Every sliding window holds at most its cap of requests."""
    now, slept = [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    pace = archive.Pace(clock=lambda: now[0], sleep=sleep, limits=((1, 3), (10, 5)))
    sent = []
    for _ in range(12):
        pace.wait()
        sent.append(pace.sent[-1])   # the full history: the deque forgets requests older than 10 s
    for span, cap in ((1, 3), (10, 5)):
        assert all(sum(1 for t in sent if s <= t < s + span) <= cap for s in sent)
    assert slept and sent[-1] >= 20 and sorted(sent) == sent


def test_default_limits_stay_under_the_provider_limits():
    """45/s, 450/min, 1,900 per 30 min: under the provider's 50, 500 and 2,000."""
    assert dict((span, cap) for span, cap in archive.LIMITS) == {1: 45, 60: 450, 1800: 1900}


class Response:
    """A provider HTTP answer with a JSON body."""

    def __init__(self, body, status=200):
        self.raw, self.status_code = json.dumps(body).encode(), status

    def close(self):
        """Released, as requests' Response.close() does."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, size):
        yield self.raw


class Session:
    def __init__(self, body):
        self.body, self.urls = body, []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return Response(self.body)


def test_reader_paces_each_call_and_validates_candles():
    """Each call waits on the pace; candles outside the asked dates are refused."""
    waits = []
    pace = type('P', (), {'wait': lambda self: waits.append(1)})()
    session = Session({'status': 'success', 'data': {'candles': [raw('2024-10-03T09:15:00+05:30')]}})
    reader = archive.ArchiveReader('token', session, pace)
    rows = reader.candles('NSE_FO|1|03-10-2024', '1minute', EXPIRY, EXPIRY)
    assert len(rows) == 1 and reader.calls == 1 and waits == [1]
    assert session.urls[0].endswith('/historical-candle/NSE_FO%7C1%7C03-10-2024/1minute/2024-10-03/2024-10-03')
    with pytest.raises(HistoryError, match='CANDLE_OUTSIDE_RANGE'):
        reader.candles('NSE_FO|1|03-10-2024', '1minute', date(2024, 10, 4), date(2024, 10, 4))


@pytest.mark.parametrize('env,code', [
    ({}, 'CONFIRMATION_REQUIRED'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'all', 'ARCHIVE_MINUTES': '5'}, 'INVALID_STAGE'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'ARCHIVE_MINUTES': 'x'}, 'INVALID_MINUTES'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'ARCHIVE_MINUTES': '0'}, 'INVALID_MINUTES'),
    ({'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'ARCHIVE_MINUTES': '301'}, 'INVALID_MINUTES')])
def test_settings_refuse_unconfirmed_or_out_of_range(env, code, capsys):
    """Unconfirmed, unknown stage or minutes outside 1-300 print a fixed code."""
    assert archive.main(env) == 1
    assert json.loads(capsys.readouterr().out) == {'status': 'BLOCKED', 'code': code}


def test_main_refuses_market_hours(monkeypatch, capsys):
    """A daytime dispatch is refused before any call."""
    monkeypatch.setattr(archive, 'reserved', lambda now: True)
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'dev2024', 'ARCHIVE_MINUTES': '5'}
    assert archive.main(env) == 1
    assert json.loads(capsys.readouterr().out) == {'status': 'BLOCKED', 'code': 'MARKET_HOURS_RESERVED'}


@pytest.mark.parametrize('trigger,code', [('schedule', 0), ('workflow_dispatch', 1), ('', 1)])
def test_late_scheduled_start_skips_cleanly_but_a_daytime_dispatch_is_refused(monkeypatch, capsys, trigger, code):
    """GitHub may deliver the nightly trigger in market hours: that run skips (exit 0, no alert) before any call."""
    monkeypatch.setattr(archive, 'reserved', lambda now: True)
    monkeypatch.setattr(archive, 'DriveArchive', lambda *a: pytest.fail('no Drive before the hours check'))
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'ARCHIVE_MINUTES': '300', 'ARCHIVE_TRIGGER': trigger}
    assert archive.main(env) == code
    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[-1])['status'] == ('SKIPPED_MARKET_HOURS' if code == 0 else 'BLOCKED')
    assert lines[0].startswith('::warning::') == (code == 0)   # skips stay visible in the run list


def test_workflow_has_a_backup_trigger_and_tells_each_step_the_trigger():
    """A dropped or late 18:30 trigger is covered at 22:00 IST; both steps know whether the run was scheduled."""
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/expired-nifty-archive.yml').read_text()
    assert "- cron: '0 13 * * *'\n    - cron: '30 16 * * *'" in text
    assert text.count('ARCHIVE_TRIGGER: ${{ github.event_name }}') == 2


def test_settings_accept_the_workflow_values():
    """The workflow's values pass."""
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'dev2024', 'ARCHIVE_MINUTES': '300'}
    assert archive.settings(env) == ('dev2024', 300, False)
    assert archive.settings(dict(env, ARCHIVE_RETRY_FAILED='true')) == ('dev2024', 300, True)


def test_unexpected_error_prints_its_class_only(monkeypatch, capsys):
    """An unexpected error prints its class, never its message."""
    def boom(*args):
        raise RuntimeError(f'leak {PRICE} SECRET')

    monkeypatch.setattr(archive, 'credentials', boom)
    monkeypatch.setattr(archive, 'reserved', lambda now: False)   # same result at any hour the suite runs
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'dev2024', 'ARCHIVE_MINUTES': '5'}
    assert archive.main(env) == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {'status': 'BLOCKED', 'code': 'UNEXPECTED_RuntimeError'}
    assert 'SECRET' not in out


def test_main_runs_and_closes_drive(monkeypatch, capsys):
    """A full run ends STAGE_COMPLETE, closes Drive and prints no price."""
    closed = []

    class Drive(FakeDrive):
        def __init__(self, creds, folder):
            super().__init__()

        def check_folder(self):
            pass

        def close(self):
            closed.append(True)

    monkeypatch.setattr(archive, 'credentials', lambda info: 'creds')
    monkeypatch.setattr(archive, 'DriveArchive', Drive)
    monkeypatch.setattr(archive, 'reserved', lambda now: False)   # same result at any hour the suite runs
    monkeypatch.setattr(archive, 'ArchiveReader', lambda token, session, pace: FakeReader(futures=[contract('9', 'FUT')]))
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'dev2024', 'ARCHIVE_MINUTES': '5'}
    assert archive.main(env) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[-1])['status'] == 'STAGE_COMPLETE' and closed == [True]
    assert all(str(PRICE) not in line for line in lines)
    # A failed expiry makes the run exit 1, so the phone alert fires.
    monkeypatch.setattr(archive, 'ArchiveReader', lambda token, session, pace: FakeReader(contracts=[]))
    assert archive.main(env) == 1
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])['status'] == 'STAGE_INCOMPLETE'


def test_workflow_is_main_only_confirmed_single_and_least_privilege():
    """Dispatch (confirmed) or nightly behind a variable; main only; one run at a time; three secrets."""
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/expired-nifty-archive.yml').read_text()
    assert 'workflow_dispatch:' in text and "- cron: '0 13 * * *'" in text and 'push:' not in text
    assert 'contents: read' in text and 'persist-credentials: false' in text and 'contents: write' not in text
    assert 'group: expired-nifty-archive\n  cancel-in-progress: false' in text
    assert "github.ref == 'refs/heads/main' &&" in text
    assert "(github.event_name == 'workflow_dispatch' || vars.EXPIRED_ARCHIVE_NIGHTLY == 'true')" in text
    assert ("ARCHIVE_RETRY_FAILED: ${{ github.event_name == 'workflow_dispatch' && inputs.retry_failed == true"
            " && 'true' || 'false' }}") in text
    assert ("ARCHIVE_CONFIRMED: ${{ (github.event_name == 'schedule' || inputs.confirm_archive == true)"
            " && 'true' || 'false' }}") in text
    assert "ARCHIVE_STAGE: ${{ github.event_name == 'schedule' && 'sealed' || inputs.stage }}" in text
    assert re.search(r"confirm_archive:\n(?:.*\n)*?\s+default: false", text)
    assert set(re.findall(r'secrets\.([A-Z_]+)', text)) == {
        'UPSTOX_ANALYTICS_TOKEN', 'DRIVE_OAUTH_TOKEN_JSON', 'OPTION_CAPTURE_DRIVE_FOLDER_ID',
        'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID'}
    assert 'DATABASE_URL' not in text and 'timeout-minutes: 360' in text


def test_part_over_the_drive_limit_stops(monkeypatch):
    """A part larger than the Drive transport limit stops instead of uploading."""
    monkeypatch.setattr(archive, 'MAX_BYTES', 10)
    drive = FakeDrive()
    with pytest.raises(ArchiveError, match='PART_TOO_LARGE'):
        archive.archive_expiry(FakeReader(), drive, EXPIRY, 'dev2024')
    assert drive.files == {}


def test_manifest_records_the_code_version(monkeypatch):
    """The manifest names the commit that wrote it (local outside Actions)."""
    monkeypatch.setenv('GITHUB_SHA', 'abc123')
    assert archive.archive_expiry(FakeReader(), FakeDrive(), EXPIRY, 'dev2024')['code_version'] == 'abc123'
    monkeypatch.delenv('GITHUB_SHA')
    assert archive.archive_expiry(FakeReader(), FakeDrive(), EXPIRY, 'dev2024')['code_version'] == 'local'


def test_part_closed_by_a_no_trade_contract_leaves_nothing_pending(monkeypatch):
    """A big contract, then only no-trade contracts: the last part is the big one, no empty part."""
    monkeypatch.setattr(archive, 'ROWS_PER_PART', 3)
    drive = FakeDrive()
    reader = FakeReader(contracts=[contract('1', 'CE', 25000), contract('3', 'CE', 26000)])
    manifest = archive.archive_expiry(reader, drive, EXPIRY, 'dev2024')
    assert [p['rows'] for p in manifest['parts']] == [6]


@pytest.mark.parametrize('failed,held,code', [([], [], 0), ([{'expiry': 'x', 'code': 'y'}], [], 1), ([], ['x'], 1)])
def test_exit_status_stays_red_while_an_expiry_is_failed_or_held(monkeypatch, capsys, failed, held, code):
    """A held expiry is an unresolved gap: the run stays red (phone alert) until it is retried and archived."""
    class Drive(FakeDrive):
        def __init__(self, creds, folder):
            super().__init__()

        def check_folder(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(archive, 'credentials', lambda info: 'creds')
    monkeypatch.setattr(archive, 'DriveArchive', Drive)
    monkeypatch.setattr(archive, 'reserved', lambda now: False)
    monkeypatch.setattr(archive, 'run', lambda *a, **k: dict(status='S', failed=failed, held_failed=held))
    monkeypatch.setattr(archive, 'ArchiveReader', lambda token, session, pace: FakeReader())
    env = {'ARCHIVE_CONFIRMED': 'true', 'ARCHIVE_STAGE': 'sealed', 'ARCHIVE_MINUTES': '5'}
    assert archive.main(env) == code


@pytest.mark.parametrize('damage', ['manifest_bytes', 'part_trashed', 'part_missing', 'part_changed', 'wrong_stage',
                                    'wrong_format', 'wrong_expiry', 'part_changed_no_checksum',
                                    'part_trashed_no_checksum'])
def test_a_manifest_that_does_not_check_out_is_reported_every_run_not_counted_done(damage):
    """Done means a manifest whose files Drive still holds with the recorded sha256; otherwise MANIFEST_UNVERIFIED,
    every run, retry_failed included, and the expiry is not re-fetched."""
    drive = FakeDrive()
    archive.archive_expiry(DayReader(), drive, date(2024, 10, 3), 'dev2024')
    manifest_id = next(i for i, f in drive.files.items() if f['kind'] == 'manifest')
    part_id = json.loads(drive.files[manifest_id]['data'])['parts'][0]['drive_file_id']
    if damage == 'manifest_bytes':
        drive.files[manifest_id]['data'] = b'{"truncated'
    elif damage == 'part_trashed':
        drive.files[part_id]['trashed'] = True
    elif damage == 'part_missing':
        del drive.files[part_id]
    elif damage == 'part_changed':
        drive.files[part_id]['data'] += b'x'
    elif damage == 'part_changed_no_checksum':
        drive.files[part_id]['data'] += b'x'
        drive.no_checksum = True
    elif damage == 'part_trashed_no_checksum':
        drive.files[part_id]['trashed'] = True
        drive.no_checksum = True
    elif damage == 'wrong_format':
        drive.files[manifest_id]['data'] = drive.files[manifest_id]['data'].replace(archive.VERSION.encode(), b'v0')
    elif damage == 'wrong_expiry':
        drive.files[manifest_id]['data'] = drive.files[manifest_id]['data'].replace(b'"2024-10-03"', b'"2024-10-04"')
    else:
        drive.files[manifest_id]['data'] = drive.files[manifest_id]['data'].replace(b'"dev2024"', b'"sealed"')
    for retry in (False, True):
        reader, lines = DayReader(expiries=OCTOBER[:1]), []
        result = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=lines.append, wall=NIGHT,
                             retry_failed=retry)
        assert result['failed'] == [{'expiry': '2024-10-03', 'code': 'MANIFEST_UNVERIFIED'}]
        assert result['status'] == 'STAGE_INCOMPLETE' and reader.calls == 1   # nothing re-fetched


@pytest.mark.parametrize('no_checksum', [False, True])
def test_a_checked_manifest_counts_as_done(no_checksum):
    """An intact archive is skipped without a single provider call beyond the expiry list (with Drive's
    checksum, or by hashing the bytes when Drive has none)."""
    drive = FakeDrive()
    archive.archive_expiry(DayReader(), drive, date(2024, 10, 3), 'dev2024')
    drive.no_checksum = no_checksum
    reader = DayReader(expiries=OCTOBER[:1])
    result = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=print, wall=NIGHT)
    assert result['status'] == 'STAGE_COMPLETE' and result['already_done'] == 1 and reader.calls == 1


class Answer:
    """One HTTP answer with a status code that records closing."""

    def __init__(self, status):
        self.status_code, self.closed = status, False

    def close(self):
        self.closed = True


def test_every_send_is_paced_and_counted_and_a_429_is_waited_out(monkeypatch):
    """Retries are sends too; a 429 waits a minute and sends again, up to one provider window, then gives up."""
    waits, slept = [], []
    pace = type('P', (), {'wait': lambda self: waits.append(1)})()
    sent = [Answer(429), Answer(429), Answer(200)]
    answers = iter(sent)
    session = type('S', (), {'get': lambda self, url, **k: next(answers)})()
    paced = archive.PacedSession(session, pace, sleep=slept.append)
    assert paced.get('u').status_code == 200
    assert paced.calls == len(waits) == 3 and slept == [60, 60]
    assert [a.closed for a in sent] == [True, True, False]   # refused answers are released
    monkeypatch.setattr(archive, 'RATE_WAIT_SECONDS', 120)
    always = archive.PacedSession(type('S', (), {'get': lambda self, url, **k: Answer(429)})(), pace, sleep=slept.append)
    assert always.get('u').status_code == 429 and always.calls == 3   # 0 s, 60 s, 120 s: then the base reader decides


def test_reader_counts_the_base_readers_retries():
    """A 500 then a 200: two sends, two pace waits, two calls in the manifest's count."""
    waits = []
    pace = type('P', (), {'wait': lambda self: waits.append(1)})()
    body = {'status': 'success', 'data': {'candles': [raw('2024-10-03T09:15:00+05:30')]}}
    replies = iter([Response(body, 500), Response(body)])
    session = type('S', (), {'get': lambda self, url, **k: next(replies)})()
    reader = archive.ArchiveReader('token', session, pace, sleep=lambda s: None)
    assert len(reader.candles('NSE_FO|1|03-10-2024', '1minute', EXPIRY, EXPIRY)) == 1
    assert reader.calls == len(waits) == 2


def test_a_fatal_error_on_the_futures_list_still_stops():
    """Auth or transport failures on the future list are not 'no future'."""
    reader = FakeReader()

    plain = reader.contracts

    def contracts(kind, expiry):
        """Only the future list fails, with an auth error; the option list would answer."""
        if kind == 'future':
            raise HistoryError('AUTH_OR_PLUS_ENTITLEMENT_REQUIRED')
        return plain(kind, expiry)

    reader.contracts = contracts
    with pytest.raises(HistoryError, match='AUTH'):
        archive.archive_expiry(reader, FakeDrive(), EXPIRY, 'dev2024')


def test_drive_failing_while_checking_a_manifest_stops_the_run():
    """A Drive outage is not a broken expiry: it stops the run instead of failing every expiry."""
    drive = FakeDrive()
    archive.archive_expiry(DayReader(), drive, date(2024, 10, 3), 'dev2024')
    drive.drive_error = 'DRIVE_HTTP_503'
    with pytest.raises(ArchiveError, match='DRIVE_HTTP_503'):
        archive.run(DayReader(expiries=OCTOBER), drive, 'dev2024', 60, clock=lambda: 0, emit=print, wall=NIGHT)


@pytest.mark.parametrize('code', ['CONTRACT_IDENTITY_UNVERIFIED', 'INVALID_JSON', 'RESPONSE_TOO_LARGE',
                                  'PROVIDER_REJECTED_CHECK_ENTITLEMENT_OR_HISTORY',
                                  'HTTP_REJECTED_CHECK_ENTITLEMENT_OR_HISTORY'])
def test_a_broken_future_list_fails_the_expiry_closed(code):
    """Only an empty future list means "no future" (the probe's weekly answer); any error fails the expiry,
    so an error never hides a future."""
    reader = FakeReader()
    plain = reader.contracts

    def contracts(kind, expiry):
        """The future list is broken."""
        if kind == 'future':
            raise HistoryError(code)
        return plain(kind, expiry)

    reader.contracts = contracts
    with pytest.raises(HistoryError, match=code):
        archive.archive_expiry(reader, FakeDrive(), EXPIRY, 'dev2024')


def test_429_waits_add_up_across_the_base_readers_retries(monkeypatch):
    """A constant 429: one provider window of waiting in total, then the base reader's retries end FATAL."""
    monkeypatch.setattr(archive, 'RATE_WAIT_SECONDS', 120)
    pace = type('P', (), {'wait': lambda self: None})()
    slept = []
    session = type('S', (), {'get': lambda self, url, **k: Response({}, 429)})()
    reader = archive.ArchiveReader('token', session, pace, sleep=slept.append)
    with pytest.raises(HistoryError, match='RETRIES_EXHAUSTED'):
        reader.candles('NSE_FO|1|03-10-2024', '1minute', EXPIRY, EXPIRY)
    assert slept.count(60) == 2 and reader.calls == 5   # 0 s, 60 s, 120 s, then one send per base retry


def test_a_429_wait_stops_for_time_or_market_hours():
    """While waiting out a 429, over() is checked: the run stops cleanly instead of waiting past its budget."""
    pace, slept = type('P', (), {'wait': lambda self: None})(), []
    paced = archive.PacedSession(type('S', (), {'get': lambda self, url, **k: Answer(429)})(), pace,
                                 sleep=slept.append)
    paced.over = lambda: True
    with pytest.raises(archive.BudgetReached):
        paced.get('u')
    assert paced.calls == 1 and slept == []   # stopped before sleeping


def test_a_429_wait_that_runs_into_market_hours_sends_nothing_more():
    """A 429 at 08:59:30 waits a minute: if that reaches 09:00 IST (or the deadline), no request follows the wait."""
    pace, slept = type('P', (), {'wait': lambda self: None})(), []
    paced = archive.PacedSession(type('S', (), {'get': lambda self, url, **k: Answer(429)})(), pace,
                                 sleep=slept.append)
    paced.over = lambda: bool(slept)   # false before the wait, true once it has slept
    with pytest.raises(archive.BudgetReached):
        paced.get('u')
    assert paced.calls == 1 and slept == [60]


def test_minute_stats_read_stamps_of_mixed_precision():
    """One answer may mix '09:15:00' and '09:16:00.000' stamps: each is parsed on its own, none is lost."""
    rows = [bar('2024-10-03T09:15:00+05:30'), bar('2024-10-03T09:16:00.000+05:30'), bar('2024-10-03T15:29:00+05:30')]
    stats = archive.minute_stats(rows, EXPIRY)
    assert (stats['earliest'], stats['latest'], stats['on_expiry'], stats['outside']) == (555, 929, 3, 0)


def test_a_non_429_answer_resets_the_wait():
    """The wait budget is for one stretch of 429s; an answer in between starts it again."""
    sent = iter([Answer(429), Answer(200), Answer(429), Answer(200)])
    pace = type('P', (), {'wait': lambda self: None})()
    paced = archive.PacedSession(type('S', (), {'get': lambda self, url, **k: next(sent)})(), pace,
                                 sleep=lambda s: None)
    assert paced.get('u').status_code == 200 and paced.waited == 0
    assert paced.get('u').status_code == 200 and paced.waited == 0 and paced.calls == 4


@pytest.mark.parametrize('late', ['market_hours', 'deadline'])
def test_run_hands_its_stop_check_to_the_paced_session(late):
    """The run's over() reaches the HTTP layer, so a 429 wait respects market hours and the time budget."""
    reader = DayReader(expiries=OCTOBER[:1])
    reader.session = archive.PacedSession(None, None)
    now = [0]
    wall = (lambda: datetime(2026, 12, 9, 9, 30, tzinfo=archive.IST)) if late == 'market_hours' else NIGHT
    archive.run(reader, FakeDrive(), 'dev2024', 1, clock=lambda: now[0], emit=print, wall=wall)
    assert reader.session.over() is (late == 'market_hours')
    now[0] = 61
    assert reader.session.over() is True


def test_a_stop_while_fetching_the_expiry_list_ends_the_run_cleanly():
    """A 429 wait on the very first call that runs into market hours stops cleanly, not as UNEXPECTED."""
    reader = DayReader(expiries=OCTOBER)

    def expiries():
        """The paced session gave up waiting."""
        raise archive.BudgetReached()

    reader.expiries = expiries
    result = archive.run(reader, FakeDrive(), 'dev2024', 60, clock=lambda: 0, emit=print, wall=NIGHT)
    assert result['status'] == 'BUDGET_REACHED' and result['expiries'] == 0


def test_a_manifest_gone_between_lookup_and_read_is_unverified(monkeypatch):
    """Drive answered the lookup, then the file was gone (404): not done, reported, not a crash."""
    monkeypatch.setattr(archive, 'lookup', lambda drive, batch_id, kind: 'gone' if kind == 'manifest' else None)
    result = archive.run(DayReader(expiries=OCTOBER[:1]), FakeDrive(), 'dev2024', 60, clock=lambda: 0, emit=print,
                         wall=NIGHT)
    assert result['failed'] == [{'expiry': '2024-10-03', 'code': 'MANIFEST_UNVERIFIED'}]


def test_the_stop_check_is_in_place_before_the_first_provider_call():
    """The expiry list call can wait out a 429 too, so the stop check must already be installed."""
    reader, seen = DayReader(expiries=OCTOBER), []
    reader.session = archive.PacedSession(None, None)
    reader.expiries = lambda: (seen.append(reader.session.over()), OCTOBER)[1]
    morning = lambda: datetime(2026, 12, 9, 9, 30, tzinfo=archive.IST)
    archive.run(reader, FakeDrive(), 'dev2024', 60, clock=lambda: 0, emit=print, wall=morning)
    assert seen == [True]


def body(*rows):
    """A provider answer holding these candle rows."""
    return {'status': 'success', 'data': {'candles': list(rows)}}


@pytest.mark.parametrize('row,flags', [
    (['2024-10-03T09:15:00+05:30', 5, 6, 4, 5, 10, 100], 0),
    (['2024-10-03T09:15:00+05:30', 0, 6, 0, 5, 10, 100], 1),          # a zero price
    (['2024-10-03T09:15:00+05:30', 5, 6, 5.5, 5, 10, 100], 2),        # low above open and close
    (['2024-10-03T09:15:00+05:30', 4, 6, 4.5, 5, 10, 100], 2),        # low above the open only
    (['2024-10-03T09:15:00+05:30', 6, 7, 5.5, 5, 10, 100], 2),        # low above the close only
    (['2024-10-03T09:15:00+05:30', 6, 5.5, 4, 5, 10, 100], 4),        # high below the open only
    (['2024-10-03T09:15:00+05:30', 5, 5.5, 4, 6, 10, 100], 4),        # high below the close
    (['2024-10-03T09:15:00+05:30', 5, 6, 4, 5, 0, 0], 0),             # zero volume / OI is normal
    (['2024-10-03T09:15:00+05:30', 5, 6, 4, 5, -1, 100], 8),
    (['2024-10-03T09:15:00+05:30', 5, 6, 4, 5, 10, -1], 16),
    (['2024-10-03T09:15:00+05:30', 0, 0, 0, 0, -1, -1], 1 | 8 | 16)])
def test_odd_numbers_are_kept_with_flags_not_rejected(row, flags):
    """The archive keeps the provider's bar as given and marks each broken sanity rule."""
    kept = archive.archive_candles(body(row), EXPIRY, EXPIRY)
    assert kept == [[row[0], *[float(x) for x in row[1:]], flags]]


@pytest.mark.parametrize('row,code', [
    (['2024-10-03T09:15:00+05:30', 5, 6, 4, 5, 10], 'INVALID_CANDLE_SHAPE'),
    ([1, 5, 6, 4, 5, 10, 100], 'INVALID_CANDLE_SHAPE'),
    ('not a row', 'INVALID_CANDLE_SHAPE'),
    (['2024-10-03T09:15:00', 5, 6, 4, 5, 10, 100], 'INVALID_CANDLE_TIME'),       # no time zone
    (['yesterday', 5, 6, 4, 5, 10, 100], 'INVALID_CANDLE_TIME'),
    (['2024-10-03T09:15:00+05:30', '5', 6, 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-03T09:15:00+05:30', True, 6, 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-03T09:15:00+05:30', None, 6, 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-03T09:15:00+05:30', float('nan'), 6, 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-03T09:15:00+05:30', 5, float('inf'), 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-03T09:15:00+05:30', 10 ** 400, 6, 4, 5, 10, 100], 'INVALID_CANDLE_NUMBER'),
    (['2024-10-04T09:15:00+05:30', 5, 6, 4, 5, 10, 100], 'CANDLE_OUTSIDE_RANGE')])
def test_what_cannot_be_stored_faithfully_still_stops(row, code):
    """Shape, numbers, a zone-less time and the asked range stay strict: each has its own code."""
    with pytest.raises(HistoryError, match=f'^{code}$'):
        archive.archive_candles(body(row), EXPIRY, EXPIRY)


def test_two_bars_at_one_instant_stop_and_order_is_by_time():
    """The same instant in another offset is a duplicate; otherwise bars come back sorted by time."""
    late, early = raw('2024-10-03T09:16:00+05:30'), raw('2024-10-03T09:15:00+05:30')
    assert [r[0] for r in archive.archive_candles(body(late, early), EXPIRY, EXPIRY)] == [early[0], late[0]]
    with pytest.raises(HistoryError, match='DUPLICATE_OR_REVISED_TIMESTAMP'):
        archive.archive_candles(body(early, raw('2024-10-03T03:45:00+00:00')), EXPIRY, EXPIRY)
    for broken in ({}, {'data': None}, {'data': {'candles': 'x'}}, None):
        with pytest.raises(HistoryError, match='INVALID_CANDLES'):
            archive.archive_candles(broken, EXPIRY, EXPIRY)


def test_flagged_bars_are_stored_and_counted_never_printed():
    """A flagged bar reaches the Parquet part with its bits; the manifest counts it per rule; no value printed."""
    reader = FakeReader()
    reader.daily['NSE_FO|2|03-10-2024'] = [bar('2024-10-01T00:00:00+05:30', flags=1 | 2)]
    drive = FakeDrive()
    manifest = archive.archive_expiry(reader, drive, EXPIRY, 'dev2024')
    assert manifest['flagged_rows'] == {'NON_POSITIVE_PRICE': 1, 'LOW_ABOVE_OPEN_OR_CLOSE': 1,
                                        'HIGH_BELOW_OPEN_OR_CLOSE': 0, 'NEGATIVE_VOLUME': 0, 'NEGATIVE_OI': 0}
    assert manifest['columns'] == archive.COLUMNS and manifest['flag_bits']['NEGATIVE_OI'] == 16
    table = parts(drive)[0]
    assert table.quality_flags.dtype == 'int64' and sorted(table.quality_flags.tolist()) == [0] * 7 + [3]
    assert str(PRICE) not in json.dumps(archive.summary(manifest))
    assert str(PRICE) not in archive.exact_json(manifest)   # the manifest file's bytes too


def test_a_mostly_empty_expiry_is_refused_not_sealed():
    """26 Dec 2024: 280 of 282 contracts came back without a bar. More than half empty = SPARSE_EXPIRY, no manifest;
    exactly half still passes (a normal expiry has far fewer untraded strikes)."""
    sparse = FakeReader()
    del sparse.daily['NSE_FO|2|03-10-2024']   # 2 of 3 contracts now empty
    drive = FakeDrive()
    with pytest.raises(HistoryError, match='^SPARSE_EXPIRY_2_OF_3$'):
        archive.archive_expiry(sparse, drive, EXPIRY, 'dev2024')
    assert 'manifest' not in [f['kind'] for f in drive.files.values()]
    half = FakeReader(contracts=[contract('1', 'CE', 25000), contract('3', 'CE', 26000)])   # 1 of 2 empty
    assert archive.archive_expiry(half, FakeDrive(), EXPIRY, 'dev2024')['empty_contracts'] == 1


def test_a_sparse_expiry_is_marked_held_and_later_ones_still_archived():
    """The run goes on, the sparse expiry is marked (retry_failed tries it again) and the exit stays red."""
    reader, current = DayReader(expiries=OCTOBER), []
    plain_candles, plain_contracts = reader.candles, reader.contracts

    def contracts(kind, expiry):
        """Remember which expiry is being archived."""
        current.append(expiry)
        return plain_contracts(kind, expiry)

    def candles(key, interval, start, end):
        """On 10 Oct only the first contract answers (3 of 4 empty, like 26 Dec 2024)."""
        if current[-1] == date(2024, 10, 10) and key != 'NSE_FO|1|03-10-2024':
            return []
        return plain_candles(key, interval, start, end)

    reader.contracts, reader.candles = contracts, candles
    drive = FakeDrive()
    result = archive.run(reader, drive, 'dev2024', 60, clock=lambda: 0, emit=print, wall=NIGHT)
    assert result['failed'] == [{'expiry': '2024-10-10', 'code': 'SPARSE_EXPIRY_3_OF_4'}] and result['archived_now'] == 2
    assert result['status'] == 'STAGE_INCOMPLETE'
    assert any(f['name'].endswith('2024-10-10.failed.json') for f in drive.files.values())


def test_contract_days_with_more_than_one_daily_bar_are_counted():
    """26 Dec 2024 had two daily bars a day (03:30 and 09:15 IST); the manifest counts such (contract, IST date)
    pairs across all contracts. A UTC stamp is judged by its IST date. Values are untouched."""
    reader = FakeReader()
    reader.daily['NSE_FO|1|03-10-2024'] = [bar('2024-09-30T22:00:00+00:00'),   # 1 Oct 03:30 IST...
                                           bar('2024-10-01T03:45:00+00:00')]   # ...and 1 Oct 09:15 IST
    reader.daily['NSE_FO|2|03-10-2024'] = [bar('2024-10-01T03:30:00+05:30'), bar('2024-10-01T09:15:00+05:30'),
                                           bar('2024-10-02T03:30:00+05:30')]
    manifest = archive.archive_expiry(reader, FakeDrive(), EXPIRY, 'dev2024')
    assert manifest['multi_bar_contract_days'] == 2 and manifest['day_rows'] == 5
    assert archive.archive_expiry(FakeReader(), FakeDrive(), EXPIRY, 'dev2024')['multi_bar_contract_days'] == 0
    assert 'multi_bar_contract_days' in archive.summary(manifest)

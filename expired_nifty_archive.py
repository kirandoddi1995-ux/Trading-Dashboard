"""Sealed archive of expired NIFTY F&O candles from Upstox Plus: one Drive batch per expiry.

GUIDE 7 Dec 2026, option A. For every listed expiry (oldest first, in case the provider drops old
months) and every contract the provider lists for it (all strikes: picking strikes would need
prices), the job saves the contract's daily candles of its last LOOKBACK_DAYS and its 1-minute
candles for every month in which it traded. Rows go to Drive as Parquet parts, each downloaded back
and checked against its sha256; the expiry's manifest is written last, and a rerun skips the expiry
only once its manifest and every file it names check out against Drive (finished()).

Stages: dev2024 = expiries up to 2024-12-31 (development data, outside the holdout); sealed = 2025+
expiries, the frozen F&O holdout. Sealed files are written and verified, never read, until a
pre-registered study opens them. Both stages print counts and bar times only, never a price.
Exit 0 = clean stop (stage complete, time up or market hours); 1 = fixed error code, or a failed or held expiry.
"""
from collections import deque
from datetime import date, datetime, timedelta
import hashlib
import io
import json
import os
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import math

from download_nifty_history import HistoryError
from drive_archive import MAX_BYTES, ArchiveError, DriveArchive, credentials, digest, exact_json
from expired_archive_probe import ProbeReader
from option_capture import CaptureError
from option_capture_archive import lookup
from nifty_futures_history import KEY

VERSION = 'expired-nifty-archive-v1'
SEALED_FROM = date(2025, 1, 1)
# shortcut: long-dated (multi-year) contracts lose their thin trading older than this; widen if a study needs it.
LOOKBACK_DAYS = 366
ROWS_PER_PART = 1_000_000
# Under the provider's Standard API limits (50/s, 500/min, 2000/30 min), with margin for retries.
LIMITS = ((1, 45), (60, 450), (1800, 1900))
RATE_WAIT_SECONDS = 1800   # a 429 is waited out for up to one provider window
STAGES = ('dev2024', 'sealed')
COLUMNS = ['expiry', 'instrument_key', 'instrument_type', 'strike', 'interval',
           'ts', 'open', 'high', 'low', 'close', 'volume', 'oi', 'quality_flags']
# Price-sanity rules only FLAG a bar (bit in `quality_flags`): the archive keeps the provider's answer as given. Seen in the
# first dev2024 run: two monthly expiries had such bars and the old all-or-nothing check lost the whole expiry.
FLAGS = (('NON_POSITIVE_PRICE', 1), ('LOW_ABOVE_OPEN_OR_CLOSE', 2), ('HIGH_BELOW_OPEN_OR_CLOSE', 4),
         ('NEGATIVE_VOLUME', 8), ('NEGATIVE_OI', 16))
OPEN_MINUTE, LAST_MINUTE = 9 * 60 + 15, 15 * 60 + 29   # 09:15 and 15:29 IST bar starts
IST = ZoneInfo('Asia/Kolkata')
# An expiry is taken only this many days after it, so the provider has loaded its last bars:
# a sealed expiry is never re-read, so a half-loaded one would stay half-loaded for good.
MIN_AGE_DAYS = 5
# More than this share of contracts without a single bar means the provider's answer for the expiry is broken,
# not that the strikes went untraded: worst 2024 weekly 15 of 198 (8%); 26 Dec 2024 monthly 280 of 282 (99%).
MAX_EMPTY_SHARE = 0.5
# Errors that would hit every expiry alike stop the run; any other error fails only its expiry.
FATAL = ('AUTH', 'TRANSPORT_FAILED', 'RETRIES_EXHAUSTED', 'DRIVE_HTTP', 'DUPLICATE_DRIVE_BATCH')


class BudgetReached(Exception):
    """The run's time is up, or weekday market hours begin; finished parts are reused by the next run."""


def reserved(now):
    """Weekday 09:00-17:15 IST: the option capture's hours, when this job must not use the shared token."""
    local = now.astimezone(IST)
    return local.weekday() < 5 and (9, 0) <= (local.hour, local.minute) < (17, 15)


class Pace:
    """Sliding windows that keep requests under LIMITS; clock and sleep are injectable for tests."""

    def __init__(self, clock=time.monotonic, sleep=time.sleep, limits=LIMITS):
        self.clock, self.sleep, self.limits, self.sent = clock, sleep, limits, deque()

    def wait(self):
        """Block until one more request fits every window, then record it."""
        while True:
            now = self.clock()
            while self.sent and now - self.sent[0] >= self.limits[-1][0]:
                self.sent.popleft()
            delay = 0.0
            for span, cap in self.limits:
                inside = [t for t in self.sent if now - t < span]
                if len(inside) >= cap:
                    delay = max(delay, span - (now - inside[len(inside) - cap]))
            if delay <= 0:
                self.sent.append(now)
                return
            self.sleep(delay)


class PacedSession:
    """Wraps the HTTP session so EVERY send, the base reader's retries included, waits on the pace and is counted.
    A 429 (the provider's per-user limit, which also counts an earlier run's or option capture's calls) waits a
    minute and sends again, for up to RATE_WAIT_SECONDS, before the base reader sees it."""

    def __init__(self, session, pace, sleep=time.sleep):
        self.session, self.pace, self.sleep, self.calls = session, pace, sleep, 0
        self.waited, self.over = 0, lambda: False   # run() sets over: time up or market hours

    def get(self, url, **kwargs):
        """One paced send; 429 answers are retried after a minute until the provider's 30-minute window clears.
        The wait adds up across the base reader's retries until a non-429 answer, so one window is the total."""
        while True:
            self.pace.wait()
            self.calls += 1
            response = self.session.get(url, **kwargs)
            if response.status_code != 429:
                self.waited = 0
                return response
            if self.waited >= RATE_WAIT_SECONDS:
                return response   # the base reader's last retries then end in RETRIES_EXHAUSTED (FATAL)
            response.close()
            if self.over():
                raise BudgetReached()
            self.sleep(60)
            self.waited += 60
            if self.over():   # the wait itself may have run into market hours or past the deadline
                raise BudgetReached()


class ArchiveReader(ProbeReader):
    """The probe's identity-checked reader over a PacedSession, with validated candle downloads."""

    def __init__(self, token, session, pace, sleep=time.sleep):
        super().__init__(token, PacedSession(session, pace, sleep), sleep)

    @property
    def calls(self):
        """Every HTTP send so far, retries included."""
        return self.session.calls

    def candles(self, key, interval, start, end):
        """Candles of one expired key: strict on shape, numbers, time and range; price-sanity rules flagged."""
        return archive_candles(self._get(f'/historical-candle/{quote(key, safe="")}/{interval}/{end}/{start}'),
                               start, end)


def archive_candles(body, start, end):
    """Provider candles as [ts, open, high, low, close, volume, oi, quality_flags], sorted by time.
    Stops (fixed code) on anything that cannot be stored faithfully: shape, a non-number, a time without zone,
    a date outside the asked range, two bars at one time. Keeps, with a flag bit per broken rule (FLAGS), bars
    whose numbers are odd: a zero price, a low above open/close, a high below them, negative volume or OI."""
    data = body.get('data') if isinstance(body, dict) else None
    rows = data.get('candles') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise HistoryError('INVALID_CANDLES')
    found = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 7 or not isinstance(row[0], str):
            raise HistoryError('INVALID_CANDLE_SHAPE')
        try:
            ts = pd.Timestamp(row[0])
            if pd.isna(ts) or ts.tzinfo is None:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise HistoryError('INVALID_CANDLE_TIME') from None
        if any(isinstance(x, (bool, str)) or not isinstance(x, (int, float)) for x in row[1:]):
            raise HistoryError('INVALID_CANDLE_NUMBER')
        try:
            values = [float(x) for x in row[1:]]
        except OverflowError:   # a JSON integer too large for a float
            raise HistoryError('INVALID_CANDLE_NUMBER') from None
        if not all(math.isfinite(x) for x in values):
            raise HistoryError('INVALID_CANDLE_NUMBER')
        if not start <= ts.tz_convert(IST).date() <= end:
            raise HistoryError('CANDLE_OUTSIDE_RANGE')
        opening, high, low, close, volume, oi = values
        flags = ((min(opening, high, low, close) <= 0) * 1 | (low > min(opening, close)) * 2
                 | (high < max(opening, close)) * 4 | (volume < 0) * 8 | (oi < 0) * 16)
        identity = ts.tz_convert('UTC').isoformat()
        if identity in found:
            raise HistoryError('DUPLICATE_OR_REVISED_TIMESTAMP')
        found[identity] = [row[0], *values, int(flags)]
    return [found[key] for key in sorted(found)]


def fetch(reader, key, interval, start, end):
    """Candles with the request shape named in a failure (stage 1 measures the provider's range limits)."""
    try:
        return reader.candles(key, interval, start, end)
    except HistoryError as error:
        raise HistoryError(f'{error}_ON_{"DAY_RANGE" if interval == "day" else "1MINUTE_MONTH"}') from None


def batch(expiry, part):
    """Deterministic Drive batch identity of one expiry part (or 'manifest')."""
    return hashlib.sha256(f'{VERSION}|{expiry}|{part}'.encode()).hexdigest()


def stage_expiries(days, stage, today):
    """The stage's expiries at least MIN_AGE_DAYS old (IST), oldest first."""
    if stage not in STAGES:
        raise HistoryError('INVALID_STAGE')
    last = today - timedelta(days=MIN_AGE_DAYS)
    return [d for d in sorted(days) if (d < SEALED_FROM) == (stage == 'dev2024') and d <= last]


def trading_months(day_rows, expiry):
    """(first, last) day of each month that has a daily bar, the last month cut at expiry."""
    starts = sorted({pd.Timestamp(r[0]).tz_convert('Asia/Kolkata').date().replace(day=1) for r in day_rows})
    return [(m, min((m.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1), expiry))
            for m in starts]


def frame(contract, expiry, interval, rows):
    """Provider candle rows of one contract and interval as archive columns (raw provider timestamps)."""
    out = pd.DataFrame(rows, columns=COLUMNS[5:])
    out[COLUMNS[6:12]] = out[COLUMNS[6:12]].astype('float64')
    out['quality_flags'] = out['quality_flags'].astype('int64')
    strike = contract.get('strike_price')
    out.insert(0, 'interval', interval)
    out.insert(0, 'strike', float(strike) if isinstance(strike, (int, float)) and not isinstance(strike, bool) else float('nan'))
    out.insert(0, 'instrument_type', contract['instrument_type'])
    out.insert(0, 'instrument_key', contract['instrument_key'])
    out.insert(0, 'expiry', str(expiry))
    return out


def minute_stats(rows, expiry):
    """Times only: bars outside 09:15-15:29 IST, earliest/latest bar minute, most bars on one day, bars on expiry day."""
    if not rows:
        return dict(outside=0, earliest=None, latest=None, most_per_day=0, on_expiry=0)
    # ISO8601: each provider stamp parsed on its own (one answer may mix '09:15:00' and '09:16:00.000').
    local = pd.to_datetime([r[0] for r in rows], format='ISO8601', utc=True).tz_convert('Asia/Kolkata')
    minutes = local.hour * 60 + local.minute
    return dict(outside=int(((minutes < OPEN_MINUTE) | (minutes > LAST_MINUTE)).sum()),
                earliest=int(minutes.min()), latest=int(minutes.max()),
                most_per_day=int(pd.Series(local.date).value_counts().max()),
                on_expiry=int(sum(d == expiry for d in local.date)))


def parquet(part):
    """Zstd Parquet bytes of one part, round-trip checked and within the Drive transport limit."""
    buffer = io.BytesIO()
    # No column min/max statistics: a footer must not reveal sealed prices to any metadata tool.
    part.to_parquet(buffer, index=False, compression='zstd', write_statistics=False)
    data = buffer.getvalue()
    if not pd.read_parquet(io.BytesIO(data)).equals(part):
        raise ArchiveError('PARQUET_ROUNDTRIP_FAILED')
    if len(data) > MAX_BYTES:
        raise ArchiveError('PART_TOO_LARGE')
    return data


def upload(drive, name, data, batch_id, kind, mime):
    """Put once (an existing identical batch is reused) and prove Drive holds exactly these bytes."""
    file_id = drive.put(name, data, batch_id, kind, mime)
    if digest(drive.download(file_id)) != digest(data):
        raise ArchiveError('DRIVE_COPY_DIFFERS_REVIEW_REQUIRED')
    return file_id


def hhmm(minute):
    """Minutes after midnight as HH:MM (None stays None)."""
    return None if minute is None else f'{minute // 60:02d}:{minute % 60:02d}'


def archive_expiry(reader, drive, expiry, stage, over=lambda: False):
    """Fetch, store and verify one expiry; returns the manifest (counts and times, never prices).
    `over()` is checked before each contract: BudgetReached stops cleanly, parts so far are reused next run."""
    calls_before = reader.calls
    # The provider's future list decides: an empty list is "no future" (weekly expiries; seen in the probe).
    # Any error on it fails the expiry (visible, marked, retried on request); no calendar guess of "monthly".
    contracts = reader.contracts('option', expiry) + reader.contracts('future', expiry)
    keys = [c['instrument_key'] for c in contracts]
    if not contracts or len(set(keys)) != len(keys):
        raise HistoryError('CONTRACTS_EMPTY_OR_DUPLICATED')
    contracts.sort(key=lambda c: (c['instrument_type'], c.get('strike_price') or 0, c['instrument_key']))
    parts, pending, pending_rows = [], [], 0
    stats = dict(empty_contracts=0, day_rows=0, minute_rows=0, months=0, outside_session=0,
                 earliest=None, latest=None, most_per_day=0, expiry_day_bars=0, expiry_day_minute_gaps=0,
                 flagged_rows={rule: 0 for rule, _ in FLAGS}, multi_bar_contract_days=0)

    def flush():
        """Write the pending contracts as the next verified part."""
        nonlocal pending, pending_rows
        if not pending:
            return
        part = pd.concat(pending, ignore_index=True)
        data, index = parquet(part), len(parts)
        # A short hash in the name too: a leftover from an earlier attempt never looks like the current part.
        name = f'{prefix}-expired-nifty-{expiry}-part{index:03d}-{digest(data)[:12]}.parquet'
        # Identity includes the bytes' hash: a changed provider answer gives new files, never a stalled expiry;
        # the manifest alone names the parts, so an earlier attempt's files are harmless leftovers.
        file_id = upload(drive, name, data, batch(expiry, f'part{index}-{digest(data)}'), 'data',
                         'application/vnd.apache.parquet')
        parts.append(dict(name=name, drive_file_id=file_id, sha256=digest(data), rows=len(part), bytes=len(data)))
        pending, pending_rows = [], 0

    prefix = 'sealed' if stage == 'sealed' else 'dev'
    # Strikes show where NIFTY traded, so the contract list is a sealed data file, not manifest text.
    listing = pd.DataFrame(dict(
        instrument_key=[c['instrument_key'] for c in contracts], instrument_type=[c['instrument_type'] for c in contracts],
        provider_contract=[json.dumps(c, sort_keys=True) for c in contracts]))
    data = parquet(listing)
    contracts_file = dict(name=f'{prefix}-expired-nifty-{expiry}-contracts.parquet', sha256=digest(data),
                          rows=len(listing), bytes=len(data),
                          drive_file_id=upload(drive, f'{prefix}-expired-nifty-{expiry}-contracts.parquet', data,
                                               batch(expiry, f'contracts-{digest(data)}'), 'data',
                                               'application/vnd.apache.parquet'))
    for contract in contracts:
        if over():
            raise BudgetReached()
        key = contract['instrument_key']
        daily = fetch(reader, key, 'day', expiry - timedelta(days=LOOKBACK_DAYS), expiry)
        minute = []
        for first, last in trading_months(daily, expiry):
            minute += fetch(reader, key, '1minute', first, last)
            stats['months'] += 1
        stats['empty_contracts'] += not daily
        # Count only: (contract, IST date) pairs with more than one daily bar (26 Dec 2024: two a day, 03:30 and 09:15).
        stats['multi_bar_contract_days'] += int((pd.Series([pd.Timestamp(r[0]).tz_convert(IST).date() for r in daily])
                                        .value_counts() > 1).sum()) if daily else 0
        stats['day_rows'] += len(daily)
        stats['minute_rows'] += len(minute)
        for rule, bit in FLAGS:   # counts only
            stats['flagged_rows'][rule] += sum(1 for r in daily + minute if r[7] & bit)
        times = minute_stats(minute, expiry)
        stats['outside_session'] += times['outside']
        stats['expiry_day_bars'] += times['on_expiry']
        # Count only: a contract that traded on expiry day (daily bar) but has no 1-minute bar that day.
        stats['expiry_day_minute_gaps'] += not times['on_expiry'] and any(
            pd.Timestamp(r[0]).tz_convert(IST).date() == expiry for r in daily)
        stats['most_per_day'] = max(stats['most_per_day'], times['most_per_day'])
        for field, pick in (('earliest', min), ('latest', max)):
            if times[field] is not None:
                stats[field] = times[field] if stats[field] is None else pick(stats[field], times[field])
        rows = len(daily) + len(minute)
        if pending and pending_rows + rows > ROWS_PER_PART:
            flush()
        pending += [frame(contract, expiry, interval, rows_) for interval, rows_ in (('day', daily), ('1minute', minute))
                    if rows_]
        pending_rows += rows
    if stats['day_rows'] and stats['empty_contracts'] > MAX_EMPTY_SHARE * len(contracts):
        # Never seal a mostly empty answer: marked and held, retried on request once the provider repairs it.
        # The counts (never a value) are in the code, so a healthy expiry wrongly caught is visible without opening it.
        raise HistoryError(f"SPARSE_EXPIRY_{stats['empty_contracts']}_OF_{len(contracts)}")
    if not stats['day_rows']:
        # A real expiry always traded; an all-empty answer (like a wrong interval) must not seal an empty expiry.
        raise HistoryError('NO_DATA_FOR_EXPIRY')
    if not stats['expiry_day_bars']:
        # Every expiry trades on its last day; none means the provider has not loaded that day yet.
        raise HistoryError('NO_EXPIRY_DAY_BARS')
    flush()
    count = {t: sum(c['instrument_type'] == t for c in contracts) for t in ('CE', 'PE', 'FUT')}
    manifest = dict(
        format=VERSION, underlying=KEY, expiry=str(expiry), stage=stage, sealed=stage == 'sealed',
        open_rule='PRE_REGISTERED_STUDY_ONLY' if stage == 'sealed' else 'DEVELOPMENT_DATA',
        prices_printed=False, intervals=['day', '1minute'], lookback_days=LOOKBACK_DAYS, columns=COLUMNS,
        flag_bits=dict(FLAGS),   # a manifest without `columns` predates quality_flags (12 columns)
        timestamps='PROVIDER_RAW_BAR_START', contracts=count, contracts_file=contracts_file,
        code_version=os.environ.get('GITHUB_SHA', 'local'), calls=reader.calls - calls_before, parts=parts,
        **{k: v for k, v in stats.items() if k not in ('earliest', 'latest')},
        earliest_minute_ist=hhmm(stats['earliest']), latest_minute_ist=hhmm(stats['latest']))
    # No clock in the manifest: the same provider answer gives the same bytes, so a rerun is a no-op.
    data = exact_json(manifest).encode()
    manifest_id = upload(drive, f'{prefix}-expired-nifty-{expiry}.manifest.json',
                         data, batch(expiry, 'manifest'), 'manifest', 'application/json')
    return {**manifest, 'drive_manifest_id': manifest_id}


def summary(manifest):
    """One progress line: counts and bar times of one expiry."""
    return {k: manifest[k] for k in ('expiry', 'stage', 'contracts', 'empty_contracts', 'day_rows', 'minute_rows',
                                     'months', 'outside_session', 'earliest_minute_ist', 'latest_minute_ist',
                                     'most_per_day', 'expiry_day_bars', 'expiry_day_minute_gaps', 'flagged_rows',
                                     'multi_bar_contract_days',
                                     'calls')} | {
        'parts': len(manifest['parts']), 'bytes': sum(p['bytes'] for p in manifest['parts'])}


def finished(drive, expiry, stage):
    """True when the expiry's manifest exists AND checks out: its own bytes parse as this expiry's manifest, and
    every file it names is on Drive, not trashed, with the recorded sha256 (Drive's checksum; only when Drive
    has none are the bytes downloaded and hashed, never parsed). A manifest that exists but does not check out
    raises MANIFEST_UNVERIFIED, so the gap stays visible; a file gone meanwhile (404) counts as not checking out."""
    manifest_id = lookup(drive, batch(expiry, 'manifest'), 'manifest')
    if not manifest_id:
        return False
    def intact(entry):
        """Drive holds this file, not trashed, with the recorded sha256."""
        info = drive.metadata(entry['drive_file_id'])
        if info.get('trashed'):
            return False
        if 'sha256Checksum' not in info:   # Drive gives it only "if available": hash the bytes (never parsed)
            return digest(drive.download(entry['drive_file_id'])) == entry['sha256']
        return info['sha256Checksum'] == entry['sha256']

    try:
        manifest = json.loads(drive.download(manifest_id))
        files = [manifest['contracts_file'], *manifest['parts']]
        ok = (manifest['format'] == VERSION and manifest['expiry'] == str(expiry) and manifest['stage'] == stage
              and all(intact(f) for f in files))
    except (ValueError, KeyError, TypeError, AttributeError):
        ok = False
    except ArchiveError as error:
        if str(error) != 'DRIVE_HTTP_404':
            raise   # Drive itself failing is FATAL for the run, not a fault of this expiry
        ok = False   # a file deleted, or gone between the lookup and the read
    if not ok:
        raise ArchiveError('MANIFEST_UNVERIFIED')
    return True


def mark_failed(drive, expiry, stage, code):
    """Count-only Drive record of a failed expiry, so later runs hold it instead of re-spending its calls."""
    record = exact_json(dict(format=VERSION, expiry=str(expiry), stage=stage, code=code)).encode()
    drive.put(f'{"sealed" if stage == "sealed" else "dev"}-expired-nifty-{expiry}.failed.json', record,
              batch(expiry, 'failed'), 'manifest', 'application/json')


def run(reader, drive, stage, minutes, clock=time.monotonic, emit=print, wall=None, retry_failed=False):
    """Archive the stage's expiries oldest first until done, out of time, or weekday market hours.
    A failed expiry is reported, marked on Drive and skipped; later runs hold marked expiries unless
    retry_failed. FATAL errors stop the run."""
    wall = wall or (lambda: datetime.now(IST))
    deadline = clock() + minutes * 60
    done, skipped, held, failed = 0, 0, [], []
    todo = []

    def result(status):
        """The run's final line: counts only."""
        return dict(status=status, stage=stage, expiries=len(todo), archived_now=done, already_done=skipped,
                    failed=failed, held_failed=held, calls=reader.calls, prices_printed=False)

    def over():
        """Time is up, or weekday market hours have begun."""
        return clock() > deadline or reserved(wall())

    if isinstance(getattr(reader, 'session', None), PacedSession):
        reader.session.over = over   # also checked while a 429 is waited out, the expiry list call included
    try:
        todo = stage_expiries(reader.expiries(), stage, wall().astimezone(IST).date())
    except BudgetReached:
        return result('BUDGET_REACHED')

    for expiry in todo:
        try:
            done_before = finished(drive, expiry, stage)
        except ArchiveError as error:   # MANIFEST_UNVERIFIED: reported every run until someone repairs it
            if str(error).startswith(FATAL):
                raise
            failed.append(dict(expiry=str(expiry), code=str(error)))
            emit(json.dumps(dict(expiry=str(expiry), status='EXPIRY_FAILED', code=str(error))))
            continue
        if done_before:
            skipped += 1
            continue
        if not retry_failed and lookup(drive, batch(expiry, 'failed'), 'manifest'):
            held.append(str(expiry))
            continue
        try:
            if over():
                raise BudgetReached()
            emit(json.dumps(summary(archive_expiry(reader, drive, expiry, stage, over))))
            done += 1
        except BudgetReached:
            return result('BUDGET_REACHED')
        except (HistoryError, ArchiveError) as error:
            if str(error).startswith(FATAL):
                raise
            failed.append(dict(expiry=str(expiry), code=str(error)))
            emit(json.dumps(dict(expiry=str(expiry), status='EXPIRY_FAILED', code=str(error))))
            mark_failed(drive, expiry, stage, str(error))
    return result('STAGE_INCOMPLETE' if failed or held else 'STAGE_COMPLETE')


def settings(env):
    """(stage, minutes, retry_failed) from the workflow environment; refuses anything unconfirmed or out of range."""
    if env.get('ARCHIVE_CONFIRMED') != 'true':
        raise HistoryError('CONFIRMATION_REQUIRED')
    stage = env.get('ARCHIVE_STAGE', '')
    if stage not in STAGES:
        raise HistoryError('INVALID_STAGE')
    try:
        minutes = int(env.get('ARCHIVE_MINUTES', ''))
    except ValueError:
        raise HistoryError('INVALID_MINUTES') from None
    if not 1 <= minutes <= 300:
        raise HistoryError('INVALID_MINUTES')
    return stage, minutes, env.get('ARCHIVE_RETRY_FAILED') == 'true'


def main(env=None):
    """Needs ARCHIVE_CONFIRMED=true, ARCHIVE_STAGE, ARCHIVE_MINUTES, the Upstox analytics token and the
    option-capture Drive folder; prints one JSON line per expiry and a final status line."""
    env = os.environ if env is None else env
    drive = None
    try:
        stage, minutes, retry_failed = settings(env)
        if reserved(datetime.now(IST)):
            if env.get('ARCHIVE_TRIGGER') == 'schedule':
                # GitHub started the nightly late (seen 10 Dec: 18:30 IST trigger at 09:27): nothing may run
                # now, the next trigger resumes; not a failure, so no phone alert.
                # A warning annotation keeps repeated skips visible in the run list (no phone alert).
                print('::warning::Started late inside weekday market hours; skipped, the next trigger resumes')
                print(json.dumps({'status': 'SKIPPED_MARKET_HOURS', 'prices_printed': False}))
                return 0
            raise HistoryError('MARKET_HOURS_RESERVED')
        drive = DriveArchive(credentials(json.loads(env.get('DRIVE_OAUTH_TOKEN_JSON') or '{}')),
                             env.get('OPTION_CAPTURE_DRIVE_FOLDER_ID', ''))
        drive.check_folder()
        with requests.Session() as session:
            reader = ArchiveReader(env.get('UPSTOX_ANALYTICS_TOKEN', ''), session, Pace())
            result = run(reader, drive, stage, minutes, retry_failed=retry_failed)
        print(json.dumps(result))
        return 1 if result['failed'] or result['held_failed'] else 0   # an unresolved gap keeps alerting
    except (HistoryError, ArchiveError, CaptureError) as error:
        print(json.dumps({'status': 'BLOCKED', 'code': str(error)}))
        return 1
    except Exception as error:  # never a traceback that could echo response text or a value
        print(json.dumps({'status': 'BLOCKED', 'code': 'UNEXPECTED_' + type(error).__name__}))
        return 1
    finally:
        if drive:
            drive.close()


if __name__ == '__main__':
    raise SystemExit(main())

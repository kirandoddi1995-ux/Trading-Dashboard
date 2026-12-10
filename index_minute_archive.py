"""Sealed 1-minute archive of the NIFTY 50 index and India VIX from Upstox V3: one Drive batch per index-month.

The F&O research lane (1 Mar 2027) needs the underlying and the volatility index at the same minutes as the
expired-contract archive (expired_nifty_archive.py): weekly expiries have no future, and IV or moneyness work needs
the spot. The provider serves 1-minute index history from January 2022, one month per request.

Months up to 2024-12 are development data; 2025+ months are sealed: written and verified, never read, until a
pre-registered study opens them. Logs and manifests carry counts and bar times only, never a price. Runs as the
first step of the expired-archive workflow (same token, Drive folder, pace and market-hours guard). A month is due
MIN_AGE_DAYS after it ends and archived once; each later run re-checks it against Drive and adds the new due months.
Sealed months are written only on the sealed stage, which the workflow allows only after the dev months are reviewed
(repo variable INDEX_ARCHIVE_SEALED).
Exit 0 = every due month archived (or time up / market hours); 1 = fixed error code, a failed, held or
calendar-waiting month, or an index with no data in any due month.
"""
from datetime import date, datetime, timedelta
import hashlib
import json
import os
import time
from urllib.parse import quote

import pandas as pd
import requests

from download_nifty_history import HistoryError
from drive_archive import ArchiveError, DriveArchive, credentials, digest, exact_json
from expired_nifty_archive import (FATAL, FLAGS, IST, LAST_MINUTE, MIN_AGE_DAYS, OPEN_MINUTE, SEALED_FROM, STAGES,
                                   ArchiveReader, BudgetReached, Pace, PacedSession, archive_candles, hhmm, parquet,
                                   reserved, upload)
from nifty_session_calendar import ANNUAL, cash_session
from option_capture import CaptureError
from option_capture_archive import lookup

VERSION = 'index-minute-archive-v1'
FIRST_MONTH = date(2022, 1, 1)   # the provider's 1-minute history starts here
# (key, slug, history known from FIRST_MONTH): NIFTY 50 is; India VIX is a newly listed instrument, so its first
# month with data is found by asking (earlier empty months are counted, not failed).
INDICES = (('NSE_INDEX|Nifty 50', 'nifty50', True), ('NSE_INDEX|India VIX', 'indiavix', False))
SESSION_BARS = 375   # 1-minute bar starts 09:15-15:29 IST
MAX_MISSING_SHARE = 0.5   # more regular sessions without a bar than this = a provider gap, never sealed
COLUMNS = ['instrument_key', 'timestamp', 'open', 'high', 'low', 'close', 'volume', 'oi', 'quality_flags']


class IndexReader(ArchiveReader):
    """The archive's paced, bounded reader over the V3 candle API (indices are live instruments, not expired)."""

    base = 'https://api.upstox.com/v3/historical-candle'

    def _expired_only(self, *args, **kwargs):
        """The expired-instruments calls do not exist on the V3 candle API: fail loudly, never ask a wrong URL."""
        raise HistoryError('NOT_AN_EXPIRED_INSTRUMENTS_READER')

    expiries = contracts = bar_count = candles = _expired_only

    def month(self, key, first, last):
        """1-minute candles of one index for first..last, validated and flagged like the expired archive's."""
        return archive_candles(self._get(f'/{quote(key, safe="")}/minutes/1/{last}/{first}'), first, last)


def next_month(month):
    """First day of the following month."""
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def due_months(today):
    """First days of every month from FIRST_MONTH whose last day is at least MIN_AGE_DAYS before `today` (an IST
    date), oldest first: as for expiries, the provider gets time to load the month's last session."""
    months, month = [], FIRST_MONTH
    while next_month(month) - timedelta(days=1) <= today - timedelta(days=MIN_AGE_DAYS):
        months.append(month)
        month = next_month(month)
    return months


def stage(month):
    """'sealed' for 2025+ months (the F&O holdout), 'dev' before."""
    return 'sealed' if month >= SEALED_FROM else 'dev'


def batch(slug, month, part):
    """Deterministic Drive batch identity of one index-month file ('manifest', 'failed' or a data hash)."""
    return hashlib.sha256(f'{VERSION}|{slug}|{month:%Y-%m}|{part}'.encode()).hexdigest()


def day_stats(rows, month):
    """Counts and bar times only: sessions with and without bars against NSE's cash calendar, odd days, flags."""
    # ISO8601: each provider stamp parsed on its own (one month may mix '09:15:00' and '09:16:00.000').
    local = pd.to_datetime([r[0] for r in rows], format='ISO8601', utc=True).tz_convert(IST)
    per_day = pd.Series(local.date).value_counts()
    days = [month + timedelta(days=i) for i in range((next_month(month) - month).days)]
    regular = [d for d in days if cash_session(d)['kind'] == 'REGULAR']
    regular_set = set(regular)
    on_regular = [int(per_day[d]) for d in regular if d in per_day.index]
    minutes = local.hour * 60 + local.minute
    return dict(
        rows=len(rows), days_with_bars=len(per_day), expected_sessions=len(regular),
        missing_sessions=len(regular) - len(on_regular),
        short_days=sum(n < SESSION_BARS for n in on_regular), long_days=int((per_day > SESSION_BARS).sum()),
        # Bars on a day the calendar calls closed or special (Muhurat, a Saturday session): counted, kept.
        other_days_with_bars=sum(d not in regular_set for d in per_day.index),
        fewest_bars_regular_day=min(on_regular) if on_regular else None, most_bars_per_day=int(per_day.max()),
        outside_session=int(((minutes < OPEN_MINUTE) | (minutes > LAST_MINUTE)).sum()),
        flagged_rows={rule: sum(1 for r in rows if r[7] & bit) for rule, bit in FLAGS},
        earliest_minute_ist=hhmm(int(minutes.min())), latest_minute_ist=hhmm(int(minutes.max())))


def archive_month(reader, drive, key, slug, month, first=False):
    """Fetch, store and verify one index-month; returns its manifest (counts and times, never prices).
    `first`: no earlier month of this index holds data, so a month where its history begins may be part-empty."""
    calls_before = reader.calls
    rows = reader.month(key, month, next_month(month) - timedelta(days=1))
    if not rows:
        raise HistoryError('NO_DATA_FOR_MONTH')
    stats = day_stats(rows, month)
    if not first and stats['missing_sessions'] > MAX_MISSING_SHARE * stats['expected_sessions']:
        # The counts (never a value) are in the code, so a healthy month wrongly caught is visible unopened.
        raise HistoryError(f"SPARSE_MONTH_{stats['missing_sessions']}_OF_{stats['expected_sessions']}")
    part = pd.DataFrame(rows, columns=COLUMNS[1:])
    part[COLUMNS[2:8]] = part[COLUMNS[2:8]].astype('float64')
    part['quality_flags'] = part['quality_flags'].astype('int64')
    part.insert(0, 'instrument_key', key)
    data = parquet(part)
    prefix, label = stage(month), f'{month:%Y-%m}'
    name = f'{prefix}-index-{slug}-{label}-{digest(data)[:12]}.parquet'
    # Identity includes the bytes' hash: a changed provider answer gives a new file, never a stalled month.
    file_id = upload(drive, name, data, batch(slug, month, f'data-{digest(data)}'), 'data',
                     'application/vnd.apache.parquet')
    manifest = dict(
        format=VERSION, index=key, slug=slug, month=label, stage=prefix, sealed=prefix == 'sealed',
        open_rule='PRE_REGISTERED_STUDY_ONLY' if prefix == 'sealed' else 'DEVELOPMENT_DATA',
        prices_printed=False, interval='1minute', timestamps='PROVIDER_RAW_BAR_START', columns=COLUMNS,
        flag_bits=dict(FLAGS), first_month_of_history=first,
        file=dict(name=name, drive_file_id=file_id, sha256=digest(data), rows=len(part), bytes=len(data)),
        calls=reader.calls - calls_before, code_version=os.environ.get('GITHUB_SHA', 'local'), **stats)
    # No clock in the manifest: the same provider answer gives the same bytes.
    manifest_id = upload(drive, f'{prefix}-index-{slug}-{label}.manifest.json', exact_json(manifest).encode(),
                         batch(slug, month, 'manifest'), 'manifest', 'application/json')
    return {**manifest, 'drive_manifest_id': manifest_id}


def summary(manifest):
    """One progress line: counts and bar times of one index-month."""
    keep = ('slug', 'month', 'stage', 'rows', 'days_with_bars', 'expected_sessions', 'missing_sessions',
            'short_days', 'long_days', 'other_days_with_bars', 'fewest_bars_regular_day', 'most_bars_per_day',
            'outside_session', 'earliest_minute_ist', 'latest_minute_ist', 'flagged_rows', 'calls')
    return {k: manifest[k] for k in keep} | {'bytes': manifest['file']['bytes']}


def finished(drive, slug, month):
    """True when the index-month's manifest exists AND checks out against Drive (as expired_nifty_archive.finished):
    a manifest that does not check out raises MANIFEST_UNVERIFIED, so the gap stays visible."""
    manifest_id = lookup(drive, batch(slug, month, 'manifest'), 'manifest')
    if not manifest_id:
        return False
    try:
        manifest = json.loads(drive.download(manifest_id))
        entry = manifest['file']
        info = drive.metadata(entry['drive_file_id'])
        if 'sha256Checksum' in info:
            intact = info['sha256Checksum'] == entry['sha256']
        else:   # Drive gives it only "if available": hash the bytes (never parsed)
            intact = digest(drive.download(entry['drive_file_id'])) == entry['sha256']
        ok = (manifest['format'] == VERSION and manifest['slug'] == slug and manifest['month'] == f'{month:%Y-%m}'
              and manifest['stage'] == stage(month) and not info.get('trashed') and intact)
    except (ValueError, KeyError, TypeError, AttributeError):
        ok = False
    except ArchiveError as error:
        if str(error) != 'DRIVE_HTTP_404':
            raise   # Drive itself failing is FATAL for the run
        ok = False
    if not ok:
        raise ArchiveError('MANIFEST_UNVERIFIED')
    return True


def mark_failed(drive, slug, month, code):
    """Count-only Drive record of a failed index-month, so later runs hold it instead of re-spending calls."""
    record = exact_json(dict(format=VERSION, slug=slug, month=f'{month:%Y-%m}', stage=stage(month), code=code)).encode()
    drive.put(f'{stage(month)}-index-{slug}-{month:%Y-%m}.failed.json', record, batch(slug, month, 'failed'),
              'manifest', 'application/json')


def run(reader, drive, stage_name, minutes, clock=time.monotonic, emit=print, wall=None, retry_failed=False):
    """Archive every due month of each index (stage dev2024: up to 2024-12 only; sealed: all), oldest first, until done, out of time, or weekday market hours.
    Months before an index's history begins (empty, with no earlier month holding data) are counted, not failed,
    and asked again next run. A failed month is reported, marked and held; FATAL errors stop the run. A month whose
    year NSE's calendar does not cover yet waits (not fetched) and keeps the run INCOMPLETE until it is added."""
    wall = wall or (lambda: datetime.now(IST))
    deadline = clock() + minutes * 60
    if stage_name not in STAGES:
        raise HistoryError('INVALID_STAGE')
    todo = [m for m in due_months(wall().astimezone(IST).date()) if stage_name == 'sealed' or m < SEALED_FROM]
    done, skipped, held, failed, waiting = 0, 0, [], [], []
    before_history = {slug: 0 for _, slug, _ in INDICES}
    no_history = []   # an index with no data in any due month: a wrong request answered empty, never "complete"

    def result(status):
        """The run's final line: counts only."""
        return dict(status=status, stage=stage_name, months=len(todo) * len(INDICES), archived_now=done, already_done=skipped,
                    before_history=before_history, no_history=no_history, failed=failed, held_failed=held,
                    waiting_calendar=waiting, calls=reader.calls, prices_printed=False)

    def over():
        """Time is up, or weekday market hours have begun."""
        return clock() > deadline or reserved(wall())

    def fail(slug, month, code):
        failed.append(dict(index=slug, month=f'{month:%Y-%m}', code=code))
        emit(json.dumps(dict(index=slug, month=f'{month:%Y-%m}', status='MONTH_FAILED', code=code)))

    if isinstance(getattr(reader, 'session', None), PacedSession):
        reader.session.over = over   # also checked while a 429 is waited out
    for key, slug, known in INDICES:
        seen = known   # an earlier month of this index holds data (stored, held or failed), or always has
        for month in todo:
            try:
                if finished(drive, slug, month):
                    skipped, seen = skipped + 1, True
                    continue
            except ArchiveError as error:   # MANIFEST_UNVERIFIED: reported every run until repaired
                if str(error).startswith(FATAL):
                    raise
                fail(slug, month, str(error))
                seen = True
                continue
            # A recorded failure: an empty answer now is a gap, never the start of history; but a non-empty one may
            # still be the month this index's history begins (`seen` tracks EARLIER months only).
            marked = bool(lookup(drive, batch(slug, month, 'failed'), 'manifest'))
            if marked and not retry_failed:
                held.append(f'{slug} {month:%Y-%m}')
                seen = True
                continue
            if month.year not in ANNUAL:
                waiting.append(f'{slug} {month:%Y-%m}')
                continue
            try:
                if over():
                    raise BudgetReached()
                emit(json.dumps(summary(archive_month(reader, drive, key, slug, month, first=not seen))))
                done, seen = done + 1, True
            except BudgetReached:
                return result('BUDGET_REACHED')
            except (HistoryError, ArchiveError) as error:
                if str(error).startswith(FATAL):
                    raise
                if str(error) == 'NO_DATA_FOR_MONTH' and not seen and not marked:
                    before_history[slug] += 1
                    continue
                fail(slug, month, str(error))
                mark_failed(drive, slug, month, str(error))
                seen = True
        if not seen and before_history[slug]:   # every month asked was empty (waiting months are not asked)
            no_history.append(slug)
    return result('INCOMPLETE' if failed or held or waiting or no_history else 'COMPLETE')


def settings(env):
    """(stage, minutes, retry_failed) from the workflow environment; refuses anything unconfirmed or out of range."""
    if env.get('ARCHIVE_CONFIRMED') != 'true':
        raise HistoryError('CONFIRMATION_REQUIRED')
    stage_name = env.get('ARCHIVE_STAGE', '')
    if stage_name not in STAGES:
        raise HistoryError('INVALID_STAGE')
    try:
        minutes = int(env.get('INDEX_ARCHIVE_MINUTES', ''))
    except ValueError:
        raise HistoryError('INVALID_MINUTES') from None
    if not 1 <= minutes <= 60:
        raise HistoryError('INVALID_MINUTES')
    return stage_name, minutes, env.get('ARCHIVE_RETRY_FAILED') == 'true'


def main(env=None):
    """Needs ARCHIVE_CONFIRMED=true, ARCHIVE_STAGE, INDEX_ARCHIVE_MINUTES, the Upstox analytics token and the option-capture
    Drive folder; prints one JSON line per archived month and a final status line."""
    env = os.environ if env is None else env
    drive = None
    try:
        stage_name, minutes, retry_failed = settings(env)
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
            reader = IndexReader(env.get('UPSTOX_ANALYTICS_TOKEN', ''), session, Pace())
            result = run(reader, drive, stage_name, minutes, retry_failed=retry_failed)
        print(json.dumps(result))
        return 1 if any(result[k] for k in ('failed', 'held_failed', 'waiting_calendar', 'no_history')) else 0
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

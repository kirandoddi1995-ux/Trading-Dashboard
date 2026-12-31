"""A batch archived by another version of the Parquet library: the same rows in other bytes.

On 30 December 2026 pyarrow went from 24.0.0 to 26.0.1, and from that night on every batch exported before and
pruned after it was refused as damaged. The stored file is now held to the checksum recorded when it was stored."""
import datetime as dt
import os

import pytest

import archive_maintenance as maintenance
import archive_restore_check as restore_check
import drive_archive
from archive_maintenance import ArchiveRepository
from drive_archive import ArchiveError, digest, parquet_bytes, upload_verified
import test_archive_maintenance_sql as sql_harness
from test_archive_restore_check import ListedDrive

pg = sql_harness.pg
needs_sql = pytest.mark.skipif(not os.environ.get('EQUITY_TEST_PGLITE_MODULE'), reason='Local SQL harness not configured')
CUTOFF = dt.date(2026, 9, 13)


def other_writer(monkeypatch):
    """The library writes as another version would: the same table, other bytes."""
    write = drive_archive.pq.write_table
    monkeypatch.setattr(drive_archive.pq, 'write_table', lambda table, sink, compression: write(
        table, sink, compression=compression, use_dictionary=False, write_statistics=False))


@pytest.fixture
def stored(pg, monkeypatch):
    """One NAV row exported and recorded by the other writer, with deletion allowed for this database and folder."""
    sql_harness.insert_nav(pg, 'A', '2026-08-01')
    sql_harness.insert_nav(pg, 'A', '2026-08-02')
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    with monkeypatch.context() as earlier:
        other_writer(earlier)
        assert maintenance.run_batch(repo, drive, 'mf_nav', CUTOFF)['custody_probe'] == 'ok'
    texts = repo.select('mf_nav', CUTOFF, 10)
    batch_id, now, _ = parquet_bytes('mf_nav', texts)
    record = repo.recorded(batch_id)
    assert record['file_sha256'] != digest(now)          # otherwise this file tests nothing
    maintenance.activate_restore_proof(restore_check.RestoreProof(
        manifests=0, presence_verified=0, deep_batches=0, deep_rows=0, exact_rows=0, added_column_rows=0, failures=(),
        issuer=restore_check._ISSUER, context=restore_check.context_key(repo, drive)))
    yield pg, repo, drive, record, texts
    maintenance._ACTIVE_PROOF = None


def rows(pg):
    """How many NAV rows the database still has."""
    return pg.execute('SELECT count(*) FROM quant_app.mf_nav').fetchone()[0]


@needs_sql
def test_rows_stored_by_another_writer_are_deleted_only_from_the_database(stored):
    """The night after a library update: nothing is uploaded again, the row goes, both files stay as they were."""
    pg, repo, drive, record, _ = stored
    before, files = rows(pg), dict(drive.data)
    result = maintenance.run_batch(repo, drive, 'mf_nav', CUTOFF, delete=True)
    assert (result['selected'], result['deleted'], result['retained']) == (1, 1, 0)
    assert rows(pg) == before - 1 and drive.data == files and repo.recorded(record['batch_id']) == record


@needs_sql
@pytest.mark.parametrize('damage', ['changed', 'rewritten', 'gone', 'manifest'])
def test_a_stored_copy_that_is_not_the_recorded_one_stops_everything(stored, damage):
    """A changed file, one rewritten with the very same rows, a missing one, a changed manifest: no row goes."""
    pg, repo, drive, record, texts = stored
    before, file_id = rows(pg), record['drive_file_id']
    if damage == 'gone':
        del drive.data[file_id]
    elif damage == 'manifest':
        drive.data[record['drive_manifest_id']] = (b'{}', 'manifest')
    else:
        drive.data[file_id] = (parquet_bytes('mf_nav', texts)[1] if damage == 'rewritten' else drive.data[file_id][0] + b'x', 'data')
    with pytest.raises((ArchiveError, KeyError)):
        maintenance.run_batch(repo, drive, 'mf_nav', CUTOFF, delete=True)
    assert rows(pg) == before


@needs_sql
def test_the_record_must_be_of_this_table_and_of_these_rows(stored):
    """Another table's record, or rows that are not the stored ones, are refused before anything is asked of the database."""
    _, repo, drive, record, texts = stored
    with pytest.raises(ArchiveError, match='DATABASE_MANIFEST_CONFLICT'):
        maintenance.stored_copy(drive, 'market_quotes', texts, record)
    with pytest.raises(ArchiveError, match='ARCHIVE_ROWS_DIFFER'):
        maintenance.stored_copy(drive, 'mf_nav', [texts[0].replace('"A"', '"B"')], record)
    assert repo.recorded('0' * 64) is None


@needs_sql
def test_a_file_nobody_recorded_is_still_refused(pg, monkeypatch):
    """Uploaded by the other writer, but the run died before the record: no checksum vouches for it, so it needs review as before."""
    sql_harness.insert_nav(pg, 'A', '2026-08-01')
    sql_harness.insert_nav(pg, 'A', '2026-08-02')
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    with monkeypatch.context() as earlier:
        other_writer(earlier)
        upload_verified(drive, 'mf_nav', repo.select('mf_nav', CUTOFF, 10))
    with pytest.raises(ArchiveError, match='ARCHIVE_CHECKSUM_MISMATCH'):
        maintenance.run_batch(repo, drive, 'mf_nav', CUTOFF)

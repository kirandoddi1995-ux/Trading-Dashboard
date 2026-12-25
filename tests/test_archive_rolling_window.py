"""Rolling window (ROLLING_WINDOW_2026-11-07.md, STORAGE_RETENTION_2026-12-24.md): ledger export and its
guarded pruning, incremental proof,
and a time-bounded prune scoped to the batches that proof deep-checked.

Synthetic Drive and the PGlite harness only; no hosted connection.
"""
import datetime as dt
import json
import os
from pathlib import Path
import time

import pytest

import archive_maintenance as maintenance
import archive_restore_check as restore_check
from archive_maintenance import ArchiveRepository
from drive_archive import APPEND_ONLY, ArchiveError, SPECS
import test_archive_maintenance_sql as sql_harness
from test_archive_restore_check import ListedDrive

pg = sql_harness.pg
needs_sql = pytest.mark.skipif(not os.environ.get('EQUITY_TEST_PGLITE_MODULE'),
                               reason='Local SQL harness not configured')
ROOT = Path(__file__).resolve().parents[1]
LEDGER = 'evidence_ledger_events'
RETENTION_SQL = ROOT / 'sql/storage_retention_2026-12-24.sql'
CUTOFF = dt.date(2026, 9, 13)
TODAY = CUTOFF + dt.timedelta(days=maintenance.HOT_RETENTION_DAYS)


def _ledger(pg, retention=False):
    """Replace the harness placeholder with the real ledger shape and its append-only triggers;
    `retention` then applies the reviewed retention script."""
    columns = ','.join(f'{name} {kind}' for name, kind in SPECS[LEDGER].items())
    pg.send({'script': f"""
        DROP TABLE quant_app.evidence_ledger_events;
        CREATE TABLE quant_app.evidence_ledger_events ({columns}, PRIMARY KEY(event_id),
            UNIQUE(aggregate_id,sequence_no), UNIQUE(idempotency_key), UNIQUE(event_hash));
        CREATE FUNCTION quant_app.reject_evidence_ledger_mutation() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'append only'; END $$;
        CREATE TRIGGER evidence_ledger_no_delete BEFORE DELETE ON quant_app.evidence_ledger_events
            FOR EACH ROW EXECUTE FUNCTION quant_app.reject_evidence_ledger_mutation();
        CREATE TRIGGER evidence_ledger_no_update BEFORE UPDATE ON quant_app.evidence_ledger_events
            FOR EACH ROW EXECUTE FUNCTION quant_app.reject_evidence_ledger_mutation();
    """})
    pg.send({'script': (ROOT / 'sql/drive_archive_ledger_export_draft.sql').read_text()})
    if retention:
        pg.send({'script': RETENTION_SQL.read_text(encoding='utf-8')})


def _event(pg, n, recorded, size=10, kind='DECISION_EVALUATED', aggregate='agg'):
    pg.execute("""INSERT INTO quant_app.evidence_ledger_events VALUES
        (%s::uuid,%s,%s,%s,%s::timestamptz,%s::timestamptz,'test','actor',%s,
         %s::jsonb,%s,%s,'sha256',1,NULL)""",
               (f'00000000-0000-0000-0000-{n:012d}', aggregate, n, kind, recorded, recorded, f'idem-{n}',
                json.dumps({'n': n, 'pad': 'x' * size, 'price': 1.123456789123456789}),
                f'prev-{n}', f'hash-{n}'))


def _count(pg, sql):
    return pg.execute(sql).fetchone()[0]


def _archived_ledger_rows(pg):
    return _count(pg, f"SELECT coalesce(sum(row_count),0) FROM quant_app.archive_manifests "
                      f"WHERE source_table='{LEDGER}'")


@needs_sql
def test_ledger_exports_closed_days_once_each_and_an_export_deletes_nothing(pg):
    """A page is one closed UTC day, archived once; exporting leaves every event in place."""
    _ledger(pg)
    for n, stamp in enumerate(['2026-09-01T08:00:00+00', '2026-09-01T20:00:00+00',
                               '2026-09-02T09:00:00+00', '2026-09-03T09:00:00+00'], 1):
        _event(pg, n, stamp)
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    repo.check(readable=(LEDGER,))
    # Only 1 Sep is closed: one batch of both its events.
    first = maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10)
    assert [r['selected'] for r in first] == [2] and first[0]['custody_probe'] == 'ok'
    # 2 Sep closes later. A page never crosses a UTC day, so the 1 Sep batch is unchanged (passed
    # over) and no event is archived twice.
    second = maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 3), 500, 10)
    assert [r['selected'] for r in second] == [1]
    assert _archived_ledger_rows(pg) == 3
    assert maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 3), 500, 10) == []
    assert _count(pg, 'SELECT count(*) FROM quant_app.evidence_ledger_events') == 4
    # Without an active restore proof a deletion is refused like any other table's.
    texts = repo.select(LEDGER, dt.date(2026, 9, 2), 500)
    manifest = {'batch_id': first[0]['batch_id'], 'source_table': LEDGER, 'rows': 2}
    with pytest.raises(ArchiveError):
        repo.acknowledge(manifest, texts, dt.date(2026, 9, 2), True)
    assert _count(pg, 'SELECT count(*) FROM quant_app.evidence_ledger_events') == 4


@needs_sql
def test_ledger_pages_split_at_the_stored_byte_budget_and_stay_stable(pg, monkeypatch):
    _ledger(pg)
    for n in range(1, 6):
        _event(pg, n, f'2026-09-01T0{n}:00:00+00', size=3000)
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    size = _count(pg, 'SELECT max(pg_column_size(payload)) FROM quant_app.evidence_ledger_events')
    monkeypatch.setattr(maintenance, 'LEDGER_PAGE_STORED_BYTES', 2 * size)
    exported = maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10)
    assert [r['selected'] for r in exported] == [2, 2, 1]
    assert maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10) == []
    # A single event larger than the budget still forms a page of one.
    monkeypatch.setattr(maintenance, 'LEDGER_PAGE_STORED_BYTES', 1)
    assert len(repo.select(LEDGER, dt.date(2026, 9, 2), 500)) == 1


@needs_sql
def test_a_nightly_export_reads_only_the_new_days_from_the_database(pg, monkeypatch):
    """The second night starts behind the last exported event, also when the same night pruned old events
    after its export, and when old events are gone. Two events of one moment are both exported."""
    _ledger(pg)
    for n, stamp in enumerate(['2026-06-01T08:00:00+00', '2026-08-31T08:00:00+00', '2026-09-01T08:00:00+00',
                               '2026-09-01T08:00:00+00'], 1):
        _event(pg, n, stamp, aggregate=f'agg-{n}')
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    assert maintenance.last_exported(repo, drive, LEDGER, dt.date(2026, 9, 2)) is None
    assert sum(r['selected'] for r in maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10)) == 4
    # What a prune leaves in the catalog after the export: a batch of old events only.
    old = repo.select(LEDGER, dt.date(2026, 6, 2), 500)
    pruned, _ = maintenance.upload_verified(drive, LEDGER, [text.replace('"idem-1"', '"idem-x"') for text in old])
    repo.acknowledge(pruned, old, dt.date(2026, 6, 2), False)
    assert repo.newest_batches(LEDGER, 1)[0]['batch_id'] == pruned['batch_id']
    pg.execute('RESET ROLE')
    _event(pg, 5, '2026-09-02T09:00:00+00', aggregate='agg-5')
    pg.execute('SET ROLE quant_archive_worker')
    read, select = [], repo.select

    def counted(*args, **kwargs):
        """The real query; what it sends is kept."""
        texts = select(*args, **kwargs)
        read.extend(json.loads(text)['sequence_no'] for text in texts)
        return texts
    monkeypatch.setattr(repo, 'select', counted)
    night = maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 3), 500, 10)
    assert [r['selected'] for r in night] == [1] and read == [5]


@needs_sql
def test_ledger_export_needs_the_read_grant_and_no_write_grant(pg):
    """Reading needs its grant, writing is never allowed, deleting only behind both row guards."""
    _ledger(pg)
    pg.execute('REVOKE SELECT ON quant_app.evidence_ledger_events FROM quant_archive_worker')
    pg.execute('SET ROLE quant_archive_worker')
    repo = ArchiveRepository('postgres://test-only')
    repo.check()  # other modes do not need the ledger
    with pytest.raises(ArchiveError, match='ARCHIVE_LEDGER_SELECT_GRANT_MISSING'):
        repo.check(readable=(LEDGER,))
    pg.execute('RESET ROLE')
    pg.execute('GRANT SELECT,DELETE ON quant_app.evidence_ledger_events TO quant_archive_worker')
    pg.execute('SET ROLE quant_archive_worker')
    # DELETE without the row guard, or a pruning run without DELETE, never starts.
    with pytest.raises(ArchiveError, match='ARCHIVE_LEDGER_DELETE_GUARD_REQUIRED'):
        repo.check()
    pg.execute('RESET ROLE')
    pg.execute('REVOKE DELETE ON quant_app.evidence_ledger_events FROM quant_archive_worker')
    pg.execute('SET ROLE quant_archive_worker')
    repo.check()
    with pytest.raises(ArchiveError, match='ARCHIVE_LEDGER_DELETE_GUARD_REQUIRED'):
        repo.check(deletable=(LEDGER,))
    pg.execute('RESET ROLE')
    pg.send({'script': RETENTION_SQL.read_text(encoding='utf-8')})
    pg.execute('SET ROLE quant_archive_worker')
    repo.check(readable=(LEDGER,), deletable=(LEDGER,))
    for trigger in ('evidence_ledger_no_delete', 'evidence_ledger_no_update'):
        pg.execute('RESET ROLE')
        pg.execute(f'ALTER TABLE quant_app.evidence_ledger_events DISABLE TRIGGER {trigger}')
        pg.execute('SET ROLE quant_archive_worker')
        with pytest.raises(ArchiveError, match='ARCHIVE_LEDGER_DELETE_GUARD_REQUIRED'):
            repo.check(readable=(LEDGER,), deletable=(LEDGER,))
        pg.execute('RESET ROLE')
        pg.execute(f'ALTER TABLE quant_app.evidence_ledger_events ENABLE TRIGGER {trigger}')
    pg.execute('RESET ROLE')
    pg.execute('GRANT UPDATE ON quant_app.evidence_ledger_events TO quant_archive_worker')
    pg.execute('SET ROLE quant_archive_worker')
    with pytest.raises(ArchiveError, match='ARCHIVE_APPEND_ONLY_WRITE_GRANT_FORBIDDEN'):
        repo.check()


# id: (recorded, type, aggregate, may go). The oldest stored scan day is 5 Nov, so 4 Nov is protected.
LEDGER_CASES = {
    1: ('2026-09-01T08:00:00+00', 'DECISION_BATCH_EVALUATED', 'scan:1', True),
    2: ('2026-09-01T09:00:00+00', 'DECISION_EVALUATED', 'decision:2', True),
    3: ('2026-09-01T09:30:00+00', 'FEATURE_QUALITY_OBSERVED', 'feature-quality:3', False),
    4: ('2026-09-01T10:00:00+00', 'FEATURE_DEFINITION_REGISTERED', 'feature:4', False),
    5: ('2026-09-01T11:00:00+00', 'DECISION_EVALUATED', 'decision:shared', False),
    6: ('2026-12-01T11:00:00+00', 'OUTCOME_MATURED', 'decision:shared', False),
    7: ('2026-11-03T23:59:59+00', 'RISK_DECISION', 'safety:7', True),
    8: ('2026-11-04T00:00:00+00', 'DECISION_BATCH_EVALUATED', 'scan:8', False),
}


@needs_sql
def test_old_ledger_records_go_only_when_no_stored_scan_can_need_them(pg):
    """The job's rule and the database's guard agree on every row; the copy on Drive comes first."""
    _ledger(pg, retention=True)
    for n, (stamp, kind, aggregate, _) in LEDGER_CASES.items():
        _event(pg, n, stamp, kind=kind, aggregate=aggregate)
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive, today = ArchiveRepository('postgres://test-only'), ListedDrive(), dt.date(2030, 1, 1)
    cutoff = maintenance.cutoff_for(LEDGER, today)
    assert cutoff == today - dt.timedelta(days=60)
    # No scan row is stored: the floor is unknown, so nothing may go.
    assert repo.preview(LEDGER, cutoff, True) == 0 and repo.select(LEDGER, cutoff, 500, deleting=True) == []
    with pytest.raises(RuntimeError, match='protected'):
        pg.execute("DELETE FROM quant_app.evidence_ledger_events WHERE aggregate_id='scan:1'")
    pg.execute('RESET ROLE')
    sql_harness.scanner(pg, 'oldest', day='2026-11-05', passed=True)
    # The guard's own clock must also be past the 60 days, whatever today is.
    guard = _count(pg, "SELECT pg_get_functiondef('quant_app.guard_ledger_archive_delete()'::regprocedure)")
    assert guard.count('statement_timestamp()') == 1 and '- 60;' in guard
    pg.send({'script': guard.replace('statement_timestamp()', "'2030-01-01Z'::timestamptz")})
    pg.execute('SET ROLE quant_archive_worker')
    wanted = {n for n, case in LEDGER_CASES.items() if case[3]}
    assert repo.preview(LEDGER, cutoff, True) == len(wanted) and repo.preview(LEDGER, cutoff) == len(LEDGER_CASES)
    for n, case in LEDGER_CASES.items():
        if not case[3]:
            with pytest.raises(RuntimeError, match='protected'):
                pg.execute('DELETE FROM quant_app.evidence_ledger_events WHERE event_id=%s::uuid',
                           (f'00000000-0000-0000-0000-{n:012d}',))
    maintenance.export_batches(repo, drive, LEDGER, today, 500, 10)
    proof = restore_check.prove(repo, drive, today=today, everything=True)
    try:
        _activate(proof)
        deleted = []
        while (result := maintenance.run_batch(repo, drive, LEDGER, cutoff, 500, True))['selected']:
            assert result['retained'] == 0
            deleted.append(result['deleted'])
    finally:
        maintenance._ACTIVE_PROOF = None
    assert deleted == [2, 1]  # a page never crosses a day
    left = {int(row[0][-12:]) for row in pg.execute('SELECT event_id::text FROM quant_app.evidence_ledger_events').fetchall()}
    assert left == set(LEDGER_CASES) - wanted
    # Everything that ever existed is on Drive, and the two copies of a pruned row do not conflict.
    assert restore_check.prove(repo, drive, today=today, everything=True).valid_now()


@needs_sql
@pytest.mark.parametrize('role', ['quant_app_runtime', None])
def test_nobody_else_deletes_or_changes_the_ledger(pg, role):
    """The app's role and even the owner still meet 'immutable'; the archive role cannot update."""
    _ledger(pg, retention=True)
    _event(pg, 1, '2020-01-01T08:00:00+00')
    sql_harness.scanner(pg, 'oldest', day='2026-11-05', passed=True)
    pg.execute('GRANT SELECT,DELETE ON quant_app.evidence_ledger_events TO quant_app_runtime')
    if role:
        pg.execute(f'SET ROLE {role}')
    with pytest.raises(RuntimeError, match='immutable'):
        pg.execute('DELETE FROM quant_app.evidence_ledger_events')
    pg.execute('RESET ROLE')
    with pytest.raises(RuntimeError, match='append only'):
        pg.execute("UPDATE quant_app.evidence_ledger_events SET source='x'")
    pg.execute('SET ROLE quant_archive_worker')
    with pytest.raises(RuntimeError):
        pg.execute("UPDATE quant_app.evidence_ledger_events SET source='x'")


def test_the_guard_and_the_job_name_the_same_events_and_days():
    """One list and one number of days in both places."""
    text = ' '.join(RETENTION_SQL.read_text(encoding='utf-8').split())
    listed = text.split("OLD.event_type IN (", 1)[1].split(')', 1)[0]
    assert {name.strip(" '") for name in listed.split(',')} == set(maintenance.LEDGER_PRUNABLE_EVENTS)
    assert f'::date - {maintenance.LEDGER_RETENTION_DAYS};' in text and f'::date - {maintenance.HOT_RETENTION_DAYS};' in text


@needs_sql
def test_preserved_candidates_never_include_ledger_batches(pg):
    _ledger(pg)
    _event(pg, 1, '2026-09-01T08:00:00+00')
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10)
    before = repo.database_now()
    expected = repo.generation(before)
    assert expected[0] == 1
    assert repo.preserved_candidates(before, 10, expected, (LEDGER, 'mf_nav')) == []


def _nav(pg, dates):
    for day in dates:
        sql_harness.insert_nav(pg, 'A', day)


def _activate(proof):
    maintenance.activate_restore_proof(proof)
    return proof


@needs_sql
def test_incremental_proof_deep_checks_new_and_unpruned_batches_only(pg):
    _nav(pg, ('2026-08-01', '2026-08-02', '2026-08-03', '2026-08-04', '2026-08-05'))
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    # An earlier cycle: two batches, of which a time-bounded prune pruned only the first.
    maintenance.export_batches(repo, drive, 'mf_nav', CUTOFF, 1, 2)
    previous = repo.database_now()
    count, fingerprint = repo.generation(previous)
    proof = restore_check.prove(repo, drive, today=TODAY, everything=True)
    try:
        _activate(proof)
        assert len(maintenance.prune_preserved(repo, drive, proof, before=previous, expected_batches=count,
                                               expected_sha256=fingerprint, today=TODAY, limit=1)) == 1
    finally:
        maintenance._ACTIVE_PROOF = None
    # This cycle: two new batches, proven after the previous generation.
    maintenance.export_batches(repo, drive, 'mf_nav', CUTOFF, 1, 10)
    before = repo.database_now()
    count, fingerprint = repo.generation(before)
    proof = restore_check.prove(repo, drive, today=TODAY, everything=True, deep_after=previous)
    assert proof.valid_now() and proof.manifests == 4 and proof.presence_verified == 4
    # The pruned batch is not deep-checked again; the stranded pending one is.
    assert proof.deep_batches == 3 and len(proof.deep_ids) == 3
    assert proof.summary()['deep_after'] == previous.isoformat()
    try:
        _activate(proof)
        pruned = maintenance.prune_preserved(repo, drive, proof, before=before, expected_batches=count,
                                             expected_sha256=fingerprint, today=TODAY, limit=50)
    finally:
        maintenance._ACTIVE_PROOF = None
    assert [r['deleted'] for r in pruned] == [1, 1, 1]
    assert _count(pg, 'SELECT count(*) FROM quant_app.archive_manifests WHERE completed_at IS NULL') == 0
    assert [r[0] for r in pg.execute('SELECT nav_date::text FROM quant_app.mf_nav').fetchall()] == ['2026-08-05']


@needs_sql
def test_prune_refuses_a_candidate_the_proof_did_not_deep_check(pg):
    _nav(pg, ('2026-08-01', '2026-08-02'))
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    maintenance.export_batches(repo, drive, 'mf_nav', CUTOFF, 1, 10)
    before = repo.database_now()
    count, fingerprint = repo.generation(before)
    proof = restore_check.RestoreProof(manifests=0, presence_verified=0, deep_batches=0, deep_rows=0,
                                       exact_rows=0, added_column_rows=0, failures=(),
                                       issuer=restore_check._ISSUER,
                                       context=restore_check.context_key(repo, drive), deep_ids=frozenset())
    try:
        _activate(proof)
        with pytest.raises(ArchiveError, match='BATCH_NOT_DEEP_PROVEN'):
            maintenance.prune_preserved(repo, drive, proof, before=before, expected_batches=count,
                                        expected_sha256=fingerprint, today=TODAY, limit=50)
    finally:
        maintenance._ACTIVE_PROOF = None
    assert _count(pg, 'SELECT count(*) FROM quant_app.mf_nav') == 2


@needs_sql
def test_prune_starts_no_batch_after_its_deadline(pg):
    _nav(pg, ('2026-08-01', '2026-08-02', '2026-08-03'))
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    maintenance.export_batches(repo, drive, 'mf_nav', CUTOFF, 1, 10)
    before = repo.database_now()
    count, fingerprint = repo.generation(before)
    proof = restore_check.prove(repo, drive, today=TODAY, everything=True)
    reports = []
    try:
        _activate(proof)
        pruned = maintenance.prune_preserved(repo, drive, proof, before=before, expected_batches=count,
                                             expected_sha256=fingerprint, today=TODAY, limit=50,
                                             deadline=time.monotonic() - 1, report=reports.append)
    finally:
        maintenance._ACTIVE_PROOF = None
    assert pruned == [] and reports == [{'stopped': 'TIME_BOUND', 'pruned_batches': 0}]
    assert _count(pg, 'SELECT count(*) FROM quant_app.mf_nav') == 3


@pytest.mark.parametrize('argv,code', [
    (['--mode', 'prune-preserved', '--table', LEDGER, '--preserved-before', '2026-11-09T01:00:00+00:00',
      '--preserved-batches', '3', '--preserved-sha256', 'a' * 64], 'LEDGER_PRUNED_IN_DELETE_MODE_ONLY'),
    (['--mode', 'export', '--table', 'growing', '--proven-after', '2026-11-05T00:00:00+00:00'],
     'PROVEN_AFTER_RESTORE_CHECK_OR_PRUNE_ONLY'),
    (['--mode', 'restore-check', '--proven-after', '2026-11-05T00:00:00'], 'PRESERVED_GENERATION_REQUIRED'),
    (['--mode', 'export', '--table', 'growing', '--max-minutes', '30'], 'INVALID_MAX_MINUTES'),
    (['--mode', 'prune-preserved', '--table', 'growing', '--max-minutes', '0'], 'INVALID_MAX_MINUTES'),
    (['--mode', 'prune-preserved', '--table', 'growing', '--max-minutes', '171'], 'INVALID_MAX_MINUTES'),
])
def test_rolling_inputs_are_refused_before_any_connection(argv, code, capsys, monkeypatch):
    """Wrong combinations end with their code before a connection is opened."""
    monkeypatch.setenv('ARCHIVE_DELETE_ENABLED', 'true')
    monkeypatch.delenv('ARCHIVE_DATABASE_URL', raising=False)
    assert maintenance.main(argv) == 1
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        'status': 'FAILED', 'error_category': code}


def test_the_ledger_is_exported_by_closed_day_and_pruned_last_after_60_days():
    """Export bound yesterday, deletion bound 60 days, last of the nightly tables."""
    assert APPEND_ONLY == {LEDGER} and maintenance.GROWING_TABLES[-1] == LEDGER
    assert maintenance.export_cutoff(LEDGER, TODAY) == TODAY - dt.timedelta(days=1)
    assert maintenance.ORDER_COLUMNS[LEDGER] == ('recorded_at', 'event_id')
    assert maintenance.cutoff_for(LEDGER, TODAY) == TODAY - dt.timedelta(days=60)


def test_recovery_review_mirrors_every_deletable_archive_table():
    import archive_recovery_review as review
    assert review.SPECS == {table: spec for table, spec in SPECS.items() if table not in APPEND_ONLY}


def test_dispatched_rolling_prune_passes_the_scope_and_time_bound(monkeypatch):
    from unittest.mock import Mock
    from test_archive_commissioning_hold import _launcher
    _, script = _launcher()
    monkeypatch.setenv('EVENT_NAME', 'workflow_dispatch')
    for name, value in {'REQUESTED_MODE': 'prune-preserved', 'REQUESTED_TABLE': 'growing',
                        'REQUESTED_MAX_BATCHES': '200', 'PRESERVED_BEFORE': '2026-11-09T01:02:03.456789+00:00',
                        'PRESERVED_BATCHES': '1100', 'PRESERVED_SHA256': 'b' * 64,
                        'PROVEN_AFTER': '2026-11-05T00:00:00+00:00', 'MAX_MINUTES': '150'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('NAV_CUTOFF', raising=False)
    monkeypatch.delenv('REQUESTED_BATCH_SIZE', raising=False)
    main = Mock(return_value=0)
    monkeypatch.setattr(maintenance, 'main', main)
    with pytest.raises(SystemExit):
        exec(compile(script, '<synthetic-workflow>', 'exec'), {})
    main.assert_called_once_with(['--mode', 'prune-preserved', '--table', 'growing', '--max-batches', '200',
                                  '--preserved-before', '2026-11-09T01:02:03.456789+00:00',
                                  '--preserved-batches', '1100', '--preserved-sha256', 'b' * 64,
                                  '--max-minutes', '150', '--proven-after', '2026-11-05T00:00:00+00:00'])


@needs_sql
def test_ledger_batches_pass_the_restore_proof_exactly(pg):
    _ledger(pg)
    for n in range(1, 4):
        _event(pg, n, f'2026-09-01T0{n}:00:00.123456+00', size=50)
    pg.execute('SET ROLE quant_archive_worker')
    repo, drive = ArchiveRepository('postgres://test-only'), ListedDrive()
    maintenance.export_batches(repo, drive, LEDGER, dt.date(2026, 9, 2), 500, 10)
    proof = restore_check.prove(repo, drive, today=TODAY, everything=True)
    assert proof.valid_now(), proof.summary()
    assert proof.deep_rows == proof.exact_rows == 3

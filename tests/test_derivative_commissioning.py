"""Offline pilot policy and actual collection provenance regression checks."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from derivative_commissioning import assess, authorised, validate_source, validate_pilot_scope
from derivative_repository import collect, main
from derivative_contracts import FoundationError


@pytest.mark.parametrize('event,confirmation,allowed', [
    ('workflow_dispatch', 'true', True), ('workflow_dispatch', 'false', False),
    ('workflow_dispatch', True, False), ('workflow_dispatch', 'TRUE', False),
    ('schedule', 'true', False), ('push', 'true', False), ('', '', False)])
def test_manual_only(event, confirmation, allowed):
    assert authorised('pilot', event=event, confirmation=confirmation) is allowed
    assert not authorised('check', event=event, confirmation=confirmation)
    assert not authorised('preview', event=event, confirmation=confirmation)


@pytest.mark.parametrize('cluster,derivatives', [(None, 0), (True, 0), (0, 0),
                                                (100, -1), (100, 101), (100.0, 0)])
def test_unknown_sizes_block(cluster, derivatives):
    with pytest.raises(ValueError):
        assess(cluster, derivatives)


def test_storage_boundaries():
    assert assess(476_000_000, 6_000_000)['pilot_storage_allowed']
    assert not assess(476_000_001, 0)['pilot_storage_allowed']
    assert not assess(471_936_147, 6_000_001)['pilot_storage_allowed']
    assert assess(471_936_147, 0)['approval_authority'] is False


@pytest.mark.parametrize('raw', [b'', b'x' * 1_048_577], ids=['empty', 'oversized'])
def test_source_bound(raw):
    with pytest.raises(ValueError):
        validate_source(raw)


def test_source_limit():
    validate_source(b'x' * 1_048_576)


@pytest.mark.parametrize('stamp,day,keys', [
    ('2026-10-02T03:00:00+00:00', date(2026, 10, 2), ['NSE_INDEX|Nifty 50']),
    ('2026-10-03T03:00:00+00:00', date(2026, 10, 3), ['NSE_INDEX|Nifty 50']),
    ('2026-02-01T03:00:00+00:00', date(2026, 2, 1), ['NSE_INDEX|Nifty 50']),
    ('2027-10-05T03:00:00+00:00', date(2027, 10, 5), ['NSE_INDEX|Nifty 50']),
    ('2026-10-05T03:00:00', date(2026, 10, 5), ['NSE_INDEX|Nifty 50']),
    ('2026-10-05T20:00:00+00:00', date(2026, 10, 5), ['NSE_INDEX|Nifty 50']),
    ('2026-10-05T03:00:00+00:00', date(2026, 10, 5), ['NSE_INDEX|Nifty Bank']),
    ('2026-10-05T03:00:00+00:00', None, []),
])
def test_pilot_date_scope_and_calendar_fail_closed(stamp, day, keys):
    with pytest.raises(ValueError):
        validate_pilot_scope(day, keys, datetime.fromisoformat(stamp))


def test_pilot_current_ist_date():
    validate_pilot_scope(date(2026, 10, 6), ['NSE_INDEX|Nifty 50'],
                         datetime(2026, 10, 5, 20, tzinfo=timezone.utc))


def test_preview_offline(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['derivative_repository.py'])
    assert main() == 0
    assert json.loads(capsys.readouterr().out)['network_calls'] == 0


def test_pilot_without_confirmation_no_connection(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['derivative_repository.py', '--mode', 'pilot'])
    monkeypatch.delenv('DERIVATIVE_PILOT_CONFIRMATION', raising=False)
    import psycopg
    monkeypatch.setattr(psycopg, 'connect', lambda *a, **k: pytest.fail('Unexpected connection'))
    assert main() == 1
    assert json.loads(capsys.readouterr().out)['status'] == 'FAILED'


def test_collection_uses_receipt_not_start():
    """Each source is stamped at its own receipt time; a stock underlying also fetches the ban list."""
    now = datetime(2026, 10, 6, 3, 15, tzinfo=timezone.utc)
    calls = []
    repo = SimpleNamespace(mark_pending=lambda *a: None,
                           ingest_master=lambda *a, **k: calls.append(k),
                           ingest_ban=lambda *a, **k: calls.append(k))
    record = {'underlying_key': 'NSE_INDEX|Nifty 50', 'segment': 'NSE_FO'}
    responses = iter([json.dumps([record]).encode(), b'ban fixture'])
    client = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(
        content=next(responses), url='https://example.org/ban', raise_for_status=lambda: None))
    receipts = iter([now + timedelta(seconds=2), now + timedelta(seconds=5)])
    pending = []
    repo.mark_pending = lambda kind, *a: pending.append(kind)
    assert collect(repo, client, trading_date=now.date(), underlyings=['NSE_INDEX|Nifty 50', 'NSE_EQ|INE002A01018'],
                   now=now, clock=lambda: next(receipts)) == {'NSE': 1}
    assert [c['received_at'] for c in calls] == [now + timedelta(seconds=2), now + timedelta(seconds=5)]
    assert pending == ['NSE_BAN', 'MASTER_NSE']


def test_index_only_scope_never_fetches_or_marks_the_stock_ban_list():
    """Index derivatives are never in the F&O ban period: no ban request, no pending ban health row."""
    now = datetime(2026, 12, 8, 12, 37, tzinfo=timezone.utc)
    pending, urls = [], []
    repo = SimpleNamespace(mark_pending=lambda kind, *a: pending.append(kind),
                           ingest_master=lambda *a, **k: None,
                           ingest_ban=lambda *a, **k: pytest.fail('Ban ingested for an index-only scope'))
    record = {'underlying_key': 'NSE_INDEX|Nifty 50', 'segment': 'NSE_FO'}
    def get(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(content=json.dumps([record]).encode(), url=url, raise_for_status=lambda: None)
    assert collect(repo, SimpleNamespace(get=get), trading_date=now.date(), underlyings=['NSE_INDEX|Nifty 50'],
                   now=now, clock=lambda: now + timedelta(seconds=1)) == {'NSE': 1}
    assert pending == ['MASTER_NSE'] and len(urls) == 1 and 'nsearchives' not in urls[0]


def test_failure_names_the_error_class_and_only_our_own_message(monkeypatch, capsys):
    """FAILED output carries the exception class; detail only for FoundationError, never provider/DB text."""
    import derivative_repository as module
    monkeypatch.setattr('sys.argv', ['derivative_repository.py', '--mode', 'pilot'])
    monkeypatch.delenv('DERIVATIVE_PILOT_CONFIRMATION', raising=False)
    assert main() == 1
    out = json.loads(capsys.readouterr().out)
    assert out == dict(status='FAILED', reason=out['reason'], error='FoundationError',
                      detail='One-run manual pilot confirmation required')
    class Leaky(Exception):
        pass
    monkeypatch.setattr(module, 'authorised', lambda *a, **k: (_ for _ in ()).throw(
        Leaky('provider said: token=sekrit-value at host db.internal')))
    assert main() == 1
    out = json.loads(capsys.readouterr().out)
    assert out['error'] == 'Leaky' and out['detail'] is None and 'sekrit' not in json.dumps(out)


def test_clock_backwards_blocks_publication():
    now = datetime(2026, 10, 6, tzinfo=timezone.utc)
    repo = SimpleNamespace(mark_pending=lambda *a: None,
                           ingest_master=lambda *a, **k: pytest.fail('Published with bad clock'))
    client = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(content=b'[]', raise_for_status=lambda: None))
    with pytest.raises(FoundationError, match='backwards'):
        collect(repo, client, trading_date=now.date(), underlyings=['NSE_INDEX|Nifty 50'],
                now=now, clock=lambda: now - timedelta(seconds=1))


def test_workflow_scheduled_read_only_and_no_push():
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/derivative-references.yml').read_text()
    assert "inputs.mode || 'check'" in text
    assert "inputs.confirm_pilot == true" in text
    assert 'default: false' in text
    assert 'contents: read' in text
    assert '  push:' not in text and '  pull_request:' not in text


@pytest.mark.parametrize('role,tables,sizes,expected', [
    (('quant_derivative_ingestor', False, False, False, False, False), (9, True), (471_936_147, 0), 0),
    (('quant_derivative_ingestor', False, False, False, False, False), (9, True), (499_000_000, 0), 1),
    (('postgres', True, True, True, True, False), (9, True), (471_936_147, 0), 1),
    (('quant_derivative_ingestor', False, False, False, False, True), (9, True), (471_936_147, 0), 1),
    (('quant_derivative_ingestor', False, False, False, False, False), (8, True), (471_936_147, 0), 1),
    (('quant_derivative_ingestor', False, False, False, False, False), (9, False), (471_936_147, 0), 1),
])
def test_check_actual_cli_read_only(monkeypatch, capsys, role, tables, sizes, expected):
    import psycopg
    import requests
    from derivative_commissioning import TABLES_SQL, STORAGE_SQL
    options = []
    queries = []
    class Connection:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def close(self):
            pass
        def execute(self, sql):
            queries.append(sql)
            value = tables if sql == TABLES_SQL else sizes if sql == STORAGE_SQL else role
            return SimpleNamespace(fetchone=lambda: value)
    def connect(*a, **k):
        options.append(k['options'])
        return Connection()
    monkeypatch.setattr(psycopg, 'connect', connect)
    monkeypatch.setattr(requests, 'Session', lambda: pytest.fail('Provider accessed during check'))
    monkeypatch.setenv('DERIVATIVE_REFERENCE_DATABASE_URL', 'private-test-value-not-printed')
    monkeypatch.setattr('sys.argv', ['derivative_repository.py', '--mode', 'check'])
    assert main() == expected
    output = capsys.readouterr().out
    assert 'private-test-value' not in output
    assert 'default_transaction_read_only=on' in options[0]
    assert 'statement_timeout=10000' in options[0]
    assert all(q.lstrip().startswith(('SELECT', 'WITH')) for q in queries)
    if expected == 0:
        assert json.loads(output)['pilot_storage_allowed'] is (sizes[0] < 476_000_001)


def test_bse_only_scope_never_fetches_the_nse_ban_list():
    """The NSE F&O ban list is for NSE stock derivatives only."""
    now = datetime(2026, 12, 8, 12, 37, tzinfo=timezone.utc)
    urls = []
    repo = SimpleNamespace(mark_pending=lambda *a: None, ingest_master=lambda *a, **k: None,
                           ingest_ban=lambda *a, **k: pytest.fail('NSE ban ingested for a BSE scope'))
    def get(url, **kwargs):
        urls.append(url)
        return SimpleNamespace(content=b'[]', url=url, raise_for_status=lambda: None)
    assert collect(repo, SimpleNamespace(get=get), trading_date=now.date(), underlyings=['BSE_EQ|INE002A01018'],
                   now=now, clock=lambda: now + timedelta(seconds=1)) == {'BSE': 0}
    assert len(urls) == 1 and 'nsearchives' not in urls[0]


def test_pilot_scope_codes_are_printable_foundation_errors():
    """Commissioning refusals carry fixed codes the FAILED output may show (FoundationError, still a ValueError)."""
    with pytest.raises(FoundationError, match='PILOT_DATE_OR_SCOPE_INVALID'):
        validate_pilot_scope(date(2026, 10, 6), ['NSE_EQ|INE002A01018'], datetime(2026, 10, 6, 4, tzinfo=timezone.utc))

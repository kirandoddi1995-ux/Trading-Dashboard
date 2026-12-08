"""Count-only expired NIFTY probe: dates and counts out, never prices; fixed error codes."""
import json
from pathlib import Path

import pytest

import expired_archive_probe as probe_module
from download_nifty_history import HistoryError
from expired_archive_probe import ProbeReader, probe

KEY = 'NSE_INDEX|Nifty 50'


def contract(token, expiry, kind, strike=None):
    """One provider-shaped expired contract."""
    day = expiry.split('-')
    return dict(instrument_key=f'NSE_FO|{token}|{day[2]}-{day[1]}-{day[0]}', underlying_key=KEY,
                expiry=expiry, instrument_type=kind, strike_price=strike, segment='NSE_FO')


BARS = {'1': 375, '2': 300, '3': 120}   # deep ITM / mid / far OTM calls trade differently


def candles(path):
    """Provider-shaped candles; how many depends on the contract token in the path."""
    token = path.split('%7C')[1]
    return dict(status='success', data=dict(candles=[['2026-12-08T09:15:00+05:30', 123.45, 130, 120, 125.5, 10, 100]]
                                            * BARS.get(token, 375)))


def reader_for(expiries=('2026-06-09', '2026-12-08')):
    """A ProbeReader whose GET serves provider-shaped bodies per path/expiry and records every call."""
    reader = object.__new__(ProbeReader)
    reader.calls = []
    def _get(path, params=None):
        """Canned body for the path (contracts carry the requested expiry)."""
        reader.calls.append((path, params))
        if path == '/expiries':
            return dict(status='success', data=list(reversed(expiries)))
        e = (params or {}).get('expiry_date')
        if path == '/option/contract':
            return dict(status='success', data=[contract(1, e, 'CE', 25000), contract(2, e, 'CE', 25500),
                                                contract(3, e, 'CE', 26000), contract(4, e, 'PE', 25500)])
        if path == '/future/contract':
            return dict(status='success', data=[contract(9, e, 'FUT')])
        return candles(path)
    reader._get = _get
    return reader


def test_counts_only_and_never_a_price():
    """Oldest/newest expiry counts; spread calls' expiry-day bars are counted, values never leave."""
    reader = reader_for()
    report = probe(reader)
    per = dict(option_contracts=4, calls=3, future_contracts=1, future_error=None, sampled_calls=3,
               expiry_day_1min_bars_min=120, expiry_day_1min_bars_max=375)
    assert report == dict(status='PROBE_COUNTS_ONLY', underlying=KEY, expiries_listed=2, oldest='2026-06-09',
                          newest='2026-12-08', prices_printed=False,
                          oldest_expiry=dict(per, expiry='2026-06-09'), newest_expiry=dict(per, expiry='2026-12-08'))
    def leaves(value):
        """Every scalar inside the report."""
        return [x for v in value.values() for x in leaves(v)] if isinstance(value, dict) else [value]
    assert not [x for x in leaves(report) if isinstance(x, float)]          # no price-like value at all
    candle_paths = [p for p, _ in reader.calls if p.startswith('/historical-candle/')]
    assert candle_paths == [f'/historical-candle/NSE_FO%7C{n}%7C{k}/1minute/{d}/{d}'
                            for k, d in (('09-06-2026', '2026-06-09'), ('08-12-2026', '2026-12-08')) for n in (1, 2, 3)]


def test_weekly_expiry_without_a_future_is_reported_not_fatal():
    """A missing future (error or null data) is None with its code; the option counts still come back."""
    reader = reader_for()
    original = reader._get
    reader._get = lambda path, params=None: (dict(status='success', data=None) if path == '/future/contract'
                                             else original(path, params))
    report = probe(reader)
    assert report['newest_expiry']['future_contracts'] is None
    assert report['newest_expiry']['future_error'] == 'CONTRACT_IDENTITY_UNVERIFIED'
    assert report['newest_expiry']['option_contracts'] == 4


@pytest.mark.parametrize('bad,code', [
    (dict(status='success', data=['2026-13-01']), 'INVALID_EXPIRIES'),
    (dict(status='success', data='2026-12-08'), 'INVALID_EXPIRIES'),
    (dict(status='success', data=[]), 'NO_EXPIRIES_LISTED'),
])
def test_bad_expiry_lists_are_fixed_codes(bad, code):
    """Malformed or empty expiry lists stop with a fixed code."""
    reader = reader_for()
    original = reader._get
    reader._get = lambda path, params=None: bad if path == '/expiries' else original(path, params)
    with pytest.raises(HistoryError, match=code):
        probe(reader)


@pytest.mark.parametrize('mutate', ['underlying', 'expiry', 'key', 'segment', 'type', 'suffix'])
def test_contract_identity_is_checked(mutate):
    """A contract for another underlying, expiry or a malformed key stops the probe."""
    reader = reader_for()
    original = reader._get
    def _get(path, params=None):
        """The canned body with the first option contract corrupted."""
        body = original(path, params)
        if path == '/option/contract':
            c = dict(body['data'][0])
            c.update(underlying_key='NSE_INDEX|Nifty Bank') if mutate == 'underlying' else None
            c.update(expiry='2026-01-01') if mutate == 'expiry' else None
            c.update(instrument_key='NSE_FO|1|2026-12-08') if mutate == 'key' else None
            c.update(segment='NSE_EQ') if mutate == 'segment' else None
            c.update(instrument_type='FUT') if mutate == 'type' else None
            c.update(instrument_key=c['instrument_key'][:-10] + '01-01-2026') if mutate == 'suffix' else None
            body = dict(body, data=[c] + body['data'][1:])
        return body
    reader._get = _get
    with pytest.raises(HistoryError, match='CONTRACT_IDENTITY_UNVERIFIED'):
        probe(reader)


def test_no_calls_means_no_bar_request():
    """An expiry without listed calls reports None bars and makes no candle request."""
    reader = reader_for()
    original = reader._get
    reader._get = lambda path, params=None: (dict(status='success', data=[]) if path == '/option/contract'
                                             else original(path, params))
    report = probe(reader)
    assert report['oldest_expiry']['expiry_day_1min_bars_min'] is None and report['oldest_expiry']['sampled_calls'] == 0
    assert not [p for p, _ in reader.calls if p.startswith('/historical-candle/')]


def test_main_needs_confirmation_and_prints_only_a_code(monkeypatch, capsys):
    """No confirmation: no network, BLOCKED with a fixed code; entitlement errors also print only the code."""
    monkeypatch.delenv('PROBE_CONFIRMED', raising=False)
    monkeypatch.setattr(probe_module.requests, 'Session', lambda: pytest.fail('network without confirmation'))
    assert probe_module.main() == 1
    assert json.loads(capsys.readouterr().out) == {'status': 'BLOCKED', 'code': 'CONFIRMATION_REQUIRED'}
    monkeypatch.setenv('PROBE_CONFIRMED', 'true')
    monkeypatch.setenv('UPSTOX_ANALYTICS_TOKEN', 'tok-secret')
    class Session:
        """Any GET answers 403 (no Plus entitlement)."""
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return None
        def get(self, *a, **k):
            return type('R', (), dict(status_code=403, __enter__=lambda s: s, __exit__=lambda s, *a: None))()
    monkeypatch.setattr(probe_module.requests, 'Session', Session)
    assert probe_module.main() == 1
    assert json.loads(capsys.readouterr().out) == {'status': 'BLOCKED', 'code': 'AUTH_OR_PLUS_ENTITLEMENT_REQUIRED'}


class Response:
    """A streamed 200 JSON response for the real Reader._get."""

    def __init__(self, body):
        self.status_code, self.raw = 200, json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None

    def iter_content(self, size):
        """The whole body in one chunk."""
        return [self.raw]


def test_main_success_runs_the_real_get_and_prints_counts(monkeypatch, capsys):
    """Through Reader._get with a fake session: bearer token sent, JSON line with counts, exit 0."""
    seen = []
    class Session:
        """Answers each path like the provider; records headers."""
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return None
        def get(self, url, params=None, headers=None, **k):
            """Provider-shaped body for the requested path."""
            seen.append(headers['Authorization'])
            reader = reader_for()
            path = url.split('/expired-instruments', 1)[1]
            return Response(reader._get(path, params))
    monkeypatch.setattr(probe_module.requests, 'Session', Session)
    monkeypatch.setenv('PROBE_CONFIRMED', 'true')
    monkeypatch.setenv('UPSTOX_ANALYTICS_TOKEN', 'tok-secret')
    assert probe_module.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out['status'] == 'PROBE_COUNTS_ONLY' and out['newest_expiry']['expiry_day_1min_bars_max'] == 375
    assert set(seen) == {'Bearer tok-secret'}


def test_unexpected_errors_print_only_their_type(monkeypatch, capsys):
    """Any other exception: BLOCKED with UNEXPECTED_<Type>, never a traceback or message text."""
    monkeypatch.setenv('PROBE_CONFIRMED', 'true')
    monkeypatch.setattr(probe_module, 'probe', lambda reader: {}['secret-response-text'])
    monkeypatch.setattr(probe_module.requests, 'Session', lambda: type('S', (), dict(
        __enter__=lambda s: s, __exit__=lambda s, *a: None))())
    monkeypatch.setenv('UPSTOX_ANALYTICS_TOKEN', 'tok')
    assert probe_module.main() == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {'status': 'BLOCKED', 'code': 'UNEXPECTED_KeyError'} and 'secret' not in out


def test_workflow_is_manual_read_only_and_confirmed():
    """Manual only, read-only token use, explicit confirmation, no database or Drive secret."""
    text = (Path(__file__).resolve().parents[1] / '.github/workflows/expired-archive-probe.yml').read_text()
    assert 'workflow_dispatch:' in text and 'schedule:' not in text and 'push:' not in text
    assert 'contents: read' in text and 'persist-credentials: false' in text
    assert "PROBE_CONFIRMED: ${{ inputs.confirm_probe == true && 'true' || 'false' }}" in text
    assert 'secrets.UPSTOX_ANALYTICS_TOKEN' in text and 'DATABASE_URL' not in text and 'DRIVE' not in text
    assert "    if: github.ref == 'refs/heads/main'\n" in text

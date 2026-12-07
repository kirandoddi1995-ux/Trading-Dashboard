"""Execute the actual workflow scripts offline; never connect to broker or Drive."""
from datetime import datetime
import json
import os
from pathlib import Path
import textwrap

import pytest

import option_capture_job as job


WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/option-research-capture.yml'


def scripts():
    text = WORKFLOW.read_text()
    return [textwrap.dedent(part.split('          PY', 1)[0])
            for part in text.split("python - <<'PY'\n")[1:]]


@pytest.mark.parametrize('event,mode,confirmation,enabled,expected', [
    ('schedule', '', False, 'True', True),
    ('workflow_dispatch', 'capture', False, 'true', False),
    ('workflow_dispatch', 'capture', True, 'false', True),
    ('workflow_dispatch', 'audit', False, 'true', False),
    ('workflow_dispatch', 'audit', True, 'false', True),
    ('schedule', '', False, 'false', False),
    ('schedule', '', False, 'true', True),
    ('workflow_dispatch', 'preview', False, 'false', False),
    ('workflow_dispatch', 'capture', 'false', 'true', False),
    ('workflow_dispatch', 'capture', 'true', 'true', False),
    ('workflow_dispatch', 'capture', 1, 'true', False),
    ('push', 'capture', True, 'true', False),
    ('pull_request', 'capture', True, 'true', False),
])
def test_authorization_and_dispatch(monkeypatch, tmp_path, capsys,
                                    event, mode, confirmation, enabled, expected):
    """Authorization table (schedule, manual consent, owner switch case-blind), then the dispatch script's
    stop before any network: preview offline, authorized runs stop at the licence, others at the switch."""
    output = tmp_path / 'output'
    for key, value in dict(EVENT_NAME=event, REQUESTED_MODE=mode,
                           CONFIRMATION_JSON=json.dumps(confirmation),
                           SCHEDULE_ENABLED=enabled, GITHUB_OUTPUT=str(output),
                           REQUESTED_SLOT='1500', ON_TIME_CRON='',
                           CRON='30 11 * * 1-5' if event == 'schedule' else '').items():
        monkeypatch.setenv(key, value)
    # GitHub's schedule now sends only the 17:00 audit; pin the clock at or after it.
    monkeypatch.setattr(job, 'now', lambda: datetime(2026, 12, 7, 17, 5, tzinfo=job.IST))
    authorize, dispatch = scripts()
    exec(compile(authorize, '<authorization>', 'exec'), {})
    assert output.read_text() == f'authorized={str(expected).lower()}\n'
    monkeypatch.setenv('OPTION_CAPTURE_ENABLED', str(expected).lower())
    # Missing license stops authorized runs before network; denied runs must
    # stop even earlier at the unchanged Python enable guard.
    monkeypatch.delenv('OPTION_CAPTURE_LICENSE_ACK', raising=False)
    calls = []
    original = job.main

    def main(args):
        calls.append(args)
        return original(args)

    monkeypatch.setattr(job, 'main', main)
    monkeypatch.setattr(job, 'DriveArchive', lambda *a, **k: pytest.fail('Network path reached'))
    with pytest.raises(SystemExit) as result:
        exec(compile(dispatch, '<dispatch>', 'exec'), {})
    if event not in {'schedule', 'workflow_dispatch'}:
        assert not calls
        return
    report = json.loads(capsys.readouterr().out)
    if mode == 'preview':
        assert result.value.code == 0
        assert report['status'] == 'PREVIEW' and report['network_calls'] == 0
    else:
        assert result.value.code == 1
        assert report['status'] == ('LICENSE_ACK_REQUIRED' if expected else 'CAPTURE_DISABLED')
    if event == 'workflow_dispatch':
        assert ('--wait-for-slot' in calls[0]) == (mode == 'capture' and expected)


def test_workflow_safety_structure():
    text = WORKFLOW.read_text()
    triggers = text.split('on:\n', 1)[1].split('\npermissions:', 1)[0]
    assert {line.strip().rstrip(':') for line in triggers.splitlines()
            if line.startswith('  ') and not line.startswith('   ')} == {'schedule', 'workflow_dispatch'}
    confirmation = triggers.split('      confirm_one_run:', 1)[1].split('  schedule:', 1)[0]
    assert 'type: boolean' in confirmation and 'default: false' in confirmation
    assert 'permissions:\n  contents: read\n\n' in text
    assert 'concurrency:\n  group: option-research-capture\n  cancel-in-progress: false' in text
    assert 'timeout-minutes: 25' in text
    assert "OPTION_CAPTURE_ENABLED: ${{ steps.authorization.outputs.authorized || 'false' }}" in text
    authorization = text.split('      - name: Compute one-run authorization', 1)[1].split('      - uses:', 1)[0]
    assert 'secrets.' not in authorization


def _run(monkeypatch, tmp_path, env, hour=11):
    """Run both workflow scripts with env; return (authorized, exit code, main args, printed report)."""
    output = tmp_path / 'output'
    base = dict(EVENT_NAME='workflow_dispatch', REQUESTED_MODE='preview', CONFIRMATION_JSON='false',
                SCHEDULE_ENABLED='true', GITHUB_OUTPUT=str(output), REQUESTED_SLOT='1015',
                ON_TIME_CRON='', CRON='')
    for key, value in {**base, **env}.items():
        monkeypatch.setenv(key, value)
    authorize, dispatch = scripts()
    exec(compile(authorize, '<authorization>', 'exec'), {})
    authorized = output.read_text() == 'authorized=true\n'
    monkeypatch.setenv('OPTION_CAPTURE_ENABLED', str(authorized).lower())
    monkeypatch.delenv('OPTION_CAPTURE_LICENSE_ACK', raising=False)
    monkeypatch.setattr(job, 'now', lambda: datetime(2026, 12, 7, hour, 0, tzinfo=job.IST))
    calls = []
    monkeypatch.setattr(job, 'main', lambda args: calls.append(args) or 7)
    with pytest.raises(SystemExit) as result:
        exec(compile(dispatch, '<dispatch>', 'exec'), {})
    return authorized, result.value.code, calls, output


@pytest.mark.parametrize('cron,slot', [('40 4 * * 1-5', '1015'), ('10 6 * * 1-5', '1145'),
                                       ('10 8 * * 1-5', '1345'), ('25 9 * * 1-5', '1500')])
def test_on_time_dispatch_runs_the_slot_like_the_schedule(monkeypatch, tmp_path, cron, slot):
    """A dispatcher run (on_time_cron set) captures its slot with the bounded wait, ignoring mode/slot inputs."""
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, dict(ON_TIME_CRON=cron, CRON=cron,
                                                                  REQUESTED_MODE='preview', REQUESTED_SLOT='1500'))
    assert authorized and code == 7
    assert calls == [['--slot', slot, '--wait-for-slot']]


@pytest.mark.parametrize('enabled', ['false', '', 'no'])
def test_on_time_dispatch_needs_the_owner_switch(monkeypatch, tmp_path, enabled):
    """Switch off: not authorized (the job-level gate also skips it); never a manual-confirm bypass."""
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, dict(ON_TIME_CRON='40 4 * * 1-5', CRON='40 4 * * 1-5',
                                                                  SCHEDULE_ENABLED=enabled, REQUESTED_MODE='capture',
                                                                  CONFIRMATION_JSON='true'))
    assert not authorized and code == 7
    assert calls == [['--slot', '1015', '--wait-for-slot']]   # the on-time branch, with the switch off
    assert os.environ['OPTION_CAPTURE_ENABLED'] == 'false'     # so Python stops at CAPTURE_DISABLED


def test_unknown_on_time_cron_is_refused(monkeypatch, tmp_path):
    """A cron the dispatcher never sends is not authorized and stops the script before main()."""
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, dict(ON_TIME_CRON='0 0 * * *', CRON='0 0 * * *'))
    assert not authorized and code == 'Unknown on-time cron' and not calls


@pytest.mark.parametrize('event', ['schedule', 'workflow_dispatch'])
def test_audit_runs_at_or_after_17_ist(monkeypatch, tmp_path, event):
    """The 17:00 audit (on-time dispatch or GitHub fallback) audits today once it is 17:00 IST or later."""
    env = dict(EVENT_NAME=event, CRON='30 11 * * 1-5', ON_TIME_CRON='' if event == 'schedule' else '30 11 * * 1-5')
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, env, hour=17)
    assert authorized and code == 7 and calls == [['--audit-today']]


def test_audit_delivered_after_midnight_audits_the_weekday_it_was_meant_for(monkeypatch, tmp_path):
    """A GitHub audit delivered after midnight IST audits the previous weekday, never the new day."""
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, dict(EVENT_NAME='schedule', CRON='30 11 * * 1-5'),
                                      hour=1)
    assert authorized and code == 7 and calls == [['--audit-previous-weekday']]


def test_manual_dispatch_is_unchanged_by_the_on_time_path(monkeypatch, tmp_path):
    """Empty on_time_cron = the old manual path: consent box, chosen slot, wait only when authorized."""
    authorized, code, calls, _ = _run(monkeypatch, tmp_path, dict(REQUESTED_MODE='capture', CONFIRMATION_JSON='true',
                                                                  SCHEDULE_ENABLED='false', REQUESTED_SLOT='1345'))
    assert authorized and code == 7 and calls == [['--slot', '1345', '--wait-for-slot']]

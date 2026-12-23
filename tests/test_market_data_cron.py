"""Supabase Cron jobs that start the intraday price snapshot and the daily exchange load on time: exact schedules, targets, safety order, and the workflows they start."""
import re
from datetime import datetime
from pathlib import Path

import intraday_ltp as il

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "supabase/market-data-cron.sql").read_text(encoding="utf-8")
JOBS = {"intraday-ltp-open-ist": ("45-55/5 3 * * 1-5", "intraday-ltp"), "intraday-ltp-day-ist": ("*/5 4-9 * * 1-5", "intraday-ltp"), "intraday-ltp-close-ist": ("0 10 * * 1-5", "intraday-ltp"), "intraday-list-1001-ist": ("31 4 * * 1-5", "intraday-list"),
        "exchange-daily-1913-ist": ("43 13 * * 1-5", "exchange-daily"), "exchange-daily-2117-ist": ("47 15 * * 1-5", "exchange-daily")}


def _field(text, top):
    """The minutes or hours one cron field selects (only the forms used here: *, */n, a, a-b, a-b/n)."""
    span, _, step = text.partition("/")
    low, high = (0, top) if span == "*" else (int(span.split("-")[0]), int(span.split("-")[-1]))
    return range(low, high + 1, int(step or 1))


def test_jobs_have_the_exact_schedule_and_target_and_send_nothing_else():
    """Six jobs; each body carries only a target and a label, never a workflow, an input or a secret value."""
    blocks = re.findall(r"select cron\.schedule\(\s*'([^']+)',\s*'([^']+)',\s*\$job\$(.*?)\$job\$", SQL, re.S)
    assert {name: (cron, re.search(r'"target":"([^"]+)"', body).group(1)) for name, cron, body in blocks} == JOBS and len(blocks) == 6
    for _, _, body in blocks:
        assert re.findall(r'"(\w+)":', body) == ["target", "schedule"] and "collector_dispatch_shared_secret" in body and "timeout_milliseconds := 10000" in body


def test_the_snapshot_starts_every_five_minutes_of_the_session_and_only_then():
    """09:15 to 15:30 IST inclusive = 76 starts, 5 minutes apart, no duplicate between the three jobs; every start is inside the script's own window."""
    starts = sorted(h * 60 + m + 330 for cron, target in JOBS.values() if target == "intraday-ltp" for h in _field(cron.split()[1], 23) for m in _field(cron.split()[0], 59))
    assert starts == list(range(9 * 60 + 15, 15 * 60 + 30 + 1, 5)) and len(starts) == 76
    assert all(il.in_window(datetime(2026, 12, 22, s // 60, s % 60, 45, tzinfo=il.IST))[0] for s in starts)


def test_the_ten_oclock_list_starts_inside_its_own_window_and_only_from_main():
    """10:01 IST leaves 14 minutes for the runner; the workflow is dispatch-only and takes no input."""
    import intraday_list as lst
    minute, hour = (int(f) for f in JOBS["intraday-list-1001-ist"][0].split()[:2])
    start = hour * 60 + minute + 330
    assert start == 601 and lst.START.hour * 60 + lst.START.minute <= start and lst.END.hour * 60 + lst.END.minute - start >= 14
    text = (ROOT / ".github/workflows/intraday-list.yml").read_text(encoding="utf-8")
    assert "schedule:" not in text and "inputs:" not in text and "if: ${{ github.ref == 'refs/heads/main' }}" in text and text.index("collector_storage_preflight.py --check") < text.index("run: python intraday_list.py")


def test_the_sql_checks_its_secrets_then_unschedules_exactly_its_own_jobs_before_scheduling():
    """A missing Vault secret stops the script before any change, and a re-run never leaves two copies of a job."""
    names = re.search(r"where jobname in \(([^)]*)\);", SQL).group(1)
    assert sorted(re.findall(r"'([^']+)'", names)) == sorted(JOBS)
    assert SQL.index("raise exception") < SQL.index("cron.unschedule(") < SQL.index("cron.schedule(")


def test_the_started_workflows_accept_the_fixed_inputs_and_the_snapshot_has_no_late_github_schedule():
    """The dispatcher's inputs exist in each workflow; the snapshot is dispatch-only and writes only when dry_run is false."""
    ltp, daily = ((ROOT / ".github/workflows" / f).read_text(encoding="utf-8") for f in ("intraday-ltp.yml", "exchange-daily.yml"))
    assert "schedule:" not in ltp and "cron:" not in ltp and "workflow_dispatch:" in ltp
    assert "REAL_RUN: ${{ github.event_name == 'workflow_dispatch' && !inputs.dry_run }}" in ltp
    assert re.search(r"dry_run:.*?default: true\n\s+type: boolean", ltp, re.S) and "      days_back:\n" in daily and "      dry_run:\n" in daily

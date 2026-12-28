"""Supabase Cron jobs that start the intraday price snapshot and the daily exchange load on time: exact schedules, targets, safety order, and the workflows they start."""
import re
from datetime import datetime
from pathlib import Path

import intraday_ltp as il

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "supabase/market-data-cron.sql").read_text(encoding="utf-8")
JOBS = {"intraday-ltp-open-ist": ("45-55/5 3 * * 1-5", "intraday-ltp"), "intraday-ltp-day-ist": ("*/5 4-9 * * 1-5", "intraday-ltp"), "intraday-ltp-close-ist": ("0 10 * * 1-5", "intraday-ltp"), "intraday-list-1001-ist": ("31 4 * * 1-5", "intraday-list"), "shortlist-alerts-ist": ("50,55 3 * * 1-5", "shortlist-alerts"), "shortlist-alerts-day-ist": ("*/15 4-8 * * 1-5", "shortlist-alerts"), "price-alerts-ist": ("10-55/15 3-9 * * 1-5", "price-alerts"),
        "live-paper-open-ist": ("35,50 3 * * 1-5", "live-paper"), "live-paper-day-ist": ("5-50/15 4-8 * * 1-5", "live-paper"),
        "exchange-daily-0717-ist": ("47 1 * * 1-5", "exchange-daily"), "exchange-daily-1913-ist": ("43 13 * * 1-5", "exchange-daily"), "exchange-daily-2117-ist": ("47 15 * * 1-5", "exchange-daily")}


def _field(text, top):
    """The minutes or hours one cron field selects (only the forms used here: *, */n, a, a-b, a-b/n)."""
    span, _, step = text.partition("/")
    low, high = (0, top) if span == "*" else (int(span.split("-")[0]), int(span.split("-")[-1]))
    return range(low, high + 1, int(step or 1))


def test_jobs_have_the_exact_schedule_and_target_and_send_nothing_else():
    """Twelve jobs; each body carries only a target and a label, never a workflow, an input or a secret value."""
    blocks = re.findall(r"select cron\.schedule\(\s*'([^']+)',\s*'([^']+)',\s*\$job\$(.*?)\$job\$", SQL, re.S)
    assert {name: (cron, re.search(r'"target":"([^"]+)"', body).group(1)) for name, cron, body in blocks} == JOBS and len(blocks) == 12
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


def test_the_alerts_start_before_the_opening_range_is_known_and_a_run_always_stands_by():
    """9:20 to 14:15 IST: the first start leaves the runner 11 minutes, a second one waits from 9:25, a used-up one is replaced within 15 minutes; one run at a time, never cancelled, and the job may last from the first start to 15:00."""
    import shortlist_alerts as sa
    early = [int(m) + 3 * 60 + 330 for m in JOBS["shortlist-alerts-ist"][0].split()[0].split(",")]
    minutes, hours = JOBS["shortlist-alerts-day-ist"][0].split()[:2]
    starts = early + [h * 60 + m + 330 for h in _field(hours, 23) for m in _field(minutes, 59)]
    first, last = (t.hour * 60 + t.minute for t in (sa.FROM, sa.UNTIL))
    text = (ROOT / ".github/workflows/shortlist-alerts.yml").read_text(encoding="utf-8")
    assert starts == [560, 565, *range(570, 856, 15)] and starts[0] + 10 <= first and starts[-1] < last
    assert "group: shortlist-alerts\n  cancel-in-progress: false" in text and last - starts[0] + 10 <= int(re.search(r"timeout-minutes: (\d+)", text).group(1)) <= 360
    assert "schedule:" not in text and "inputs:" not in text and "if: ${{ github.ref == 'refs/heads/main' }}" in text and text.index("collector_storage_preflight.py --check") < text.index("run: python shortlist_alerts.py")


def test_the_price_alerts_are_watched_from_the_open_to_the_close():
    """A start every 15 minutes from 08:40 to 15:25 IST; one run at a time, never cancelled; a used-up run is replaced before the close."""
    import price_alerts as pa
    minutes, hours = JOBS["price-alerts-ist"][0].split()[:2]
    starts = sorted(h * 60 + m + 330 for h in _field(hours, 23) for m in _field(minutes, 59))
    text = (ROOT / ".github/workflows/price-alerts.yml").read_text(encoding="utf-8")
    limit = int(re.search(r"timeout-minutes: (\d+)", text).group(1))
    assert starts == [*range(520, 926, 15)] and starts[1] + 10 <= pa.FROM.hour * 60 + pa.FROM.minute and starts[-1] < pa.UNTIL.hour * 60 + pa.UNTIL.minute and starts[0] + 2 * pa.LONGEST.total_seconds() / 60 > 930 and pa.LONGEST.total_seconds() / 60 + 15 < limit <= 360
    assert "group: price-alerts\n  cancel-in-progress: false" in text and "schedule:" not in text and "inputs:" not in text and "if: ${{ github.ref == 'refs/heads/main' }}" in text
    assert text.index("collector_storage_preflight.py --check") < text.index("run: python price_alerts.py")


def test_the_live_paper_trades_run_from_before_the_open_to_the_end():
    """Starts at 09:05 and 09:20, then every 15 minutes to 14:20 IST. The first run lasts past the last entry; the one waiting since 14:20 then leaves the open trades; one at a time, never cancelled."""
    import live_paper as lp
    early = [int(m) + 3 * 60 + 330 for m in JOBS["live-paper-open-ist"][0].split()[0].split(",")]
    minutes, hours = JOBS["live-paper-day-ist"][0].split()[:2]
    starts = early + [h * 60 + m + 330 for h in _field(hours, 23) for m in _field(minutes, 59)]
    text = (ROOT / ".github/workflows/live-paper.yml").read_text(encoding="utf-8")
    limit, longest = int(re.search(r"timeout-minutes: (\d+)", text).group(1)), lp.LONGEST.total_seconds() / 60
    assert starts == [*range(545, 861, 15)] and starts[0] + longest > 555 + lp.LAST_SIGNAL and starts[-1] < starts[0] + longest < 555 + lp.OUT and longest + 15 < limit <= 360
    assert "group: live-paper\n  cancel-in-progress: false" in text and "schedule:" not in text and "inputs:" not in text and "if: ${{ github.ref == 'refs/heads/main' }}" in text
    assert text.index("collector_storage_preflight.py --check") < text.index("run: python live_paper.py")


def test_every_workflow_that_reports_its_failure_by_phone_has_a_name_and_a_label_the_sender_takes():
    """The sender refuses a name with a comma, a colon or the like without a word: the message would never come."""
    import run_failure_alert as phone
    texts = [t for t in (p.read_text(encoding="utf-8") for p in (ROOT / ".github/workflows").glob("*.yml")) if "run_failure_alert.py --label" in t]
    assert len(texts) >= 5 and all(phone.WORKFLOW_PATTERN.fullmatch(re.search(r"^name: (.+)$", t, re.M).group(1).strip("'\"")) for t in texts)
    assert all(phone.LABEL_PATTERN.fullmatch(label) for t in texts for label in re.findall(r"run_failure_alert\.py --label ([^\s\"$]+)", t))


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


def test_running_the_collector_file_again_leaves_the_retired_jobs_off():
    """The three jobs retired in October are defined there, and switched off after that, in one go with the rest."""
    text = (Path(il.__file__).parent / "supabase" / "scheduled-collector-cron.sql").read_text(encoding="utf-8")
    off = text.index("select cron.alter_job(jobid, active := false)")
    assert off > text.rindex("select cron.schedule(")
    retired = text[off:text.index(";", off)]
    assert all(f"'{name}'" in retired for name in ("collector-open-0925-ist", "collector-close-1545-ist", "collector-global-0315-ist"))
    assert "scan" not in retired and "weekly" not in retired

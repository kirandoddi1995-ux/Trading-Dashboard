"""On-time option snapshots: Supabase Cron -> Edge Function -> option-research-capture.yml.

Checks that the SQL jobs, the Edge Function targets and the workflow's slot map agree, that
the SQL dispatch wiring is byte-equal to the live archive job except for its body, and that
the workflow gates a dispatched run by the owner switch. No network, no database, no credentials.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from test_archive_on_time_dispatch import _http_post_without_body

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "supabase/option-capture-cron.sql").read_text(encoding="utf-8")
ARCHIVE_SQL = (ROOT / "supabase/archive-nightly-cron.sql").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github/workflows/option-research-capture.yml").read_text(encoding="utf-8")
EDGE = (ROOT / "supabase/functions/dispatch-scheduled-collector/index.ts").read_text(encoding="utf-8")
JOBS = {"option-capture-1015-ist": "40 4 * * 1-5", "option-capture-1145-ist": "10 6 * * 1-5",
        "option-capture-1345-ist": "10 8 * * 1-5", "option-capture-1500-ist": "25 9 * * 1-5",
        "option-capture-audit-ist": "30 11 * * 1-5"}
AUDIT = "30 11 * * 1-5"


def _workflow_slots():
    """The dispatch script's cron -> slot map, read from the workflow text."""
    raw = re.search(r"slots = (\{[^}]+\})", WORKFLOW).group(1)
    return json.loads(raw.replace("'", '"'))


def test_sql_jobs_cover_every_workflow_slot_and_the_audit_once():
    """One Cron job per slot plus the audit, each at the cron the workflow maps to that slot."""
    scheduled = dict(re.findall(r"select cron\.schedule\(\n  '([^']+)',\n  '([^']+)',", SQL))
    assert scheduled == JOBS
    slots = _workflow_slots()
    assert set(JOBS.values()) == set(slots) | {AUDIT}
    assert [slots[JOBS[f"option-capture-{s}-ist"]] for s in ("1015", "1145", "1345", "1500")] == [
        "1015", "1145", "1345", "1500"]
    authorized = set(re.findall(r"'([^']+)'", re.search(r"on_time_crons = \{([^}]+)\}", WORKFLOW).group(1)))
    assert authorized == set(JOBS.values())
    unschedule = re.search(r"where jobname in \(([^)]*)\);", SQL).group(1)
    assert sorted(re.findall(r"'([^']+)'", unschedule)) == sorted(JOBS)
    assert SQL.index("cron.unschedule(") < SQL.index("cron.schedule(")


def test_each_job_sends_its_own_target_and_the_target_carries_that_jobs_cron():
    """Job -> target -> Edge Function on_time_cron == the job's own cron."""
    jobs = re.findall(r"select cron\.schedule\(\n  '([^']+)',\n  '([^']+)',.*?body := '(\{.*?\})'::jsonb", SQL, re.S)
    assert len(jobs) == len(JOBS)
    for name, cron, raw in jobs:
        body = json.loads(raw)
        assert set(body) == {"target", "schedule"}
        assert body["target"] == name.removesuffix("-ist")
        line = (f'"{body["target"]}": Object.freeze({{ workflow: "option-research-capture.yml", '
                f'inputs: Object.freeze({{ on_time_cron: "{cron}" }}) }}),')
        assert line in EDGE
    assert EDGE.count('workflow: "option-research-capture.yml"') == len(JOBS)


def test_sql_prechecks_vault_secrets_before_changing_anything():
    """Step 0 raises, changing nothing, when a Vault secret the jobs read is missing."""
    precheck = SQL.index("raise exception 'collector_dispatch_* Vault secrets missing")
    assert precheck < SQL.index("cron.unschedule(") < SQL.index("cron.schedule(")


def test_sql_dispatch_wiring_is_the_archive_jobs_except_the_body():
    """URL, function path, header, Vault names, timeout: byte-equal to the live archive job."""
    archive = _http_post_without_body(ARCHIVE_SQL, '"target":"archive-nightly"')
    for slot in ("1015", "1145", "1345", "1500", "audit"):
        assert _http_post_without_body(SQL, f'"target":"option-capture-{slot}"') == archive
    assert not re.search(r"gh[pousr]_|github_pat_|eyJ", SQL)


def test_workflow_input_and_gates():
    """Optional string input; a dispatched on-time run is skipped at job level when the switch is off;
    GitHub's own schedule keeps only the audit (late slot runs can never capture)."""
    dispatch = WORKFLOW.split("  workflow_dispatch:\n", 1)[1].split("\n  schedule:", 1)[0]
    block = dispatch.split("      on_time_cron:\n", 1)[1]
    assert "type: string" in block and "required: false" in block and "default: ''" in block
    assert re.findall(r"^\s+- cron: '([^']+)'", WORKFLOW, re.M) == [AUDIT]
    gate = WORKFLOW.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0]
    assert gate == ("      (github.event_name == 'workflow_dispatch' && (inputs.on_time_cron == '' || "
                    "vars.OPTION_CAPTURE_ENABLED == 'true'))\n"
                    "      || (github.event_name == 'schedule' && vars.OPTION_CAPTURE_ENABLED == 'true')\n")
    assert WORKFLOW.startswith(
        "name: Research-only option snapshots\nrun-name: >-\n"
        "  ${{ (github.event_name == 'workflow_dispatch' && inputs.on_time_cron != '')\n"
        "  && format('Option snapshot (on-time dispatch {0})', inputs.on_time_cron) || github.workflow }}\n")
    assert "CRON: ${{ github.event.schedule || inputs.on_time_cron }}" in WORKFLOW
    assert "ON_TIME_CRON: ${{ inputs.on_time_cron }}" in WORKFLOW

"""The repository is public: no market data file gets in unseen (DATA_RIGHTS.md)."""
import fnmatch
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = (".csv", ".tsv", ".parquet", ".feather", ".gz", ".zip", ".7z", ".xls", ".xlsx", ".xlsb", ".pkl", ".npz", ".npy", ".db", ".sqlite", ".sqlite3", ".dat", ".dbf", ".duckdb", ".json", ".jsonl")
KNOWN = (          # looked at on 27 December 2026: no price, quote or exchange record in any of them
    "PROJECT_STATUS_LEDGER_2026-10-16.csv", "APP_SECURITY_SOURCE_TRANSITIONS*.json", "*_UPLOAD*.json", "*_look.json",
    "nse_industries.json", "momentum_lists/????-??-??.json",          # names and industries, see "Known exceptions"
    "weak_trees.json",          # a trained model: limits and shares
    "FRIDAY_COMPLETION_WITNESS_2026-10-16.json", "OPERATIONS_EVIDENCE_2026-10-16.json", "PROGRAMME_VERIFICATION_2026-10-17.json", "STORAGE_MAIN_BASELINE_2026-10-07.json",
    "SHA256_MANIFEST.json", "SOURCE_SUPERSESSIONS.json", "fo_costs_review_template.json", "resilience_policy.json", "tests/sql-harness/package*.json",
    "test_iv_cache.json", "test_verified_iv.json",          # one figure each, written by a test
)


def test_no_data_file_that_nobody_looked_at():
    """A new file of these kinds must be looked at and named here; prices, quotes and exchange files never are."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, text=True).stdout.split("\0")
    assert not [n for n in names if n.lower().endswith(DATA) and not any(fnmatch.fnmatchcase(n, k) for k in KNOWN)]


def test_the_job_whose_run_files_hold_prices_stays_shut_in_public():
    """Both jobs that start it stop first, before anything is read or uploaded."""
    text = (ROOT / ".github/workflows/stage2-rule-replay.yml").read_text(encoding="utf-8")
    jobs = text.split("    steps:\n")[1:]          # members, replay (waits for members), summarise
    shut = [job.startswith("      - name: Not in a public repository") and "if: ${{ !github.event.repository.private }}" in job[:300] and "exit 1" in job[:400] for job in jobs]
    assert shut == [True, False, True] and "    needs: members\n    if: ${{ inputs.from_run == '' }}\n" in text


def test_the_rules_name_both_sources():
    """The file the rule points to exists and says what is allowed and what is not."""
    text = (ROOT / "DATA_RIGHTS.md").read_text(encoding="utf-8")
    assert all(word in text for word in ("Upstox API", "NSE website", "does not agree with the terms", "Require approval for all external contributors"))

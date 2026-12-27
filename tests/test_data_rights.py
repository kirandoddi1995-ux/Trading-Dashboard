"""The repository is public: no market data file gets in unseen (DATA_RIGHTS.md)."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = (".csv", ".tsv", ".parquet", ".feather", ".gz", ".zip", ".7z", ".xls", ".xlsx", ".xlsb", ".pkl", ".npz", ".npy", ".db", ".sqlite", ".sqlite3", ".dat", ".dbf", ".duckdb")
KNOWN = {"PROJECT_STATUS_LEDGER_2026-10-16.csv"}          # a list of tasks, no market data


def test_no_data_file_that_nobody_looked_at():
    """A new file of these kinds must be looked at and named here; prices, quotes and exchange files never are."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, text=True).stdout.split("\0")
    assert {n for n in names if n.lower().endswith(DATA)} <= KNOWN


def test_the_rules_name_both_sources():
    """The file the rule points to exists and says what is allowed and what is not."""
    text = (ROOT / "DATA_RIGHTS.md").read_text(encoding="utf-8")
    assert all(word in text for word in ("Upstox API", "NSE website", "does not agree with the terms", "Require approval for all external contributors"))

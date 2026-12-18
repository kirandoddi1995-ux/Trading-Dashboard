"""Row identity includes the provider unless it is Moneycontrol, and the Moneycontrol loader counts only its own rows as loaded."""
import hashlib
from datetime import date, datetime, timezone

import fundamental_ingest as fi
import fundamental_load as fl

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)
LINES = {"cfo": 4.0}


def test_moneycontrol_key_is_unchanged_and_another_source_gets_its_own_row():
    """Moneycontrol (any #sc_id suffix) keeps the old hash so reloads still dedupe; the same figures from NSE are a different row, so the NSE publication time is kept."""
    body = '{"cfo":4.0}'
    old = hashlib.sha256(f"ABB|2024-03-31|annual|consolidated|cash-flow|{body}".encode()).hexdigest()
    mc = fi.filing_row("ABB", date(2024, 3, 31), "consolidated", "cash-flow", LINES, observed_at=NOW)
    assert mc["filing_id"] == old
    assert fi.filing_row("ABB", date(2024, 3, 31), "consolidated", "cash-flow", LINES, observed_at=NOW, source=fi.SOURCE + "#sc_id=X")["filing_id"] == old
    nse = fi.filing_row("ABB", date(2024, 3, 31), "consolidated", "cash-flow", LINES, observed_at=NOW, source="nse-xbrl/x")
    again = fi.filing_row("ABB", date(2024, 3, 31), "consolidated", "cash-flow", LINES, observed_at=NOW, source="nse-xbrl/x")
    assert nse["filing_id"] != old and nse["filing_id"] == again["filing_id"]


def test_moneycontrol_state_query_ignores_other_producers():
    """Only Moneycontrol-sourced rows make a company loaded for the Moneycontrol loader."""
    assert "source LIKE 'moneycontrol-com/%'" in fl.STATE_SQL

"""nse_quarter_probe: structure-only summaries with a fake NSE (invented numbers)."""
import json

import nse_quarter_probe as qp
from tests.test_nse_fundamental_load import rec
from tests.test_nse_xbrl import xbrl


def fake(files, quarterly, integrated=(200, b'{"data":[{"symbol":"X","period":"Q"}]}')):
    """A get(url) answering the quarterly results URL, the integrated URL and XBRL files by name."""
    def get(url):
        """Answer by URL kind."""
        if "integrated-filing" in url:
            return integrated
        if "corporates-financial-results" in url:
            assert "period=Quarterly" in url
            return 200, json.dumps(quarterly).encode()
        return files.get(url.rsplit("/", 1)[-1], (404, b""))
    return get


def test_spans_lists_whole_entity_day_spans_only():
    """Dimensional and undated contexts are ignored; spans are inclusive day counts."""
    diag = {"where": {"RevenueFromOperations": [["a", "2024-01-01", "2024-03-31", None, False], ["b", "2023-04-01", "2024-03-31", None, True], ["c", None, None, None, False]],
                      "ProfitBeforeTax": [["a", "2024-01-01", "2024-03-31", None, False]]}}
    assert qp.spans(diag) == [91] and qp.spans({}) == []


def test_probe_reports_year_and_quarter_files_without_values():
    """A year-length file is annual_pl True (366 days), a quarter-length one False (91 days), a 404 file just its status; banks are left out; the integrated shape is reported; no value appears."""
    quarter = xbrl(prior=False, dim=False).replace(b"2023-04-01", b"2024-01-01")
    records = [rec(2024, period="Quarterly", name="y"), rec(2024, consolidated="Standalone", period="Quarterly", name="q"), rec(2023, name="gone"), rec(2022, bank="B", name="b")]
    get = fake({"y_2024_Con_New.xml": (200, xbrl(prior=False, dim=False)), "q_2024_Sta_New.xml": (200, quarter)}, records)
    out = qp.probe_symbol("ABB", get)
    files = {(f["period_end"], f["consolidated"]): f for f in out["quarterly"]["files"]}
    assert out["quarterly"]["linked_records"] == 3
    assert files[("2024-03-31", "Consolidated")]["annual_pl"] is True and files[("2024-03-31", "Consolidated")]["pl_day_spans"] == [366]
    assert files[("2024-03-31", "Standalone")]["annual_pl"] is False and files[("2024-03-31", "Standalone")]["pl_day_spans"] == [91]
    assert files[("2023-03-31", "Consolidated")] == {"period_end": "2023-03-31", "format": "New", "consolidated": "Consolidated", "status": 404}
    assert out["integrated"]["shape"]["records"] == 1 and "5000" not in json.dumps(out)


def test_integrated_failure_is_reported_not_raised():
    """A non-200 integrated answer gives status and no shape; a failing quarterly list gives no files."""
    out = qp.probe_symbol("ABB", fake({}, [], integrated=(403, b"")))
    assert out["integrated"] == {"status": 403, "shape": None} and out["quarterly"]["files"] == []


def test_main_prints_json_for_each_symbol(monkeypatch, capsys):
    """main() builds one paced get, probes each listed symbol (default ABB,ACC) and prints a JSON list; exit code 0."""
    monkeypatch.setattr(qp.nl, "make_get", lambda opener: fake({}, []))
    monkeypatch.setattr(qp.ep, "make_opener", lambda: None)
    assert qp.main(["abb, acc"]) == 0
    assert [x["symbol"] for x in json.loads(capsys.readouterr().out)] == ["ABB", "ACC"]
    assert qp.main([]) == 0 and len(json.loads(capsys.readouterr().out)) == 2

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


def test_main_reports_cookie_block_and_one_failing_symbol_and_keeps_the_rest(monkeypatch, capsys):
    """NseBlocked at start gives an error row per symbol; an exception inside one symbol is reported and the other symbol's findings stay; exit code is 0 either way."""
    def blocked(opener):
        """make_get that is refused."""
        raise qp.nl.NseBlocked("NSE home page refuses cookies")
    monkeypatch.setattr(qp.ep, "make_opener", lambda: None)
    monkeypatch.setattr(qp.nl, "make_get", blocked)
    assert qp.main(["ABB,ACC"]) == 0
    assert [(x["symbol"], x["error"]) for x in json.loads(capsys.readouterr().out)] == [("ABB", "NseBlocked: NSE home page refuses cookies"), ("ACC", "NseBlocked: NSE home page refuses cookies")]
    ok = fake({}, [])
    monkeypatch.setattr(qp.nl, "make_get", lambda opener: lambda url: (_ for _ in ()).throw(qp.nl.NseBlocked("again")) if "symbol=ACC" in url else ok(url))
    assert qp.main(["ABB,ACC"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got[0]["symbol"] == "ABB" and "quarterly" in got[0] and got[1] == {"symbol": "ACC", "error": "NseBlocked: again"}


def test_quarterly_shape_separates_empty_list_from_undecodable_body_and_rounding_text_is_filtered():
    """An empty JSON list, an HTML body and a non-list JSON all give zero records but different `shape`; a rounding string that is not a known unit name is logged as 'unrecognised'."""
    shapes = []
    for body in (b"[]", b"<html>blocked</html>", b'{"unexpected": 1}'):
        out = qp.probe_symbol("ABB", lambda url, body=body: (200, body) if "corporates-financial" in url else (404, b""))
        shapes.append(out["quarterly"]["shape"])
        assert out["quarterly"]["linked_records"] == 0
    assert shapes[0] == {"records": 0, "fields": []} and shapes[1] == "not json" and shapes[2] == {"keys": ["unexpected"]}
    odd = xbrl(prior=False, dim=False, rounding="Secret text 123")
    get = fake({"y_2024_Con_New.xml": (200, odd)}, [rec(2024, period="Quarterly", name="y")])
    assert qp.probe_symbol("ABB", get)["quarterly"]["files"][0]["rounding"] == ["unrecognised"]
    assert "secret" not in json.dumps(qp.probe_symbol("ABB", get)).lower()

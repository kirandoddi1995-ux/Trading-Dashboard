"""nse_industry: NSE's NIFTY 500 file parsed fail-closed, and the diversifier's sector cap using it."""
import datetime as dt
import json

import pandas as pd
import pytest

import nse_industry
from quantitative_services import optimize_portfolio


def _csv(n, industry="Capital Goods", extra=""):
    """A NIFTY 500-shaped CSV with n valid rows (plus `extra` raw lines)."""
    lines = ["Company Name,Industry,Symbol,Series,ISIN Code"]
    lines += [f"Co {i},{industry},S{i},EQ,INE{i:06d}01{i % 10}" for i in range(n)]
    return "\n".join(lines) + ("\n" + extra if extra else "") + "\n"


def test_parse_keeps_valid_rows_and_normalises_industry():
    """Invalid rows drop out; industry whitespace is collapsed; ISIN kept."""
    rows = nse_industry.parse(_csv(400, extra="Bad,,BAD,EQ,INE000000010\nBad2,Power,bad sym,EQ,INE000000011\n"
                                              "Ok,  Oil  Gas &  Consumable Fuels ,OK,EQ,INE999999019"))
    assert len(rows) == 401
    assert rows["OK"] == {"industry": "Oil Gas & Consumable Fuels", "isin": "INE999999019", "name": "Ok"}
    assert "BAD" not in rows


def test_parse_drops_a_row_with_a_malformed_isin():
    """A valid symbol and industry with a broken ISIN is not a member (the ISIN keys renames and splits)."""
    rows = nse_industry.parse(_csv(400, extra="Odd,Power,ODD,EQ,INE12345"))
    assert "ODD" not in rows and len(rows) == 400


def test_industry_reads_any_case_and_padding(monkeypatch):
    """The app may pass a padded or lower-case symbol; NSE's snapshot keys are upper case."""
    monkeypatch.setattr(nse_industry, "members", lambda: {"RELIANCE": {"industry": "Oil Gas & Consumable Fuels",
                                                                       "isin": "INE002A01018", "name": "R"}})
    assert nse_industry.industry(" reliance ") == "Oil Gas & Consumable Fuels"
    assert nse_industry.industry(None) is None and nse_industry.industry("TCS") is None


def test_parse_refuses_a_short_or_wrong_file():
    """Fewer than MIN_MEMBERS valid rows (or an HTML block page) raises."""
    with pytest.raises(ValueError):
        nse_industry.parse(_csv(399))
    with pytest.raises(ValueError):
        nse_industry.parse("<html>blocked</html>")


def test_snapshot_round_trip_and_fail_closed_reads(tmp_path, caplog):
    """A written snapshot reads back; missing, broken or short files read as {}."""
    rows = nse_industry.parse(_csv(400))
    good = tmp_path / "good.json"
    good.write_text(json.dumps(nse_industry.snapshot(rows, dt.date(2026, 12, 6))))
    assert nse_industry.members(good) == rows
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert nse_industry.members(bad) == {}
    with caplog.at_level("WARNING", logger="nse_industry"):
        assert nse_industry.members(tmp_path / "missing.json") == {}
    assert "nse_industries.json missing" in caplog.text
    short = tmp_path / "short.json"
    short.write_text(json.dumps({"industries": {"A": {"industry": "Power", "isin": "INE000000011"}}}))
    assert nse_industry.members(short) == {}


def test_changes_lists_added_removed_relabelled():
    """The refresh diff names added, removed and re-labelled symbols."""
    old = {"A": {"industry": "Power", "isin": "INE000000011"}, "B": {"industry": "IT", "isin": "INE000000022"}}
    new = {"B": {"industry": "Services", "isin": "INE000000022"}, "C": {"industry": "Power", "isin": "INE000000033"}}
    assert nse_industry.changes(old, new) == {"added": ["C"], "removed": ["A"], "relabelled": ["B"]}


def test_optimizer_caps_by_nse_industry_not_the_unclassified_bucket(monkeypatch):
    """Unmapped stocks in different NSE industries no longer share one 30% cap."""
    known = {"P1": "Power", "P2": "Power", "P3": "Power", "P4": "Power", "IT1": "Information Technology",
             "CG1": "Capital Goods", "CG2": "Capital Goods", "HC1": "Healthcare", "FS1": "Financial Services",
             "AU1": "Automobile and Auto Components"}
    monkeypatch.setattr(nse_industry, "members",
                        lambda path=None: {s: {"industry": i, "isin": "INE000000011"} for s, i in known.items()})
    rows = [{"Ticker": t, "score": 100 - i, "_sector": "Unclassified", "_returns": pd.Series(dtype=float)}
            for i, t in enumerate(known)]
    picks = optimize_portfolio(rows + [{"Ticker": "NOTNSE", "score": 1, "Sector": "Unclassified"}], max_positions=10,
                               max_sector_weight=.30)
    # Before: 3 "Unclassified" picks at most. Now each NSE industry has its own 30% cap.
    assert [r["Ticker"] for r in picks] == ["P1", "P2", "P3", "IT1", "CG1", "CG2", "HC1", "FS1", "AU1", "NOTNSE"]
    # each pick shows the industry the cap used (the app's Sector column and breakdown read it); a stock NSE's
    # snapshot does not name keeps the app's label, and the caller's rows are not changed
    assert [r["Sector"] for r in picks] == [known[t] for t in known if t != "P4"] + ["Unclassified"]
    assert all("Sector" not in r for r in rows)


def test_optimizer_keeps_the_app_label_when_nse_has_no_row(monkeypatch):
    """No snapshot: the old behaviour (one Unclassified cap) is unchanged."""
    monkeypatch.setattr(nse_industry, "members", lambda path=None: {})
    rows = [{"Ticker": f"X{i}", "score": 10 - i, "_sector": "Unclassified"} for i in range(5)]
    assert len(optimize_portfolio(rows, max_positions=10, max_sector_weight=.30)) == 3


class _Response:
    """A requests-like response with fixed text."""

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        return None


class _Client:
    """A requests-like session that serves one CSV and records the URL asked for."""

    def __init__(self, text):
        self.text, self.urls = text, []

    def get(self, url, **_kwargs):
        self.urls.append(url)
        return _Response(self.text)


def test_refresh_writes_the_snapshot_and_prints_the_diff(tmp_path, monkeypatch, capsys):
    """`refresh` fetches NSE's URL, writes a readable snapshot and reports the change counts."""
    import requests
    client = _Client(_csv(400))
    monkeypatch.setattr(requests, "Session", lambda: client)
    out = tmp_path / "nse_industries.json"
    # --out is the committed file itself: the diff must be taken before writing (else "0 added")
    real = nse_industry.members.__wrapped__
    monkeypatch.setattr(nse_industry, "members", lambda path=None: real(out))
    assert nse_industry.main(["refresh", "--out", str(out)]) == 0
    assert client.urls == [nse_industry.URL]
    payload = json.loads(out.read_text())
    assert payload["members"] == 400 and payload["source"] == nse_industry.URL
    assert json.loads(capsys.readouterr().out.splitlines()[0])["added"] == 400

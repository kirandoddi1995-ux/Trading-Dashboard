"""Tests for momentum_list (PREREG4 v1: claude/PREREG4_2026-12-04_momentum_list.md)."""
import datetime as dt
import math
import re
from pathlib import Path

import pandas as pd
import pytest

import momentum_list as m

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "momentum-list.yml").read_text(encoding="utf-8")
CUTOFF = dt.date(2026, 11, 30)


def _closes(growth, n=m.MIN_CLOSES, noise=0.01, jump_at=None, jump=1.0, end=CUTOFF):
    """n business-day closes ending at `end`: exp(growth x t) with an alternating +-noise (so sigma > 0)."""
    index = pd.bdate_range(end=pd.Timestamp(end), periods=n)
    values = [100 * math.exp(growth * t + noise * (-1) ** t) for t in range(n)]
    if jump_at is not None:
        values = [v * (jump if t >= jump_at else 1.0) for t, v in enumerate(values)]
    return pd.Series(values, index=index)


def _frame(series):
    return pd.DataFrame({"Close": series})


def test_normalised_score_follows_the_published_formula():
    """1 + Z above zero, 1 / (1 - Z) below."""
    assert (m.normalised(0.0), m.normalised(1.0), m.normalised(-1.0), m.normalised(-3.0)) == (1.0, 2.0, 0.5, 0.25)


def test_zscores_are_population_and_winsorised():
    """Population sd; capped at +-3; all equal -> zeros."""
    values = {f"S{i}": 0.0 for i in range(20)} | {"BIG": 100.0}
    z = m._zscores(values)
    assert z["BIG"] == m.WINSOR and z["S0"] < 0
    assert m._zscores({"A": 1.0, "B": 1.0}) == {"A": 0.0, "B": 0.0}
    z2 = m._zscores({"A": 1.0, "B": 3.0})
    assert (z2["A"], z2["B"]) == (-1.0, 1.0)   # pstdev = 1


def test_inputs_need_274_closes_and_compute_both_variants():
    """Too short -> None; exact returns on a pure exponential."""
    assert m.inputs(_closes(0.001, n=m.MIN_CLOSES - 1)) is None
    closes = _closes(0.001, noise=0.0)
    got = m.inputs(closes.where(closes.index != closes.index[5], other=None).ffill())
    assert got is not None
    flat = m.inputs(_closes(0.001, noise=0.0) + 0)   # pure exponential: returns are exact
    assert flat["A"][0] == pytest.approx(math.exp(0.001 * 126) - 1)
    assert flat["A"][1] == pytest.approx(math.exp(0.001 * 252) - 1)
    assert flat["B"][0] == pytest.approx(math.exp(0.001 * 126) - 1)       # same length, ends 21 sessions earlier
    assert flat["sigma"] == pytest.approx(0.0, abs=1e-9) and flat["jump"] is False


def test_variant_b_skips_the_last_month():
    """A rise inside the last 21 sessions moves A, not B."""
    closes = _closes(0.0, noise=0.0)
    closes.iloc[-m.MONTH:] = closes.iloc[-m.MONTH:] * 1.2   # a rise inside the last month only (no one-day jump > guard)
    got = m.inputs(closes)
    assert got["A"][0] == pytest.approx(0.2) and got["B"][0] == pytest.approx(0.0)
    assert got["A"][1] == pytest.approx(0.2) and got["B"][1] == pytest.approx(0.0)


def test_sigma_is_the_sample_sd_of_the_last_252_log_returns_annualised():
    """sigma = stdev(last 252 log returns) x sqrt(252)."""
    closes = _closes(0.0, noise=0.01)
    logs = [math.log(b / a) for a, b in zip(closes.iloc[-253:-1], closes.iloc[-252:])]
    mean = sum(logs) / len(logs)
    expected = math.sqrt(sum((x - mean) ** 2 for x in logs) / (len(logs) - 1)) * math.sqrt(252)
    assert m.inputs(closes)["sigma"] == pytest.approx(expected)


@pytest.mark.parametrize("ratio, jumped", [(1.36, True), (1 / 1.36, True), (1.30, False), (0.80, False)])
def test_jump_guard_is_symmetric_in_log_terms(ratio, jumped):
    """|log move| > ln 1.35 either way is guarded."""
    assert m.inputs(_closes(0.0, noise=0.001, jump_at=100, jump=ratio))["jump"] is jumped


def test_a_jump_outside_the_window_is_ignored():
    """Only the last 273 returns count for the guard."""
    closes = _closes(0.0, n=m.MIN_CLOSES + 10, jump_at=5, jump=2.0)
    assert m.inputs(closes)["jump"] is False


def test_rank_orders_by_volatility_adjusted_momentum_with_symbol_ties():
    """Higher momentum first; equal scores by symbol; sigma 0 unusable."""
    stock_inputs = {s: m.inputs(_closes(g)) for s, g in [("LOW", 0.0), ("MID", 0.001), ("HIGH", 0.002)]}
    stock_inputs["TIE"] = stock_inputs["MID"]
    order = [r["symbol"] for r in m.rank(stock_inputs, "A")]
    assert order == ["HIGH", "MID", "TIE", "LOW"]
    assert m.rank({"Z": stock_inputs["MID"] | {"sigma": 0.0}}, "A") == []


def test_fo_symbols_reads_the_padded_second_column():
    """Header rows skipped, symbols stripped and upper-cased."""
    text = ("UNDERLYING                 ,SYMBOL       ,DEC-26 ,JAN-27\n"
            "Derivatives on Individual Securities,SYMBOL,DEC-26,JAN-27\n"
            "NIFTY 50                   ,NIFTY        ,75     ,75\n"
            "RELIANCE INDUSTRIES LTD    ,reliance     ,500    ,500\n"
            ",\n")
    assert m.fo_symbols(text) == {"NIFTY", "RELIANCE"}


def _universe(n=50, fo_out=("S49",)):
    """n members (growth rises with i); fo_out are not in the F&O list."""
    members = [(f"S{i:02d}", f"NSE_EQ|K{i:02d}") for i in range(n)]
    fo = {s for s, _k in members if s not in fo_out}
    frames = {k: _frame(_closes(0.0001 * i)) for i, (_s, k) in enumerate(members)}
    return members, fo, frames


def test_build_ranks_fo_members_and_reports_f1_overlap():
    """Non-F&O members never ranked; F1 overlap and PASS."""
    members, fo, frames = _universe()
    official = [f"S{i:02d}" for i in range(48, 18, -1)]   # the 30 strongest of the F&O-eligible are S19..S48
    report = m.build(members, fo, CUTOFF, frames.__getitem__, official)
    assert report["status"] == "COMPLETE" and report["fo_eligible"] == 49 and report["ranked"] == 49
    a = report["variant_A"]
    assert a["top"][0] == "S48" and "S49" not in a["top"] + a["next"]
    assert len(a["top"]) == m.TOP and len(a["next"]) == m.SHOWN - m.TOP
    assert a["f1"] == {"overlap": 30, "pass": True, "missed": [], "extra": []}
    assert report["members_sha256"] and report["version"] == m.VERSION


def test_f1_fails_below_24_and_lists_the_misses():
    """23 of 30 fails, 24 passes; misses listed."""
    members, fo, frames = _universe()
    official = [f"S{i:02d}" for i in range(0, 30)]   # the weakest 30: overlap 30 - 19 = 11
    f1 = m.build(members, fo, CUTOFF, frames.__getitem__, official)["variant_A"]["f1"]
    assert f1["pass"] is False and f1["overlap"] == 11 and len(f1["missed"]) == 19
    official = [f"S{i:02d}" for i in range(48, 18, -1)][:23] + ["S00", "S01", "S02", "S03", "S04", "S05", "S06"]
    assert m.build(members, fo, CUTOFF, frames.__getitem__, official)["variant_A"]["f1"]["overlap"] == 23
    official = [f"S{i:02d}" for i in range(48, 18, -1)][:24] + ["S00", "S01", "S02", "S03", "S04", "S05"]
    assert m.build(members, fo, CUTOFF, frames.__getitem__, official)["variant_A"]["f1"]["pass"] is True


def test_bars_after_the_cutoff_are_not_used():
    """A crash after C neither ranks nor jump-guards the stock."""
    members, fo, frames = _universe()
    before = _closes(0.01)                               # the steepest rise up to C
    after = pd.Series(1.0, index=pd.bdate_range(CUTOFF + dt.timedelta(days=1), periods=30))   # a crash after C
    frames["NSE_EQ|K00"] = _frame(pd.concat([before, after]))
    report = m.build(members, fo, CUTOFF, frames.__getitem__)
    assert report["variant_A"]["top"][0] == "S00" and report["jump_guarded"] == []


def test_failures_and_jumps_over_5_percent_make_the_run_incomplete():
    """5% left out is complete; above it counts only."""
    members, fo, frames = _universe(n=100, fo_out=())
    for i in range(5):                                   # 5 of 100 left out: still complete
        frames[f"NSE_EQ|K{i:02d}"] = _frame(_closes(0.0, jump_at=100, jump=1.5))
    report = m.build(members, fo, CUTOFF, frames.__getitem__)
    assert report["status"] == "COMPLETE" and len(report["jump_guarded"]) == 5

    def load(key):
        """One failed history, the rest from the fixture."""
        if key == "NSE_EQ|K99":
            raise RuntimeError("HTTP 500")
        return frames[key]
    report = m.build(members, fo, CUTOFF, load)        # 6 of 100: incomplete, counts only
    assert report["status"] == "INCOMPLETE" and report["failed"] == ["S99"] and "variant_A" not in report


def test_short_history_is_ineligible_not_a_failure_but_too_few_ranked_is_incomplete():
    """Short history is listed, not failed; < 45 ranked -> INCOMPLETE."""
    members, fo, frames = _universe()
    frames["NSE_EQ|K10"] = _frame(_closes(0.001, n=100))
    report = m.build(members, fo, CUTOFF, frames.__getitem__)
    assert report["status"] == "COMPLETE" and report["short_history"] == ["S10"]
    members, fo, frames = _universe()
    few = members[:m.SHOWN]
    assert m.build(few, {s for s, _ in few}, CUTOFF, frames.__getitem__)["status"] == "COMPLETE"
    fewer = members[:m.SHOWN - 1]
    assert m.build(fewer, {s for s, _ in fewer}, CUTOFF, frames.__getitem__)["status"] == "INCOMPLETE"


def test_a_rejected_token_stops_the_run():
    members, fo, _frames = _universe()

    def load(_key):
        """One failed history, the rest from the fixture."""
        raise PermissionError("Upstox rejected the Analytics Token")
    with pytest.raises(PermissionError):
        m.build(members, fo, CUTOFF, load)


def test_main_needs_the_token(monkeypatch, capsys):
    """No token: exit 2 before any request."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert m.main(["--cutoff", "2026-11-30"]) == 2
    assert "UPSTOX_ANALYTICS_TOKEN is not set" in capsys.readouterr().err


def test_workflow_is_manual_read_only_and_loud():
    """Manual, one secret, read-only, no masking of a failed run."""
    assert "workflow_dispatch:" in WORKFLOW and "schedule:" not in WORKFLOW
    assert re.findall(r"secrets\.(\w+)", WORKFLOW) == ["UPSTOX_ANALYTICS_TOKEN"]
    assert "permissions:\n  contents: read" in WORKFLOW and "persist-credentials: false" in WORKFLOW
    assert 'run: python momentum_list.py --cutoff "$CUTOFF" --official-url "$OFFICIAL_URL" --out momentum-list.json' \
        in WORKFLOW
    assert "|| true" not in WORKFLOW and "continue-on-error" not in WORKFLOW
    assert "${{ inputs." not in WORKFLOW.split("run: python momentum_list.py")[1].split("\n")[0]


def test_main_ranks_and_writes_the_report(monkeypatch, tmp_path, capsys):
    """End to end with fakes: NSE lists, F&O list, official list, loader; exit 0 and the file written."""
    import stage2_rule_replay as replay
    members, _fo, frames = _universe(n=50, fo_out=())
    official = [f"S{i:02d}" for i in range(49, 19, -1)]

    def index_members(_client, url, *, minimum, name):
        """The Nifty 200 list, or the official list for F1."""
        return members if url == m.NIFTY200_URL else [(s, f"NSE_EQ|{s}") for s in official]

    class Client:
        """Only the F&O list is fetched directly."""
        def get(self, url, **_kw):
            """The F&O CSV, 50 stocks plus 60 others."""
            assert url == m.FO_LOTS_URL
            rows = "\n".join(f"X,{s},1" for s in [s for s, _k in members] + [f"O{i}" for i in range(60)])
            return type("R", (), {"text": "U,SYMBOL,DEC\n" + rows, "raise_for_status": lambda self: None})()

    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", Client)
    monkeypatch.setattr(replay, "index_members", index_members)
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: frames[key])
    out = tmp_path / "r.json"
    assert m.main(["--cutoff", "2026-11-30", "--official-url", "https://x/y.csv", "--out", str(out)]) == 0
    report = __import__("json").loads(out.read_text())
    assert report["status"] == "COMPLETE" and report["variant_A"]["f1"]["pass"] is True
    assert '"status": "COMPLETE"' in capsys.readouterr().out


def test_main_refuses_a_short_fo_list(monkeypatch):
    """Fewer than 100 F&O symbols: the list looks wrong, so the run stops."""
    import stage2_rule_replay as replay

    class Client:
        """An F&O CSV with one row."""
        def get(self, _url, **_kw):
            """One symbol only."""
            return type("R", (), {"text": "U,SYMBOL\nX,ABC", "raise_for_status": lambda self: None})()

    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", Client)
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: [("A", "NSE_EQ|A")])
    with pytest.raises(RuntimeError, match="F&O list looks wrong"):
        m.main(["--cutoff", "2026-11-30"])


def test_client_is_a_requests_session():
    """The network client is a plain requests session."""
    import requests
    assert isinstance(m._client(), requests.Session)

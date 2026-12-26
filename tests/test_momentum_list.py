"""Tests for momentum_list (PREREG4 v1: claude/PREREG4_2026-12-04_momentum_list.md)."""
import datetime as dt
import json
import math
import re
from pathlib import Path

import pandas as pd
import pytest

import momentum_list as m
import stage2_rule_replay as replay

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "momentum-list.yml").read_text(encoding="utf-8")
CUTOFF = dt.date(2026, 11, 30)
SESSIONS = list(pd.bdate_range(end=pd.Timestamp(CUTOFF), periods=m.MIN_CLOSES + 40))


def _closes(growth, n=m.MIN_CLOSES, noise=0.01, jump_at=None, jump=1.0, end=CUTOFF):
    """n business-day closes ending at `end`: exp(growth x t) with an alternating +-noise (so sigma > 0)."""
    index = pd.bdate_range(end=pd.Timestamp(end), periods=n)
    values = [100 * math.exp(growth * t + noise * (-1) ** t) for t in range(n)]
    if jump_at is not None:
        values = [v * (jump if t >= jump_at else 1.0) for t, v in enumerate(values)]
    return pd.Series(values, index=index)


def _frame(series):
    """A loader frame with a Close column."""
    return pd.DataFrame({"Close": series})


def _universe(n=50, fo_out=("S49",)):
    """n members (growth rises with i); fo_out are not in the F&O list."""
    members = [(f"S{i:02d}", f"NSE_EQ|K{i:02d}") for i in range(n)]
    fo = {s for s, _k in members if s not in fo_out}
    frames = {k: _frame(_closes(0.0001 * i, n=m.MIN_CLOSES + 40)) for i, (_s, k) in enumerate(members)}
    return members, fo, frames


def _build(members, fo, frames_or_load, sessions=SESSIONS):
    """build() with a dict of frames or a loader."""
    load = frames_or_load.__getitem__ if isinstance(frames_or_load, dict) else frames_or_load
    return m.build(members, fo, CUTOFF, load, sessions)


# ---------- the score ----------

def test_normalised_score_follows_the_published_formula():
    """1 + Z above zero, 1 / (1 - Z) below."""
    assert (m.normalised(0.0), m.normalised(1.0), m.normalised(-1.0), m.normalised(-3.0)) == (1.0, 2.0, 0.5, 0.25)


def test_zscores_are_population_and_winsorised_both_ways():
    """Population sd; capped at +3 and -3; all equal -> zeros."""
    values = {f"S{i}": 0.0 for i in range(20)}
    assert m._zscores(values | {"BIG": 100.0})["BIG"] == m.WINSOR
    assert m._zscores(values | {"LOW": -100.0})["LOW"] == -m.WINSOR
    assert m._zscores({"A": 1.0, "B": 1.0}) == {"A": 0.0, "B": 0.0}
    z2 = m._zscores({"A": 1.0, "B": 3.0})
    assert (z2["A"], z2["B"]) == (-1.0, 1.0)   # pstdev = 1


def test_inputs_need_274_closes_and_compute_both_variants():
    """Too short -> None; exact returns on a pure exponential."""
    assert m.inputs(_closes(0.001, n=m.MIN_CLOSES - 1)) is None
    flat = m.inputs(_closes(0.001, noise=0.0))
    assert flat["A"][0] == pytest.approx(math.exp(0.001 * 126) - 1)
    assert flat["A"][1] == pytest.approx(math.exp(0.001 * 252) - 1)
    assert flat["B"][0] == pytest.approx(math.exp(0.001 * 126) - 1)       # same length, ends 21 sessions earlier
    assert flat["sigma"] == pytest.approx(0.0, abs=1e-9) and flat["jump"] is False


def test_variant_b_skips_the_last_month():
    """A rise inside the last 21 sessions moves A, not B."""
    closes = _closes(0.0, noise=0.0)
    closes.iloc[-m.MONTH:] = closes.iloc[-m.MONTH:] * 1.2
    got = m.inputs(closes)
    assert got["A"][0] == pytest.approx(0.2) and got["B"][0] == pytest.approx(0.0)
    assert got["A"][1] == pytest.approx(0.2) and got["B"][1] == pytest.approx(0.0)


def test_sigma_is_the_sample_sd_of_the_last_252_log_returns_annualised():
    """Wild moves in the first 21 returns of the window do not enter sigma; the last 252 do."""
    values = [100 * math.exp(0.01 * (-1) ** t) for t in range(m.MIN_CLOSES)]
    values = [v * (1.25 if t < 21 and t % 2 else 1.0) for t, v in enumerate(values)]
    closes = pd.Series(values, index=pd.bdate_range(end=pd.Timestamp(CUTOFF), periods=m.MIN_CLOSES))
    logs = [math.log(b / a) for a, b in zip(values[-253:-1], values[-252:])]
    mean = sum(logs) / len(logs)
    expected = math.sqrt(sum((x - mean) ** 2 for x in logs) / (len(logs) - 1)) * math.sqrt(252)
    assert m.inputs(closes)["sigma"] == pytest.approx(expected)


@pytest.mark.parametrize("ratio, jumped", [(1.36, True), (1 / 1.36, True), (1.30, False), (0.80, False)])
def test_jump_guard_is_symmetric_in_log_terms(ratio, jumped):
    """|log move| > ln 1.35 either way is guarded."""
    assert m.inputs(_closes(0.0, noise=0.001, jump_at=100, jump=ratio))["jump"] is jumped


def test_jump_guard_covers_exactly_the_273_returns_of_the_window():
    """A jump 260 returns back is guarded; the return just before the window is not."""
    assert m.inputs(_closes(0.0, noise=0.001, jump_at=13, jump=1.5))["jump"] is True
    assert m.inputs(_closes(0.0, noise=0.001, n=m.MIN_CLOSES + 1, jump_at=1, jump=1.5))["jump"] is False


def test_rank_orders_by_volatility_adjusted_momentum_with_symbol_ties():
    """Higher momentum first; equal scores by symbol; sigma 0 unusable."""
    stock_inputs = {s: m.inputs(_closes(g)) for s, g in [("LOW", 0.0), ("MID", 0.001), ("HIGH", 0.002)]}
    stock_inputs["TIE"] = stock_inputs["MID"]
    assert [r["symbol"] for r in m.rank(stock_inputs, "A")] == ["HIGH", "MID", "TIE", "LOW"]
    assert m.rank({"Z": stock_inputs["MID"] | {"sigma": 0.0}}, "A") == []


def test_returns_are_divided_by_sigma_before_ranking():
    """The calmer of two equal risers ranks first (momentum ratio = return / sigma)."""
    stock_inputs = {"CALM": m.inputs(_closes(0.001, noise=0.002)), "WILD": m.inputs(_closes(0.001, noise=0.02)),
                    "FLAT": m.inputs(_closes(0.0, noise=0.002))}
    assert [r["symbol"] for r in m.rank(stock_inputs, "A")][0] == "CALM"


def test_combined_z_is_the_equal_average_of_the_6_and_12_month_z_scores():
    """Z = 0.5 z6 + 0.5 z12."""
    steady, late = _closes(0.001), _closes(0.0)
    late.iloc[-126:] = late.iloc[-126:].to_numpy() * [math.exp(0.003 * t) for t in range(1, 127)]
    stock_inputs = {"STEADY": m.inputs(steady), "LATE": m.inputs(late), "FLAT": m.inputs(_closes(0.0))}
    z6 = m._zscores({s: v["A"][0] / v["sigma"] for s, v in stock_inputs.items()})
    z12 = m._zscores({s: v["A"][1] / v["sigma"] for s, v in stock_inputs.items()})
    rows = {r["symbol"]: r for r in m.rank(stock_inputs, "A")}
    for symbol in stock_inputs:
        assert rows[symbol]["z"] == pytest.approx(0.5 * z6[symbol] + 0.5 * z12[symbol])
    assert z6["LATE"] != z12["LATE"]


def test_fo_symbols_reads_the_padded_second_column():
    """Header rows skipped, symbols stripped and upper-cased."""
    text = ("UNDERLYING                 ,SYMBOL       ,DEC-26 ,JAN-27\n"
            "Derivatives on Individual Securities,SYMBOL,DEC-26,JAN-27\n"
            "NIFTY 50                   ,NIFTY        ,75     ,75\n"
            "RELIANCE INDUSTRIES LTD    ,reliance     ,500    ,500\n"
            ",\n")
    assert m.fo_symbols(text) == {"NIFTY", "RELIANCE"}


# ---------- the run ----------

def test_build_ranks_fo_members_only():
    """Non-F&O members are never ranked; 30 + 15 shown; digests and window recorded."""
    members, fo, frames = _universe()
    report = _build(members, fo, frames)
    assert report["status"] == "COMPLETE" and report["fo_eligible"] == 49 and report["ranked"] == 49
    a = report["variant_A"]
    assert a["top"][0] == "S48" and "S49" not in a["top"] + a["next"] and a["rank"]["S48"] == 1
    assert len(a["top"]) == m.TOP and len(a["next"]) == m.SHOWN - m.TOP
    assert report["members_sha256"] and report["fo_sha256"] and report["version"] == m.VERSION
    assert report["window"] == [SESSIONS[-m.MIN_CLOSES].date().isoformat(), "2026-11-30"]


def test_build_needs_enough_nifty_sessions():
    """Fewer NIFTY sessions than the window: refuse."""
    members, fo, frames = _universe()
    with pytest.raises(ValueError):
        _build(members, fo, frames, sessions=SESSIONS[-m.MIN_CLOSES + 1:])


def test_a_gap_a_stale_feed_or_a_bad_price_is_a_failure_not_a_shift():
    """Every one of the last 274 NIFTY sessions needs a positive close."""
    members, fo, frames = _universe()
    full = frames["NSE_EQ|K05"]["Close"]
    frames["NSE_EQ|K05"] = _frame(full.drop(full.index[-100]))          # one session missing
    frames["NSE_EQ|K06"] = _frame(full.iloc[:-10])                       # data stop 10 sessions before C
    bad = full.copy()
    bad.iloc[-50] = 0.0
    frames["NSE_EQ|K07"] = _frame(bad)
    frames["NSE_EQ|K08"] = _frame(pd.Series(100.0, index=full.index))
    report = _build(members, fo, frames)
    assert report["failed"] == {"S05": "missing 1 of the last 274 sessions", "S06": "missing 10 of the last 274 sessions",
                                "S07": "non-positive close", "S08": "zero volatility"}
    assert report["status"] == "INCOMPLETE"                              # 4 of 49 > 5%


def test_bars_after_the_cutoff_are_not_used():
    """A crash after C neither ranks nor jump-guards the stock."""
    members, fo, frames = _universe()
    before = _closes(0.01, n=m.MIN_CLOSES + 40)
    after = pd.Series(1.0, index=pd.bdate_range(CUTOFF + dt.timedelta(days=1), periods=30))
    frames["NSE_EQ|K00"] = _frame(pd.concat([before, after]))
    report = _build(members, fo, frames)
    assert report["variant_A"]["top"][0] == "S00" and report["jump_guarded"] == []


def test_failures_and_jumps_over_5_percent_make_the_run_incomplete():
    """5% left out is complete; above it counts only."""
    members, fo, frames = _universe(n=100, fo_out=())
    for i in range(5):
        frames[f"NSE_EQ|K{i:02d}"] = _frame(_closes(0.0, n=m.MIN_CLOSES + 40, jump_at=100, jump=1.5))
    report = _build(members, fo, frames)
    assert report["status"] == "COMPLETE" and len(report["jump_guarded"]) == 5

    def load(key):
        """One failed history, the rest from the fixture."""
        if key == "NSE_EQ|K99":
            raise RuntimeError("HTTP 500")
        return frames[key]
    report = _build(members, fo, load)
    assert report["status"] == "INCOMPLETE" and report["failed"] == {"S99": "load: RuntimeError"}
    assert "variant_A" not in report


def test_short_history_is_ineligible_but_too_few_ranked_is_incomplete():
    """A history starting inside the window is short (not failed); < 45 ranked -> INCOMPLETE."""
    members, fo, frames = _universe()
    frames["NSE_EQ|K10"] = _frame(_closes(0.001, n=100))
    report = _build(members, fo, frames)
    assert report["status"] == "COMPLETE" and report["short_history"] == ["S10"] and report["failed"] == {}
    members, fo, frames = _universe()
    few = members[:m.SHOWN]
    assert _build(few, {s for s, _ in few}, frames)["status"] == "COMPLETE"
    fewer = members[:m.SHOWN - 1]
    assert _build(fewer, {s for s, _ in fewer}, frames)["status"] == "INCOMPLETE"


def test_a_rejected_token_stops_the_run():
    """PermissionError is never counted as one failed stock."""
    members, fo, _frames = _universe()

    def load(_key):
        """The token is rejected."""
        raise PermissionError("Upstox rejected the Analytics Token")
    with pytest.raises(PermissionError):
        _build(members, fo, load)


# ---------- F1 ----------

def test_official_list_must_hold_exactly_30_distinct_symbols():
    """The Nifty 200 list or a 50-stock index is the wrong list, not a pass."""
    rows = [(f"S{i:02d}", "k") for i in range(30)]
    assert m.official_symbols(rows) == sorted(s for s, _ in rows)
    for wrong in (rows[:29], rows + [("X", "k")], rows[:29] + [rows[0]]):
        with pytest.raises(ValueError):
            m.official_symbols(wrong)


def test_f1_passes_at_24_fails_at_23_and_explains_each_miss():
    """Overlap >= 24 passes; each miss carries our rank or why it was not ranked."""
    members, fo, frames = _universe()
    frames["NSE_EQ|K03"] = _frame(_closes(0.0, n=100))                    # short history
    strong = [f"S{i:02d}" for i in range(48, 18, -1)]
    report = _build(members, fo, frames)
    m.fidelity(report, strong, "u")
    assert report["variant_A"]["f1"] == {"overlap": 30, "pass": True, "missed": {}, "extra": []}
    assert report["official"]["url"] == "u" and report["official"]["symbols_sha256"]
    official = strong[:23] + ["S00", "S01", "S02", "S03", "S49", "ZZZ", "S04"]
    m.fidelity(report, official, "u")
    f1 = report["variant_A"]["f1"]
    assert (f1["overlap"], f1["pass"]) == (23, False)
    assert f1["missed"] == {"S00": 48, "S01": 47, "S02": 46, "S03": "short history", "S04": 45,
                            "S49": "not in the F&O list", "ZZZ": "not in the Nifty 200 list"}
    m.fidelity(report, strong[:24] + ["S00", "S01", "S02", "S04", "S05", "S06"], "u")
    assert report["variant_A"]["f1"]["pass"] is True and report["variant_B"]["f1"]["overlap"] >= 0


# ---------- the CLI: rank ----------

def _fake_network(monkeypatch, members, frames, official_rows, *, today=dt.date(2027, 1, 5), fo_extra=60,
                  nifty=None):
    """NSE lists, the F&O CSV, NIFTY's sessions and the loader, all faked; today fixed."""
    nifty = nifty if nifty is not None else _frame(pd.Series(1.0, index=SESSIONS))

    def index_members(_client, url, *, minimum, name):
        """The Nifty 200 list, or the official list for F1."""
        return members if url == m.NIFTY200_URL else official_rows

    class Client:
        """Only the F&O list is fetched directly."""
        def get(self, url, **_kw):
            """The F&O CSV."""
            assert url == m.FO_LOTS_URL
            rows = "\n".join(f"X,{s},1" for s in [s for s, _k in members] + [f"O{i}" for i in range(fo_extra)])
            return type("R", (), {"text": "U,SYMBOL,DEC\n" + rows, "raise_for_status": lambda self: None})()

    def load_bars(_c, _t, key, *, today, days):
        """NIFTY's sessions or a stock's frame."""
        return nifty if key == replay.NIFTY_KEY else frames[key]

    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", Client)
    monkeypatch.setattr(m, "_today", lambda: today)
    monkeypatch.setattr(replay, "index_members", index_members)
    monkeypatch.setattr(replay, "load_bars", load_bars)


def _rank_report(monkeypatch, tmp_path, n=50):
    """A frozen rank report for C = 30 Nov 2026 written by main (rank mode), and the fixture behind it."""
    members, _fo, frames = _universe(n=n, fo_out=())
    _fake_network(monkeypatch, members, frames, [(f"S{i:02d}", "k") for i in range(n - 1, n - 31, -1)])
    path = tmp_path / "2026-11-30.json"
    assert m.main(["--cutoff", "2026-11-30", "--out", str(path)]) == 0
    _previous_review(tmp_path, [f"P{i:02d}" for i in range(30)])
    return path, members, frames


def _previous_review(folder, symbols):
    """The previous review's frozen report next to it, with the list NSE published for it (v1.3 switch check)."""
    (folder / "2026-05-31.json").write_text(json.dumps({"cutoff": "2026-05-31", "official": {"symbols": symbols}}))


def test_rank_writes_a_report_to_freeze_with_the_lists_it_used(monkeypatch, tmp_path, capsys):
    """rank: exit 0, the members list kept for F2, the window ends on C, the list date recorded."""
    path, members, _frames = _rank_report(monkeypatch, tmp_path)
    report = json.loads(path.read_text())
    assert report["status"] == "COMPLETE" and report["window"][1] == "2026-11-30"
    assert report["members_list"] == [list(p) for p in sorted(members)] and report["lists_downloaded"] == "2027-01-05"
    assert '"status": "COMPLETE"' in capsys.readouterr().out


def test_rank_defaults_to_the_last_day_of_the_previous_month(monkeypatch, capsys):
    """On 1 Dec the cut-off is 30 Nov."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [], today=dt.date(2026, 12, 1))
    assert m.main([]) == 0 and json.loads(capsys.readouterr().out)["cutoff"] == "2026-11-30"
    assert m._previous_month_end(dt.date(2027, 3, 1)) == dt.date(2027, 2, 28)


def test_rank_refuses_a_future_cutoff_and_allows_today(monkeypatch, capsys):
    """C > today: exit 2 before any request; C == today runs."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [], today=CUTOFF)
    assert m.main(["--cutoff", "2026-12-01"]) == 2 and "in the future" in capsys.readouterr().err
    assert m.main(["--cutoff", "2026-11-30"]) == 0


@pytest.mark.parametrize("gap_days, refused", [(7, False), (8, True)])
def test_nifty_bars_may_end_up_to_7_days_before_the_cutoff(monkeypatch, gap_days, refused):
    """Last NIFTY bar C - 7 is accepted, C - 8 refused (C = Thu 26 Nov: both are weekdays)."""
    members, _fo, frames = _universe(n=50, fo_out=())
    cutoff = dt.date(2026, 11, 26)
    last = pd.Timestamp(cutoff - dt.timedelta(days=gap_days))
    nifty = _frame(pd.Series(1.0, index=pd.bdate_range(end=last, periods=m.MIN_CLOSES + 5)))
    shifted = {k: _frame(_closes(0.0001 * i, n=m.MIN_CLOSES + 5, end=last.date())) for i, k in enumerate(frames)}
    _fake_network(monkeypatch, members, shifted, [], nifty=nifty)
    if refused:
        with pytest.raises(RuntimeError, match="NIFTY bars end"):
            m.main(["--cutoff", cutoff.isoformat()])
    else:
        assert m.main(["--cutoff", cutoff.isoformat()]) == 0


def test_rank_refuses_a_short_fo_list(monkeypatch):
    """Fewer than 100 F&O symbols: the list looks wrong."""
    members, _fo, frames = _universe(n=20, fo_out=())
    _fake_network(monkeypatch, members, frames, [], fo_extra=0)
    with pytest.raises(RuntimeError, match="F&O list looks wrong"):
        m.main(["--cutoff", "2026-11-30"])


def test_rank_exits_1_on_an_incomplete_run(monkeypatch):
    """INCOMPLETE (every history fails) is a failed run, not a quiet success."""
    members, _fo, _frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, {}, [])
    nifty = _frame(pd.Series(1.0, index=SESSIONS))

    def load_bars(_c, _t, key, *, today, days):
        """NIFTY loads; every stock fails."""
        if key == replay.NIFTY_KEY:
            return nifty
        raise RuntimeError("HTTP 500")
    monkeypatch.setattr(replay, "load_bars", load_bars)
    assert m.main(["--cutoff", "2026-11-30"]) == 1


def test_rank_and_f2_need_the_token(monkeypatch, capsys):
    """No token: exit 2 before any request."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    monkeypatch.setattr(m, "_client", lambda: pytest.fail("no request may be made"))
    assert m.main(["--cutoff", "2026-11-30"]) == 2
    assert m.main(["--mode", "f2", "--report", "x.json"]) == 2
    assert "UPSTOX_ANALYTICS_TOKEN is not set" in capsys.readouterr().err


# ---------- the CLI: f1 on a frozen report ----------

def test_f1_on_the_frozen_report_inside_its_dates(monkeypatch, tmp_path, capsys):
    """f1 reads the frozen file (no ranking again) and adds the F1 result."""
    path, members, frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(replay, "load_bars", lambda *_a, **_k: pytest.fail("f1 must not load prices"))
    for today in (dt.date(2026, 12, 31), dt.date(2027, 5, 31)):
        monkeypatch.setattr(m, "_today", lambda today=today: today)
        out = tmp_path / "f1.json"
        assert m.main(["--mode", "f1", "--report", str(path), "--official-url", "u", "--out", str(out)]) == 0
        report = json.loads(out.read_text())
        assert report["variant_A"]["f1"]["pass"] is True and report["f1_run"] == today.isoformat()
        assert report["official"]["url"] == "u"


def test_a_first_file_based_f1_needs_nse_file_to_have_switched(monkeypatch, tmp_path, capsys):
    """v1.3: without an earlier result, the file must differ from the previous review's official list; with no
    such list on record, F1 must come from the announcement. Refused = exit 2, nothing written."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    in_file = [(f"S{i:02d}", "k") for i in range(49, 19, -1)]
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: in_file)
    out = tmp_path / "f1.json"
    _previous_review(tmp_path, sorted(s for s, _k in in_file))
    capsys.readouterr()
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 2
    assert "still holds the previous review's list" in capsys.readouterr().err and not out.exists()
    (tmp_path / "2026-05-31.json").unlink()
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 2
    assert "no list of the previous review (2026-05-31) on record" in capsys.readouterr().err and not out.exists()
    for broken in ("{", json.dumps({"cutoff": "2026-05-31"}), json.dumps({"official": None})):
        (tmp_path / "2026-05-31.json").write_text(broken)
        assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 2 and not out.exists()
    _previous_review(tmp_path, sorted(s for s, _k in in_file)[1:] + ["Z"])
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["official"]["basis"] == "constituents"
    out.unlink()
    (tmp_path / "2026-05-31.json").unlink()                  # no record: refused until C + 45, then taken as switched
    for today, code in ((dt.date(2027, 1, 13), 2), (dt.date(2027, 1, 14), 0)):
        monkeypatch.setattr(m, "_today", lambda today=today: today)
        assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == code
        assert out.exists() is (code == 0)
    _previous_review(tmp_path, sorted(s for s, _k in in_file))   # NSE changed nothing: accepted from C + 45 too
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 0
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 13))
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 2
    assert "taken as switched from 2027-01-14" in capsys.readouterr().err
    assert m.previous_cutoff(dt.date(2026, 11, 30)) == dt.date(2026, 5, 31)
    assert m.previous_cutoff(dt.date(2027, 5, 31)) == dt.date(2026, 11, 30)


@pytest.mark.parametrize("today", [dt.date(2026, 12, 30), dt.date(2027, 6, 1)])
def test_f1_is_refused_outside_its_dates(monkeypatch, tmp_path, capsys, today):
    """Before C + 31 the old list is in force; from C + 183 the next review's may be."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: today)
    assert m.main(["--mode", "f1", "--report", str(path), "--official-url", "u"]) == 2
    assert "from 2026-12-31 until before 2027-06-01" in capsys.readouterr().err


def test_f1_needs_its_inputs_and_a_complete_report(monkeypatch, tmp_path, capsys):
    """Missing --report / --official-url, or an INCOMPLETE frozen report: exit 2."""
    assert m.main(["--mode", "f1", "--official-url", "u"]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"cutoff": "2026-11-30", "status": "INCOMPLETE"}))
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 5))
    assert m.main(["--mode", "f1", "--report", str(bad), "--official-url", "u"]) == 2
    assert "not COMPLETE" in capsys.readouterr().err


def test_f1_with_a_wrong_official_list_prints_the_ranking_and_exits_1(monkeypatch, tmp_path, capsys):
    """50 official rows: f1_error, exit 1, the frozen ranking still printed."""
    path, members, frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: members)
    capsys.readouterr()
    assert m.main(["--mode", "f1", "--report", str(path), "--official-url", "u"]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert "ValueError" in printed["f1_error"] and printed["variant_A"]["top"]


# ---------- F1 from NSE's announcement (PREREG4 v1.2) ----------

ANNOUNCEMENT = "https://www.niftyindices.com/Press_Release/ind_prs11122026.pdf"


def test_announced_symbols_applies_the_press_release_and_refuses_bad_transcriptions():
    """In force - exclusions + inclusions; a switched file, a wrong count or a repeat is refused."""
    current = [f"S{i:02d}" for i in range(30)]
    universe = set(current) | {"X1", "X2"}
    assert m.announced_symbols(current, ["S00", "S01"], ["X1", "X2"], universe) == sorted(current[2:] + ["X1", "X2"])
    with pytest.raises(ValueError):          # the result is held to exactly 30 too, whatever was in force
        m.announced_symbols(current[:29], ["S00"], ["X1"], universe)
    assert m.MOMENTUM_URL == "https://nsearchives.nseindia.com/content/indices/ind_nifty200Momentum30_list.csv"
    for excluded, included, why in ((["ZZ"], ["X1"], "not in the list in force (switched already?): ZZ"),
                                    (["S00"], ["S05"], "inclusions already in the list in force: S05"),
                                    (["S00", "S01"], ["X1"], "2 exclusions but 1 inclusions"),
                                    (["S00", "S00"], ["X1", "X2"], "a symbol is listed twice"),
                                    (["S00"], ["X1", "X1"], "a symbol is listed twice"),
                                    (["S00"], ["X9"], "not in the rank run's Nifty 200 list (typo?): X9"),
                                    ([], [], "no exclusions: an announcement of this review changes the list")):
        with pytest.raises(ValueError, match=re.escape(why)):
            m.announced_symbols(current, excluded, included, universe)


def _announce(path, out, excluded="S20,S21", included="S00,S01"):
    """argv for an announcement-based f1 run."""
    return ["--mode", "f1", "--report", str(path), "--out", str(out), "--announcement-url", ANNOUNCEMENT,
            "--excluded", excluded, "--included", included]


def test_f1_from_the_announcement_any_day_after_the_cutoff(monkeypatch, tmp_path):
    """C + 1 .. C + 182: the file in force (nsearchives by default) with the press release applied; both recorded."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    urls = []
    rows = [(f"S{i:02d}", "k") for i in range(49, 19, -1)]
    monkeypatch.setattr(replay, "index_members", lambda _c, url, **_k: urls.append(url) or rows)
    for today in (dt.date(2026, 12, 1), dt.date(2026, 12, 11), dt.date(2027, 5, 31)):
        monkeypatch.setattr(m, "_today", lambda today=today: today)
        out = tmp_path / "f1.json"
        assert m.main(_announce(path, out)) == 0
        report = json.loads(out.read_text())
        assert report["variant_A"]["f1"] == {"overlap": 28, "pass": True, "missed": {"S00": 50, "S01": 49},
                                             "extra": ["S20", "S21"]}
        assert report["official"] | {"symbols_sha256": None} == {
            "url": ANNOUNCEMENT, "symbols_sha256": None, "basis": "announcement", "constituents_url": m.MOMENTUM_URL,
            "excluded": ["S20", "S21"], "included": ["S00", "S01"],
            "symbols": sorted([f"S{i:02d}" for i in range(22, 50)] + ["S00", "S01"])}
        assert report["f1_run"] == today.isoformat() and "f1_confirmed" not in report
    assert set(urls) == {m.MOMENTUM_URL}
    first = json.loads(out.read_text())
    assert m.main(_announce(path=out, out=tmp_path / "no.json", excluded="S20", included="S00")) == 2
    assert not (tmp_path / "no.json").exists()     # a corrected transcription needs --replace
    assert m.main(_announce(path=out, out=out, excluded="S20", included="S00") + ["--replace"]) == 0
    report = json.loads(out.read_text())
    assert "f1_confirmed" not in report and report["official"]["excluded"] == ["S20"]
    assert report["variant_A"]["f1"]["overlap"] == 29 and report["f1_run"] == "2027-05-31"
    assert report["f1_history"] == [{"official": first["official"], "f1_run": "2027-05-31",
                                     "f1": {v: first[v]["f1"] for v in ("variant_A", "variant_B")}}]
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 6, 1) - dt.timedelta(days=2))
    assert m.main(_announce(path=out, out=out, excluded="S20", included="S00")) == 0   # the same list again
    again = json.loads(out.read_text())
    assert again["f1_run"] == "2027-05-31" and again["f1_rechecked"] == ["2027-05-30"]
    assert again["variant_A"] == report["variant_A"] and len(again["f1_history"]) == 1


@pytest.mark.parametrize("today", [dt.date(2026, 11, 30), dt.date(2027, 6, 1)])
def test_f1_from_the_announcement_is_refused_on_the_cutoff_and_from_c_plus_183(monkeypatch, tmp_path, capsys,
                                                                                 today):
    """The announcement of THIS review comes after C; from C + 183 the next review's may be out."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: today)
    assert m.main(_announce(path, tmp_path / "f1.json")) == 2
    assert "announcement only from 2026-12-01 until before 2027-06-01" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [["--excluded", "S20"], ["--announcement-url", "http://x/y"],
                                   ["--included", "S00", "--announcement-url", ""],
                                   ["--announcement-url", ANNOUNCEMENT],
                                   ["--announcement-url", ANNOUNCEMENT, "--excluded", "S20"],
                                   ["--announcement-url", ANNOUNCEMENT, "--included", "S00"]])
def test_f1_from_the_announcement_needs_an_https_press_release(monkeypatch, tmp_path, capsys, extra):
    """Symbols without a press release, a plain-http one, or a press release without both symbol lists (it would
    score the list still in force): refused before any request."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_client", lambda: pytest.fail("no request may be made"))
    assert m.main(["--mode", "f1", "--report", str(path), *extra]) == 2
    assert "https --announcement-url" in capsys.readouterr().err


@pytest.mark.parametrize("excluded, included, why", [("S20,S99", "S00,S01", "switched already?): S99"),
                                                     ("S20", "S00X", "Nifty 200 list (typo?): S00X"),
                                                     (",", ",", "no exclusions"),
                                                     ("S20", "S00,S01", "1 exclusions but 2 inclusions"),
                                                     ("s20", "S00", "not NSE symbols: s20"),
                                                     ("S20;X", "S00", "not NSE symbols: S20;X")])
def test_f1_from_a_wrong_transcription_prints_the_ranking_and_exits_1(monkeypatch, tmp_path, capsys, excluded,
                                                                      included, why):
    """A transcription that does not fit the file in force: f1_error, no F1 result, exit 1."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 11))
    out = tmp_path / "f1.json"
    assert m.main(_announce(path, out, excluded, included)) == 1
    report = json.loads(out.read_text())
    assert why in report["f1_error"] and "f1" not in report["variant_A"] and "f1_run" not in report


def test_the_constituent_file_confirms_an_announcement_or_replaces_it(monkeypatch, tmp_path):
    """From C + 31: the same 30 symbols keep the announcement's result and date; a different list replaces it,
    and the announcement's record is kept beside it. As for the first review, no previous review's list is on
    record: the v1.3 switch check applies only to a first F1, so this path is the way the first review is checked."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    (tmp_path / "2026-05-31.json").unlink()
    announced = tmp_path / "announced.json"
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 11))
    assert m.main(_announce(path, announced)) == 0
    first = json.loads(announced.read_text())
    switched = [(f"S{i:02d}", "k") for i in range(49, 21, -1)] + [("S00", "k"), ("S01", "k")]
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: switched)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    out = tmp_path / "confirmed.json"
    assert m.main(["--mode", "f1", "--report", str(announced), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["f1_confirmed"] == {"run": "2026-12-31", "url": m.MOMENTUM_URL, "same_list": True}
    assert {k: report[k] for k in ("official", "f1_run", "variant_A")} == {
        k: first[k] for k in ("official", "f1_run", "variant_A")}
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: switched[:29] + [("S02", "k")])
    assert m.main(["--mode", "f1", "--report", str(announced), "--out", str(out), "--official-url", "u"]) == 0
    report = json.loads(out.read_text())
    assert report["f1_confirmed"]["same_list"] is False and report["f1_confirmed"]["url"] == "u"
    assert report["f1_confirmed"]["replaced"] == {"official": first["official"], "f1_run": "2026-12-11",
                                                  "f1": {v: first[v]["f1"] for v in ("variant_A", "variant_B")}}
    assert report["official"]["basis"] == "constituents" and report["official"]["url"] == "u"
    assert report["f1_run"] == "2026-12-31" and report["variant_A"]["f1"]["missed"] == {"S00": 50, "S02": 48}
    before = [(f"S{i:02d}", "k") for i in range(49, 19, -1)]      # the file has not switched yet
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: before)
    late = tmp_path / "late.json"
    assert m.main(["--mode", "f1", "--report", str(announced), "--out", str(late)]) == 2 and not late.exists()


def test_an_announcement_record_without_an_f1_result_is_never_confirmed(monkeypatch, tmp_path):
    """A report that says "announcement" but holds no F1 result (edited by hand) gets a fresh file-based F1."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 11))
    announced = tmp_path / "announced.json"
    assert m.main(_announce(path, announced)) == 0
    edited = json.loads(announced.read_text())
    del edited["variant_A"]["f1"]
    announced.write_text(json.dumps(edited))
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: [(f"S{i:02d}", "k") for i in range(49, 21, -1)]
                        + [("S00", "k"), ("S01", "k")])
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    out = tmp_path / "f1.json"
    assert m.main(["--mode", "f1", "--report", str(announced), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert "f1_confirmed" not in report and report["variant_A"]["f1"]["overlap"] == 28
    assert report["official"]["basis"] == "constituents" and report["f1_run"] == "2026-12-31"


def test_a_file_based_f1_rerun_never_moves_the_recorded_result(monkeypatch, tmp_path, capsys):
    """v1.1's path: no f1_confirmed, basis constituents, default URL nsearchives. A rerun with the same list keeps
    the result and its day (logged in f1_rechecked); a different list is refused without --replace."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    urls = []
    rows = [(f"S{i:02d}", "k") for i in range(49, 19, -1)]
    monkeypatch.setattr(replay, "index_members", lambda _c, url, **_k: urls.append(url) or rows)
    out = tmp_path / "f1.json"
    for today in (dt.date(2026, 12, 31), dt.date(2027, 1, 20)):
        monkeypatch.setattr(m, "_today", lambda today=today: today)
        assert m.main(["--mode", "f1", "--report", str(out if out.exists() else path), "--out", str(out)]) == 0
        report = json.loads(out.read_text())
        assert report["official"]["basis"] == "constituents" and "f1_confirmed" not in report
        assert report["f1_run"] == "2026-12-31"
    assert report["f1_rechecked"] == ["2027-01-20"] and urls == [m.MOMENTUM_URL] * 2
    rows[0] = ("S00", "k")
    capsys.readouterr()
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(tmp_path / "x.json")]) == 2
    assert "--replace" in capsys.readouterr().err and not (tmp_path / "x.json").exists()
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out), "--replace"]) == 0
    replaced = json.loads(out.read_text())
    assert replaced["f1_run"] == "2027-01-20" and replaced["f1_history"][0]["f1_run"] == "2026-12-31"
    assert replaced["variant_A"]["f1"]["overlap"] == 29 and "f1_rechecked" not in replaced
    assert replaced["f1_history"][0]["f1_rechecked"] == ["2027-01-20"]   # moved with the result it described


def test_a_confirmed_announcement_is_never_replaced_quietly(monkeypatch, tmp_path, capsys):
    """Only the first file-based run confirms; later runs follow the rerun rule (same list stands, a different one
    needs --replace, the confirmation then kept in f1_history)."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 11))
    out = tmp_path / "f1.json"
    assert m.main(_announce(path, out)) == 0
    switched = [(f"S{i:02d}", "k") for i in range(49, 21, -1)] + [("S00", "k"), ("S01", "k")]
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: switched)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out)]) == 0
    confirmed = json.loads(out.read_text())
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 3, 15))
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out)]) == 0      # the same list again
    again = json.loads(out.read_text())
    assert again["f1_confirmed"] == confirmed["f1_confirmed"] and again["f1_rechecked"] == ["2027-03-15"]
    assert again["f1_run"] == "2026-12-11"
    changed = switched[:29] + [("S02", "k")]                    # e.g. an ad-hoc replacement in March
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: changed)
    capsys.readouterr()
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(tmp_path / "x.json")]) == 2
    assert "--replace" in capsys.readouterr().err and not (tmp_path / "x.json").exists()
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out), "--replace"]) == 0
    replaced = json.loads(out.read_text())
    assert replaced["f1_run"] == "2027-03-15" and replaced["official"]["basis"] == "constituents"
    assert "f1_confirmed" not in replaced and "f1_rechecked" not in replaced
    assert replaced["f1_history"] == [{"official": confirmed["official"], "f1_run": "2026-12-11",
                                       "f1": {v: confirmed[v]["f1"] for v in ("variant_A", "variant_B")},
                                       "f1_confirmed": confirmed["f1_confirmed"], "f1_rechecked": ["2027-03-15"]}]


def test_a_failed_rerun_leaves_a_recorded_result_untouched(monkeypatch, tmp_path, capsys):
    """NSE's file unreachable, or an announcement after the file switched: exit 1, nothing written."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    out = tmp_path / "f1.json"
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 0
    recorded = out.read_text()

    def broken(*_a, **_k):
        """NSE's file is unreachable."""
        raise RuntimeError("HTTP 503")
    monkeypatch.setattr(replay, "index_members", broken)
    capsys.readouterr()
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out)]) == 1
    assert "the recorded result is unchanged: RuntimeError: HTTP 503" in capsys.readouterr().err
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: [(f"S{i:02d}", "k") for i in range(49, 19, -1)])
    assert m.main(_announce(out, out, excluded="S00", included="S01")) == 1      # S00 not in the file in force
    assert out.read_text() == recorded


def test_a_successful_f1_clears_an_earlier_error(monkeypatch, tmp_path):
    """f1_error from a failed attempt does not survive the run that succeeds."""
    path, _members, _frames = _rank_report(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    rows = [(f"S{i:02d}", "k") for i in range(49, 19, -1)]

    def broken(*_a, **_k):
        """NSE's file is unreachable."""
        raise RuntimeError("HTTP 503")
    monkeypatch.setattr(replay, "index_members", broken)
    out = tmp_path / "f1.json"
    assert m.main(["--mode", "f1", "--report", str(path), "--out", str(out)]) == 1
    assert "HTTP 503" in json.loads(out.read_text())["f1_error"]
    monkeypatch.setattr(replay, "index_members", lambda *_a, **_k: rows)
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out)]) == 0
    assert "f1_error" not in json.loads(out.read_text())
    out.write_text(json.dumps(json.loads(out.read_text()) | {"f1_error": "old"}))
    assert m.main(["--mode", "f1", "--report", str(out), "--out", str(out)]) == 0   # a recheck clears it too
    assert "f1_error" not in json.loads(out.read_text())


# ---------- F2 ----------

def _month_frames(members, start, *, drift=0.01, missing=(), stop=()):
    """Closes from Oct to Dec 2026: flat before `start`, then each stock i rises by drift x (i + 1) to 31 Dec."""
    days = pd.bdate_range("2026-10-01", "2026-12-31")
    start = pd.Timestamp(start)
    frames = {}
    for i, (s, k) in enumerate(members):
        values = pd.Series([100.0 if d <= start else 100.0 * (1 + drift * (i + 1)) for d in days], index=days)
        if s in missing:
            values = values.drop(start)
        if s in stop:
            values = values[values.index <= pd.Timestamp("2026-12-15")]
        frames[k] = _frame(values)
    frames[m.NIFTY200_KEY] = _frame(pd.Series([100.0 if d <= start else 105.0 for d in days], index=days))
    frames[m.MOMENTUM_INDEX_KEY] = _frame(pd.Series([100.0 if d <= start else 110.0 for d in days], index=days))
    return frames, list(days)


def _report_for(members, top):
    """A minimal frozen report: members and a variant A top list."""
    return {"cutoff": "2026-11-30", "members_list": [list(p) for p in members], "variant_A": {"top": top}}


def test_month_record_is_equal_weight_minus_nifty200_from_the_last_session_before_the_month():
    """Start = last session of November, end = last of December; official index reported beside it."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert (record["start_session"], record["end_session"], record["status"]) == ("2026-11-30", "2026-12-31", "COMPLETE")
    expected = sum(0.01 * (i + 1) for i in range(30)) / 30
    assert record["list_return"] == pytest.approx(expected) and record["nifty200_return"] == pytest.approx(0.05)
    assert record["difference"] == pytest.approx(expected - 0.05)
    assert record["minus_official_index"] == pytest.approx(expected - 0.10)
    assert record["list_sha256"] == m._digest([s for s, _ in members])


def test_month_record_counts_a_stopped_stock_from_its_last_close_and_fails_a_missing_start():
    """Stopped trading mid-month: its last close counts. No close on the start session: INCOMPLETE."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30), stop=("S05",))
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert record["returns"]["S05"] == pytest.approx(0.06) and record["status"] == "COMPLETE"
    frames, days = _month_frames(members, dt.date(2026, 11, 30), missing=("S07",))
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert record["status"] == "INCOMPLETE" and record["failed"] == ["S07"] and "list_return" not in record


def test_month_record_needs_30_names_a_benchmark_and_sessions_around_the_month():
    """A short list is INCOMPLETE; no Nifty 200 start close or no session in the month is an error."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))
    assert m.month_record(_report_for(members, [s for s, _ in members][:29]), "2026-12", frames.__getitem__,
                          days)["status"] == "INCOMPLETE"
    broken = dict(frames)
    broken[m.NIFTY200_KEY] = _frame(frames[m.NIFTY200_KEY]["Close"].drop(pd.Timestamp("2026-11-30")))
    with pytest.raises(RuntimeError, match="Nifty 200"):
        m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", broken.__getitem__, days)
    with pytest.raises(ValueError):
        m.month_record(_report_for(members, [s for s, _ in members]), "2027-01", frames.__getitem__, days)


def test_month_record_needs_the_indexes_on_the_end_session_too():
    """Nifty 200 ending a session early would compare different spans: an error (rerun later), never COMPLETE.
    The official index (context) without its end close is left out; a stock keeps its last-close rule."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))
    end = pd.Timestamp("2026-12-31")
    short = dict(frames)
    short[m.NIFTY200_KEY] = _frame(frames[m.NIFTY200_KEY]["Close"].drop(end))
    with pytest.raises(RuntimeError, match="start or end session"):
        m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", short.__getitem__, days)
    short = dict(frames)
    short[m.MOMENTUM_INDEX_KEY] = _frame(frames[m.MOMENTUM_INDEX_KEY]["Close"].drop(end))
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", short.__getitem__, days)
    assert record["status"] == "COMPLETE" and record["official_index_return"] is None
    assert record["nifty200_return"] == pytest.approx(0.05)


def test_month_record_without_the_official_index_still_stands():
    """The official index is context: missing, the record is still COMPLETE."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))

    def load(key):
        """The official index fails to load."""
        if key == m.MOMENTUM_INDEX_KEY:
            raise RuntimeError("HTTP 400")
        return frames[key]
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", load, days)
    assert record["status"] == "COMPLETE" and record["official_index_return"] is None


@pytest.mark.parametrize("month, review", [("2026-12", "2026-05-31"), ("2027-01", "2026-11-30"),
                                           ("2027-06", "2026-11-30"), ("2027-07", "2027-05-31")])
def test_review_in_force_is_the_latest_cutoff_31_days_before_the_month(month, review):
    """31 May + 31 = 1 Jul; 30 Nov + 31 = 31 Dec."""
    assert m.review_in_force(month).isoformat() == review


def _saved(folder, cutoff, f1=None):
    """Write a frozen report for `cutoff` (with an F1 result when given)."""
    report = {"cutoff": cutoff, "variant_A": {"top": []} | ({"f1": {"pass": f1}} if f1 is not None else {})}
    (folder / f"{cutoff}.json").write_text(json.dumps(report))


def test_only_the_review_in_force_counts_never_an_older_list(tmp_path):
    """Missing or un-run newer review: exit 1 (commit it); failed F1: withdrawn (0); nothing frozen yet: 0."""
    assert m.current_list([], "2026-12")[2] == 0                                       # before the first review
    assert m.current_list([], "2027-01")[2] == 1                                       # first review not committed
    _saved(tmp_path, "2026-05-31", True)
    reports = m.frozen_reports(str(tmp_path))
    assert [r["cutoff"] for r in reports] == ["2026-05-31"]
    assert m.current_list(reports, "2026-12")[0]["cutoff"] == "2026-05-31"
    report, reason, code = m.current_list(reports, "2027-01")                          # Nov review not committed
    assert report is None and code == 1 and "2026-11-30 review is missing" in reason
    _saved(tmp_path, "2026-11-30")
    assert m.current_list(m.frozen_reports(str(tmp_path)), "2027-01")[2] == 1           # F1 not run yet
    _saved(tmp_path, "2026-11-30", False)
    report, reason, code = m.current_list(m.frozen_reports(str(tmp_path)), "2027-03")
    assert report is None and code == 0 and "withdrawn" in reason
    _saved(tmp_path, "2026-11-30", True)
    assert m.current_list(m.frozen_reports(str(tmp_path)), "2027-03")[0]["cutoff"] == "2026-11-30"
    assert m.frozen_reports(str(tmp_path / "none")) == []


def test_a_mislabelled_frozen_report_is_refused(tmp_path):
    """The file name must be the report's own cut-off."""
    (tmp_path / "2026-11-30.json").write_text(json.dumps({"cutoff": "2026-05-31"}))
    with pytest.raises(ValueError, match="2026-05-31"):
        m.frozen_reports(str(tmp_path))


def test_month_record_lists_early_ends_and_fails_a_jump_inside_the_month():
    """A stock whose last close is before the month's end is listed; a > ln 1.35 move makes it INCOMPLETE."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30), stop=("S05",))
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert record["ended_early"] == ["S05"] and record["jump_guarded"] == [] and record["status"] == "COMPLETE"
    frames, days = _month_frames(members, dt.date(2026, 11, 30), drift=0.0)
    cut = frames["K03"]["Close"].copy()
    cut[cut.index > pd.Timestamp("2026-12-10")] = 50.0
    frames["K03"] = _frame(cut)
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert record["jump_guarded"] == ["S03"] and record["status"] == "INCOMPLETE" and "list_return" not in record


def test_f2_cli_records_last_month_from_the_folder_and_refuses_an_unfinished_month(monkeypatch, tmp_path, capsys):
    """f2 with --report-folder: the list in force; nothing in force: exit 0, nothing recorded."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))
    frames[replay.NIFTY_KEY] = _frame(pd.Series(1.0, index=days))
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", lambda: object())
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: frames[key])
    folder = tmp_path / "lists"
    folder.mkdir()
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 1))
    monkeypatch.setattr(replay, "load_bars", lambda *_a, **_k: pytest.fail("nothing in force: no prices loaded"))
    assert m.main(["--mode", "f2", "--report-folder", str(folder)]) == 0
    assert "nothing to record" in capsys.readouterr().out
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: frames[key])
    report = _report_for(members, [s for s, _ in members]) | {"cutoff": "2026-05-31",
                                                               "variant_A": {"top": [s for s, _ in members],
                                                                             "f1": {"pass": True}}}
    (folder / "2026-05-31.json").write_text(json.dumps(report))
    out = tmp_path / "rec.json"
    assert m.main(["--mode", "f2", "--report-folder", str(folder), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["month"] == "2026-12"
    assert m.main(["--mode", "f2", "--report-folder", str(folder), "--month", "2027-01"]) == 2
    assert "2027-01 is not over yet" in capsys.readouterr().err
    assert m.main(["--mode", "f2"]) == 2


def test_a_stock_that_split_is_recorded_under_its_new_code(monkeypatch, tmp_path):
    """Bosch, 23 Dec 2026: the provider refuses the old code. With today's code the month is complete and the record names the change; without a database the run stops, as before."""
    old, new = "NSE_EQ|INE323A01026", "NSE_EQ|INE323A01034"
    members = [("BOSCHLTD", old), *((f"S{i:02d}", f"K{i:02d}") for i in range(1, 30))]
    frames, days = _month_frames(members, dt.date(2026, 11, 30))
    frames[replay.NIFTY_KEY], frames[new] = _frame(pd.Series(1.0, index=days)), frames.pop(old)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(m, "_client", lambda: object())
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 1))
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: frames[key])
    path, out, top = tmp_path / "r.json", tmp_path / "rec.json", [s for s, _ in members]
    path.write_text(json.dumps(_report_for(members, top) | {"cutoff": "2026-05-31", "variant_A": {"top": top, "f1": {"pass": True}}}))
    with pytest.raises(KeyError):
        m.main(["--mode", "f2", "--report", str(path), "--month", "2026-12"])
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/d")
    monkeypatch.setattr(m.share_codes, "read", lambda repo, today: {"BOSCHLTD": "INE323A01034", "S01": "INE000000000"} if repo.url and today == dt.date(2027, 1, 1) else {})
    assert m.main(["--mode", "f2", "--report", str(path), "--month", "2026-12", "--out", str(out)]) == 0
    record = json.loads(out.read_text())
    assert record["status"] == "COMPLETE" and record["new_codes"] == {"BOSCHLTD": new} and record["list"] == top


def test_f2_cli_with_a_report_and_an_incomplete_month_exits_1(monkeypatch, tmp_path):
    """A list stock without a start close: the record is INCOMPLETE and the run fails."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30), missing=("S01",))
    frames[replay.NIFTY_KEY] = _frame(pd.Series(1.0, index=days))
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", lambda: object())
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 1))
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: frames[key])
    path = tmp_path / "r.json"
    report = _report_for(members, [s for s, _ in members])
    report |= {"cutoff": "2026-05-31", "variant_A": {"top": [s for s, _ in members], "f1": {"pass": True}}}
    path.write_text(json.dumps(report))
    assert m.main(["--mode", "f2", "--report", str(path), "--month", "2026-12"]) == 1
    path.write_text(json.dumps(report | {"variant_A": {"top": report["variant_A"]["top"]}}))
    assert m.main(["--mode", "f2", "--report", str(path), "--month", "2026-12"]) == 1   # no F1: refused, loud


def test_helpers_today_and_client():
    """The two small helpers."""
    import requests
    assert isinstance(m._today(), dt.date) and isinstance(m._client(), requests.Session)


# ---------- the workflow ----------

def test_workflow_runs_rank_and_f2_on_schedule_and_is_read_only():
    """Schedules: rank 1 Jun / 1 Dec, f2 monthly; two secrets; read-only; inputs only through env; no masking."""
    assert "- cron: '30 2 1 6,12 *'" in WORKFLOW and "- cron: '45 2 2 * *'" in WORKFLOW   # never the same day
    assert """if [ "$SCHEDULE" = '45 2 2 * *' ]; then MODE=f2; elif [ -n "$SCHEDULE" ]; then MODE=rank; fi""" in WORKFLOW
    assert re.findall(r"secrets\.(\w+)", WORKFLOW) == ["UPSTOX_ANALYTICS_TOKEN", "DATABASE_URL"]
    assert "permissions:\n  contents: read" in WORKFLOW and "persist-credentials: false" in WORKFLOW
    run = WORKFLOW.split("        run: |\n")[1].split("      - uses:")[0]
    assert "${{" not in run and "set -euo pipefail" in run and 'python momentum_list.py "${args[@]}"' in run
    assert "^momentum_lists/[0-9]{4}-[0-9]{2}-[0-9]{2}\\.json$" in run and "--report-folder momentum_lists" in run
    assert "|| true" not in WORKFLOW and "continue-on-error" not in WORKFLOW
    assert "group: momentum-list\n  cancel-in-progress: false" in WORKFLOW
    assert (ROOT / "momentum_lists" / "README.md").is_file()


def test_workflow_passes_the_announcement_through_env_and_checks_it():
    """v1.2 inputs: env only, each declared with its description and default."""
    for name in ("announcement_url", "excluded", "included"):
        assert re.search(rf"\n      {name}:\n        description: f1 from NSE's announcement - .+\n"
                         r"        required: false\n        default: ''\n", WORKFLOW), name
        assert f"${{{{ inputs.{name} }}}}" in WORKFLOW
    assert "      replace:\n        description: f1 - " in WORKFLOW and "REPLACE: ${{ inputs.replace }}" in WORKFLOW


def _run_block(tmp_path, **env):
    """The workflow's run step in bash, with a stand-in python that prints its arguments."""
    import shutil
    import subprocess
    if not shutil.which("bash"):
        pytest.skip("bash is not available")
    run = WORKFLOW.split("        run: |\n")[1].split("      - uses:")[0]
    script = tmp_path / "run.sh"
    script.write_text("\n".join(line[10:] for line in run.splitlines()) + "\n")
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    (stub / "python").write_text('#!/bin/sh\nfor a in "$@"; do printf "%s|" "$a"; done\n')
    (stub / "python").chmod(0o755)
    names = ("SCHEDULE", "MODE", "CUTOFF", "REPORT", "OFFICIAL_URL", "ANNOUNCEMENT_URL", "EXCLUDED", "INCLUDED",
             "REPLACE", "MONTH")
    full = {n: "" for n in names} | {"MODE": "f1", "REPORT": "momentum_lists/2026-11-30.json"} | env
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, cwd=tmp_path,
                            env={"PATH": f"{stub}:/usr/bin:/bin"} | full)
    return result.returncode, result.stdout, result.stderr


def test_workflow_run_step_builds_the_announcement_arguments(tmp_path):
    """A valid announcement reaches the tool as --announcement-url, --excluded=..., --included=..., --replace."""
    code, out, err = _run_block(tmp_path, ANNOUNCEMENT_URL=ANNOUNCEMENT, EXCLUDED="TECHM,M&M",
                                INCLUDED="BAJAJ-AUTO,ABB", REPLACE="true")
    assert (code, err) == (0, "")
    assert out == ("momentum_list.py|--mode|f1|--out|momentum-list.json|--announcement-url|" + ANNOUNCEMENT
                   + "|--excluded=TECHM,M&M|--included=BAJAJ-AUTO,ABB|--replace|--report|"
                   "momentum_lists/2026-11-30.json|")
    code, out, _err = _run_block(tmp_path, REPLACE="false")
    assert code == 0 and "--replace" not in out and "--excluded" not in out


@pytest.mark.parametrize("env, words", [
    ({"ANNOUNCEMENT_URL": "https://evil.com/x", "EXCLUDED": "A", "INCLUDED": "B"}, "URLs must be NSE's own"),
    ({"ANNOUNCEMENT_URL": "https://www.niftyindices.com/x;rm", "EXCLUDED": "A", "INCLUDED": "B"}, "NSE's own"),
    ({"ANNOUNCEMENT_URL": "https://www.nseindia.com.evil.com/x", "EXCLUDED": "A", "INCLUDED": "B"}, "NSE's own"),
    ({"OFFICIAL_URL": "https://example.com/list.csv"}, "URLs must be NSE's own"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "techm", "INCLUDED": "ABB"}, "capitals"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "A B", "INCLUDED": "C"}, "capitals"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "A,", "INCLUDED": "C"}, "capitals"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "A;id", "INCLUDED": "C"}, "capitals"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT}, "together"),
    ({"ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "A"}, "together"),
    ({"EXCLUDED": "A", "INCLUDED": "B"}, "together"),
    ({"MODE": "rank", "ANNOUNCEMENT_URL": ANNOUNCEMENT, "EXCLUDED": "A", "INCLUDED": "B"}, "are f1 inputs"),
    ({"MODE": "f2", "REPLACE": "true"}, "are f1 inputs"),
    ({"SCHEDULE": "45 2 2 * *", "EXCLUDED": "A"}, "are f1 inputs"),
    ({"REPORT": "../secrets.json"}, "report must be"),
])
def test_workflow_run_step_refuses_bad_inputs(tmp_path, env, words):
    """Every refusal happens in bash, before python runs."""
    code, out, err = _run_block(tmp_path, **env)
    assert code == 2 and words in err and out == ""


def test_previous_month_end_from_any_day():
    """Mid-month days map to the end of the previous month too."""
    assert m._previous_month_end(dt.date(2027, 1, 15)) == dt.date(2026, 12, 31)


def test_month_record_ignores_bars_after_the_month_and_uses_the_mean():
    """January bars are not December's; one big winner moves the mean (not the median)."""
    members = [(f"S{i:02d}", f"K{i:02d}") for i in range(30)]
    frames, days = _month_frames(members, dt.date(2026, 11, 30), drift=0.0)
    jan = pd.bdate_range("2027-01-01", "2027-01-08")
    frames = {k: _frame(pd.concat([f["Close"], pd.Series(500.0, index=jan)])) for k, f in frames.items()}
    big = frames["K00"]["Close"].copy()
    december = (big.index > pd.Timestamp("2026-11-30")) & (big.index <= pd.Timestamp("2026-12-31"))
    steps = int(december.sum())
    big[december] = [100.0 * 4 ** ((k + 1) / steps) for k in range(steps)]   # 4x, no single-day jump
    frames["K00"] = _frame(big)
    record = m.month_record(_report_for(members, [s for s, _ in members]), "2026-12", frames.__getitem__, days)
    assert record["returns"]["S01"] == pytest.approx(0.0) and record["list_return"] == pytest.approx(3.0 / 30)


def test_f2_is_refused_on_the_months_last_day(monkeypatch, tmp_path, capsys):
    """The month is over only after its last day."""
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", lambda: object())
    monkeypatch.setattr(m, "_today", lambda: dt.date(2026, 12, 31))
    assert m.main(["--mode", "f2", "--report", "x.json", "--month", "2026-12"]) == 2
    assert "not over yet" in capsys.readouterr().err


def test_f2_refuses_a_report_that_is_not_the_list_in_force(monkeypatch, tmp_path, capsys):
    """--report must be the review in force for the month: exit 2 otherwise."""
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_client", lambda: object())
    monkeypatch.setattr(m, "_today", lambda: dt.date(2027, 1, 5))
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"cutoff": "2026-11-30", "variant_A": {"top": [], "f1": {"pass": True}}}))
    assert m.main(["--mode", "f2", "--report", str(path), "--month", "2026-12"]) == 2
    assert "not the list in force in 2026-12 (review 2026-05-31)" in capsys.readouterr().err

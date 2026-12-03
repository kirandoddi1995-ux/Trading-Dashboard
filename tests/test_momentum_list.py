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


# ---------- the CLI ----------

def _fake_network(monkeypatch, members, frames, official_rows, *, today=dt.date(2027, 1, 5), fo_extra=60):
    """NSE lists, the F&O CSV, NIFTY's sessions and the loader, all faked; today fixed."""
    nifty = _frame(pd.Series(1.0, index=SESSIONS))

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


def test_main_ranks_runs_f1_and_writes_the_report(monkeypatch, tmp_path, capsys):
    """End to end: exit 0, F1 computed, report printed and written."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [(f"S{i:02d}", "k") for i in range(49, 19, -1)])
    out = tmp_path / "r.json"
    assert m.main(["--cutoff", "2026-11-30", "--official-url", "https://x/y.csv", "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["status"] == "COMPLETE" and report["variant_A"]["f1"]["pass"] is True
    assert report["window"][1] == "2026-11-30"          # the window ends on C's own session
    assert '"status": "COMPLETE"' in capsys.readouterr().out


def test_main_reports_an_unusable_official_list_without_hiding_the_ranking(monkeypatch, capsys):
    """A wrong official list: exit 1, f1_error, the ranking still printed."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [(s, k) for s, k in members])   # 50 rows: the wrong list
    assert m.main(["--cutoff", "2026-11-30", "--official-url", "https://x/y.csv"]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert "ValueError" in printed["f1_error"] and printed["variant_A"]["top"]


@pytest.mark.parametrize("args, today, message", [
    (["--cutoff", "2026-12-31"], dt.date(2026, 12, 4), "in the future"),
    (["--cutoff", "2026-11-30", "--official-url", "u"], dt.date(2026, 12, 30), "from 2026-12-31 until before 2027-06-01"),
    (["--cutoff", "2026-11-30", "--official-url", "u"], dt.date(2027, 6, 1), "from 2026-12-31 until before 2027-06-01"),
])
def test_main_refuses_a_future_cutoff_and_an_early_f1(monkeypatch, capsys, args, today, message):
    """Exit 2 before any request."""
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(m, "_today", lambda: today)
    monkeypatch.setattr(m, "_client", lambda: pytest.fail("no request may be made"))
    assert m.main(args) == 2 and message in capsys.readouterr().err


def test_main_refuses_stale_nifty_bars(monkeypatch):
    """NIFTY's bars ending more than a week before C: the data are not there yet."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [])
    nifty = _frame(pd.Series(1.0, index=SESSIONS[:-10]))
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: nifty)
    with pytest.raises(RuntimeError, match="NIFTY bars end"):
        m.main(["--cutoff", "2026-11-30"])


def test_main_refuses_a_short_fo_list(monkeypatch):
    """Fewer than 100 F&O symbols: the list looks wrong."""
    members, _fo, frames = _universe(n=20, fo_out=())
    _fake_network(monkeypatch, members, frames, [], fo_extra=0)
    with pytest.raises(RuntimeError, match="F&O list looks wrong"):
        m.main(["--cutoff", "2026-11-30"])


def test_main_exits_1_on_an_incomplete_run(monkeypatch):
    """INCOMPLETE (every history fails) is a failed run, not a quiet success."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [])
    nifty = _frame(pd.Series(1.0, index=SESSIONS))

    def load_bars(_c, _t, key, *, today, days):
        """NIFTY loads; every stock fails."""
        if key == replay.NIFTY_KEY:
            return nifty
        raise RuntimeError("HTTP 500")
    monkeypatch.setattr(replay, "load_bars", load_bars)
    assert m.main(["--cutoff", "2026-11-30"]) == 1


def test_main_needs_the_token(monkeypatch, capsys):
    """No token: exit 2 before any request."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert m.main(["--cutoff", "2026-11-30"]) == 2
    assert "UPSTOX_ANALYTICS_TOKEN is not set" in capsys.readouterr().err


def test_today_is_a_date_and_the_client_a_requests_session():
    """The two small helpers."""
    import requests
    assert isinstance(m._today(), dt.date) and isinstance(m._client(), requests.Session)


def test_workflow_is_manual_read_only_and_loud():
    """Manual, one secret, read-only, no default official list, no masking of a failed run."""
    assert "workflow_dispatch:" in WORKFLOW and "schedule:" not in WORKFLOW
    assert re.findall(r"secrets\.(\w+)", WORKFLOW) == ["UPSTOX_ANALYTICS_TOKEN"]
    assert "permissions:\n  contents: read" in WORKFLOW and "persist-credentials: false" in WORKFLOW
    assert 'run: python momentum_list.py --cutoff "$CUTOFF" --official-url "$OFFICIAL_URL" --out momentum-list.json' \
        in WORKFLOW
    assert "default: ''" in WORKFLOW.split("official_url:")[1].split("permissions:")[0]
    assert "|| true" not in WORKFLOW and "continue-on-error" not in WORKFLOW
    assert "${{ inputs." not in WORKFLOW.split("run: python momentum_list.py")[1].split("\n")[0]


@pytest.mark.parametrize("today", [dt.date(2026, 12, 31), dt.date(2027, 5, 31)])
def test_f1_runs_on_the_first_and_last_allowed_day(monkeypatch, today):
    """C + 31 and C + 182 are inside the F1 dates."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [(f"S{i:02d}", "k") for i in range(49, 19, -1)], today=today)
    assert m.main(["--cutoff", "2026-11-30", "--official-url", "u"]) == 0


def test_a_cutoff_of_today_is_allowed(monkeypatch):
    """C == today is not in the future."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [], today=CUTOFF)
    assert m.main(["--cutoff", "2026-11-30"]) == 0


@pytest.mark.parametrize("gap_days, refused", [(7, False), (8, True)])
def test_nifty_bars_may_end_up_to_7_days_before_the_cutoff(monkeypatch, gap_days, refused):
    """Last NIFTY bar C - 7 is accepted, C - 8 refused (C = Thu 26 Nov: both are weekdays)."""
    members, _fo, frames = _universe(n=50, fo_out=())
    _fake_network(monkeypatch, members, frames, [])
    cutoff = dt.date(2026, 11, 26)
    last = pd.Timestamp(cutoff - dt.timedelta(days=gap_days))
    nifty = _frame(pd.Series(1.0, index=pd.bdate_range(end=last, periods=m.MIN_CLOSES + 5)))
    shifted = {k: _frame(_closes(0.0001 * i, n=m.MIN_CLOSES + 5, end=last.date())) for i, k in enumerate(frames)}
    monkeypatch.setattr(replay, "load_bars", lambda _c, _t, key, *, today, days: nifty if key == replay.NIFTY_KEY
                        else shifted[key])
    if refused:
        with pytest.raises(RuntimeError, match="NIFTY bars end"):
            m.main(["--cutoff", cutoff.isoformat()])
    else:
        assert m.main(["--cutoff", cutoff.isoformat()]) == 0


def test_a_history_starting_on_the_first_window_session_is_eligible():
    """Exactly 274 closes ending at C: ranked, not short."""
    members, fo, frames = _universe()
    frames["NSE_EQ|K10"] = _frame(_closes(0.001, n=m.MIN_CLOSES))
    report = _build(members, fo, frames)
    assert report["short_history"] == [] and "S10" in report["variant_A"]["rank"]

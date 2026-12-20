"""swing_setup_replay (pre-registered VCP replay) and intraday_drift on synthetic bars (main only)."""
import json

import numpy as np
import pandas as pd
import pytest

import intraday_drift
import stage2_rule_replay as s2
import swing_setup_replay as replay
import swing_setups as setups
from test_swing_setups import BASE, RISE, _bars, _nifty



def test_replay_gate_and_outcome():
    """Rising NIFTY: both variants take the Buy and hit the target. Falling NIFTY: only the ungated one."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    up = replay.replay_stock("TEST", bars, _nifty(bars.index, rising=True))
    buys = [r for r in up if r["variant"] in replay.VARIANTS]
    assert sorted(r["variant"] for r in buys) == sorted(replay.VARIANTS)
    assert all(r["reason"] == "TARGET" and r["day"] == str(bars.index[RISE + BASE + 1].date()) for r in buys)
    assert any(r["variant"] == replay.BASELINE for r in up)
    down = replay.replay_stock("TEST", bars, _nifty(bars.index, rising=False))
    assert [r["variant"] for r in down if r["variant"] in replay.VARIANTS] == [replay.UNGATED]


def test_holding_window_takes_the_requested_horizon():
    """stage2's window helpers accept the 40-session horizon and keep their own default otherwise."""
    bars = _bars(after=[1.0] * 60)
    nifty = _nifty(bars.index)
    window, _ = s2.holding_window(bars, RISE, nifty, 40)
    assert len(window) == 40
    assert len(s2.holding_window(bars, RISE, nifty)[0]) == s2.HORIZON


def _row(variant, day, gross, nifty=0.0, reason="TARGET"):
    """A replay row as replay_stock writes it."""
    return {"ticker": "T", "variant": variant, "day": day, "gross_pct": gross, "nifty_pct": nifty,
            "reason": reason, "sessions": 10, "risk_pct": 5.0}


def test_verdict_needs_every_check_and_an_incomplete_run_is_blind():
    """30 good Buys spread over years beat a flat baseline: SHOW_KIRAN; too few: NOT_SHOWN; incomplete: counts only."""
    rows = [_row(replay.GATED, f"{2019 + k % 6}-03-01", 4.0) for k in range(30)]
    rows += [_row(replay.UNGATED, f"{2019 + k % 6}-03-01", 2.0) for k in range(10)]
    rows += [_row(replay.BASELINE, "2020-01-01", 0.5, reason="TIME") for _ in range(50)]
    report = replay.summarise(rows, complete=True)
    assert report["variants"][replay.GATED]["verdict"] == "SHOW_KIRAN"
    assert report["variants"][replay.UNGATED]["verdict"] == "NOT_SHOWN"
    assert not report["variants"][replay.UNGATED]["checks"]["min_buys"]
    assert report["gate_effect_excess_60bp"] == pytest.approx(2.0)
    blind = replay.summarise(rows, complete=False)
    assert blind["variants"][replay.GATED] == {"buys": 30} and "baseline_excess_60bp" not in blind


@pytest.mark.parametrize("check, change, baseline_gross", [
    ("net_100bp_positive", lambda r: {**r, "gross_pct": 0.9, "nifty_pct": -0.5}, 1.0),      # net at 100 bp -0.1
    ("excess_60bp_positive", lambda r: {**r, "gross_pct": 4.0, "nifty_pct": 3.3 if r["day"] < "2022" else 3.9},
     0.0),                                                                             # +0.1 x3 / -0.5 x3 years
    ("beats_baseline_60bp", lambda r: {**r, "gross_pct": 1.5, "nifty_pct": 0.6}, 1.0),    # 0.3 < baseline 0.4
    ("half_years_positive", lambda r: {**r, "nifty_pct": 3.5} if r["day"] < "2023" else r, 1.0),   # 4 of 6 years < 0
])
def test_verdict_each_failing_check_alone_withholds_it(check, change, baseline_gross):
    """Each pre-registered check, failing while every other holds, turns SHOW_KIRAN into NOT_SHOWN."""
    good = [_row(replay.GATED, f"{2019 + k % 6}-03-01", 4.0) for k in range(30)]
    baseline = [_row(replay.BASELINE, "2020-01-01", baseline_gross, reason="TIME") for _ in range(50)]
    gated = replay.summarise([change(r) for r in good] + baseline, complete=True)["variants"][replay.GATED]
    assert gated["verdict"] == "NOT_SHOWN" and [k for k, ok in gated["checks"].items() if not ok] == [check]
    assert replay.summarise(good + baseline, complete=True)["variants"][replay.GATED]["verdict"] == "SHOW_KIRAN"


def test_half_years_fails_without_a_year_of_five_buys():
    """30 good Buys, but no calendar year with 5 or more: check 4 fails (v1.1)."""
    rows = [_row(replay.GATED, f"{1990 + k}-03-01", 4.0) for k in range(30)]
    rows += [_row(replay.BASELINE, "2020-01-01", 0.5, reason="TIME") for _ in range(50)]
    checks = replay.summarise(rows, complete=True)["variants"][replay.GATED]["checks"]
    assert not checks["half_years_positive"] and all(v for k, v in checks.items() if k != "half_years_positive")


def test_a_second_signal_inside_an_open_trade_is_not_a_buy(monkeypatch):
    """Buys never overlap per stock and variant: a signal while a trade is open (up to its exit session) is
    skipped; one entering the session after the exit is a new Buy."""
    bars = _bars(after=[1.0] * 120)
    signal = pd.Series(False, index=bars.index)
    signal.iloc[[RISE + BASE, RISE + BASE + 5]] = True     # the second fires 5 sessions into the first trade
    features = setups.features(bars).assign(signal=signal)
    monkeypatch.setattr(setups, "features", lambda b: features)
    buys = [r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]
    assert sorted(r["variant"] for r in buys) == sorted(replay.VARIANTS)
    first = s2.outcome(bars, RISE + BASE + 1, *setups.levels(float(bars["Open"].iloc[RISE + BASE + 1]),
                                                             float(features["stop"].iloc[RISE + BASE])),
                       _nifty(bars.index), setups.HORIZON)
    signal.iloc[RISE + BASE + 5] = False
    signal.iloc[first["exit_index"] - 1] = True             # its entry open is the first trade's exit session
    features = features.assign(signal=signal)
    buys = [r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]
    assert len(buys) == 2
    signal.iloc[first["exit_index"]] = True                 # entry the session after the exit: a new Buy
    features = features.assign(signal=signal)
    assert len([r for r in replay.replay_stock("T", bars, _nifty(bars.index)) if r["variant"] in replay.VARIANTS]) == 4


@pytest.mark.parametrize("at_stop", [False, True])
def test_an_invalid_entry_is_counted_not_traded(monkeypatch, at_stop):
    """A gap down to or through the stop is not traded but is counted by reason in the report (v1.1)."""
    bars = _bars()
    stop = float(setups.features(bars)["stop"].iloc[RISE + BASE])
    bars.loc[bars.index[RISE + BASE + 1], ["Open", "Low"]] = stop if at_stop else 1.0
    rows = replay.replay_stock("T", bars, _nifty(bars.index))
    assert not [r for r in rows if r["variant"] in replay.VARIANTS]
    assert replay.summarise(rows, complete=True)["skipped_entries"] == {"OPEN_AT_OR_BELOW_STOP": 1}
    assert replay.summarise(rows, complete=False)["skipped_entries"] == {"OPEN_AT_OR_BELOW_STOP": 1}


def test_problems_flag_missing_shards_mixed_data_and_failures():
    """A complete set has no problems; a missing shard, mixed as_of or >2% failures are named."""
    head = {"version": replay.VERSION, "shards": 2, "universe": "nifty500", "universe_sha256": "x", "universe_size": 100,
            "as_of": "2026-12-04", "days": 3000}
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1}], failed=2) == []
    # a run on another universe or history window, even one that agrees with itself, is not the pre-registered run
    for key, value in (("universe", "holdout"), ("days", 2999), ("universe", None), ("days", None)):
        assert replay.problems([{**head, "shard": 0, key: value}, {**head, "shard": 1, key: value}], failed=0) == [
            f"{key} is not the pre-registered {head[key]}"]
    assert replay.problems([{**head, "shard": 0}], failed=0)
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1, "as_of": "2026-12-05"}], failed=0)
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1}], failed=3)


def test_run_shard_and_summarise_files(tmp_path, monkeypatch, capsys):
    """A shard replays its members from the members file; summarise merges shards into one report."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    data = {s2.NIFTY_KEY: _nifty(bars.index), "NSE_EQ|INE000000011": bars}
    monkeypatch.setattr(s2, "load_bars", lambda client, token, key, **kw: data[key])
    members = [["AAA", "NSE_EQ|INE000000011"], ["BBB", "NSE_EQ|INE000000022"]]
    listing = tmp_path / "members.json"
    listing.write_text(json.dumps({"universe": "nifty500", "members": members, "as_of": "2026-12-04",
                                   "sha256": s2.universe_digest([tuple(m) for m in members])}))
    shard0, shard1 = tmp_path / "s0.json", tmp_path / "s1.json"
    assert replay.run_shard(None, "t", shard=0, shards=2, members_file=listing, days=3000, out=shard0)["failed"] == 0
    assert replay.run_shard(None, "t", shard=1, shards=2, members_file=listing, days=3000, out=shard1)["failed"] == 1
    out = tmp_path / "report.json"
    assert replay.main(["summarise", str(shard0), str(shard1), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["fetch_failures"] == 1 and report["problems"] and not report["complete"]   # 1 of 2 failed: blind
    capsys.readouterr()


def test_run_command_needs_the_token(monkeypatch, tmp_path):
    """`run` refuses without UPSTOX_ANALYTICS_TOKEN and passes its arguments through with it."""
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    args = ["run", "--shard", "0", "--shards", "1", "--members-file", str(tmp_path / "m.json"), "--out", str(tmp_path / "o.json")]
    assert replay.main(args) == 2
    seen = {}
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(replay, "run_shard", lambda client, token, **kw: seen.update(kw) or {"rows": 0})
    assert replay.main(args) == 0 and seen["shard"] == 0 and seen["days"] == s2.PERIODS["recent"]["days"]


# --- intraday drift --------------------------------------------------------------------------------------------


def _days(rows, start="2023-01-02"):
    """Daily bars from (open, close) pairs on consecutive business days."""
    index = pd.bdate_range(start, periods=len(rows))
    opens, closes = zip(*rows)
    return pd.DataFrame({"Open": opens, "High": [max(r) for r in rows], "Low": [min(r) for r in rows],
                         "Close": closes, "Volume": 1.0}, index=index)


def test_drift_splits_intraday_and_overnight_and_leaves_out_jumps():
    """Day 1 has no previous close; a 50% gap is left out and counted; the rest are summed as ln returns."""
    years = intraday_drift.stock_years(_days([(100, 101), (102, 101), (150, 150), (150, 149)]))
    n, intra, over, skipped = years["2023"]
    assert (n, skipped) == (2, 1)
    assert intra == pytest.approx(np.log(101 / 102) + np.log(149 / 150))
    assert over == pytest.approx(np.log(102 / 101) + np.log(150 / 150))


def test_drift_verdict_needs_every_full_year():
    """Negative intraday below overnight in 2023, 2024 and 2025: CONFIRMED; one year off: NOT_CONFIRMED;
    one full year only: UNDECIDED. The partial current year never decides."""
    bad = {"2023": [100, -0.05, 0.08, 0], "2024": [100, -0.02, 0.01, 0], "2025": [100, -0.01, 0.03, 0],
           "2026": [50, 0.5, -0.5, 0]}
    assert intraday_drift.summarise({"A": bad}, "2026-12-04")["verdict"] == "CONFIRMED"
    report = intraday_drift.summarise({"A": {**bad, "2024": [100, 0.02, 0.01, 0]}}, "2026-12-04")
    assert report["verdict"] == "NOT_CONFIRMED" and report["years"]["2024"]["intraday_bp"] == 2.0
    assert intraday_drift.summarise({"A": bad}, "2024-06-01")["verdict"] == "UNDECIDED"


def test_shards_carry_drift_and_the_report_is_blind_when_incomplete(tmp_path, monkeypatch, capsys):
    """run_shard writes per-stock drift years; a complete summary reports them, an incomplete one only counts."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    monkeypatch.setattr(s2, "load_bars", lambda client, token, key, **kw: _nifty(bars.index) if key == s2.NIFTY_KEY else bars)
    members = [["AAA", "NSE_EQ|INE000000011"]]
    listing = tmp_path / "members.json"
    listing.write_text(json.dumps({"universe": "nifty500", "members": members, "as_of": "2026-12-04",
                                   "sha256": s2.universe_digest([tuple(m) for m in members])}))
    shard = tmp_path / "s0.json"
    replay.run_shard(None, "t", shard=0, shards=1, members_file=listing, days=3000, out=shard)
    assert set(json.loads(shard.read_text())["drift"]["AAA"]) == {"2020", "2021"}
    out = tmp_path / "r.json"
    replay.summarise_files([shard], out)
    assert json.loads(out.read_text())["intraday_drift"]["verdict"] == "UNDECIDED"   # synthetic years end in 2021
    replay.summarise_files([shard, shard], out)   # shard 0 twice: incomplete, blind
    assert json.loads(out.read_text())["intraday_drift"] == {"stocks": 1}
    capsys.readouterr()


def test_a_bad_bar_in_the_holding_window_vetoes_the_buy_and_is_counted():
    """v1.3: price_guard refuses a trade whose holding window holds a bar that cannot be real; the veto is a
    counted row and shows in the report by variant and reason (never a silent drop)."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    bars.iloc[RISE + BASE + 3, bars.columns.get_loc("Low")] = 0.01
    rows = replay.replay_stock("T", bars, _nifty(bars.index))
    assert not [r for r in rows if r["variant"] in replay.VARIANTS]
    vetoes = [r for r in rows if r["variant"] == replay.VETOED and r["of"] in replay.VARIANTS]
    assert sorted(r["of"] for r in vetoes) == sorted(replay.VARIANTS) and {r["reason"] for r in vetoes} == {"RANGE"}
    head = replay.summarise(rows, complete=False)["vetoed_windows"]
    assert head[replay.GATED] == {"RANGE": 1} and head[replay.UNGATED] == {"RANGE": 1}
    assert replay.summarise(rows, complete=True)["vetoed_windows"] == head
    assert replay.VERSION.endswith("v1.3")


def test_a_bad_bar_just_before_the_signal_vetoes_it_but_one_far_back_does_not():
    """The stop and ATR read the last sessions, so the guard looks SIGNAL_LOOKBACK bars back; an older bad bar is left alone."""
    good = _bars(after=[1.0 + 0.01 * k for k in range(1, 60)])
    signal = RISE + BASE
    assert replay.SIGNAL_LOOKBACK == 60
    for offset, expect_veto in ((59, True), (80, False)):
        bars = good.copy()
        bars.iloc[signal - offset, bars.columns.get_loc("Low")] = 0.01
        rows = replay.replay_stock("T", bars, _nifty(bars.index))
        assert bool([r for r in rows if r["variant"] == replay.VETOED and r["of"] in replay.VARIANTS]) is expect_veto


def test_a_vetoed_baseline_window_is_counted_not_averaged():
    """A baseline window holding a bad bar becomes a VETOED row of the baseline, not a BASELINE row."""
    bars = _bars(after=[1.0 + 0.01 * k for k in range(1, 400)])
    nifty = _nifty(bars.index)
    clean = replay.replay_stock("T", bars, nifty)
    bars.iloc[-20, bars.columns.get_loc("Low")] = 0.01
    dirty = replay.replay_stock("T", bars, nifty)
    n_clean = sum(r["variant"] == replay.BASELINE for r in clean)
    n_dirty = sum(r["variant"] == replay.BASELINE for r in dirty)
    vetoed = [r for r in dirty if r["variant"] == replay.VETOED and r["of"] == replay.BASELINE]
    assert vetoed and n_dirty < n_clean and {r["reason"] for r in vetoed} == {"RANGE"}
    assert n_dirty + len(vetoed) >= n_clean - 1      # windows moved from averaged to vetoed, not lost (edge: data end)

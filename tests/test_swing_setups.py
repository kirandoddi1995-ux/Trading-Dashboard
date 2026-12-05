"""swing_setups (VCP rules, radar state) and swing_setup_replay (pre-registered replay) on synthetic bars."""
import json

import numpy as np
import pandas as pd
import pytest

import stage2_rule_replay as s2
import swing_setup_replay as replay
import swing_setups as setups

RISE, BASE = 280, 10                      # sessions of steady rise, then a tight base, then the breakout


def _bars(after=None):
    """A steady uptrend, a 10-session tight base near the high, a breakout close on 2x volume, then
    `after` (closes as multiples of the breakout close; default: a climb through a 3R target)."""
    closes = [100 * 1.0025 ** i for i in range(RISE)]
    top = closes[-1]
    closes += [top] * BASE + [top * 1.02]
    after = after if after is not None else [1.03, 1.05, 1.08, 1.12, 1.15]
    closes += [closes[-1] * m for m in after]
    close = pd.Series(closes, index=pd.bdate_range("2020-01-01", periods=len(closes)))
    opens = close.shift(1).fillna(close.iloc[0])
    flat = (close.index >= close.index[RISE]) & (close.index < close.index[RISE + BASE])
    width = np.where(flat, 0.005, 0.01)
    volume = pd.Series(1_000_000.0, index=close.index)
    volume.iloc[RISE + BASE] = 2_000_000.0
    return pd.DataFrame({"Open": opens, "High": np.maximum(opens, close) * (1 + width),
                         "Low": np.minimum(opens, close) * (1 - width), "Close": close, "Volume": volume})


def _nifty(index, rising=True):
    """A NIFTY series on the same sessions, rising (above its SMA200) or falling (below it)."""
    step = 1.001 if rising else 0.999
    close = pd.Series([10_000 * step ** i for i in range(len(index))], index=index)
    return pd.DataFrame({"Open": close, "High": close * 1.002, "Low": close * 0.998, "Close": close})


def test_signal_fires_only_on_the_breakout_close():
    """The VCP signal is True on the breakout session and nowhere before it."""
    bars = _bars()
    fired = list(np.flatnonzero(setups.features(bars)["signal"].to_numpy()))
    assert fired[0] == RISE + BASE


def test_levels_refuse_invalid_or_too_wide_trades():
    """Stop at/above entry, NaN, or risk over 25% gives no trade; else 3R target."""
    assert setups.levels(100, 100) is None and setups.levels(100, float("nan")) is None
    assert setups.levels(100, 74) is None
    assert setups.levels(100, 95) == (95, 115)


def test_radar_state_forming_then_triggered():
    """Before the breakout the base is FORMING with its trigger; on the breakout close it is TRIGGERED."""
    bars = _bars()
    forming = setups.setup_state(bars.iloc[:RISE + BASE])
    assert forming["state"] == "FORMING"
    assert forming["trigger"] == pytest.approx(bars["High"].iloc[RISE:RISE + BASE].max())
    assert forming["stop"] < forming["close"] < forming["trigger"] + 1e-9
    triggered = setups.setup_state(bars.iloc[:RISE + BASE + 1])
    assert triggered["state"] == "TRIGGERED" and triggered["target_from_close"] > triggered["close"]
    assert setups.setup_state(bars.iloc[:200]) is None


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


def test_problems_flag_missing_shards_mixed_data_and_failures():
    """A complete set has no problems; a missing shard, mixed as_of or >2% failures are named."""
    head = {"version": replay.VERSION, "shards": 2, "universe_sha256": "x", "universe_size": 100, "as_of": "2026-12-04",
            "days": 3000}
    assert replay.problems([{**head, "shard": 0}, {**head, "shard": 1}], failed=2) == []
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

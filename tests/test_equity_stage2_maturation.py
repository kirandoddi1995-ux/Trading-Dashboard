"""Forward outcome labels for scheduled Stage-2 shadow passes (equity_stage2_maturation.py).

Synthetic bars only (minute bars first, daily bars built from them, so both sources agree);
no network and no hosted database. The pending query and the read-only report run on the
local PGlite harness when it is configured.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import re
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
import pytest

import equity_stage2_collector as s2
import equity_stage2_maturation as m
import scheduled_collector as collector
from equity_stage2_engine import derive_long_trade_levels
from prediction_validation import TARGET_VERSION

ROOT = Path(__file__).resolve().parents[1]
IST = m.IST
D0 = dt.date(2026, 11, 2)                      # decision day (Monday)
TODAY = D0 + dt.timedelta(days=30)
EVALUATED = dt.datetime(2026, 11, 2, 10, 9, tzinfo=IST)
ENABLED = {m.ENABLE_ENV: "1"}
INC, CH = m.shadow_target_version(m.INCUMBENT), m.shadow_target_version(m.CHALLENGER)


# ---------- synthetic evidence ----------

def _days(start: dt.date, count: int) -> list[dt.date]:
    """`count` weekdays from `start` (inclusive)."""
    out, day = [], start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += dt.timedelta(days=1)
    return out


def _bars(prices_by_day: dict[dt.date, list[tuple[float, float]]]):
    """Minute bars from (open, close) pairs, high/low = their max/min, and the daily bars they imply."""
    rows = []
    for day, prices in prices_by_day.items():
        start = pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15)
        for i, (opening, price) in enumerate(prices):
            rows.append((start + pd.Timedelta(minutes=i), opening, price))
    index = pd.DatetimeIndex([t for t, _, _ in rows])
    opens, closes = [o for _, o, _ in rows], [p for _, _, p in rows]
    minutes = pd.DataFrame({"Open": opens, "High": np.maximum(opens, closes), "Low": np.minimum(opens, closes),
                            "Close": closes, "Volume": 1000.0}, index=index)
    grouped = minutes.groupby(minutes.index.normalize())
    daily = pd.DataFrame({"Open": grouped["Open"].first(), "High": grouped["High"].max(),
                          "Low": grouped["Low"].min(), "Close": grouped["Close"].last(),
                          "Volume": grouped["Volume"].sum()})
    return daily, minutes


def _path(sessions: int = 20, *, jump_day: int | None = None, jump_to: float = 105.0,
          drop_day: int | None = None, drop_to: float = 96.0, gap_day: int | None = None,
          gap_to: float = 90.0, base: float = 100.0):
    """Flat path from a week before D0; on session N (D0 = 0) a one-minute spike/dip, or a gap open."""
    prices, session = {}, -1
    for day in _days(D0 - dt.timedelta(days=7), sessions + 5):
        minute_prices = [(base, base)] * 375
        if day >= D0:
            session += 1
            if session == jump_day:
                minute_prices[200] = (base, jump_to)
            if session == drop_day:
                minute_prices[200] = (base, drop_to)
            if session == gap_day:
                minute_prices = [(gap_to, gap_to)] * 375
        prices[day] = minute_prices
    return _bars(prices)


def _custom_path(mods: dict[int, dict[int, tuple[float, float]]], base: float = 100.0):
    """Flat path with given (open, close) minute bars: {session: {minute index: (open, close)}}."""
    prices, session = {}, -1
    for day in _days(D0 - dt.timedelta(days=7), 25):
        minute_prices = [(base, base)] * 375
        if day >= D0:
            session += 1
            for minute, bar in mods.get(session, {}).items():
                minute_prices[minute] = bar
        prices[day] = minute_prices
    return _bars(prices)


def _candidate(**over):
    """A shadow pass as the Stage-2 ledger batch records it (only the fields maturation reads)."""
    # latest_indicators: the scan's last completed bar = the synthetic paths' flat pre-D0 bar
    inputs = {"atr_val": 2.0, "levels": {"support20": 79.0, "resistance20": 103.0, "resistance60": 103.0},
              "latest_indicators": {"Open": 100.0, "High": 100.0, "Low": 100.0, "Close": 100.0, "EMA_20": 99.0}}
    used = {"stage2_pass": True, "evaluated_at": EVALUATED.astimezone(dt.timezone.utc).isoformat(),
            "signal_action": "Watch", "equity_capture": {"inputs": inputs}}
    candidate = {"instrument_key": "NSE_EQ|SYN", "decision_id": "obs-1", "costs": {"round_trip_bps": 20.0},
                 "inputs_used": used}
    candidate.update(over)
    return candidate


def _row(obs="obs-1", key="NSE_EQ|SYN", day=D0, stored=(), candidate=None):
    """A raw pending row exactly as PENDING_SQL returns it."""
    return (obs, day, key, key.split("|")[1], 100.0, 80.0, 128.0,
            json.dumps(candidate or _candidate(instrument_key=key, decision_id=obs)), list(stored))


def _decision(**kw):
    """Parse a pending row exactly as the run does."""
    return m.parse_pending_row(_row(**kw))


# ---------- levels ----------

def _incumbent_stop(df, price, atr):
    """derive_long_trade_levels' unrounded stop and levels, recomputed from the frame."""
    prior = df.tail(60).iloc[:-1]
    s20, r20, r60 = prior["Low"].tail(20).min(), prior["High"].tail(20).max(), prior["High"].max()
    atr_stop = price - 1.5 * atr
    stop = min(atr_stop, s20 - 0.15 * atr if s20 < price else atr_stop)
    return (stop if 0 < stop < price else price - 1.5 * atr), r20, r60


def test_levels_for_stop_reproduces_the_incumbent_target_exactly():
    """Differential: with the incumbent stop, the target half equals derive_long_trade_levels."""
    rng = np.random.default_rng(7)
    checked = 0
    for _ in range(400):
        close = 100 * np.exp(np.cumsum(rng.normal(0.002, 0.02, 80)))
        high = close * (1 + rng.uniform(0, 0.03, 80))
        low = close * (1 - rng.uniform(0, 0.03, 80))
        df = pd.DataFrame({"Open": close, "High": high, "Low": low, "Close": close})
        price, atr = float(close[-1] * rng.uniform(0.97, 1.05)), float(close[-1] * rng.uniform(0.005, 0.08))
        expected = derive_long_trade_levels(df, price, atr, 15)
        stop, r20, r60 = _incumbent_stop(df, price, atr)
        got = m.levels_for_stop(price, atr, stop, r20, r60, 15)
        if expected[0] is None:
            assert got is None
            continue
        assert got == (expected[0], expected[1])
        checked += 1
    assert checked > 350


def test_challenger_is_the_atr_stop_with_the_same_target_logic():
    """SADBHIN, 11 Nov: entry 3.09, ATR 0.1707 -> stop 2.83; no suitable resistance -> ATR target."""
    assert m.challenger_levels(3.09, 0.17074242509889112, 3.4, 3.4) == (2.83, 3.5)
    # Suitable resistance caps the target at the floor (1.4 x risk) at horizon 15.
    assert m.challenger_levels(100.0, 2.0, 110.0, 110.0) == (97.0, 104.2)
    assert m.challenger_levels(100.0, 70.0, 0, 0) is None        # stop would be negative
    assert m.levels_for_stop(100.0, 2.0, 100.0, 0, 0) is None    # stop not below entry
    assert m.levels_for_stop(100.0, 0.0, 90.0, 0, 0) is None     # no volatility


def test_shadow_versions_never_collide_with_the_production_label():
    """Calibration, readiness counts and training read TARGET_VERSION only."""
    assert {INC, CH} == {"stage2-shadow:net-excess-app-contract-v2:incumbent-levels-v1",
                         "stage2-shadow:net-excess-app-contract-v2:atr15-stop-v1"}
    assert TARGET_VERSION not in {INC, CH}
    source = (ROOT / "production_repository.py").read_text()
    assert f"target_version='{TARGET_VERSION}'" in source  # the readiness count is exact
    assert "place_order" not in (ROOT / "equity_stage2_maturation.py").read_text()
    report = (ROOT / "sql/stage2_shadow_outcomes_report.sql").read_text()
    assert f"'stage2-shadow:{m.SHADOW_LABEL_VERSION}:' || p.policy" in report


# ---------- parsing and labels ----------

def test_pending_row_parsing_takes_the_recorded_inputs():
    """ATR, levels, costs and decision time come from the ledger batch; a 0 cost stays 0."""
    decision = _decision(stored=["x"])
    assert decision["as_of_date"] == D0 and decision["atr"] == 2.0
    assert (decision["resistance20"], decision["resistance60"], decision["cost_bps"]) == (103.0, 103.0, 20.0)
    assert decision["evaluated_at"] == pd.Timestamp(EVALUATED)
    assert decision["stored_versions"] == {"x"}
    assert _decision(candidate=_candidate(costs={}))["cost_bps"] == m.DEFAULT_COST_BPS
    assert _decision(candidate=_candidate(costs={"round_trip_bps": 0}))["cost_bps"] == 0.0
    broken = _candidate()
    del broken["inputs_used"]["equity_capture"]
    with pytest.raises(KeyError):
        _decision(candidate=broken)


def test_the_trade_contract_is_the_apps_timing_on_the_nifty_calendar():
    """Entry window 10:09-10:24 (15 min after the decision), exit 15:15 on the 15th NIFTY session
    after D0; a holiday moves the exit; after 15:15 there is no entry window; a decision time on
    another day or a decision day NIFTY did not trade is a problem; too few sessions: awaiting."""
    daily, _ = _path()
    after = daily.loc[daily.index > pd.Timestamp(D0)].index
    contract, why = m.trade_contract(_decision(), daily, TODAY)
    assert why == "" and contract["decided_at"] == pd.Timestamp("2026-11-02 10:09")
    assert contract["entry_until"] == pd.Timestamp("2026-11-02 10:24")
    assert contract["exit_at"] == pd.Timestamp(after[14]) + pd.Timedelta(hours=15, minutes=15)
    assert contract["sessions"] == [D0] + [d.date() for d in after[:15]]
    holiday = daily.drop(after[3])
    moved, _ = m.trade_contract(_decision(), holiday, TODAY)
    assert moved["exit_at"].normalize() == pd.Timestamp(after[15]) and len(moved["sessions"]) == 16
    late = _candidate()
    late["inputs_used"]["evaluated_at"] = "2026-11-02T15:16:00+05:30"
    assert m.trade_contract(_decision(candidate=late), daily, TODAY) == (None, "no_entry_window")
    cut = _candidate()
    cut["inputs_used"]["evaluated_at"] = "2026-11-02T15:10:00+05:30"
    assert m.trade_contract(_decision(candidate=cut), daily, TODAY)[0]["entry_until"] == pd.Timestamp("2026-11-02 15:15")
    other_day = _candidate()
    other_day["inputs_used"]["evaluated_at"] = "2026-11-03T10:09:00+05:30"
    assert "is not on the decision day" in m.trade_contract(_decision(candidate=other_day), daily, TODAY)[1]
    assert "is not a regular NIFTY session" in m.trade_contract(_decision(), daily.drop(pd.Timestamp(D0)), TODAY)[1]
    early, why = m.trade_contract(_decision(), daily.loc[:after[13]], TODAY)   # 14 sessions: early window
    assert why == "" and (early["final"], early["exit_at"]) == (False, None)
    assert early["sessions"] == [D0] + [d.date() for d in after[:14]] and contract["final"] is True
    assert m.trade_contract(_decision(), daily.loc[:pd.Timestamp(D0) - pd.Timedelta(days=1)], TODAY) == (None, "awaiting")


def test_special_sessions_never_count_towards_the_horizon(monkeypatch):
    """A Muhurat (or any SPECIAL) session, weekend or not, is not one of the 15: the exit moves to
    the next regular session, and selection counts the same way."""
    daily, _ = _path()
    after = daily.loc[daily.index > pd.Timestamp(D0)].index
    monkeypatch.setitem(m.SPECIAL, str(after[3].date()), ([("18:00", "19:00")], "test"))
    sunday = pd.Timestamp(_days(D0, 11)[10]) - pd.Timedelta(days=1)      # 15 Nov: not in SPECIAL
    assert str(sunday.date()) not in m.SPECIAL
    weekend = pd.concat([daily, daily.iloc[[0]].set_axis([sunday])]).sort_index()
    assert m.exit_session(D0, weekend, TODAY) == after[15].date()
    assert m.completed_decisions([("x", D0)], weekend.loc[:after[14]], today=TODAY) == ([], 1)
    assert m.completed_decisions([("x", D0)], weekend.loc[:after[15]], today=TODAY) == (["x"], 0)
    contract, _ = m.trade_contract(_decision(), weekend, TODAY)
    assert after[3].date() not in contract["sessions"] and sunday.date() not in contract["sessions"]


def test_special_session_bars_on_the_path_are_checked_like_any_session(monkeypatch):
    """A Sunday special session inside the window never counts, but its bars are on the path: a bad
    print there (low 1.0, or high below open) is reported, never a stop; clean bars that reach the
    stop are a real stop; a special day the stock did not trade is fine."""
    daily, minutes = _path()
    sunday = pd.Timestamp("2026-11-08")
    monkeypatch.setitem(m.SPECIAL, "2026-11-08", ([("18:00", "19:00")], "test"))
    bars = pd.date_range("2026-11-08 18:00", periods=60, freq="min")
    clean = pd.DataFrame({"Open": 100.0, "High": 100.0, "Low": 100.0, "Close": 100.0, "Volume": 10.0}, index=bars)
    day_bar = pd.DataFrame({"Open": [100.0], "High": [100.0], "Low": [100.0], "Close": [100.0], "Volume": [600.0]},
                           index=[sunday])
    nifty_daily = pd.concat([daily, day_bar]).sort_index()

    def label(minute_rows, daily_row):
        notes = {}
        out = m.label_decision(_decision(), daily=pd.concat([daily, daily_row]).sort_index(),
                               minutes=pd.concat([minutes, minute_rows]).sort_index(), benchmark=nifty_daily,
                               benchmark_minutes=pd.concat([minutes, clean]).sort_index(), today=TODAY, notes=notes)
        return out, notes
    for field, value in (("Low", 1.0), ("High", 99.0)):
        bad = clean.copy()
        bad.iloc[30, bad.columns.get_loc(field)] = value
        out, notes = label(bad, day_bar)
        assert out == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["window_problem"] == 1, field
    dip, dip_day = clean.copy(), day_bar.copy()
    dip.iloc[30, dip.columns.get_loc("Low")] = 96.0
    dip_day["Low"] = 96.0
    out, _ = label(dip, dip_day)
    assert out[m.CHALLENGER]["outcome"] == "stop" and out[m.CHALLENGER]["outcome_date"] == "2026-11-08"
    out, notes = label(clean.iloc[0:0], day_bar.iloc[0:0])                # no stock bars that day
    assert out[m.INCUMBENT]["outcome"] == "horizon" and notes == {}


def test_the_recorded_entry_window_is_used_when_present():
    """The window the app showed (inputs.timing.entry_valid_until) ends the entry search; without
    a readable recorded value the same function's answer does."""
    shown = _candidate()
    shown["inputs_used"]["equity_capture"]["inputs"]["timing"] = {"entry_valid_until": "2026-11-02T10:12:00+05:30"}
    contract, _ = m.trade_contract(_decision(candidate=shown), _path()[0], TODAY)
    assert contract["entry_until"] == pd.Timestamp("2026-11-02 10:12")
    for broken in ("soon", "2026-11-02 10:12", None):                   # unreadable or naive: ignored
        shown["inputs_used"]["equity_capture"]["inputs"]["timing"] = {"entry_valid_until": broken}
        assert m.trade_contract(_decision(candidate=shown), _path()[0], TODAY)[0]["entry_until"] == \
            pd.Timestamp("2026-11-02 10:24")


def test_exit_session_needs_fifteen_completed_nifty_sessions_and_ignores_today():
    """14 sessions after D0: not yet. 15: the 15th date. A bar stamped today never counts."""
    daily, _ = _path()
    after = daily.loc[daily.index > pd.Timestamp(D0)]
    assert m.exit_session(D0, daily.loc[:after.index[13]], TODAY) is None
    assert m.exit_session(D0, daily.loc[:after.index[14]], TODAY) == after.index[14].date()
    assert m.exit_session(D0, daily.loc[:after.index[14]], after.index[14].date()) is None
    assert m.exit_session(D0, pd.DataFrame(), TODAY) is None      # empty Upstox answer
    assert m.exit_session(D0, None, TODAY) is None


def test_completed_evidence_drops_bars_stamped_today_or_later():
    """_before keeps only bars strictly before the run day."""
    daily, minutes = _path()
    cut = daily.index[10].date()
    assert m._before(daily, cut).index.max() < pd.Timestamp(cut)
    assert m._before(minutes, cut).index.max() < pd.Timestamp(cut)
    assert m._before(None, cut).empty and isinstance(m._before(None, cut).index, pd.DatetimeIndex)


def test_challenger_hits_its_target_while_the_wide_incumbent_times_out():
    """Same decision, two policies: 105 spike on session 5 > challenger target 104.86 < 128."""
    daily, minutes = _path(jump_day=5)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)
    inc, ch = labels[m.INCUMBENT], labels[m.CHALLENGER]
    assert inc["outcome"] == "horizon" and (inc["stop"], inc["target"]) == (80.0, 128.0)
    assert ch["outcome"] == "target" and (ch["stop"], ch["target"]) == (97.0, 104.86)
    assert (inc["target_version"], ch["target_version"]) == (INC, CH)
    assert inc["entry_quality"] == m.ENTRY_QUALITY and inc["cost_bps"] == 20.0
    assert inc["entry_timestamp"] == "2026-11-02T10:10:00" and inc["fill"] == "time_exit_open"
    assert inc["net_return"] == pytest.approx(-0.002)            # flat path, 20 bps costs
    assert ch["net_return"] == pytest.approx(104.86 / 100 - 1 - 0.002)
    assert inc["excess_return"] is not None


def test_a_late_touch_inside_the_horizon_still_counts():
    """Spike on session 14 (the last one in the window) hits the challenger target."""
    daily, minutes = _path(jump_day=14)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)
    assert labels[m.CHALLENGER]["outcome"] == "target"


def test_a_dip_stops_the_challenger_only_and_fills_at_the_stop():
    """96 low inside a minute that opens at 100: stop 97 is reached in the bar -> fill at 97."""
    daily, minutes = _path(drop_day=3)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)
    ch = labels[m.CHALLENGER]
    assert ch["outcome"] == "stop" and labels[m.INCUMBENT]["outcome"] == "horizon"
    assert ch["exit"] == 97.0 and ch["fill"] == "stop"


def test_a_gap_through_the_stop_fills_at_the_open():
    """Session 3 opens at 90, below stop 97: exit 90, not 97 (production label would say 97)."""
    daily, minutes = _path(gap_day=3)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)
    ch = labels[m.CHALLENGER]
    assert ch["outcome"] == "stop" and ch["exit"] == 90.0 and ch["fill"] == "gap_open"
    assert ch["net_return"] == pytest.approx(0.90 - 1 - 0.002)
    assert ch["excess_return"] == pytest.approx(ch["net_return"] - ch["benchmark_return"])
    assert labels[m.INCUMBENT]["outcome"] == "horizon"           # stop 80 never reached


EARLY = D0 + dt.timedelta(days=8)    # Tue 10 Nov: sessions 0-5 (2-6 and 9 Nov) completed


def test_window_end_is_the_exit_session_once_completed_else_the_last_completed_session():
    """Final at the 15th session; before it, the last completed session from the decision day on."""
    daily, _ = _path()
    after = [d.date() for d in daily.index if d.date() > D0]
    assert m.window_end(D0, daily, TODAY) == (after[14], True)
    assert m.window_end(D0, daily, EARLY) == (dt.date(2026, 11, 9), False)
    assert m.window_end(D0, daily, D0 + dt.timedelta(days=1)) == (D0, False)   # the decision day only
    assert m.window_end(D0, daily, D0) == (None, False) and m.window_end(D0, None, TODAY) == (None, False)


def test_an_early_pair_that_already_exited_is_the_full_windows_labels():
    """Both stops reached inside one bar on session 3 (Thu 5 Nov, low 79): labelled once 5 sessions
    have completed after the exit (13 Nov run: 6, 9-12 Nov) exactly as on 2 Dec, except that the
    label window ends at the last completed session; not on 12 Nov (4 sessions), counted open."""
    daily, minutes = _path(drop_day=3, drop_to=79.0)
    early = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                             benchmark_minutes=minutes, today=dt.date(2026, 11, 13))
    full = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                            benchmark_minutes=minutes, today=TODAY)
    for policy in m.POLICIES:
        assert early[policy]["outcome"] == "stop" and early[policy]["fill"] == "stop"
        assert early[policy] == {**full[policy], "label_end_date": "2026-11-12"}
        assert full[policy]["label_end_date"] > "2026-11-20"
    notes = {}
    unsettled = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                                 benchmark_minutes=minutes, today=dt.date(2026, 11, 12), notes=notes)
    assert unsettled == {policy: None for policy in m.POLICIES} and notes == {"open": 1}
    assert m.EARLY_SETTLE_SESSIONS == 5


def test_an_early_exit_through_a_gap_is_left_to_the_full_window():
    """Both stops gapped through at the session-3 open (what an unadjusted split looks like): not
    stored early even 5 sessions on (counted open); the full window labels the same gap."""
    daily, minutes = _path(gap_day=3, gap_to=78.0)
    notes = {}
    early = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                             benchmark_minutes=minutes, today=dt.date(2026, 11, 13), notes=notes)   # settled
    assert early == {policy: None for policy in m.POLICIES} and notes == {"open": 1}
    full = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                            benchmark_minutes=minutes, today=TODAY)
    assert {full[policy]["fill"] for policy in m.POLICIES} == {"gap_open"}
    touched = daily.copy()
    touched.loc[pd.Timestamp(dt.date(2026, 11, 3)), "Low"] = 79.0    # a daily-only touch before the gap
    notes = {}
    m.label_decision(_decision(), daily=touched, minutes=minutes, benchmark=daily, benchmark_minutes=minutes,
                     today=EARLY, notes=notes)
    assert notes["basis_problems"][0]["error_kind"] == "TouchDisagreement"   # still checked up to the exit
    up = _custom_path({3: {0: (110.0, 110.0)}})                 # a gap over the challenger target
    trade = m._walk(m.trade_contract(_decision(), up[0], EARLY)[0], up[1], 97.0, 104.86)
    assert trade["outcome"] == "target" and trade["gapped"] is True


def test_an_entry_minute_stop_is_the_same_in_the_early_and_full_windows():
    """The stop is reached inside the entry bar itself: both windows exit there."""
    daily, minutes = _custom_path({0: {55: (100.0, 96.0)}})    # the 10:10 entry bar dips to 96
    early_contract = m.trade_contract(_decision(), daily, EARLY)[0]
    full_contract = m.trade_contract(_decision(), daily, TODAY)[0]
    early, full = m._walk(early_contract, minutes, 97.0, 104.86), m._walk(full_contract, minutes, 97.0, 104.86)
    assert early == full and early["exit_at"] == pd.Timestamp("2026-11-02 10:10") and early["outcome"] == "stop"


def test_an_early_window_never_ends_three_weeks_after_the_decision_day():
    """Missing NIFTY sessions (a holiday cluster) can leave 15 sessions incomplete 24 days on: an
    early label then would look like a full-window one in the outcomes report, so it waits."""
    daily, minutes = _path(drop_day=3, drop_to=79.0, sessions=25)
    after = daily.loc[daily.index > pd.Timestamp(D0)].index
    bench = daily.drop(after[1:5])
    today = D0 + dt.timedelta(days=22)                        # the window ends exactly 21 days on
    contract = m.trade_contract(_decision(), bench, today)[0]
    assert contract["final"] is False and contract["sessions"][-1] == D0 + dt.timedelta(days=m.EARLY_LAST_DAYS)
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=bench,
                              benchmark_minutes=minutes, today=today, notes=notes)
    assert labels == {policy: None for policy in m.POLICIES} and notes == {"open": 1}


def test_an_early_window_with_a_policy_still_running_stores_nothing_and_counts_open():
    """The challenger stopped on session 3; the incumbent (80/128) is still running: no label, one
    `open`, nothing reported. With both still running it is `open` too."""
    for path in (_path(drop_day=3), _path()):
        daily, minutes = path
        notes = {}
        labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                                  benchmark_minutes=minutes, today=EARLY, notes=notes)
        assert labels == {policy: None for policy in m.POLICIES}
        assert notes == {"open": 1}


def test_an_early_window_runs_the_data_checks_on_the_sessions_so_far():
    """Missing minute bars, a daily-only touch of a running trade, and a rescaled history are each
    caught before the horizon completes (reported like the full window's)."""
    daily, minutes = _path()
    gap = minutes.loc[minutes.index.normalize() != pd.Timestamp(dt.date(2026, 11, 4))]
    notes = {}
    m.label_decision(_decision(), daily=daily, minutes=gap, benchmark=daily, benchmark_minutes=minutes,
                     today=EARLY, notes=notes)
    assert notes["window_problem"] == 1 and "no minute bars on 2026-11-04" in notes["basis_problems"][0]["message"]
    touched = daily.copy()
    touched.loc[pd.Timestamp(dt.date(2026, 11, 4)), "Low"] = 79.0       # daily shows a stop the minutes do not
    notes = {}
    m.label_decision(_decision(), daily=touched, minutes=minutes, benchmark=daily, benchmark_minutes=minutes,
                     today=EARLY, notes=notes)
    assert notes["basis_problems"][0]["error_kind"] == "TouchDisagreement" and "open" not in notes
    for day in (dt.date(2026, 11, 9), dt.date(2026, 11, 3)):    # the last session; before an early exit
        touched = (_path(drop_day=3, drop_to=79.0) if day.day == 3 else (daily, minutes))[0].copy()
        touched.loc[pd.Timestamp(day), "Low"] = 79.0
        notes = {}
        labels = m.label_decision(_decision(), daily=touched, minutes=_path(drop_day=3, drop_to=79.0)[1]
                                  if day.day == 3 else minutes, benchmark=daily, benchmark_minutes=minutes,
                                  today=EARLY, notes=notes)
        assert notes["basis_problems"][0]["error_kind"] == "TouchDisagreement", day
        assert labels == {policy: None for policy in m.POLICIES}
    notes = {}
    m.label_decision(_decision(), daily=daily * 0.5, minutes=minutes, benchmark=daily, benchmark_minutes=minutes,
                     today=EARLY, notes=notes)
    assert notes["basis_mismatch"] == 1


def test_missing_minute_evidence_on_any_session_labels_neither_policy_and_is_reported():
    """A session with a daily bar but no minute bars is a data gap: no label for either policy
    (the pair stays together), reported as a window problem; retried later."""
    daily, minutes = _path(jump_day=5)
    touch_day = daily.loc[daily["High"] >= 105].index[0]
    minutes = minutes.loc[minutes.index.normalize() != touch_day]
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["window_problem"] == 1
    assert notes["basis_problems"][0]["message"] == f"no minute bars on {touch_day.date()}"


def test_a_stop_only_the_minute_bars_show_is_never_missed():
    """ChatGPT P1 (a): a minute low through the challenger stop on a day whose daily low stays
    above it. The production label reads minutes only on daily-touch days and calls it a time
    exit; here the feeds' disagreement is reported and neither policy is labelled."""
    daily, minutes = _custom_path({5: {200: (100.0, 96.0)}})       # minute low 96 < stop 97
    day = minutes.index[(minutes["Low"] <= 97).to_numpy()][0].normalize()
    daily.loc[day, "Low"] = 99.0                                     # the daily bar never shows it
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["window_problem"] == 1
    assert notes["basis_problems"][0] == {
        "observation_id": "obs-1", "error_kind": "TouchDisagreement",
        "message": f"the daily and minute bars disagree on the stop touch on {day.date()} (daily no hit)"}


def test_a_touch_only_the_daily_bar_shows_is_ambiguous_too():
    """The reverse: the daily high reaches the challenger target, no minute does."""
    daily, minutes = _path()
    day = daily.loc[daily.index > pd.Timestamp(D0)].index[4]
    daily.loc[day, "High"] = 106.0
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["basis_problems"][0]["message"].endswith(f"target touch on {day.date()} (daily hit)")


def test_one_bar_reaching_both_levels_is_a_stop():
    """Conservative: a minute whose low reaches the stop and whose high reaches the target ends
    the challenger at the stop (the order inside a minute is unknown)."""
    daily, minutes = _custom_path({4: {200: (100.0, 100.0)}})
    bar = minutes.index[minutes.index.normalize() == pd.Timestamp(_days(D0, 5)[4])][200]
    minutes.loc[bar, ["Low", "High"]] = [96.0, 106.0]
    daily.loc[bar.normalize(), ["Low", "High"]] = [96.0, 106.0]
    ch = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                          benchmark_minutes=minutes, today=TODAY)[m.CHALLENGER]
    assert (ch["outcome"], ch["exit"], ch["fill"]) == ("stop", 97.0, "stop")


def test_levels_reached_exactly_count_and_an_open_exactly_at_the_stop_is_no_gap():
    """A low exactly at the stop is a stop at the stop; a high exactly at the target is a target;
    a bar opening exactly at the stop fills at the stop (no gap), its NIFTY end at the close."""
    for bar, outcome, fill in (((100.0, 97.0), "stop", "stop"), ((100.0, 104.86), "target", "target"),
                               ((97.0, 96.0), "stop", "stop")):
        daily, minutes = _custom_path({4: {200: bar}})
        ch = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY)[m.CHALLENGER]
        assert (ch["outcome"], ch["fill"]) == (outcome, fill), bar
        assert ch["exit"] == (97.0 if outcome == "stop" else 104.86)
        assert ch["label_end_date"] == _days(D0, 16)[15].isoformat()      # the window, not the exit day
        assert ch["outcome_date"] == _days(D0, 5)[4].isoformat()
        assert ch["benchmark_end"] == ch["exit_timestamp"]


def test_an_entry_exactly_at_a_level_is_outside_it():
    """The 10:10 open exactly at the challenger's 97 stop is not strictly inside its levels."""
    daily, minutes = _custom_path({0: {55: (97.0, 100.0)}})
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels[m.CHALLENGER] is None and labels[m.INCUMBENT] is not None and notes == {"outside_levels": 1}


def test_an_invalid_daily_bar_in_the_window_is_reported():
    """A daily bar whose high is below its own open is bad data, like a bad minute bar."""
    daily, minutes = _path()
    day = daily.loc[daily.index > pd.Timestamp(D0)].index[5]
    daily.loc[day, "High"] = 99.0
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["basis_problems"][0]["message"] == f"invalid bars on {day.date()}"


def test_disagreements_after_the_outcome_do_not_matter():
    """The challenger stops on session 3; a daily-only high on session 8 is after its exit (but
    inside the incumbent's window, whose 128 target it does not reach): both labelled."""
    daily, minutes = _path(drop_day=3)
    daily.loc[daily.loc[daily.index > pd.Timestamp(D0)].index[7], "High"] = 106.0
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY)
    assert labels[m.CHALLENGER]["outcome"] == "stop" and labels[m.INCUMBENT]["outcome"] == "horizon"


def test_no_bar_in_the_entry_window_is_no_trade_never_a_later_day():
    """ChatGPT P1 (b): the decision-day minutes stop at 10:00 (before the 10:09 decision), or the
    stock does not trade 10:10-10:24: no fill, counted, neither policy labelled. The production
    label would enter at the next day's 09:15 open."""
    daily, minutes = _path()
    day = minutes.index.normalize() == pd.Timestamp(D0)
    for cut in (minutes.loc[~day | (minutes.index <= pd.Timestamp("2026-11-02 10:00"))],
                minutes.drop(pd.date_range("2026-11-02 10:10", "2026-11-02 10:24", freq="min"))):
        notes = {}
        labels = m.label_decision(_decision(), daily=daily, minutes=cut, benchmark=daily,
                                  benchmark_minutes=minutes, today=TODAY, notes=notes)
        assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes == {"no_fill": 1}
    later = minutes.drop(pd.date_range("2026-11-02 10:10", "2026-11-02 10:23", freq="min"))
    label = m.label_decision(_decision(), daily=daily, minutes=later, benchmark=daily,
                             benchmark_minutes=minutes, today=TODAY)[m.INCUMBENT]
    assert label["entry_timestamp"] == "2026-11-02T10:24:00"          # the window's last minute


def test_the_time_exit_is_the_15_15_open_of_the_15th_session_after_the_decision():
    """ChatGPT P1 (c): the window runs to 15:15 on the 15th session after D0 (the session
    completed_decisions waits for), so a spike on that day at 15:14 still hits the challenger
    target, one at 15:15 does not; the time exit sells at the 15:15 open."""
    after = _days(D0, 16)[1:]
    for minute, outcome in ((359, "target"), (360, "horizon")):     # 15:14, 15:15
        daily, minutes = _custom_path({15: {minute: (100.0, 105.0)}})
        labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                                  benchmark_minutes=minutes, today=TODAY)
        ch = labels[m.CHALLENGER]
        assert ch["outcome"] == outcome and ch["label_end_date"] == after[14].isoformat()
    inc = labels[m.INCUMBENT]
    assert inc["exit_timestamp"] == f"{after[14]}T15:15:00" and inc["fill"] == "time_exit_open"
    assert (inc["entry_date"], inc["horizon_sessions"]) == (D0.isoformat(), 15)


def test_a_time_exit_without_a_bar_from_15_15_sells_at_the_last_close_just_before_it():
    """No bar 15:15-15:20 on the exit day: the last bar 15:10-15:14, at its close (not its open);
    the benchmark then ends at NIFTY's close of that minute. A feed that stops earlier (11:00) is
    never an exit hours early: no label for either policy, reported."""
    daily, minutes = _custom_path({15: {356: (100.0, 101.0)}})       # 15:11 closes at 101
    last = pd.Timestamp(_days(D0, 16)[15])
    on_day = minutes.index.normalize() == last
    stamp = (last + pd.Timedelta(hours=15, minutes=11)).isoformat()
    for resumes in (None, "15:22"):                  # a bar after 15:20 is too late to be the exit
        gone = on_day & (minutes.index >= last + pd.Timedelta(hours=15, minutes=12))
        if resumes:
            gone &= minutes.index < pd.Timestamp(f"{last.date()} {resumes}")
        label = m.label_decision(_decision(), daily=daily, minutes=minutes.drop(minutes.index[gone]),
                                 benchmark=daily, benchmark_minutes=minutes, today=TODAY)[m.INCUMBENT]
        assert (label["fill"], label["exit_timestamp"], label["benchmark_end"]) == ("time_exit_last_close", stamp, stamp)
        assert label["exit"] == 101.0
    early = minutes.drop(minutes.index[on_day & (minutes.index >= last + pd.Timedelta(hours=11))])
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=early, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["basis_problems"][0]["message"] == f"no minute bar within 5 minutes of the {last.date()} 15:15 time exit"


def test_an_entry_already_through_a_level_skips_only_that_policy():
    """The 10:10 entry bar opens at 96.5, below the challenger's 97 stop (the scan quoted 100):
    that policy has no valid trade (counted outside_levels, never retried into a label); the
    incumbent, 80-128, is labelled from the same fetch."""
    daily, minutes = _custom_path({0: {55: (96.5, 100.0)}})
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels[m.CHALLENGER] is None and labels[m.INCUMBENT]["entry"] == 96.5
    assert notes == {"outside_levels": 1}


def test_bars_must_be_unique_ordered_finite_and_consistent():
    """Direct: duplicated or unordered stamps and impossible OHLC fail; clean bars pass."""
    _, minutes = _path()
    day = minutes.iloc[:375]
    assert m._bars_valid(day)
    assert not m._bars_valid(pd.concat([day.iloc[:2], day.iloc[1:]]))   # ordered, one stamp twice
    assert not m._bars_valid(day.iloc[::-1])
    low_above = day.copy()
    low_above.iloc[3, low_above.columns.get_loc("Low")] = 100.5          # above the high too
    assert not m._bars_valid(low_above)
    above_close = day.copy()                                             # low 98 > close 96, < high
    above_close.iloc[3] = [100.0, 100.0, 98.0, 96.0, 1000.0]
    assert not m._bars_valid(above_close)
    zero = day.copy()
    zero.iloc[3, :4] = 0.0                                               # consistent but no price
    assert not m._bars_valid(zero)


def test_a_window_problem_in_a_run_is_reported_and_stores_nothing(monkeypatch):
    """Run level: a minute stop the daily bar does not show makes the run PARTIAL with the reason."""
    fetch = Fetch()
    fetch.daily, fetch.minutes = _custom_path({5: {200: (100.0, 96.0)}})
    day = fetch.minutes.index[(fetch.minutes["Low"] <= 97).to_numpy()][0].normalize()
    fetch.daily.loc[day, "Low"] = 99.0
    real = fetch.day
    clean, _ = _custom_path({})
    fetch.day = lambda c, t, key, s_, e: clean.loc[pd.Timestamp(s_):pd.Timestamp(e)] if key == m.NIFTY_KEY \
        else real(c, t, key, s_, e)
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["window_problem"], summary["stored"], summary["status"]) == (1, 0, "PARTIAL")
    (_source, severity, _code, message, detail), = repo.events
    assert severity == "WARNING" and message.endswith("0 decision failures, 1 label-window problems")
    assert detail["failures"][0]["error_kind"] == "TouchDisagreement"


def test_a_label_without_a_benchmark_return_is_not_stored():
    """No NIFTY evidence: excess unknown -> no label (retried later)."""
    daily, minutes = _path(jump_day=5)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=None,
                            benchmark_minutes=None, today=TODAY)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}


def test_invalid_challenger_levels_give_no_label():
    """An ATR so large the challenger stop would be <= 0 is never labelled."""
    huge = _candidate()
    huge["inputs_used"]["equity_capture"]["inputs"]["atr_val"] = 80.0
    daily, minutes = _path()
    labels = m.label_decision(_decision(candidate=huge), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY)
    assert labels[m.CHALLENGER] is None and labels[m.INCUMBENT] is not None


# ---------- the run ----------

class _Conn:
    """A DB-API connection stand-in: records executemany batches and commits on its repo."""

    def __init__(self, repo):
        """Bound to the recording repo."""
        self.repo = repo

    def cursor(self):
        """The connection is its own cursor (context manager)."""
        return self

    def __enter__(self):
        """Enter the cursor block."""
        return self

    def __exit__(self, *exc):
        """Leave the cursor block."""
        return False

    def executemany(self, sql, rows):
        """Record a batch (or fail like a missing table)."""
        if self.repo.connect_error is not None:
            raise self.repo.connect_error
        self.repo.batches.append((sql, list(rows)))

    def commit(self):
        """Count commits."""
        self.repo.commits += 1


class Repo:
    """Records label writes, quality events and disposition batches."""

    def __init__(self):
        """Start empty."""
        self.saved, self.events, self.batches = [], [], []
        self.commits, self.connect_error = 0, None

    @contextlib.contextmanager
    def connect(self):
        """One recording connection."""
        yield _Conn(self)

    @property
    def dispositions(self):
        """Every disposition row written, as (observation_id, disposition, detail dict)."""
        return [(row[0], row[2], json.loads(row[3])) for _sql, rows in self.batches for row in rows]

    def save_prediction_target(self, observation_id, target):
        """Append-only label write."""
        self.saved.append((observation_id, target["target_version"], target["outcome"], target))

    def record_quality_event(self, *args):
        """Quality index entry."""
        self.events.append(args)

    def archive_corporate_actions(self, isin, actions):
        """The corporate-actions archive (terminal mark for held-back decisions)."""
        self.archived = [*getattr(self, "archived", []), (isin, list(actions))]
        return len(actions)


class Fetch:
    """Upstox history fakes; `fail` maps an instrument to an exception; `log` is shared with sleep.

    NIFTY gets the same bars unless `bench_minutes` is set; `actions` maps an instrument to its
    corporate actions (none by default)."""

    def __init__(self, fail=None):
        """Synthetic path with a session-5 spike."""
        self.daily, self.minutes = _path(jump_day=5)
        self.bench_minutes = None
        self.actions = {}
        self.calls, self.fail, self.log = [], fail or {}, []

    def corporate(self, client, token, key):
        """Corporate actions of one instrument (an exception in `actions` is raised)."""
        self.calls.append(("actions", key))
        self.log.append("actions")
        found = self.actions.get(key, [])
        if isinstance(found, Exception):
            raise found
        return found

    def day(self, client, token, key, start, end):
        """Daily bars from start to end."""
        self.calls.append(("daily", key, start, end))
        self.log.append("daily")
        if key in self.fail:
            raise self.fail[key]
        return self.daily.loc[pd.Timestamp(start):pd.Timestamp(end)]

    def minute(self, client, token, key, start, end):
        """One-minute bars from start to end (inclusive days)."""
        self.calls.append(("minutes", key, start, end))
        self.log.append("minutes")
        source = self.bench_minutes if key == m.NIFTY_KEY and self.bench_minutes is not None else self.minutes
        return source.loc[pd.Timestamp(start):pd.Timestamp(end) + pd.Timedelta(days=1)]


def _select(monkeypatch, rows, *, missing=(), early=()):
    """Fake the selection queries over raw `rows` (pending) and `early` (open passes for an early
    check); ids in `missing` have no ledger entry."""
    monkeypatch.setattr(m, "pending_shadow_passes", lambda repo_, today: [(r[0], r[1]) for r in rows])
    monkeypatch.setattr(m, "early_shadow_passes",
                        lambda repo_, today, limit: [(r[0], r[1]) for r in early][:limit])
    # Like DECISIONS_SQL: newest decision day first.
    monkeypatch.setattr(m, "decision_rows", lambda repo_, ids: sorted(
        (r for r in [*rows, *early] if r[0] in ids and r[0] not in missing), key=lambda r: (-r[1].toordinal(), r[0])))


def _run(monkeypatch, rows, *, fetch=None, environ=ENABLED, check_lease=None, clock=None, early=()):
    """One maturation run over raw pending `rows` (and `early` open passes) with fake fetchers;
    sleeps go to fetch.log."""
    repo, fetch = Repo(), fetch or Fetch()
    _select(monkeypatch, rows, early=early)
    summary = m.mature_shadow_passes(
        repo, None, "token", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
        fetch_actions=fetch.corporate,
        check_lease=check_lease, environ=environ, sleep=lambda s: fetch.log.append(("sleep", s)),
        **({"clock": clock} if clock else {}))
    return summary, repo, fetch


def test_switch_off_does_nothing(monkeypatch):
    """Default: no query, no request, no write."""
    monkeypatch.setattr(m, "pending_shadow_passes", lambda *a, **k: pytest.fail("queried"))
    summary = m.mature_shadow_passes(Repo(), None, "t", today=TODAY, fetch_daily=None,
                                     fetch_minutes=None, environ={})
    assert summary == {"status": "DISABLED", "reason": f"{m.ENABLE_ENV} is not enabled"}


def test_run_stores_both_policy_labels_with_a_pause_before_every_request(monkeypatch):
    """One decision -> two labels with excess return; NIFTY daily once; minutes end at the horizon."""
    summary, repo, fetch = _run(monkeypatch, [_row()])
    assert summary["status"] == "SUCCESS" and summary["stored"] == 2 and summary["pending"] == 1
    assert sorted(s[:3] for s in repo.saved) == sorted([("obs-1", INC, "horizon"), ("obs-1", CH, "target")])
    assert all(s[3]["excess_return"] is not None for s in repo.saved)
    pause = ("sleep", s2.REQUEST_PAUSE_SECONDS)
    assert fetch.log == [pause, "daily", pause, "actions", pause, "daily", pause, "minutes", pause, "minutes"]
    assert [c[1] for c in fetch.calls] == [m.NIFTY_KEY, "NSE_EQ|SYN", "NSE_EQ|SYN", "NSE_EQ|SYN", m.NIFTY_KEY]
    after = fetch.daily.loc[fetch.daily.index > pd.Timestamp(D0)].index
    assert fetch.calls[1] == ("actions", "NSE_EQ|SYN")             # before any stock history
    assert fetch.calls[2][2:] == (D0.replace(day=1) - dt.timedelta(days=m.TICK_LOOKBACK_DAYS), TODAY - dt.timedelta(days=1))
    assert fetch.calls[3][2:] == fetch.calls[4][2:] == (D0, after[14].date())   # NIFTY: same window
    assert repo.events == []


def test_two_scans_of_one_stock_day_share_one_history_fetch(monkeypatch):
    """10:07 and 14:37 passes of the same stock and day: one daily and one minute request each."""
    second = _candidate(decision_id="obs-2")
    second["inputs_used"]["evaluated_at"] = "2026-11-02T09:09:00+00:00"
    summary, repo, fetch = _run(monkeypatch, [_row(), _row(obs="obs-2", candidate=second)])
    assert summary["stored"] == 4
    assert [c[0] for c in fetch.calls] == ["daily", "actions", "daily", "minutes", "minutes"]


def test_an_already_stored_policy_is_not_written_again(monkeypatch):
    """Retry after a partial label writes only the missing policy (labels are immutable)."""
    summary, repo, _ = _run(monkeypatch, [_row(stored=[INC])])
    assert [s[1] for s in repo.saved] == [CH]
    assert (summary["stored"], summary["already_stored"]) == (1, 1)


def test_an_incomplete_horizon_awaits_sessions_without_stock_requests(monkeypatch):
    """Too few NIFTY sessions since the decision (3 of 15): no stock request, no write, no failure."""
    fetch = Fetch()
    recent = fetch.daily.index[-4].date()
    summary, repo, fetch = _run(monkeypatch, [_row(day=recent)], fetch=fetch)
    assert (summary["awaiting_sessions"], summary["selected"]) == (1, 0)
    assert summary["status"] == "SUCCESS" and repo.saved == [] and [c[1] for c in fetch.calls] == [m.NIFTY_KEY]


def test_a_stock_that_stopped_trading_in_the_window_is_counted_not_reported(monkeypatch):
    """NIFTY complete but the stock's daily bars stop after D0+10 (a suspension): no label for
    either policy, counted as no_trading; the run stays SUCCESS (a fact, not a data error)."""
    fetch = Fetch()
    cut = pd.Timestamp(D0) + pd.Timedelta(days=10)
    real, short = fetch.day, fetch.daily.loc[:cut]
    fetch.day = lambda c, t, key, s_, e: real(c, t, key, s_, e) if key == m.NIFTY_KEY else short
    nifty_minutes = fetch.minutes
    fetch.bench_minutes = nifty_minutes
    fetch.minutes = nifty_minutes.loc[nifty_minutes.index < cut + pd.Timedelta(days=1)]
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["no_trading"], summary["status"], repo.saved, repo.events) == (1, "SUCCESS", [], [])


def test_a_daily_bar_missing_while_minutes_traded_is_a_reported_gap():
    """The daily feed lacks a session the minutes have: a data gap, not a suspension."""
    daily, minutes = _path()
    gap = daily.loc[daily.index > pd.Timestamp(D0)].index[6]
    notes = {}
    labels = m.label_decision(_decision(), daily=daily.drop(gap), minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["basis_problems"][0]["message"] == f"no daily bar on {gap.date()} (minute bars present)"


def test_completed_decisions_fill_the_cap_while_waiting_ones_take_no_slot():
    """Holiday cluster: 70 newest still waiting, 5 older complete -> the 5 are selected."""
    daily, _ = _path(sessions=40)
    last = daily.index.max().date()
    waiting = [(f"w{i}", last - dt.timedelta(days=1)) for i in range(70)]
    done = [(f"d{i}", D0) for i in range(5)]
    selected, awaiting = m.completed_decisions(waiting + done, daily, today=TODAY, limit=60)
    assert selected == [f"d{i}" for i in range(5)] and awaiting == 70
    sessions = sorted(daily.index.normalize())
    edge = sessions[-16].date()            # exactly 15 sessions after it: complete
    short = sessions[-15].date()           # 14 sessions after it: still waiting
    assert m.completed_decisions([("e", edge), ("s", short)], daily, today=TODAY) == (["e"], 1)


def test_over_the_cap_half_newest_and_half_the_oldest_with_daily_tie_shuffles():
    """Newest first: 40 on D0+1, then 40 on D0. The 30 newest always; the other 30 all from D0
    (closest to expiry); which D0 ties win changes by day, never repeating within a run."""
    daily, _ = _path(sessions=40)
    newer = [(f"n{i}", D0 + dt.timedelta(days=1)) for i in range(40)]
    older = [(f"o{i}", D0) for i in range(40)]
    picks = [m.completed_decisions(newer + older, daily, today=TODAY + dt.timedelta(days=k), limit=60)[0]
             for k in range(3)]
    for picked in picks:
        assert picked[:30] == [f"n{i}" for i in range(30)] and len(set(picked)) == 60
        assert all(x.startswith("o") for x in picked[30:])
    assert len({tuple(sorted(p_[30:])) for p_ in picks}) > 1          # ties reshuffled by day
    assert m.completed_decisions(newer + older, daily, today=TODAY, limit=1)[0] == ["n0"]
    assert m.completed_decisions(older[:60], daily, today=TODAY, limit=60)[0] == [f"o{i}" for i in range(40)]


def test_selection_rotates_on_the_run_day(monkeypatch):
    """The run hands its own date to the selection (the tie shuffle changes daily)."""
    seen = []

    def spy(pending, benchmark, *, today, limit=m.MAX_DECISIONS_PER_RUN):
        """Record the date; select nothing."""
        seen.append(today)
        return [], 0
    monkeypatch.setattr(m, "completed_decisions", spy)
    summary, _, _ = _run(monkeypatch, [_row()])
    assert seen == [TODAY] and summary["selected"] == 0


def test_an_empty_stock_answer_is_deferred_not_failed(monkeypatch):
    """HTTP 200 with no candles for the stock (benchmark fine): deferred, run stays SUCCESS."""
    fetch = Fetch()
    real = fetch.day
    fetch.day = lambda c, t, key, s, e: real(c, t, key, s, e) if key == m.NIFTY_KEY else pd.DataFrame()
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["deferred"] == 1 and summary["status"] == "SUCCESS" and repo.events == []


def test_an_empty_benchmark_fails_the_run_before_stock_requests(monkeypatch):
    """No NIFTY history: FAILED, no stock request, no label, an ERROR event."""
    fetch = Fetch()
    fetch.daily = fetch.daily.iloc[0:0]
    summary, repo, fetch = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["status"] == "FAILED" and len(fetch.calls) == 1 and repo.saved == []
    assert repo.events[0][1] == "ERROR"


def test_a_failed_stock_is_contained_and_reported(monkeypatch):
    """One stock's fetch error: PARTIAL (a WARNING event), the other stock still labelled."""
    fetch = Fetch(fail={"NSE_EQ|BAD": ValueError("HTTP 200 error body")})
    summary, repo, _ = _run(monkeypatch, [_row(obs="obs-bad", key="NSE_EQ|BAD"), _row()], fetch=fetch)
    assert summary["status"] == "PARTIAL" and summary["failed"] == 1 and summary["stored"] == 2
    (source, severity, code, _message, detail), = repo.events
    assert (source, severity, code) == ("scheduled_stage2_maturation", "WARNING", "STAGE2_MATURATION_FAILED")
    assert detail["failures"][0]["observation_id"] == "obs-bad"


def test_a_malformed_row_is_counted_and_never_stops_the_run(monkeypatch):
    """A batch entry missing its capture inputs: one failure, the next decision still labelled."""
    broken = _candidate(decision_id="obs-x")
    del broken["inputs_used"]["equity_capture"]
    summary, repo, _ = _run(monkeypatch, [_row(obs="obs-x", candidate=broken), _row()])
    assert summary["failed"] == 1 and summary["stored"] == 2 and summary["status"] == "PARTIAL"
    assert repo.events[0][4]["failures"][0] == {"observation_id": "obs-x", "error_kind": "KeyError",
                                                "message": "'equity_capture'"}


def test_a_rejected_token_stops_the_run(monkeypatch):
    """PermissionError: no more requests with a rejected token; FAILED, not raised."""
    fetch = Fetch(fail={"NSE_EQ|DENIED": PermissionError("Upstox rejected the Analytics Token")})
    summary, repo, fetch = _run(monkeypatch, [_row(obs="o-d", key="NSE_EQ|DENIED"), _row()], fetch=fetch)
    assert summary["status"] == "FAILED" and summary["error_type"] == "PermissionError"
    assert len(fetch.calls) == 3 and repo.saved == [] and len(repo.events) == 1


def _lease_valid_for(checks: int):
    """A lease that is lost after `checks` successful checks."""
    calls = []

    def lease():
        """Raise once the allowance is used."""
        calls.append(1)
        if len(calls) > checks:
            raise RuntimeError("Collector lease was lost; fenced worker stopped")
    return lease


def _fenced_run(monkeypatch, checks):
    """A run whose lease is lost after `checks` checks; returns (repo, fetch)."""
    repo, fetch = Repo(), Fetch()
    _select(monkeypatch, [_row()])
    with pytest.raises(s2.LeaseLost):
        m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
                               fetch_actions=fetch.corporate,
                               check_lease=_lease_valid_for(checks), environ=ENABLED, sleep=lambda s: None)
    return repo, fetch


def test_a_lease_lost_before_the_write_stops_with_nothing_saved(monkeypatch):
    """Checks 1-2 pass (run start, decision start); the pre-write check fails: nothing saved."""
    repo, fetch = _fenced_run(monkeypatch, 2)
    assert repo.saved == [] and repo.events == []
    assert [c[0] for c in fetch.calls] == ["daily", "actions", "daily", "minutes", "minutes"]


def test_a_lease_lost_at_a_decision_start_stops_before_its_requests(monkeypatch):
    """Only the run-start check passes: the stock is never fetched."""
    repo, fetch = _fenced_run(monkeypatch, 1)
    assert [c[1] for c in fetch.calls] == [m.NIFTY_KEY] and repo.saved == []


def test_a_fenced_failure_writes_no_quality_event():
    """FAILED after the lease is gone: the report write is skipped, never raised."""
    repo, summary = Repo(), {"status": "FAILED", "failed": 0}
    m._report(repo, summary, [], _lease_valid_for(0))
    assert repo.events == []


def test_guard_turns_any_lease_error_into_lease_lost():
    """Direct: no lease check is a no-op; a valid one passes; any error becomes LeaseLost."""
    m._guard(None)
    m._guard(lambda: None)
    with pytest.raises(s2.LeaseLost, match="RuntimeError"):
        m._guard(lambda: (_ for _ in ()).throw(RuntimeError()))


def test_mature_one_defers_without_a_horizon_and_skips_stored_policies():
    """Direct: no horizon end -> deferred, nothing written; a stored policy is not written again."""
    repo, summary = Repo(), {"deferred": 0, "unlabelled": 0, "already_stored": 0, "stored": 0}
    daily, minutes = _path(jump_day=5)
    m._mature_one(repo, _decision(), history=(daily, minutes, None, minutes), benchmark=daily,
                  today=TODAY, check_lease=None, summary=summary)
    assert summary["deferred"] == 1 and repo.saved == []
    m._mature_one(repo, _decision(stored=[INC]), history=(daily, minutes, D0, minutes), benchmark=daily,
                  today=TODAY, check_lease=None, summary=summary)
    assert (summary["already_stored"], summary["stored"]) == (1, 1) and [s[1] for s in repo.saved] == [CH]


def test_the_budget_stops_the_run_as_partial(monkeypatch):
    """Over budget: stop before the next decision, keep what is stored, say PARTIAL (a WARNING)."""
    ticks = iter([0.0, 0.0, m.BUDGET_SECONDS + 1, m.BUDGET_SECONDS + 1])
    summary, repo, _ = _run(monkeypatch, [_row(), _row(obs="obs-2")], clock=lambda: next(ticks))
    assert summary["stopped"] == "BUDGET" and summary["stored"] == 2 and summary["status"] == "PARTIAL"
    (_source, severity, _code, message, _detail), = repo.events
    assert severity == "WARNING" and message.endswith("stopped by BUDGET")
    assert [s[0] for s in repo.saved] == ["obs-1", "obs-1"]          # obs-2 untouched: retried later


def test_budget_fits_a_full_batch_so_only_a_slow_provider_makes_a_run_partial():
    """A full batch at 8 s a decision (slowest seen ~7 s) fits the budget; the job's 45 minutes fit the scan's and
    the maturation's budgets with 10 minutes to spare for setup and the scan itself."""
    import equity_stage2_collector
    assert m.BUDGET_SECONDS >= m.MAX_DECISIONS_PER_RUN * 8.0
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/scheduled-collector.yml").read_text()
    assert "timeout-minutes: 45" in text
    assert m.BUDGET_SECONDS + equity_stage2_collector.DEFAULT_BUDGET_SECONDS + 10 * 60 <= 45 * 60


def test_no_pending_decisions_makes_no_request(monkeypatch):
    """Nothing old enough: no NIFTY request."""
    summary, _, fetch = _run(monkeypatch, [])
    assert summary["pending"] == 0 and fetch.calls == []


def _open_row(obs, day):
    """A pass decided at 10:09 on `day` (its window still open on TODAY)."""
    candidate = _candidate(decision_id=obs)
    candidate["inputs_used"]["evaluated_at"] = dt.datetime.combine(day, dt.time(10, 9), IST).isoformat()
    return _row(obs=obs, day=day, candidate=candidate)


def test_spare_slots_go_to_early_checks_after_completed_decisions(monkeypatch):
    """One completed decision and three open passes with a 3-slot cap: the completed one first, then
    two early checks (the third waits for a later run). Open passes store nothing and get an `open`
    disposition; the completed one is labelled."""
    monkeypatch.setattr(m, "MAX_DECISIONS_PER_RUN", 3)
    open_day = D0 + dt.timedelta(days=21)                     # Mon 23 Nov: 6 sessions by 2 Dec
    early = [_open_row(f"open-{i}", open_day) for i in range(3)]
    waiting = _row(obs="wait", day=TODAY - dt.timedelta(days=22))   # pending, 15 sessions not complete
    summary, repo, fetch = _run(monkeypatch, [_row(), waiting], early=early)
    assert (summary["selected"], summary["early"], summary["open"], summary["stored"]) == (1, 2, 2, 2)
    assert summary["awaiting_sessions"] == 1
    assert summary["status"] == "SUCCESS" and {s[0] for s in repo.saved} == {"obs-1"}
    minute_calls = [c for c in fetch.calls if c[0] == "minutes" and c[1] != m.NIFTY_KEY]
    assert minute_calls[0][2] == D0                            # the completed decision went first
    last_session = fetch.daily.index.max().date()            # the fake NIFTY's last completed session
    assert {c[3] for c in minute_calls[1:]} == {last_session} and last_session < TODAY
    assert [(row[0], row[1]) for row in repo.dispositions] == [
        ("obs-1", "labelled"), ("open-0", "open"), ("open-1", "open")]


def test_only_open_passes_still_run_their_early_checks(monkeypatch):
    """Nothing completed yet (the state until 4 Dec): the benchmark is fetched for the open passes."""
    summary, repo, fetch = _run(monkeypatch, [], early=[_open_row("open-0", D0 + dt.timedelta(days=21))])
    assert (summary["pending"], summary["selected"], summary["early"], summary["open"]) == (0, 0, 1, 1)
    assert fetch.calls[0][:2] == ("daily", m.NIFTY_KEY) and repo.saved == []


def test_a_failed_early_selection_is_reported_and_completed_decisions_still_run(monkeypatch):
    """The early query fails (e.g. the disposition table is missing): PARTIAL with the reason; the
    completed decision is still labelled."""
    _select(monkeypatch, [_row()])

    def broken(repo_, today, limit):
        raise RuntimeError("relation stage2_shadow_dispositions does not exist")
    monkeypatch.setattr(m, "early_shadow_passes", broken)
    fetch, repo = Fetch(), Repo()
    summary = m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day,
                                     fetch_minutes=fetch.minute, fetch_actions=fetch.corporate,
                                     environ=ENABLED, sleep=lambda s_: None)
    assert summary["status"] == "PARTIAL" and summary["stored"] == 2 and summary["early"] == 0
    kinds = [event[-1]["failures"][0]["error_kind"] for event in repo.events]
    assert kinds == ["EarlySelectionFailed"]
    assert [(row[0], row[1]) for row in repo.dispositions] == [("obs-1", "labelled")]   # no row without an id


def test_a_selected_decision_missing_from_its_ledger_batch_is_a_failure(monkeypatch):
    """Selected but no batch entry: counted with its id, the run goes on (PARTIAL)."""
    repo, fetch = Repo(), Fetch()
    _select(monkeypatch, [_row(obs="obs-gone"), _row()], missing={"obs-gone"})
    summary = m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day,
                                     fetch_minutes=fetch.minute, fetch_actions=fetch.corporate,
                                     environ=ENABLED, sleep=lambda s_: None)
    assert summary["failed"] == 1 and summary["stored"] == 2 and summary["status"] == "PARTIAL"
    assert repo.events[0][4]["failures"][0]["error_kind"] == "MissingDecisionInputs"


class _HTTPError(Exception):
    """requests.HTTPError stand-in: carries the response status."""

    def __init__(self, status):
        """Store a response with `status_code`."""
        super().__init__(f"HTTP {status}")
        self.response = type("R", (), {"status_code": status})()


@pytest.mark.parametrize("status,counter,run_status", [(400, "provider_rejected", "SUCCESS"),
                                                       (404, "provider_rejected", "SUCCESS"),
                                                       (429, "failed", "PARTIAL"),
                                                       (500, "failed", "PARTIAL")])
def test_an_instrument_the_provider_rejects_is_not_a_run_failure(monkeypatch, status, counter, run_status):
    """4xx for one instrument (dead key) is a data fact; rate limits and 5xx stay failures."""
    fetch = Fetch(fail={"NSE_EQ|DEAD": _HTTPError(status)})
    summary, repo, _ = _run(monkeypatch, [_row(obs="o-dead", key="NSE_EQ|DEAD"), _row()], fetch=fetch)
    assert summary[counter] == 1 and summary["stored"] == 2 and summary["status"] == run_status


def test_a_4xx_on_the_minute_request_is_a_failure_not_a_rejection(monkeypatch):
    """Only the per-instrument daily request can be 'provider_rejected'; the minute API failing is a failure."""
    fetch = Fetch()

    def minute(*args):
        """The minute endpoint answers 400 for everything."""
        raise _HTTPError(400)
    fetch.minute = minute
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["provider_rejected"] == 0 and summary["failed"] == 1 and summary["status"] == "PARTIAL"


def test_a_stale_benchmark_fails_the_run_before_stock_requests(monkeypatch):
    """NIFTY answers only bars older than STALE_BENCHMARK_DAYS: FAILED, nothing selected."""
    fetch = Fetch()
    fetch.daily = fetch.daily.loc[:pd.Timestamp(TODAY - dt.timedelta(days=m.STALE_BENCHMARK_DAYS + 1))]
    summary, repo, fetch = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["status"] == "FAILED" and [c[1] for c in fetch.calls] == [m.NIFTY_KEY]
    assert repo.saved == [] and repo.events[0][1] == "ERROR"
    assert repo.events[0][4]["summary"]["error_type"] == "ValueError"


@pytest.mark.parametrize("field, value", [("Open", float("nan")), ("Open", 0.0), ("High", 99.0),
                                          ("Low", float("inf"))])
def test_an_invalid_bar_in_the_window_labels_neither_policy_and_is_reported(field, value):
    """A NaN, zero, infinite or inconsistent (high below open) price on any window bar is bad
    data, not a gap: no label for either policy, reported as a window problem."""
    daily, minutes = _custom_path({3: {200: (100.0, 96.0)}})
    bad = minutes.index[(minutes["Low"] <= 97).to_numpy()][0]
    minutes.loc[bad, field] = value
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["basis_problems"][0]["message"] == f"invalid bars on {bad.date()}"


def test_missing_nifty_minutes_on_the_entry_day_are_counted(monkeypatch):
    """NIFTY one-minute bars lack the decision day: no label for either policy, counted, retried."""
    fetch = Fetch()
    fetch.bench_minutes = fetch.minutes.loc[fetch.minutes.index.normalize() != pd.Timestamp(D0)]
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["no_benchmark"], summary["unlabelled"], summary["stored"]) == (1, 2, 0)
    assert summary["status"] == "SUCCESS" and repo.saved == []


def test_an_empty_nifty_minute_answer_is_a_failure(monkeypatch):
    """HTTP 200 with no NIFTY minutes: a broken feed, not `no_benchmark`; PARTIAL with a WARNING."""
    fetch = Fetch()
    fetch.bench_minutes = fetch.minutes.iloc[0:0]
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["failed"], summary["no_benchmark"], summary["status"]) == (1, 0, "PARTIAL")
    assert repo.events[0][4]["failures"][0]["message"] == "NIFTY minute history is empty"


def test_nifty_minutes_are_shared_per_decision_day_window(monkeypatch):
    """Three stocks, one decision day: one NIFTY request for the window the NIFTY calendar sets;
    a stock that missed a session does not move it (it is counted as no_trading)."""
    fetch = Fetch()
    real = fetch.day
    suspended_day = fetch.daily.index[8]
    fetch.day = lambda c, t, key, s_, e: real(c, t, key, s_, e).drop(suspended_day, errors="ignore") \
        if key == "NSE_EQ|SUS" else real(c, t, key, s_, e)
    real_minute = fetch.minute
    fetch.minute = lambda c, t, key, s_, e: (lambda f: f.loc[f.index.normalize() != suspended_day])(
        real_minute(c, t, key, s_, e)) if key == "NSE_EQ|SUS" else real_minute(c, t, key, s_, e)
    rows = [_row(obs="a", key="NSE_EQ|A"), _row(obs="b", key="NSE_EQ|B"), _row(obs="s", key="NSE_EQ|SUS")]
    summary, _, _ = _run(monkeypatch, rows, fetch=fetch)
    nifty = [c[3] for c in fetch.calls if c[:2] == ("minutes", m.NIFTY_KEY)]
    after = fetch.daily.loc[fetch.daily.index > pd.Timestamp(D0)].index
    assert nifty == [after[14].date()] and summary["no_trading"] == 1 and summary["stored"] == 4


def test_one_stock_on_two_decision_days_gets_two_histories(monkeypatch):
    """The per-run cache is per stock AND decision day."""
    later = _candidate(decision_id="obs-2")
    later["inputs_used"]["evaluated_at"] = "2026-11-03T04:39:00+00:00"
    summary, _, fetch = _run(monkeypatch, [_row(), _row(obs="obs-2", day=D0 + dt.timedelta(days=1),
                                                         candidate=later)])
    # corporate actions once per stock, history once per stock-day
    assert [c[0] for c in fetch.calls] == ["daily", "actions", "daily", "minutes", "minutes", "daily", "minutes", "minutes"]


def test_a_pre_signal_dip_on_the_entry_day_is_not_the_stop_fill():
    """09:45 bar at 95 (before the 10:09 decision); 12:35 dip opens at 100: fill at the stop, 97."""
    daily, minutes = _custom_path({0: {30: (95.0, 95.0), 200: (100.0, 96.0)}})
    label = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)[m.CHALLENGER]
    assert label["outcome"] == "stop" and label["exit"] == 97.0


def _nifty(rises_at: tuple[int, int], to: float = 101.0):
    """NIFTY flat at 100, at `to` from (session, minute) on: its daily and one-minute bars."""
    session, minute = rises_at
    mods = {s_: {i: (to, to) for i in range(minute if s_ == session else 0, 375)} for s_ in range(session, 20)}
    return _custom_path(mods)


def test_the_benchmark_starts_at_the_entry_minute_not_the_day_open():
    """NIFTY +1% between 09:15 and the 10:10 entry, flat after: the stock's excess is not charged it."""
    daily, minutes = _path()                                   # stock flat at 100
    nifty_daily, nifty_minutes = _nifty((0, 30))               # 09:45: 100 -> 101
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=nifty_minutes, today=TODAY)
    inc = labels[m.INCUMBENT]
    assert inc["entry_timestamp"] == "2026-11-02T10:10:00" and inc["outcome"] == "horizon"
    assert inc["benchmark_return"] == 0.0                      # the production label says +1%
    assert inc["excess_return"] == pytest.approx(inc["net_return"]) == pytest.approx(-0.002)


def test_the_benchmark_ends_at_the_exit_minute_of_a_stop():
    """Challenger stopped at 12:35 on session 3; NIFTY falls 1% at 12:36: not in its benchmark."""
    daily, minutes = _path(drop_day=3)                         # stop 97 touched at minute 200
    nifty_daily, nifty_minutes = _nifty((3, 201), to=99.0)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=nifty_minutes, today=TODAY)
    ch, inc = labels[m.CHALLENGER], labels[m.INCUMBENT]
    assert ch["outcome"] == "stop" and ch["benchmark_return"] == 0.0
    assert ch["excess_return"] == pytest.approx(0.97 - 1 - 0.002)
    assert inc["outcome"] == "horizon" and inc["benchmark_return"] == pytest.approx(-0.01)  # held through it


def _nifty_ramp(close_bump: float = 0.0):
    """NIFTY rising every minute (open != close), daily closes bumped by `close_bump`."""
    prices, k = {}, 0
    for day in _days(D0 - dt.timedelta(days=7), 25):
        bars = []
        for _ in range(375):
            bars.append((100 + 0.001 * k, 100 + 0.001 * k + 0.0005))
            k += 1
        prices[day] = bars
    daily, minutes = _bars(prices)
    daily["Close"] = daily["Close"] + close_bump
    return daily, minutes


def test_the_benchmark_uses_exactly_the_entry_open_and_the_matching_exit_price():
    """Stop exit inside a bar: open of the 10:10 entry minute -> close of the 12:35 exit minute.
    Time exit at the 15:15 open: -> NIFTY's 15:15 open, never its daily close (bumped here)."""
    daily, minutes = _path(drop_day=3)
    nifty_daily, nifty_minutes = _nifty_ramp(close_bump=0.5)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=nifty_minutes, today=TODAY)
    base = nifty_minutes.loc[pd.Timestamp("2026-11-02 10:10"), "Open"]
    exit_at = pd.Timestamp(_days(D0, 4)[3]) + pd.Timedelta(hours=9, minutes=15 + 200)
    ch = labels[m.CHALLENGER]
    assert ch["benchmark_return"] == pytest.approx(nifty_minutes.loc[exit_at, "Close"] / base - 1)
    assert (ch["benchmark_start"], ch["benchmark_end"]) == ("2026-11-02T10:10:00", exit_at.isoformat())
    inc = labels[m.INCUMBENT]
    time_exit = pd.Timestamp(inc["label_end_date"]) + pd.Timedelta(hours=15, minutes=15)
    assert inc["exit_timestamp"] == inc["benchmark_end"] == time_exit.isoformat()
    assert inc["benchmark_return"] == pytest.approx(nifty_minutes.loc[time_exit, "Open"] / base - 1)


def test_nifty_minutes_too_far_from_entry_or_exit_give_no_label():
    """NIFTY missing 10:10-10:20 on the entry day: no start within 5 min -> no label for either policy.
    Missing 12:28-12:35 on the stop day: the challenger's exit has no NIFTY minute -> no label."""
    daily, minutes = _path(drop_day=3)
    nifty_daily, nifty_minutes = _nifty_ramp()
    late = nifty_minutes.drop(pd.date_range("2026-11-02 10:10", "2026-11-02 10:20", freq="min"))
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=late, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes == {"no_benchmark": 1}
    # Only the challenger's stop minute lacks NIFTY: the incumbent alone would survive, so the
    # surviving policy would depend on a NIFTY gap. Neither is labelled; both retry together.
    exit_at = pd.Timestamp(_days(D0, 4)[3]) + pd.Timedelta(hours=9, minutes=15 + 200)
    early = nifty_minutes.drop(pd.date_range(exit_at - pd.Timedelta(minutes=7), exit_at, freq="min"))
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=early, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes == {"no_benchmark": 1}


def test_a_benchmark_window_never_runs_backwards():
    """Entry 10:10, stop at 10:11, NIFTY missing 10:10-10:13: its first minute (10:14) is after the
    exit, so no benchmark (never close-before-open)."""
    daily, minutes = _custom_path({0: {56: (100.0, 96.0)}})      # 10:11 dip through the 97 stop
    nifty_daily, nifty_minutes = _nifty_ramp()
    gap = nifty_minutes.drop(pd.date_range("2026-11-02 10:10", "2026-11-02 10:13", freq="min"))
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                              benchmark_minutes=gap, today=TODAY)
    assert labels[m.CHALLENGER] is None
    full = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=nifty_daily,
                            benchmark_minutes=nifty_minutes, today=TODAY)[m.CHALLENGER]
    assert full["outcome"] == "stop" and full["benchmark_return"] > 0


def test_nifty_return_needs_both_ends_in_order_and_positive():
    """Direct: open at the entry minute; an exit at a bar open takes the open of the first minute
    from the exit, an exit inside a bar the close of the last minute up to it; each within
    BENCH_GAP; missing, reversed or non-positive ends give None."""
    _, nifty = _nifty_ramp()
    entry, exit_ = pd.Timestamp("2026-11-02 10:10"), pd.Timestamp("2026-11-05 12:35")
    ret, start, end = m._nifty_return(nifty, entry, exit_, exit_on_open=True)
    assert (start, end) == (entry, exit_) and ret == pytest.approx(nifty.loc[exit_, "Open"] / nifty.loc[entry, "Open"] - 1)
    ret, _, end = m._nifty_return(nifty, entry, exit_, exit_on_open=False)
    assert end == exit_ and ret == pytest.approx(nifty.loc[exit_, "Close"] / nifty.loc[entry, "Open"] - 1)
    assert m._nifty_return(nifty.drop(pd.date_range(entry, entry + m.BENCH_GAP, freq="min")), entry, exit_, True) is None
    assert m._nifty_return(nifty.drop(pd.date_range(exit_, exit_ + m.BENCH_GAP, freq="min")), entry, exit_, True) is None
    assert m._nifty_return(nifty.drop(pd.date_range(exit_ - m.BENCH_GAP, exit_, freq="min")), entry, exit_, False) is None
    zero = nifty.copy()
    zero.loc[entry, "Open"] = 0.0
    assert m._nifty_return(zero, entry, exit_, True) is None
    assert m._nifty_return(pd.DataFrame(), entry, exit_, True) is None and m._nifty_return(None, entry, exit_, True) is None


def test_the_first_touching_bar_sets_the_stop_fill():
    """First touch opens above the stop (fill 97); a later gap bar at 90 must not be used."""
    daily, minutes = _custom_path({3: {200: (100.0, 96.0), 300: (90.0, 90.0)}})
    label = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)[m.CHALLENGER]
    assert label["outcome"] == "stop" and label["exit"] == 97.0


def test_the_gap_fill_never_touches_a_target_exit():
    """Target hit at 12:35; a gap bar at 90 later that day does not change the exit."""
    daily, minutes = _custom_path({5: {200: (100.0, 105.0), 300: (90.0, 90.0)}})
    label = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes, today=TODAY)[m.CHALLENGER]
    assert label["outcome"] == "target" and label["exit"] == 104.86 and label["fill"] == "target"


# ---------- collector wiring ----------

def test_scan_reports_maturation_and_off_by_default(monkeypatch):
    """The scan result carries the maturation summary; the switch is off unless set."""
    from test_equity_stage2_collector import Repo as ScanRepo, _scan
    monkeypatch.delenv(m.ENABLE_ENV, raising=False)
    result, client = _scan(monkeypatch, ScanRepo(), enabled=False)
    assert result["stage2_maturation"]["status"] == "DISABLED" and client.calls == []


def test_scan_hands_maturation_the_lease_and_the_scan_date(monkeypatch):
    """Today = the scan's IST date; history fetchers = the collector's own."""
    from test_equity_stage2_collector import NOW, Repo as ScanRepo, _scan
    seen = {}

    def spy(repo, client, token, **kwargs):
        """Record the arguments."""
        seen.update(kwargs)
        return {"status": "SUCCESS", "stored": 3}

    monkeypatch.setattr(collector, "mature_shadow_passes", spy)
    lease = type("Lease", (), {"assert_valid": lambda self: None})()
    result, _ = _scan(monkeypatch, ScanRepo(), enabled=False, lease=lease)
    assert seen["today"] == NOW.astimezone(IST).date()
    assert seen["fetch_daily"] is collector.fetch_daily_history
    assert seen["fetch_minutes"] is collector.fetch_historical_minutes
    assert seen["check_lease"] == lease.assert_valid
    assert result["stage2_maturation"] == {"status": "SUCCESS", "stored": 3}


class RunRepo:
    """The run/lease API run('scan') needs."""

    def __init__(self):
        """Start empty."""
        self.finished = []

    def acquire_collector_lease(self, *a, **k):
        """Grant the lease."""
        return {"fencing_token": 7}

    def renew_collector_lease(self, *a, **k):
        """Keep the lease."""
        return True

    def release_collector_lease(self, *a, **k):
        """Release the lease."""
        return True

    def start_run(self, *a, **k):
        """Run id."""
        return "run-1"

    def finish_run(self, run_id, **kwargs):
        """Record the final status."""
        self.finished.append(kwargs)


@pytest.mark.parametrize("status,expected", [("SUCCESS", "SUCCESS"), ("PARTIAL", "PARTIAL"),
                                             ("FAILED", "PARTIAL")])
def test_run_status_and_record_count_include_maturation(monkeypatch, status, expected):
    """A PARTIAL/FAILED maturation makes the scan run PARTIAL; stored labels count as records."""
    repo = RunRepo()
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "token")
    monkeypatch.setattr(collector, "ProductionRepository", lambda *a, **k: repo)
    monkeypatch.setattr(collector, "session", lambda: None)
    monkeypatch.setattr(collector, "_scheduled_stage1", lambda *a, **k: {
        "status": "SUCCESS", "scanner_observations": 5, "stage2_shadow": {"status": "SUCCESS"},
        "stage2_maturation": {"status": status, "stored": 4}})
    result = collector.run("scan")
    assert result["status"] == expected and repo.finished[-1]["status"] == expected
    assert repo.finished[-1]["record_count"] == 5 + 4


def test_workflow_passes_the_switch():
    """Repository variable, unset = off."""
    workflow = (ROOT / ".github/workflows/scheduled-collector.yml").read_text()
    assert "SCHEDULED_STAGE2_MATURATION: ${{ vars.SCHEDULED_STAGE2_MATURATION }}" in workflow


# ---------- dispositions (one row per attempted decision) ----------

def _dispositions(repo):
    """{observation_id: (disposition, counts, messages)} of the run's disposition rows."""
    return {obs: (name, detail["counts"], detail.get("messages", [])) for obs, name, detail in repo.dispositions}


def test_each_attempted_decision_gets_one_disposition_row_in_one_commit(monkeypatch):
    """Labelled under both policies: one row, the counters it moved, the shadow label version."""
    summary, repo, _ = _run(monkeypatch, [_row(), _row(obs="obs-2", stored=[INC])])
    assert _dispositions(repo) == {"obs-1": ("labelled", {"stored": 2}, []),
                                   "obs-2": ("labelled", {"already_stored": 1, "stored": 1}, [])}
    (sql, rows), = repo.batches
    assert sql == m.DISPOSITION_SQL and repo.commits == 1 and summary["dispositions"] == 2
    assert {row[1] for row in rows} == {m.SHADOW_LABEL_VERSION} and summary["status"] == "SUCCESS"


def test_held_back_and_failed_decisions_record_their_reason_and_message(monkeypatch):
    """Each not-labelled path is named by the counter it moved, with the message naming it."""
    fetch, key, odd = Fetch(fail={"NSE_EQ|BAD": ValueError("HTTP 200 error body"),
                                  "NSE_EQ|DEAD": _HTTPError(404)}), "NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029"
    fetch.actions[key] = [_action("Bonus", D0 + dt.timedelta(days=4), ratio="1:1")]
    fetch.actions[odd] = [{"name": "Dividend", "amt": 5, "expiry_date": (D0 + dt.timedelta(days=4)).strftime("%d %b %Y")}]
    broken = _candidate(decision_id="obs-x")
    del broken["inputs_used"]["equity_capture"]
    summary, repo, _ = _run(monkeypatch, [_row(obs="obs-ca", key=key), _row(obs="obs-un", key=odd),
                                          _row(obs="obs-bad", key="NSE_EQ|BAD"),
                                          _row(obs="obs-dead", key="NSE_EQ|DEAD"),
                                          _row(obs="obs-x", candidate=broken), _row()], fetch=fetch)
    got = _dispositions(repo)
    assert got["obs-ca"] == ("corporate_action", {"corporate_action": 1}, [])
    assert got["obs-un"] == ("unreadable_action", {"corporate_action": 1, "unreadable_action": 1},
                             [f"UnreadableCorporateAction: Dividend ex {D0 + dt.timedelta(days=4)} "
                              "with an unreadable amount"])
    assert got["obs-bad"] == ("failed", {"failed": 1}, ["ValueError: HTTP 200 error body"])
    assert got["obs-dead"] == ("provider_rejected", {"provider_rejected": 1}, [])
    assert got["obs-x"] == ("failed", {"failed": 1}, ["KeyError: 'equity_capture'"])
    assert got["obs-1"] == ("labelled", {"stored": 2}, [])
    assert summary["dispositions"] == 6 and summary["status"] == "PARTIAL"


def test_a_window_problem_and_a_deferred_stock_are_recorded(monkeypatch):
    """Reported problem (with its message) and a quiet deferral each get their own reason."""
    fetch = Fetch()
    fetch.daily, fetch.minutes = _custom_path({5: {200: (100.0, 96.0)}})
    day = fetch.minutes.index[(fetch.minutes["Low"] <= 97).to_numpy()][0].normalize()
    fetch.daily.loc[day, "Low"] = 99.0
    real = fetch.day
    clean, _ = _custom_path({})
    fetch.day = lambda c, t, key, s_, e: (clean.loc[pd.Timestamp(s_):pd.Timestamp(e)] if key == m.NIFTY_KEY
                                          else pd.DataFrame() if key == "NSE_EQ|GONE" else real(c, t, key, s_, e))
    _, repo, _ = _run(monkeypatch, [_row(), _row(obs="obs-gone", key="NSE_EQ|GONE")], fetch=fetch)
    got = _dispositions(repo)
    name, counts, (message,) = got["obs-1"]
    assert (name, counts) == ("window_problem", {"unlabelled": 2, "window_problem": 1})
    assert message.startswith("TouchDisagreement: ")
    assert got["obs-gone"] == ("deferred", {"deferred": 1}, [])


def test_an_invalid_policy_level_is_the_disposition_even_with_the_other_label_stored(monkeypatch):
    """One policy labelled, the other never can be: not 'labelled', the reason is counted and kept."""
    huge = _candidate()
    huge["inputs_used"]["equity_capture"]["inputs"]["atr_val"] = 80.0
    summary, repo, _ = _run(monkeypatch, [_row(candidate=huge)])
    name, counts, _ = _dispositions(repo)["obs-1"]
    assert name == "invalid_levels" and counts == {"invalid_levels": 1, "stored": 1, "unlabelled": 1}
    assert summary["invalid_levels"] == 1 and summary["status"] == "SUCCESS"


def test_a_decision_missing_from_its_ledger_batch_is_recorded_as_failed(monkeypatch):
    """_select's own failures get rows too, with the message."""
    repo, fetch = Repo(), Fetch()
    _select(monkeypatch, [_row(obs="obs-gone"), _row()], missing={"obs-gone"})
    m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
                           fetch_actions=fetch.corporate, environ=ENABLED, sleep=lambda s_: None)
    got = _dispositions(repo)
    assert got["obs-gone"] == ("failed", {"failed": 1},
                               ["MissingDecisionInputs: decision not found in its ledger batch"])
    assert got["obs-1"][0] == "labelled"


def test_no_attempt_means_no_connection(monkeypatch):
    """Nothing selected (awaiting sessions, or nothing pending): the table is never touched."""
    fetch = Fetch()
    summary, repo, _ = _run(monkeypatch, [_row(day=fetch.daily.index[-4].date())], fetch=fetch)
    assert repo.batches == [] and repo.commits == 0 and summary["dispositions"] == 0
    summary, repo, _ = _run(monkeypatch, [])
    assert repo.batches == [] and summary["status"] == "SUCCESS"


def test_a_failed_disposition_write_is_partial_and_keeps_the_labels(monkeypatch):
    """A missing table (DDL not run yet): labels stored, run PARTIAL, the reason in the event."""
    repo, fetch = Repo(), Fetch()
    repo.connect_error = RuntimeError('relation "quant_app.stage2_shadow_dispositions" does not exist')
    _select(monkeypatch, [_row()])
    summary = m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day,
                                     fetch_minutes=fetch.minute, fetch_actions=fetch.corporate,
                                     environ=ENABLED, sleep=lambda s_: None)
    assert (summary["stored"], len(repo.saved), summary["status"]) == (2, 2, "PARTIAL")
    assert summary["disposition_error"] == "RuntimeError"
    assert "dispositions" not in summary and repo.commits == 0
    (_source, severity, _code, message, detail), = repo.events
    assert severity == "WARNING"
    assert message.endswith(", dispositions not written (RuntimeError)")
    (failure,) = detail["failures"]
    assert (failure["error_kind"], failure["observation_id"]) == ("DispositionWriteFailed", None)
    assert failure["message"] == ('RuntimeError: relation "quant_app.stage2_shadow_dispositions" '
                                  'does not exist')


def test_a_lease_lost_before_the_disposition_write_raises_and_writes_nothing(monkeypatch):
    """The final write is fenced like every other write (run start, decision, label write, then it)."""
    repo, fetch = Repo(), Fetch()
    _select(monkeypatch, [_row()])
    with pytest.raises(s2.LeaseLost):
        m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
                               fetch_actions=fetch.corporate, check_lease=_lease_valid_for(4),
                               environ=ENABLED, sleep=lambda s: None)
    assert len(repo.saved) == 2 and repo.batches == []


def test_a_rejected_token_still_records_the_decisions_attempted_before_it(monkeypatch):
    """FAILED mid-run: the earlier decision's row is written, the one that hit the token is not."""
    fetch = Fetch(fail={"NSE_EQ|DENIED": PermissionError("Upstox rejected the Analytics Token")})
    _, repo, _ = _run(monkeypatch, [_row(), _row(obs="z-denied", key="NSE_EQ|DENIED")], fetch=fetch)
    assert list(_dispositions(repo)) == ["obs-1"]


def test_a_failed_run_before_any_decision_writes_nothing(monkeypatch):
    """Stale NIFTY: FAILED before selection, no disposition rows."""
    fetch = Fetch()
    fetch.daily = fetch.daily.loc[:pd.Timestamp(TODAY - dt.timedelta(days=m.STALE_BENCHMARK_DAYS + 1))]
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["status"] == "FAILED" and repo.batches == []


def test_disposition_names_the_first_moved_counter_and_never_drops_a_new_one():
    """Direct: precedence order, an unknown counter is still named (also next to `unlabelled`, which
    moves with every policy left without a label), nothing else moved = unlabelled."""
    base = {"stored": 0, "already_stored": 0, "unlabelled": 0, "failed": 0, "no_fill": 0, "basis_mismatch": 0,
            "new_reason": 0}
    before = m._counters(base)
    for moved, expected in (({"no_fill": 1, "basis_mismatch": 1}, "basis_mismatch"),
                            ({"new_reason": 1}, "new_reason"), ({}, "unlabelled"),
                            ({"new_reason": 1, "unlabelled": 2}, "new_reason"),
                            ({"no_fill": 1, "unlabelled": 2}, "no_fill"), ({"unlabelled": 2}, "unlabelled"),
                            ({"invalid_levels": 1, "open": 1, "unlabelled": 2}, "invalid_levels"),
                            ({"stored": 1}, "unlabelled"), ({"stored": 2}, "labelled")):
        after = {**base, **moved}
        row = m.disposition("o", before, after, [])
        assert row[:3] == ("o", m.SHADOW_LABEL_VERSION, expected)
        assert json.loads(row[3]) == {"counts": moved}


def test_disposition_keeps_at_most_three_messages_of_its_own_decision():
    """Messages are filtered to the decision, cut to 200 characters and capped at three."""
    summary = {"failed": 1, "basis_problems": [{"observation_id": "other", "error_kind": "K", "message": "x"}]}
    failures = [{"observation_id": "o", "error_kind": "E", "message": "y" * 300}] * 4
    row = m.disposition("o", {"failed": 0}, summary, failures)
    messages = json.loads(row[3])["messages"]
    assert len(messages) == 3 and all(len(text) == 200 and text.startswith("E: y") for text in messages)


def test_every_reason_the_run_counts_has_a_disposition_name():
    """Every reason counter of a fresh run summary is in NOT_LABELLED, the label counts are not, and
    nothing else is (a counter added on the fly is still named: see the precedence test)."""
    source = Path(m.__file__).read_text()
    keys = set(re.findall(r'"(\w+)": 0', source.split("    summary = {", 1)[1].split("}", 1)[0]))
    progress = {"pending", "awaiting_sessions", "selected", "early"}
    assert set(m.LABEL_COUNTS) <= keys and not set(m.LABEL_COUNTS) & set(m.NOT_LABELLED)
    assert keys - progress - set(m.LABEL_COUNTS) == set(m.NOT_LABELLED)


# ---------- SQL on the local PGlite harness ----------

needs_sql = pytest.mark.skipif(not os.environ.get("EQUITY_TEST_PGLITE_MODULE"),
                               reason="Local SQL harness not configured")


@pytest.fixture
def db():
    """Real column shapes: scanner rows and ledger (drive_archive SPECS), production label DDL."""
    from drive_archive import SPECS
    from test_archive_maintenance_sql import Pg
    pg = Pg()
    source = (ROOT / "production_repository.py").read_text()
    ddl = re.search(r"CREATE TABLE IF NOT EXISTS \{SCHEMA\}\.prediction_targets \((.*?)\n\s*\)\n",
                    source, re.S).group(1).replace("{SCHEMA}", "quant_app")
    try:
        pg.send({"script": "CREATE SCHEMA quant_app;"})
        for table, key in (("scanner_observations", "observation_id"), ("evidence_ledger_events", "event_id")):
            columns = ",".join(f"{n} {k}" for n, k in SPECS[table].items())
            pg.execute(f"CREATE TABLE quant_app.{table} ({columns}, PRIMARY KEY({key}))")
        pg.send({"script": f"CREATE TABLE quant_app.prediction_targets ({ddl});"})
        actions = re.search(r"CREATE TABLE IF NOT EXISTS \{SCHEMA\}\.corporate_actions \((.*?)\n\s*\)\n",
                            source, re.S).group(1).replace("{SCHEMA}", "quant_app").replace("{{}}", "{}")
        pg.send({"script": f"CREATE TABLE quant_app.corporate_actions ({actions});"})
        yield pg
    finally:
        pg.send({"close": True})
        pg.process.communicate(timeout=15)


class SqlRepo:
    """repo.connect() over the harness."""

    def __init__(self, pg):
        """Wrap the harness."""
        self.pg = pg

    def connect(self):
        """The harness' transaction context."""
        return self.pg.connect()


def _seed(pg, run="run-1", day=D0, symbol="SYN", observed=None, score=72.0, passed=True,
          strategy=s2.STAGE2_SHADOW_VERSION, action="Buy", obs=None):
    """One shadow scanner row and its entry in the run's ledger batch (created once per run)."""
    key, obs = f"NSE_EQ|{symbol}", obs or f"obs-{run}-{symbol}"
    observed = observed or f"{day.isoformat()}T04:37:57Z"
    pg.execute("INSERT INTO quant_app.scanner_observations VALUES (%s,%s,%s::timestamptz,%s,%s,%s,%s,true,%s,"
               "NULL,%s,100,80,128,%s::jsonb)",
               (obs, day, observed, key, symbol, strategy, day, passed, score,
                json.dumps({"retention": "ledger_v1", "scan_run_id": f"{run}{s2.STAGE2_RUN_SUFFIX}"})))
    aggregate = f"scan:{run}{s2.STAGE2_RUN_SUFFIX}"
    existing = pg.execute("SELECT payload FROM quant_app.evidence_ledger_events WHERE aggregate_id=%s",
                          (aggregate,)).fetchone()
    candidate = _candidate(instrument_key=key, decision_id=obs)
    candidate["inputs_used"].update(stage2_pass=passed, signal_action=action)
    if existing is None:
        pg.execute("INSERT INTO quant_app.evidence_ledger_events VALUES (gen_random_uuid(),%s,1,"
                   "'DECISION_BATCH_EVALUATED',now(),now(),'t','a',%s,%s::jsonb,'p',%s,'sha256',1,NULL)",
                   (aggregate, aggregate, json.dumps({"candidates": [candidate]}), aggregate))
    else:
        payload = existing[0] if isinstance(existing[0], dict) else json.loads(existing[0])
        payload["candidates"].append(candidate)
        pg.execute("UPDATE quant_app.evidence_ledger_events SET payload=%s::jsonb WHERE aggregate_id=%s",
                   (json.dumps(payload), aggregate))
    return obs


def _label(pg, obs, version, outcome="target", net=0.03, excess=0.01, horizon=15, end="2026-11-20"):
    """One stored label under `version` (a policy name means its shadow version); `end` is its
    label_end_date."""
    version = m.shadow_target_version(version) if version in m.POLICIES else version
    pg.execute("INSERT INTO quant_app.prediction_targets(observation_id,horizon_sessions,target_version,"
               "entry_date,label_end_date,outcome_date,outcome,target_before_stop,gross_return,net_return,"
               "benchmark_return,excess_return,positive_excess,cost_bps,entry_quality) VALUES "
               "(%s,%s,%s,'2026-11-02',%s,'2026-11-10',%s,%s,%s,%s,0.02,%s,%s,20,"
               "'first_minute_after_signal')",
               (obs, horizon, version, str(end), outcome, outcome == "target", net + 0.002, net, excess, excess > 0))


@needs_sql
def test_pending_query_selects_unlabelled_shadow_passes_newest_first(db):
    """Window [today-60, today-22] inclusive; passes only; shadow strategy only; not fully labelled."""
    partial = _seed(db, run="r30", symbol="B", day=TODAY - dt.timedelta(days=30))
    _label(db, partial, m.INCUMBENT)
    _label(db, partial, TARGET_VERSION)               # a production label never counts as shadow
    done = _seed(db, run="r30", symbol="C", day=TODAY - dt.timedelta(days=30))
    for policy in m.POLICIES:
        _label(db, done, policy)
    edge_new = _seed(db, run="r22", symbol="N", day=TODAY - dt.timedelta(days=22))
    edge_old = _seed(db, run="r60", symbol="O", day=TODAY - dt.timedelta(days=60))
    _seed(db, run="r21", symbol="Y", day=TODAY - dt.timedelta(days=21))
    _seed(db, run="r61", symbol="Z", day=TODAY - dt.timedelta(days=61))
    _seed(db, run="r30", symbol="REJ", day=TODAY - dt.timedelta(days=30), passed=False)
    _seed(db, run="app", symbol="APP", day=TODAY - dt.timedelta(days=30), strategy="equity-scanner-v19.0:quick")
    pending = m.pending_shadow_passes(SqlRepo(db), today=TODAY)
    assert [r[0] for r in pending] == [edge_new, partial, edge_old]   # newest first, no cap here
    assert [pd.Timestamp(r[1]).date() for r in pending] == [TODAY - dt.timedelta(days=d) for d in (22, 30, 60)]
    rows = m.decision_rows(SqlRepo(db), [edge_old, partial])
    assert [r[0] for r in rows] == [partial, edge_old]                # full rows, newest first
    parsed = {r[0]: m.parse_pending_row(r) for r in rows}
    assert parsed[partial]["stored_versions"] == {INC}
    assert parsed[edge_old]["stored_versions"] == set() and parsed[edge_old]["atr"] == 2.0
    assert m.decision_rows(SqlRepo(db), []) == []


@needs_sql
def test_early_query_selects_open_passes_least_recently_checked_first(roles_db):
    """Decided before today and younger than 22 days, not labelled, not excluded; never checked
    first (oldest decision first), then by the disposition's last attempt; LIMIT applies."""
    pg = roles_db
    young, mid, old = (_seed(pg, run=f"e{n}", symbol=f"E{n}", day=TODAY - dt.timedelta(days=n)) for n in (1, 5, 21))
    _seed(pg, run="e22", symbol="E22", day=TODAY - dt.timedelta(days=22))     # completed range: PENDING_SQL's
    _seed(pg, run="e0", symbol="E0", day=TODAY)                               # decided today
    done = _seed(pg, run="e3", symbol="DONE", day=TODAY - dt.timedelta(days=3))
    for policy in m.POLICIES:
        _label(pg, done, policy)
    _seed(pg, run="e4", symbol="REJ", day=TODAY - dt.timedelta(days=4), passed=False)
    split = _seed(pg, run="e6", symbol="INE002A01018", day=TODAY - dt.timedelta(days=6))
    pg.execute("INSERT INTO quant_app.corporate_actions VALUES (%s,'Split',%s,NULL,NULL,NULL,'Upstox',now(),'{}'::jsonb)",
               ("INE002A01018", TODAY - dt.timedelta(days=2)))
    repo = SqlRepo(pg)
    later = _seed(pg, run="e7", symbol="E7", day=TODAY - dt.timedelta(days=7))
    m.save_dispositions(repo, [m._disposition_row(obs, "open", {"open": 1}, []) for obs in (mid, later)], None)
    pg.execute("UPDATE quant_app.stage2_shadow_dispositions SET last_at = now() - interval '2 hours' "
               "WHERE observation_id = %s", (mid,))                      # mid was checked before later
    assert [r[0] for r in m.early_shadow_passes(repo, today=TODAY, limit=10)] == [old, young, mid, later]
    assert [r[0] for r in m.early_shadow_passes(repo, today=TODAY, limit=2)] == [old, young]
    assert m.early_shadow_passes(repo, today=TODAY, limit=0) == [] and split


def _scan_days(pg, after, today, skip=()):
    """A shadow scan (one rejected row) on every weekday after `after` and before `today`."""
    day = after + dt.timedelta(days=1)
    while day < today:
        if day.weekday() < 5 and day not in skip:
            _seed(pg, run=f"s-{day}", symbol="SESS", day=day, passed=False)
        day += dt.timedelta(days=1)


def _ist_today():
    """The report's own date: the database clock in IST."""
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()


def _report(db):
    """Run the read-only report; {(sample, policy, action, band): (eligible, labelled, ...)}."""
    rows = db.execute((ROOT / "sql/stage2_shadow_outcomes_report.sql").read_text()).fetchall()
    return {tuple(r[0:4]): r[4:13] for r in rows}


@needs_sql
def test_report_scores_both_policies_on_the_same_first_scan_of_each_stock_day(db):
    """A1 (earliest scan) is the decision for stock A even though only A2 has a challenger label."""
    day = _ist_today() - dt.timedelta(days=30)
    full = day + dt.timedelta(days=21)   # full-window end, relative to `day` (a fixed date expired on 30 Nov 2026)
    a1 = _seed(db, run="r1", symbol="A", day=day, observed=f"{day}T04:37:57Z", score=70.0, action="Buy")
    a2 = _seed(db, run="r2", symbol="A", day=day, observed=f"{day}T09:07:57Z", score=70.0, action="Buy")
    b = _seed(db, run="r1", symbol="B", day=day, score=55.0, action="Watch")
    _label(db, a1, m.INCUMBENT, "horizon", 0.01, end=full)
    _label(db, a2, m.CHALLENGER, "stop", -0.03, end=full)      # later scan of the same stock-day: not the decision
    _label(db, b, m.CHALLENGER, "target", 0.04, 0.02, end=full)
    _label(db, b, m.INCUMBENT, "stop", -0.02, -0.01, end=full)
    _label(db, b, TARGET_VERSION, "target", 0.5)     # production label: ignored
    _label(db, a1, m.CHALLENGER, "target", 0.9, horizon=10)   # another horizon: ignored
    table = _report(db)
    # eligible, labelled, targets, stops, time exits, avg net %, median, excess, positive %
    assert table[("all", m.CHALLENGER, "ALL", "ALL")][:5] == (2, 1, 1, 0, 0)
    assert float(table[("all", m.CHALLENGER, "ALL", "ALL")][5]) == 4.0
    assert table[("all", m.INCUMBENT, "ALL", "ALL")][:5] == (2, 2, 0, 1, 1)
    assert table[("all", m.INCUMBENT, "Buy", "70+")][:2] == (1, 1)        # score exactly 70 -> 70+
    assert table[("all", m.CHALLENGER, "Buy", "70+")][:2] == (1, 0)       # A has no challenger label
    assert table[("paired", m.CHALLENGER, "ALL", "ALL")][:2] == (1, 1)    # only B is paired
    assert table[("paired", m.INCUMBENT, "Watch", "50-60")][:4] == (1, 1, 0, 1)
    assert float(table[("all", m.CHALLENGER, "ALL", "ALL")][8]) == 100.0  # positive share of labelled


@needs_sql
def test_report_eligibility_age_passes_only_and_missing_ledger_entries(db):
    """22 days old counts, 21 not; rejected rows never; a decision missing from its batch, or whose batch
    event is gone, still counts."""
    today = _ist_today()
    _scan_days(db, today - dt.timedelta(days=22), today)      # 21 days: exactly 15 weekdays
    _seed(db, run="r22", symbol="OLD", day=today - dt.timedelta(days=22))
    _seed(db, run="r21", symbol="NEW", day=today - dt.timedelta(days=21))
    _seed(db, run="r22", symbol="REJ", day=today - dt.timedelta(days=22), passed=False)
    lost = _seed(db, run="r22", symbol="LOST", day=today - dt.timedelta(days=22))
    db.execute("UPDATE quant_app.evidence_ledger_events SET payload = jsonb_build_object('candidates', "
               "(SELECT jsonb_agg(c) FROM jsonb_array_elements(payload->'candidates') c "
               "WHERE c->>'decision_id' <> %s)) WHERE aggregate_id = %s", (lost, f"scan:r22{s2.STAGE2_RUN_SUFFIX}"))
    gone = _seed(db, run="r22b", symbol="GONE", day=today - dt.timedelta(days=22))
    db.execute("DELETE FROM quant_app.evidence_ledger_events WHERE aggregate_id = %s", (f"scan:r22b{s2.STAGE2_RUN_SUFFIX}",))
    del gone
    table = _report(db)
    assert table[("all", m.INCUMBENT, "ALL", "ALL")][:2] == (3, 0)        # OLD, LOST and GONE
    assert table[("all", m.INCUMBENT, "unknown", "ALL")][:2] == (2, 0)    # LOST, GONE: no recorded action


def _weekdays_after(day, count):
    """The first `count` weekdays after `day`."""
    return [d for d in (day + dt.timedelta(days=i) for i in range(1, 15)) if d.weekday() < 5][:count]


@needs_sql
def test_report_waits_for_fifteen_shadow_scan_sessions(db):
    """A missed session leaves a 22-day-old decision at 14: not eligible. Neither an app scan on
    the missed day nor a shadow scan today makes it a 15th."""
    today = _ist_today()
    d22, d30 = today - dt.timedelta(days=22), today - dt.timedelta(days=30)
    missed, = _weekdays_after(d22, 1)
    _scan_days(db, d30, today, skip={missed})
    _seed(db, run="app", symbol="APP", day=missed, passed=False, strategy="equity-scanner-v19.0:quick")
    _seed(db, run="now", symbol="TOD", day=today, passed=False)
    _seed(db, run="r30", symbol="OLD", day=d30)
    _seed(db, run="r22", symbol="SHORT", day=d22)
    assert _report(db)[("all", m.INCUMBENT, "ALL", "ALL")][:2] == (1, 0)          # OLD only


@needs_sql
def test_report_counts_every_pass_of_a_day_once_any_of_it_is_labelled(db):
    """Two missed sessions: days 22 and 23 have 13 and 14. Day 23 has a full-window shadow label
    (its window ends 21 days after the day), so all its passes count (LAB and SAME); day 22 has only
    an early shadow label (window ends 20 days after), a horizon-10 and a production label: not
    eligible."""
    today = _ist_today()
    d22, d23, d30 = (today - dt.timedelta(days=n) for n in (22, 23, 30))
    _scan_days(db, d30, today, skip=set(_weekdays_after(d22, 2)))
    _seed(db, run="r30", symbol="OLD", day=d30, score=45.0)
    _label(db, _seed(db, run="r23", symbol="LAB", day=d23, score=72.0), m.INCUMBENT, end=d23 + dt.timedelta(days=21))
    _seed(db, run="r23", symbol="SAME", day=d23, score=65.0)
    other = _seed(db, run="r22", symbol="OTHER", day=d22, score=55.0)
    _label(db, other, m.CHALLENGER, horizon=10)
    _label(db, other, TARGET_VERSION)
    _label(db, other, m.INCUMBENT, "stop", end=d22 + dt.timedelta(days=20))   # early: settles nothing
    table = _report(db)
    assert table[("all", m.INCUMBENT, "ALL", "ALL")][:2] == (3, 1)        # OLD, LAB, SAME
    assert table[("all", m.CHALLENGER, "ALL", "ALL")][:2] == (3, 0)
    # by score band: OLD <50, SAME 60-70 (unlabelled, same day as LAB), LAB 70+; OTHER (50-60) absent
    assert {k[3] for k in table if k[:3] == ("all", m.INCUMBENT, "Buy")} == {"ALL", "<50", "60-70", "70+"}


@needs_sql
def test_report_counts_a_day_whose_every_decision_is_labelled(db):
    """Two missed sessions; no full-window label anywhere. Day 22: both passes labelled early under
    both policies -> a complete cohort, eligible. Day 23: one pass labelled, one not -> waits."""
    today = _ist_today()
    d22, d23, d30 = (today - dt.timedelta(days=n) for n in (22, 23, 30))
    _scan_days(db, d30, today, skip=set(_weekdays_after(d22, 2)))
    for symbol in ("A", "B"):
        obs = _seed(db, run="r22", symbol=symbol, day=d22)
        for policy in m.POLICIES:
            _label(db, obs, policy, "stop", end=d22 + dt.timedelta(days=5))
    first = _seed(db, run="r23", symbol="C", day=d23)
    for policy in m.POLICIES:
        _label(db, first, policy, "target", end=d23 + dt.timedelta(days=5))
    _seed(db, run="r23", symbol="D", day=d23)
    assert _report(db)[("all", m.INCUMBENT, "ALL", "ALL")][:2] == (2, 2)          # A and B only


# ---------- corporate actions / price basis ----------

def _action(name, ex, *, amount=0.0, ratio=None, ex_label=None, top_level=True):
    """An Upstox corporate action shaped like the archived rows (expiry_date = ex-date)."""
    item = {"name": name, "ratio": ratio, "amount": amount,
            "event_details": [{"name": "Announcement date", "value": "13 Jul 2026"}]}
    if ex is not None:
        text = ex.strftime("%d %b %Y")
        if top_level:
            item["expiry_date"] = text
        item["event_details"].append({"name": ex_label or f"Ex {name.lower()} date", "value": text})
    return item


def test_isin_comes_from_an_nse_equity_key_only():
    """The ISIN after the '|'; index keys and synthetic keys are refused."""
    assert m.isin_of("NSE_EQ|INE002A01018") == "INE002A01018"
    for key in ("NSE_EQ|SYN", "NSE_INDEX|Nifty 50", "INE002A01018", "NSE_EQ|INE002A0101X"):
        with pytest.raises(ValueError):
            m.isin_of(key)


class _Client:
    """requests.Session fake: one canned answer, the request recorded."""

    def __init__(self, status=200, payload=None):
        """Answer with `status` and `payload`."""
        self.status, self.payload, self.requests = status, payload, []

    def get(self, url, headers, timeout):
        """Record the request; return the canned answer."""
        self.requests.append((url, headers))
        return type("R", (), {"status_code": self.status, "json": lambda _self: self.payload})()


def test_fetch_corporate_actions_reads_the_archived_endpoint_and_fails_closed():
    """200 list -> actions ([] = none); auth -> PermissionError; anything else, data null included
    (Upstox answers [] for no actions), -> ValueError."""
    client = _Client(payload={"status": "success", "data": [_action("Bonus", D0)]})
    assert m.fetch_corporate_actions(client, "tok", "NSE_EQ|INE002A01018")[0]["name"] == "Bonus"
    url, headers = client.requests[0]
    assert url == f"{s2.UPSTOX_API}/v2/fundamentals/INE002A01018/corporate-actions"
    assert headers["Authorization"] == "Bearer tok"
    empty = {"status": "success", "data": []}
    assert m.fetch_corporate_actions(_Client(payload=empty), "t", "NSE_EQ|INE002A01018") == []
    for status in (401, 403):
        with pytest.raises(PermissionError):
            m.fetch_corporate_actions(_Client(status=status), "t", "NSE_EQ|INE002A01018")
    for client in (_Client(status=500), _Client(payload={"status": "success", "data": {}}), _Client(payload=[]),
                   _Client(payload={"status": "success"}), _Client(payload={"data": []}),
                   _Client(payload={"status": "error", "data": None}),
                   _Client(payload={"status": "success", "data": None})):
        with pytest.raises(ValueError):
            m.fetch_corporate_actions(client, "t", "NSE_EQ|INE002A01018")
    silent = _Client()
    with pytest.raises(ValueError):
        m.fetch_corporate_actions(silent, "t", "NSE_EQ|SYN")
    assert silent.requests == []                                     # no request without an ISIN
    import inspect
    default = inspect.signature(m.mature_shadow_passes).parameters["fetch_actions"].default
    assert default is m.fetch_corporate_actions                      # the collector passes none


def test_basis_events_window_is_after_the_decision_day_up_to_the_run_day():
    """Ex-date on the decision day or after the run day: no event; strictly between: event."""
    decision = _decision()
    day = lambda n: D0 + dt.timedelta(days=n)                         # noqa: E731
    assert m.basis_events([_action("Bonus", D0)], decision, TODAY) == []
    assert m.basis_events([_action("Bonus", day(-3))], decision, TODAY) == []
    assert m.basis_events([_action("Bonus", TODAY + dt.timedelta(days=1))], decision, TODAY) == []
    assert m.basis_events([_action("Bonus", day(1))], decision, TODAY) == [(f"Bonus ex {day(1)}", False)]
    assert m.basis_events([_action("Split", TODAY)], decision, TODAY) == [(f"Split ex {TODAY}", False)]
    # after the 15-session window but before the run: history is back-adjusted to the fetch day
    assert m.basis_events([_action("Rights Issue", TODAY - dt.timedelta(days=2))], decision, TODAY)


def test_basis_events_skip_small_dividends_and_fail_closed_on_the_rest():
    """Dividend < 2% of entry never counts (even undated); a large or 0-amount one does; any other
    or unknown type counts; what cannot be read counts and is marked unreadable."""
    decision, inside = _decision(), D0 + dt.timedelta(days=3)       # entry 100
    outside = (TODAY + dt.timedelta(days=10)).strftime("%d %b %Y")
    events = lambda *items: m.basis_events(list(items), decision, TODAY)   # noqa: E731
    assert events(_action("Dividend", inside, amount=1.5)) == []
    assert events(_action("DIVIDEND", inside, amount=1.5)) == []    # the type is matched case-blind
    # the small-dividend skip needs one readable ex-date: undated, unparsable or conflicting dates
    # are reported, never skipped
    assert events(_action("Dividend", None, amount=1.99)) == [("Dividend without a readable ex-date", True)]
    conflicting = _action("Dividend", D0 - dt.timedelta(days=200), amount=1.0)
    conflicting["expiry_date"] = inside.strftime("%d %b %Y")
    assert events(conflicting) == [("Dividend with conflicting ex-dates", True)]
    garbled_small = _action("Dividend", D0 - dt.timedelta(days=200), amount=1.0)
    garbled_small["expiry_date"] = "soon"
    assert events(garbled_small) == [("Dividend without a readable ex-date", True)]
    # a small dividend with one date in the window and one unparsable: reported, never a quiet hold
    half_read = _action("Dividend", inside, amount=0.5)
    half_read["event_details"].append({"name": "Ex date", "value": "soon"})
    assert events(half_read) == [("Dividend without a readable ex-date", True)]
    # conflicting dates that all lie outside the window do not matter
    old_conflict = _action("Dividend", D0 - dt.timedelta(days=240), amount=1.0)
    old_conflict["expiry_date"] = (D0 - dt.timedelta(days=239)).strftime("%d %b %Y")
    assert events(old_conflict) == []
    assert events(_action("Dividend", inside, amount=2.0)) == [(f"Dividend ex {inside}", False)]
    assert events(_action("Dividend", inside, amount=0.0)) == [(f"Dividend ex {inside}", False)]  # not announced
    for amount in (None, -50.0, "", "n/a", float("nan"), float("inf")):
        assert events(_action("Dividend", inside, amount=amount)) == [
            (f"Dividend ex {inside} with an unreadable amount", True)], amount
    renamed = {"name": "Dividend", "amt": 5, "expiry_date": inside.strftime("%d %b %Y")}
    assert events(renamed) == [(f"Dividend ex {inside} with an unreadable amount", True)]
    untyped = {"type": "", "expiry_date": inside.strftime("%d %b %Y")}
    assert events(untyped) == [(f"action ex {inside} of an unreadable type", True)]
    assert events(_action("Demerger", inside)) == [(f"Demerger ex {inside} of an unknown type", True)]
    for known in ("Bonus", "Split", "Rights Issue", "SPLIT"):
        assert events(_action(known, inside)) == [(f"{known} ex {inside}", False)], known
    # any type naming a dividend is one: small ones pass, large ones hold back quietly
    assert events(_action("Interim Dividend", inside, amount=1.0)) == []
    assert events(_action("Special dividend", inside, amount=5.0)) == [(f"Special dividend ex {inside}", False)]
    assert events(_action("Split", None)) == [("Split without a readable ex-date", True)]
    garbled = _action("Bonus", inside)
    garbled["expiry_date"] = "soon"                                  # the detail's date is in the window
    assert events(garbled) == [(f"Bonus ex {inside}", False)]
    garbled_old = _action("Bonus", D0 - dt.timedelta(days=240))
    garbled_old["expiry_date"] = "soon"
    assert events(garbled_old) == [("Bonus without a readable ex-date", True)]
    # a dash or NA is "no such date": an old split with one is not held back
    for blank in ("-", " -- ", "NA", "N/A", "\u2013", "nil", "NULL", "None"):
        old = _action("Split", D0 - dt.timedelta(days=240))
        old["event_details"].append({"name": "Ex rights date", "value": blank})
        assert events(old) == [], blank
    # any of its dates in the window counts: expiry_date outside, the named ex-date inside
    split_dates = _action("Rights Issue", inside, ex_label="Ex rights date")
    split_dates["expiry_date"] = outside
    assert events(split_dates) == [(f"Rights Issue ex {inside}", False)]
    top_ex = {"name": "Split", "ex_date": inside.strftime("%d %b %Y"), "expiry_date": outside}
    assert events(top_ex) == [(f"Split ex {inside}", False)]         # the top-level ex_date is read
    top_only = _action("Split", inside)
    top_only["event_details"] = []
    assert events(top_only) == [(f"Split ex {inside}", False)]
    assert events("junk") == [("unreadable action", True)]
    # ex-date only in event_details (no top-level field), as the Bonus rows carry it
    only_details = _action("Bonus", inside, ex_label="Ex Bonus date", top_level=False)
    assert events(only_details) == [(f"Bonus ex {inside}", False)]


def _scaled(frame, factor):
    """A history back-adjusted by `factor` (prices only)."""
    out = frame.copy()
    out[["Open", "High", "Low", "Close"]] = out[["Open", "High", "Low", "Close"]] * factor
    return out


def test_a_back_adjusted_history_gives_no_label():
    """A 1:1 bonus after the decision halves the fetched history: entry 100 is outside the decision
    day's range, so neither policy is labelled (every stop would look hit)."""
    daily, minutes = _path()
    notes = {}
    labels = m.label_decision(_decision(), daily=_scaled(daily, 0.5), minutes=_scaled(minutes, 0.5),
                              benchmark=daily, benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["basis_mismatch"] == 1
    (problem,) = notes["basis_problems"]
    assert problem["error_kind"] == "BasisMismatch" and "outside the daily decision-day range" in problem["message"]


def test_the_basis_check_reads_daily_and_minutes_separately_within_half_a_percent():
    """Only the minute feed rescaled -> caught; a 0.4% rounding gap passes, 0.6% does not; NaN fails."""
    daily, minutes = _path()
    assert m._basis_problem(_decision(), daily=daily, minutes=_scaled(minutes, 0.9)).startswith(
        "recorded entry 100.0 outside the minutes")
    # the range check alone: the recorded bar is taken from the same rescaled history
    day_high = float(daily.loc[pd.Timestamp(D0), "High"])
    near = _scaled(daily, 100.0 / (day_high * 1.004))
    assert m._basis_problem(_anchored(near), daily=near, minutes=minutes) is None
    far = _scaled(daily, 100.0 / (day_high * 1.006))
    assert "daily" in m._basis_problem(_anchored(far), daily=far, minutes=minutes)
    blank = daily.copy()
    blank.loc[pd.Timestamp(D0), ["Low", "High"]] = np.nan
    assert m._basis_problem(_decision(), daily=blank, minutes=minutes) == (
        "invalid daily decision-day range or recorded entry")
    # a non-positive low would contain any entry and match the minutes' ratio: named, not passed
    negative_daily, negative_minutes = daily.copy(), minutes.copy()
    negative_daily.loc[pd.Timestamp(D0), "Low"] = -5.0
    negative_minutes.loc[negative_minutes.index.normalize() == pd.Timestamp(D0), "Low"] = -5.0
    assert m._basis_problem(_decision(), daily=negative_daily, minutes=negative_minutes) == (
        "invalid daily decision-day range or recorded entry")
    no_day = daily.drop(pd.Timestamp(D0))
    assert m._basis_problem(_decision(), daily=no_day, minutes=minutes) == "no decision-day bars in the daily history"
    assert m._basis_problem(_decision(), daily=daily, minutes=minutes.iloc[0:0]) == (
        "no decision-day bars in the minutes history")
    above = _scaled(daily, 100.0 / (float(daily.loc[pd.Timestamp(D0), "Low"]) * 0.98))  # entry under the low
    assert "daily" in m._basis_problem(_anchored(above), daily=above, minutes=minutes)


def test_a_corporate_action_holds_the_decision_back_before_any_history_request(monkeypatch):
    """A bonus since the decision day: counted, nothing stored, no stock history fetched."""
    fetch, key = Fetch(), "NSE_EQ|INE002A01018"
    bonus = _action("Bonus", D0 + dt.timedelta(days=4), ratio="1:1")
    fetch.actions[key] = [bonus]
    summary, repo, _ = _run(monkeypatch, [_row(key=key), _row(obs="obs-2", key=key)], fetch=fetch)
    assert (summary["corporate_action"], summary["stored"], summary["status"]) == (2, 0, "SUCCESS")
    assert [c[0] for c in fetch.calls] == ["daily", "actions"]      # NIFTY, then one actions call
    assert repo.saved == [] and repo.events == []
    assert repo.archived == [("INE002A01018", [bonus])]              # terminal mark, written once


def test_a_hold_back_on_unreadable_corporate_actions_makes_the_run_partial(monkeypatch):
    """A renamed amount field holds dividends back: never silent (PARTIAL, reason per decision);
    a readable dated event in the same run stays quiet."""
    fetch, key, other = Fetch(), "NSE_EQ|INE002A01018", "NSE_EQ|INE467B01029"
    fetch.actions[key] = [{"name": "Dividend", "amt": 5, "expiry_date": (D0 + dt.timedelta(days=4)).strftime("%d %b %Y")}]
    fetch.actions[other] = [_action("Bonus", D0 + dt.timedelta(days=4))]
    summary, repo, _ = _run(monkeypatch, [_row(key=key), _row(obs="obs-2", key=other)], fetch=fetch)
    assert (summary["corporate_action"], summary["unreadable_action"], summary["stored"]) == (2, 1, 0)
    (_source, severity, _code, message, detail), = repo.events
    assert summary["status"] == "PARTIAL" and severity == "WARNING"
    assert message == ("Shadow Stage-2 maturation PARTIAL: 0 decision failures, "
                       "1 held back on unreadable corporate actions")
    (failure,) = detail["failures"]
    assert failure["observation_id"] == "obs-1" and failure["error_kind"] == "UnreadableCorporateAction"
    assert failure["message"] == f"Dividend ex {D0 + dt.timedelta(days=4)} with an unreadable amount"
    assert "basis_problems" not in summary


def test_the_minutes_must_be_on_the_daily_feeds_basis():
    """Only the minute feed rescaled x0.97 (entry still inside its range, daily anchor intact): the
    minute and daily decision-day ranges differ -> no label. Within 0.5% passes, 0.6% does not."""
    daily, minutes = _custom_path({0: {100: (99.0, 104.0)}})
    decision = _anchored(daily)
    assert m._basis_problem(decision, daily=daily, minutes=_scaled(minutes, 0.97)) == (
        "the minute and daily decision-day ranges differ (low ratio 0.9700, high ratio 0.9700)")
    assert m._basis_problem(decision, daily=daily, minutes=_scaled(minutes, 0.996)) is None
    assert m._basis_problem(decision, daily=daily, minutes=_scaled(minutes, 1.006)) is not None
    narrow = minutes.copy()                       # a missing high minute (only the high differs)
    day = narrow.index.normalize() == pd.Timestamp(D0)
    narrow.loc[day, "High"] = narrow.loc[day, "High"].clip(upper=102.0)
    assert "high ratio 0.9808" in m._basis_problem(decision, daily=daily, minutes=narrow)
    notes = {}
    labels = m.label_decision(decision, daily=daily, minutes=_scaled(minutes, 0.97), benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["basis_mismatch"] == 1


def test_a_back_adjusted_history_in_a_run_is_counted_and_not_stored(monkeypatch):
    """No event in the feed but the history was rescaled: basis_mismatch, both policies unlabelled."""
    fetch = Fetch()
    fetch.daily, fetch.minutes = _scaled(fetch.daily, 0.5), _scaled(fetch.minutes, 0.5)
    fetch.bench_minutes = _path(jump_day=5)[1]
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["basis_mismatch"], summary["unlabelled"], summary["stored"]) == (1, 2, 0)
    assert repo.saved == [] and "basis_problems" not in summary
    # never silent: a restated feed would drop every label, so each mismatch is reported (PARTIAL)
    (_source, severity, _code, message, detail), = repo.events
    assert summary["status"] == "PARTIAL" and severity == "WARNING"
    assert message == "Shadow Stage-2 maturation PARTIAL: 0 decision failures, 1 price-basis mismatches"
    assert detail["failures"][0]["error_kind"] == "BasisMismatch"


def test_an_unreadable_corporate_actions_answer_is_a_failure_and_a_rejected_token_stops_the_run(monkeypatch):
    """HTTP 500 / changed schema: that decision fails (PARTIAL), no history fetched for it.
    A rejected token on this request stops the run as FAILED."""
    fetch = Fetch()
    fetch.actions["NSE_EQ|SYN"] = ValueError("Corporate-actions API returned HTTP 500")
    summary, repo, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert (summary["failed"], summary["stored"], summary["status"]) == (1, 0, "PARTIAL")
    assert [c[0] for c in fetch.calls] == ["daily", "actions"]
    assert repo.events[0][4]["failures"][0]["message"] == "Corporate-actions API returned HTTP 500"
    fetch = Fetch()
    fetch.actions["NSE_EQ|SYN"] = PermissionError("Upstox rejected the Analytics Token")
    summary, _, _ = _run(monkeypatch, [_row()], fetch=fetch)
    assert summary["status"] == "FAILED" and summary["error_type"] == "PermissionError"


def _anchored(daily, *, back=1, **kw):
    """A decision recording the scan's last completed bar: the `back`-th bar before D0 in `daily`."""
    bar = daily.loc[daily.index < pd.Timestamp(D0)].iloc[-back]
    candidate = _candidate(instrument_key=kw.get("key", "NSE_EQ|SYN"), decision_id=kw.get("obs", "obs-1"))
    candidate["inputs_used"]["equity_capture"]["inputs"]["latest_indicators"] = {
        **{name: float(bar[name]) for name in ("Open", "High", "Low", "Close")}, "EMA_20": 1.0}
    return m.parse_pending_row(_row(candidate=candidate, **kw))


def test_the_exact_anchor_catches_a_small_rescale_inside_the_day_range():
    """Decision day 99-104, history back-adjusted x0.97 (demerger-sized): the entry still lies in
    the day's range, but the scan's last completed bar no longer matches -> no label."""
    daily, minutes = _custom_path({0: {100: (99.0, 104.0)}})
    decision = _anchored(daily)
    assert decision["anchor"] == {name: float(daily.loc[daily.index < pd.Timestamp(D0), name].iloc[-1])
                                  for name in ("Open", "High", "Low")}
    assert m._basis_problem(decision, daily=daily, minutes=minutes) is None
    small = m._basis_problem(decision, daily=_scaled(daily, 0.97), minutes=_scaled(minutes, 0.97))
    assert small == "the scan's last completed bar is not in the fetched daily history (low ratio 0.9700)"
    # a pass without a readable recorded bar cannot be proven on basis: no label (x0.97 passes the ranges)
    bare = _candidate()
    bare["inputs_used"]["equity_capture"]["inputs"]["latest_indicators"] = {"Open": 100.0, "High": None, "Low": 1}
    unproven = m.parse_pending_row(_row(candidate=bare))
    assert unproven["anchor"] is None
    assert m._basis_problem(unproven, daily=_scaled(daily, 0.97), minutes=_scaled(minutes, 0.97)) == (
        "no recorded last completed bar to check the price basis against")
    notes = {}
    labels = m.label_decision(decision, daily=_scaled(daily, 0.97), minutes=_scaled(minutes, 0.97),
                              benchmark=daily, benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["basis_mismatch"] == 1


def test_the_anchor_matches_a_bar_a_lagging_scan_feed_ended_on_and_fails_closed_without_bars():
    """The scan's history ended one session early: that bar is still found. Within 0.1% passes;
    0.11% off, a NaN bar, a zero recorded price, or no bar before the decision day fails."""
    daily, minutes = _custom_path({})
    prior = daily.index[daily.index < pd.Timestamp(D0)]
    daily.loc[prior[-1], ["Open", "High", "Low", "Close"]] = [100.4, 100.9, 100.2, 100.6]
    lagging = _anchored(daily, back=2)
    assert m._basis_problem(lagging, daily=daily, minutes=minutes) is None
    exact = _anchored(daily)
    assert m._basis_problem(exact, daily=_scaled(daily, 1.0009), minutes=minutes) is None
    assert m._basis_problem(exact, daily=_scaled(daily, 1.0011), minutes=minutes) is not None
    assert m._basis_problem(exact, daily=_scaled(daily, 1.002), minutes=minutes) is not None
    blank = daily.copy()
    blank.loc[prior, "Low"] = np.nan
    assert m._basis_problem(exact, daily=blank, minutes=minutes) is not None
    revised = daily.copy()                                           # only the close re-stated: same basis
    revised.loc[prior[-1], "Close"] = 100.9
    assert m._basis_problem(exact, daily=revised, minutes=minutes) is None
    assert m._basis_problem(exact, daily=daily.loc[daily.index >= pd.Timestamp(D0)], minutes=minutes) == (
        "no daily bar before the decision day to check the price basis against")
    for field in ("Open", "Low"):                                    # 0 is no price: no anchor
        bar = {"Open": 100.4, "High": 100.9, "Low": 100.2, field: 0.0}
        assert m._anchor(bar) is None, field
    assert m._anchor({"Open": 100.4, "High": 100.9, "Low": 100.2}) == {"Open": 100.4, "High": 100.9, "Low": 100.2}


def test_label_decision_checks_each_feed_on_its_own():
    """Only the minute feed rescaled, or only the daily feed: either gives no label."""
    daily, minutes = _custom_path({0: {100: (99.0, 104.0)}})
    decision = _anchored(daily)
    for frames in ({"daily": daily, "minutes": _scaled(minutes, 0.5)},
                   {"daily": _scaled(daily, 0.97), "minutes": minutes}):
        notes = {}
        labels = m.label_decision(decision, **frames, benchmark=daily, benchmark_minutes=minutes,
                                  today=TODAY, notes=notes)
        assert labels == {m.INCUMBENT: None, m.CHALLENGER: None} and notes["basis_mismatch"] == 1


def test_a_failed_corporate_actions_answer_is_requested_once_per_stock(monkeypatch):
    """Two decisions of one stock, the answer fails: one request, both counted as failed."""
    fetch = Fetch()
    fetch.actions["NSE_EQ|SYN"] = ValueError("Corporate-actions API returned HTTP 502")
    summary, _, _ = _run(monkeypatch, [_row(), _row(obs="obs-2")], fetch=fetch)
    assert summary["failed"] == 2 and [c[0] for c in fetch.calls] == ["daily", "actions"]


@needs_sql
def test_pending_query_leaves_out_passes_with_an_archived_basis_event(db):
    """Archived action of a known non-dividend type after the decision day, up to today: out. A
    dividend (any type naming one), an unknown type (reported later by basis_events), an ex-date on
    or before the decision day, after today, or another stock's action: still pending."""
    day = TODAY - dt.timedelta(days=30)
    held = _seed(db, run="r30", symbol="INE111A01011", day=day)
    kept = [_seed(db, run="r30", symbol=f"INE22{n}A01011", day=day) for n in range(8)]

    def archive(isin, kind, ex, amount=0.0):
        """One archived action row (the close-mode archive's columns)."""
        db.execute("INSERT INTO quant_app.corporate_actions VALUES (%s,%s,%s,NULL,%s,NULL,'Upstox',now(),'{}'::jsonb)",
                   (isin, kind, ex, amount))
    archive("INE111A01011", "Bonus", day + dt.timedelta(days=3))
    archive("INE220A01011", "Dividend", day + dt.timedelta(days=3), amount=50.0)
    archive("INE221A01011", "Split", day)
    archive("INE222A01011", "Split", TODAY + dt.timedelta(days=1))
    archive("INE223A01011", "Rights Issue", day - dt.timedelta(days=1))
    archive("INE999A01011", "Bonus", day + dt.timedelta(days=3))      # no pass of this stock
    archive("INE224A01011", "Split", TODAY)                           # today itself: out
    archive("INE225A01011", "Interim Dividend", day + dt.timedelta(days=3), amount=50.0)
    archive("INE226A01011", "Demerger", day + dt.timedelta(days=3))   # unknown type: stays pending
    archive("INE227A01011", " RIGHTS ISSUE ", day + dt.timedelta(days=3))   # known after trim: out
    pending = {r[0] for r in m.pending_shadow_passes(SqlRepo(db), today=TODAY)}
    assert held not in pending and kept[4] not in pending and kept[7] not in pending
    assert set(kept[:4]) | {kept[5], kept[6]} <= pending


def test_the_anchor_compares_open_high_and_low_not_the_close():
    """A re-stated close alone (official vs last trade) keeps the basis; 0.2% off on any of
    Open, High or Low breaks it; only the 2 bars before the decision day are searched."""
    daily, minutes = _custom_path({})
    prior = daily.index[daily.index < pd.Timestamp(D0)]
    daily.loc[prior[-1], ["Open", "High", "Low", "Close"]] = [100.4, 100.9, 100.2, 100.6]
    decision = _anchored(daily)
    closed = daily.copy()
    closed.loc[prior[-1], "Close"] = 101.6
    assert m._basis_problem(decision, daily=closed, minutes=minutes) is None
    for field in ("Open", "High", "Low"):
        moved = daily.copy()
        moved.loc[prior[-1], field] = float(daily.loc[prior[-1], field]) * 1.002
        assert m._basis_problem(decision, daily=moved, minutes=minutes) is not None, field
    # the recorded bar three sessions back would match only with an unbounded search
    old = daily.copy()
    old.loc[prior[-3], ["Open", "High", "Low", "Close"]] = [101.5, 102.0, 101.0, 101.8]
    far_back = _anchored(old, back=3)
    assert m._basis_problem(far_back, daily=old, minutes=minutes) is not None
    assert m._basis_problem(_anchored(old, back=2), daily=old, minutes=minutes) is None


def test_ex_date_labels_with_hyphens_or_no_type_are_read():
    """'Ex date' and 'Ex-date' are ex-dates too (an expiry date is not one)."""
    decision, inside = _decision(), D0 + dt.timedelta(days=3)
    for label in ("Ex date", "Ex-date", "EX DIVIDEND DATE"):
        item = _action("Bonus", inside, ex_label=label, top_level=False)
        assert m.basis_events([item], decision, TODAY) == [(f"Bonus ex {inside}", False)], label
    expiry_only = {"name": "Bonus", "event_details": [{"name": "Expiry date", "value": inside.strftime("%d %b %Y")}]}
    assert m.basis_events([expiry_only], decision, TODAY) == [("Bonus without a readable ex-date", True)]


class _FailingArchive(Repo):
    """A repository whose corporate-actions archive write fails."""

    def archive_corporate_actions(self, isin, actions):
        """Simulate a database error."""
        raise RuntimeError("connection reset")


def test_a_failed_archive_write_still_holds_the_decision_back(monkeypatch):
    """The terminal mark is best effort: the hold-back stands and the archive failure alone is no
    run failure; junk actions never reach the archive (and are reported: PARTIAL)."""
    key, fetch = "NSE_EQ|INE002A01018", Fetch()
    fetch.actions[key] = [_action("Split", D0 + dt.timedelta(days=4)), "junk"]
    repo = _FailingArchive()
    _select(monkeypatch, [_row(key=key)])
    summary = m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day,
                                     fetch_minutes=fetch.minute, fetch_actions=fetch.corporate,
                                     environ=ENABLED, sleep=lambda s_: None)
    assert (summary["corporate_action"], summary["failed"], summary["unreadable_action"]) == (1, 0, 1)
    assert summary["status"] == "PARTIAL"
    clean = dict(fetch.actions)
    fetch.actions = {key: [_action("Split", D0 + dt.timedelta(days=4))]}
    _select(monkeypatch, [_row(key=key)])
    summary = m.mature_shadow_passes(_FailingArchive(), None, "t", today=TODAY, fetch_daily=fetch.day,
                                     fetch_minutes=fetch.minute, fetch_actions=fetch.corporate,
                                     environ=ENABLED, sleep=lambda s_: None)
    assert (summary["corporate_action"], summary["failed"], summary["status"]) == (1, 0, "SUCCESS")
    fetch.actions = clean
    good = Repo()
    _select(monkeypatch, [_row(key=key)])
    m.mature_shadow_passes(good, None, "t", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
                           fetch_actions=fetch.corporate, environ=ENABLED, sleep=lambda s_: None)
    assert [len(actions) for _, actions in good.archived] == [1]


def test_a_lease_lost_before_the_archive_write_writes_nothing(monkeypatch):
    """Checks 1-2 pass (run start, decision start); the check before the archive write fails."""
    key, fetch, repo = "NSE_EQ|INE002A01018", Fetch(), Repo()
    fetch.actions[key] = [_action("Bonus", D0 + dt.timedelta(days=4))]
    _select(monkeypatch, [_row(key=key)])
    with pytest.raises(s2.LeaseLost):
        m.mature_shadow_passes(repo, None, "t", today=TODAY, fetch_daily=fetch.day, fetch_minutes=fetch.minute,
                               fetch_actions=fetch.corporate, check_lease=_lease_valid_for(2),
                               environ=ENABLED, sleep=lambda s_: None)
    assert not hasattr(repo, "archived") and repo.events == []


# ---------- disposition table (sql/stage2_shadow_dispositions.sql) on the local PGlite harness ----------

DISPOSITION_DDL = (ROOT / "sql/stage2_shadow_dispositions.sql").read_text()
DISPOSITION_REPORT = (ROOT / "sql/stage2_shadow_dispositions_report.sql").read_text()


RESCORE_REPORT = (ROOT / "sql/stage2_shadow_rescore_report.sql").read_text()


def _set_input(pg, obs, path, value):
    """Set one ledger-candidate field (a jsonb path) of a seeded pass."""
    pg.execute("UPDATE quant_app.evidence_ledger_events SET payload = jsonb_set(payload, '{candidates}', "
               "(SELECT jsonb_agg(CASE WHEN c->>'decision_id' = %s THEN jsonb_set(c, %s::text[], "
               "to_jsonb(%s::numeric)) ELSE c END) FROM jsonb_array_elements(payload->'candidates') c)) "
               "WHERE event_type = 'DECISION_BATCH_EVALUATED'", (obs, path, value))


def _scored(pg, obs, score, rr_component, atr=None):
    """Give a seeded pass the score inputs the live scan records (score, risk_reward, horizon) and,
    optionally, another ATR."""
    if atr is not None:
        _set_input(pg, obs, "{inputs_used,equity_capture,inputs,atr_val}", atr)
    pg.execute("UPDATE quant_app.evidence_ledger_events SET payload = jsonb_set(payload, '{candidates}', "
               "(SELECT jsonb_agg(CASE WHEN c->>'decision_id' = %s THEN jsonb_set(jsonb_set(c, "
               "'{inputs_used,score}', to_jsonb(%s::numeric)), '{inputs_used,features}', "
               "jsonb_build_object('horizon_days', 15, 'components', jsonb_build_object('risk_reward', %s::numeric))) "
               "ELSE c END) FROM jsonb_array_elements(payload->'candidates') c)) "
               "WHERE event_type = 'DECISION_BATCH_EVALUATED'", (obs, score, rr_component))


@needs_sql
def test_rescore_report_recomputes_actions_per_policy_scale_and_threshold(db):
    """Pass 100/80/128, ATR 2, 20 bps: the incumbent is wide (target 28 > 2 x sqrt(15) ATR) under
    every variant. The challenger (97 / 104.86, net R:R ~1.455) fits the gate; recorded score 66 with
    risk_reward 12.7 re-scores to about 66.4 (scale 1-4), 67.5 (1-3), 70.9 (1-2), so it is a Buy at 65
    and 60 for every scale and at 70 only on the 1-2 scale. Live variant = the recorded action (Watch).
    Its full-window label counts in the Buy outcomes; the incumbent's label in Watch."""
    obs = _seed(db, run="rs", symbol="RS", day=D0, score=66.0, action="Watch")
    _scored(db, obs, 66.0, 12.666666666666663)
    _label(db, obs, m.CHALLENGER, "target", excess=0.02, end=D0 + dt.timedelta(days=21))
    _label(db, obs, m.INCUMBENT, "horizon", excess=-0.01, end=D0 + dt.timedelta(days=21))
    rows = {(r[0], float(r[1]), r[2]): r[3:] for r in db.execute(RESCORE_REPORT).fetchall()}
    assert len(rows) == 18 and all(r[0] == 1 and r[1] == 0 for r in rows.values())   # 1 pass, 0 recorded Buys
    buys = {key for key, r in rows.items() if r[2] == 1}
    assert buys == {(m.CHALLENGER, h, t) for h in (4.0, 3.0, 2.0) for t in (65, 60)} | {(m.CHALLENGER, 2.0, 70)}
    assert all(rows[(m.INCUMBENT, h, t)][3] == 1 for h in (4.0, 3.0, 2.0) for t in (70, 65, 60))   # wide
    challenger_buy = rows[(m.CHALLENGER, 4.0, 65)]
    assert (challenger_buy[5], float(challenger_buy[6]), float(challenger_buy[7])) == (1, 0.02, 1.0)
    assert (challenger_buy[8], float(challenger_buy[9])) == (1, 0.02)
    assert rows[(m.CHALLENGER, 4.0, 70)][4] == 1                                     # gate ok, score Watch
    assert float(rows[(m.INCUMBENT, 4.0, 70)][10]) == -0.01                          # Watch outcome
    # The challenger target formula is the maturation's own (levels_for_stop).
    assert m.challenger_levels(100.0, 2.0, 103.0, 103.0) == (97.0, 104.86)


@needs_sql
def test_rescore_report_boundaries_costs_stop_arm_and_early_labels(db):
    """Score 69.3 (risk_reward 12.7): the challenger (net R:R 1.46) re-scores to 69.7 on the live
    scale (Watch at 70; without the cost on either side, or without removing the recorded component,
    it would cross 70) and above 70 on
    1-3 and 1-2. Its early label (window ends 20 days on) counts as labelled, not full-window. A pass
    with a 25% stop and a target inside the ATR limit is wide by the stop arm alone: never a Buy."""
    near = _seed(db, run="rb", symbol="NEAR", day=D0, score=69.3, action="Watch")
    _scored(db, near, 69.3, 12.666666666666663)
    _label(db, near, m.CHALLENGER, "stop", excess=-0.03, end=D0 + dt.timedelta(days=20))
    far = _seed(db, run="rb", symbol="FARSTOP", day=D0, score=95.0, action="Watch")
    _scored(db, far, 95.0, 12.666666666666663, atr=5.0)
    db.execute("UPDATE quant_app.scanner_observations SET stop = 75, target = 135 WHERE observation_id = %s", (far,))
    rows = {(r[0], float(r[1]), r[2]): r[3:] for r in db.execute(RESCORE_REPORT).fetchall()}
    assert all(rows[(m.INCUMBENT, h, t)][2] == 0 for h in (4.0, 3.0, 2.0) for t in (70, 65, 60))
    assert all(rows[(m.INCUMBENT, h, t)][3] == 2 for h in (4.0, 3.0, 2.0) for t in (70, 65, 60))  # NEAR target, FARSTOP stop
    live = rows[(m.CHALLENGER, 4.0, 70)]
    assert live[2] == 1                                       # FARSTOP's challenger only; NEAR stays Watch at 69.7
    assert rows[(m.CHALLENGER, 3.0, 70)][2] == rows[(m.CHALLENGER, 2.0, 70)][2] == 2
    early = rows[(m.CHALLENGER, 2.0, 70)]
    assert (early[5], early[8], early[9]) == (1, 0, None)     # NEAR's label is early: labelled, not full-window


@needs_sql
def test_rescore_report_self_check_gate_resistance_clamp_and_first_scan(db):
    """Recorded levels (ATR 2, 20 bps), horizon 15:
    BUY    96/106, net R:R 1.38, score 75: Buy under every variant; recorded Buy (the self-check).
    LOW    96/105, net R:R 1.14: below 1.30, never a Buy, not counted as score-Watch.
    RES    80/128 (wide); a resistance at 105 makes the challenger target 104.2 (net R:R 1.25): never a Buy.
    CLAMP  98/105, net R:R 2.18, score 50, risk_reward 39.3: the 1-2 scale caps at 100, so 59.1 < 60.
    UNSC   80/128 (wide) with no risk_reward recorded: unscorable only, not wide, no Watch outcome.
    BUY's second scan that day (score 99, recorded Buy) is not counted: first scan per stock per day."""
    buy = _seed(db, run="rc", symbol="BUY", day=D0, score=75.0, action="Buy")
    _scored(db, buy, 75.0, 12.666666666666666)
    _seed(db, run="rc2", symbol="BUY", day=D0, observed=f"{D0.isoformat()}T09:07:57Z", score=99.0, action="Buy",
          obs="obs-rc2-BUY-late")
    _scored(db, "obs-rc2-BUY-late", 99.0, 0.0)
    low = _seed(db, run="rc", symbol="LOW", day=D0, score=50.0, action="Watch")
    _scored(db, low, 50.0, 0.0)
    res = _seed(db, run="rc", symbol="RES", day=D0, score=95.0, action="Watch")
    _scored(db, res, 95.0, 12.666666666666666)
    for side in ("resistance20", "resistance60"):
        _set_input(db, res, "{inputs_used,equity_capture,inputs,levels,%s}" % side, 105.0)
    clamp = _seed(db, run="rc", symbol="CLAMP", day=D0, score=50.0, action="Watch")
    _scored(db, clamp, 50.0, 39.333333333333336)
    unsc = _seed(db, run="rc", symbol="UNSC", day=D0, score=80.0, action="Watch")
    _label(db, unsc, m.INCUMBENT, "stop", excess=-0.5, end=D0 + dt.timedelta(days=21))
    for obs, stop, target in ((buy, 96, 106), (low, 96, 105), (clamp, 98, 105)):
        db.execute("UPDATE quant_app.scanner_observations SET stop = %s, target = %s WHERE observation_id = %s",
                   (stop, target, obs))
    rows = {(r[0], float(r[1]), r[2]): r[3:] for r in db.execute(RESCORE_REPORT).fetchall()}
    for policy in m.POLICIES:
        for h in (4.0, 3.0, 2.0):
            for t in (70, 65, 60):
                passes, recorded, buys, wide, score_watch = rows[(policy, h, t)][:5]
                assert (passes, recorded, buys) == (5, 1, 1), (policy, h, t)
                assert rows[(policy, h, t)][-1] == 1                     # UNSC: unscorable
                if policy == m.INCUMBENT:
                    assert (wide, score_watch) == (1, 1), (h, t)         # RES wide; CLAMP score-Watch; LOW none
                    assert rows[(policy, h, t)][10] is None          # UNSC's label is no Watch outcome
    assert m.challenger_levels(100.0, 2.0, 105.0, 105.0) == (97.0, 104.2)



@pytest.fixture
def roles_db(db):
    """The `db` fixture plus the live roles and grants the table file relies on, then the file."""
    db.send({"script": """
        CREATE ROLE quant_app_runtime LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS;
        CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role;
        CREATE ROLE equity_research_collector; CREATE ROLE quant_archive_worker;
        GRANT USAGE ON SCHEMA quant_app TO quant_app_runtime;
        GRANT SELECT ON quant_app.scanner_observations TO quant_app_runtime;
    """})
    db.send({"script": DISPOSITION_DDL})
    db.commit = lambda: None            # connect() already commits; save_dispositions calls commit()
    yield db
    db.execute("RESET ROLE")


@needs_sql
def test_the_table_file_is_rerunnable_with_rls_one_runtime_policy_and_no_public_grant(roles_db):
    """Twice in a row: one table, RLS on, one runtime policy, runtime SELECT/INSERT/UPDATE only."""
    roles_db.send({"script": DISPOSITION_DDL})
    (rls, policies), = roles_db.execute("""
        SELECT c.relrowsecurity, (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid)
        FROM pg_class c WHERE c.oid = 'quant_app.stage2_shadow_dispositions'::regclass""").fetchall()
    assert (rls, policies) == (True, 1)
    grants = roles_db.execute("""
        SELECT grantee, string_agg(privilege_type, ',' ORDER BY privilege_type)
        FROM information_schema.role_table_grants
        WHERE table_schema = 'quant_app' AND table_name = 'stage2_shadow_dispositions'
          AND grantee <> current_user GROUP BY grantee""").fetchall()
    assert grants == [("quant_app_runtime", "INSERT,SELECT,UPDATE")]
    # A grant someone added by hand (or a default privilege) is taken back on the next run, the
    # runtime's DELETE and TRUNCATE included.
    roles_db.send({"script": "GRANT SELECT ON quant_app.stage2_shadow_dispositions TO PUBLIC, anon, "
                             "authenticated, service_role, equity_research_collector, quant_archive_worker; "
                             "GRANT DELETE, TRUNCATE ON quant_app.stage2_shadow_dispositions TO quant_app_runtime; "
                             + DISPOSITION_DDL})
    assert roles_db.execute("""
        SELECT grantee, string_agg(privilege_type, ',' ORDER BY privilege_type)
        FROM information_schema.role_table_grants
        WHERE table_schema = 'quant_app' AND table_name = 'stage2_shadow_dispositions'
          AND grantee <> current_user GROUP BY grantee""").fetchall() == [("quant_app_runtime", "INSERT,SELECT,UPDATE")]
    gaps = [row for row in roles_db.execute((ROOT / "sql/check_rls_policy_gaps.sql").read_text()).fetchall()
            if row[2] == "stage2_shadow_dispositions"]
    assert gaps == []


@needs_sql
def test_the_table_file_runs_where_an_optional_role_does_not_exist(roles_db):
    """A database without one of the revoked roles (a restore, a fresh project) still takes the file."""
    roles_db.send({"script": "DROP OWNED BY quant_archive_worker; DROP ROLE quant_archive_worker; " + DISPOSITION_DDL})
    assert roles_db.execute("""
        SELECT grantee, string_agg(privilege_type, ',' ORDER BY privilege_type)
        FROM information_schema.role_table_grants
        WHERE table_schema = 'quant_app' AND table_name = 'stage2_shadow_dispositions'
          AND grantee <> current_user GROUP BY grantee""").fetchall() == [("quant_app_runtime", "INSERT,SELECT,UPDATE")]


@needs_sql
def test_the_foreign_key_keeps_the_nightly_archive_running(roles_db):
    """The archive refuses any FK on scanner_observations whose delete action is not RESTRICT ('r');
    the default (NO ACTION, 'a') would stop it, so the file must say RESTRICT explicitly."""
    source = (ROOT / "archive_maintenance.py").read_text()
    assert "contype='f' AND confdeltype<>'r')" in source and "SCANNER_ARCHIVE_RESTRICT_FK_REQUIRED" in source
    # The fixture's prediction_targets DDL predates the live RESTRICT migration, so check per table.
    check = """SELECT confdeltype::text FROM pg_constraint
               WHERE conrelid = %s::regclass AND contype = 'f'
                 AND confrelid = 'quant_app.scanner_observations'::regclass"""
    assert roles_db.execute(check, ("quant_app.stage2_shadow_dispositions",)).fetchall() == [("r",)]
    roles_db.execute("CREATE TABLE quant_app.default_fk_probe (observation_id text "
                     "REFERENCES quant_app.scanner_observations(observation_id))")
    assert roles_db.execute(check, ("quant_app.default_fk_probe",)).fetchall() == [("a",)]   # what it catches
    roles_db.execute("DROP TABLE quant_app.default_fk_probe")


@needs_sql
def test_the_runtime_upserts_dispositions_and_cannot_delete_them(roles_db):
    """As quant_app_runtime: insert, then a second attempt replaces the conclusion and counts itself."""
    obs = _seed(roles_db, run="r30", symbol="SYN", day=TODAY - dt.timedelta(days=30))
    repo = SqlRepo(roles_db)
    roles_db.execute("SET ROLE quant_app_runtime")
    stamps = "SELECT first_at::text, last_at::text FROM quant_app.stage2_shadow_dispositions"
    m.save_dispositions(repo, [m._disposition_row(obs, "no_fill", {"no_fill": 1}, [])], None)
    first = roles_db.execute(stamps).fetchone()
    for name in ("window_problem", "no_fill", "labelled"):
        m.save_dispositions(repo, [m._disposition_row(obs, name, {name: 1}, [])], None)
    rows = roles_db.execute("SELECT observation_id, label_version, disposition, reasons::text, detail::text, "
                            "attempts FROM quant_app.stage2_shadow_dispositions").fetchall()
    assert len(rows) == 1
    got_obs, version, name, reasons, detail, attempts = rows[0]
    assert (got_obs, version, name, attempts) == (obs, m.SHADOW_LABEL_VERSION, "labelled", 4)
    assert reasons == "{no_fill,window_problem,labelled}"           # every conclusion, first-seen order
    assert json.loads(detail) == {"counts": {"labelled": 1}}
    last = roles_db.execute(stamps).fetchone()
    assert last[0] == first[0] and last[1] > first[1]               # first kept, last advanced
    with pytest.raises(RuntimeError, match="permission denied"):
        roles_db.execute("DELETE FROM quant_app.stage2_shadow_dispositions")
    with pytest.raises(RuntimeError, match="foreign key"):
        m.save_dispositions(repo, [m._disposition_row("no-such-obs", "failed", {"failed": 1}, [])], None)
    nul = {"observation_id": obs, "error_kind": "ValueError", "message": "bad\x00byte"}
    m.save_dispositions(repo, [m._disposition_row(obs, "failed", {"failed": 1}, [nul])], None)
    assert roles_db.execute("SELECT detail->'messages'->>0 FROM quant_app.stage2_shadow_dispositions"
                            ).fetchone() == ("ValueError: badbyte",)


@needs_sql
def test_the_report_states_final_excluded_expired_retrying_and_open(roles_db):
    """Each state from the real dates (IST today), at its boundaries; stored labels win over a stale
    disposition; every pass decided before today counts, with no row as `no_record` (22 days
    retrying, 21 open; today's pass and non-passes out); excluded wins over expired; earlier
    conclusions are counted; examples carry symbol, day, attempts, message."""
    today = (pd.Timestamp.now(tz="Asia/Kolkata")).date()
    recent, old = today - dt.timedelta(days=30), today - dt.timedelta(days=61)
    edge = today - dt.timedelta(days=60)
    seeds = {name: _seed(roles_db, run=name, symbol=symbol, day=day) for name, symbol, day in (
        ("done", "DONE", recent), ("stale", "STALE", recent), ("split", "INE002A01018", recent),
        ("gone", "OLD", old), ("edge", "EDGE", edge), ("again", "RETRY", recent),
        ("dividend", "INE467B01029", recent), ("before", "INE040A01034", recent),
        ("later", "INE009A01021", recent), ("sameday", "INE154A01025", recent),
        ("splittoday", "INE030A01027", recent), ("one", "ONE", old), ("oldsplit", "INE062A01020", old),
        ("norow", "NOROW", recent), ("norowlab", "NOROWLAB", recent),
        ("d22", "D22", today - dt.timedelta(days=22)), ("d21", "D21", today - dt.timedelta(days=21)))}
    _seed(roles_db, run="lost", symbol="FAILEDPASS", day=recent, passed=False)   # not a pass: never counted
    _seed(roles_db, run="now", symbol="TODAYPASS", day=today)                    # decided today: not yet
    actions = (("INE002A01018", "Split", recent + dt.timedelta(days=3)),
               ("INE467B01029", "Dividend", recent + dt.timedelta(days=3)),
               ("INE040A01034", "Split", recent - dt.timedelta(days=1)),     # before the decision
               ("INE009A01021", "Split", today + dt.timedelta(days=2)),      # not ex-dated yet
               ("INE154A01025", "Bonus", recent),                            # on the decision day
               ("INE030A01027", "Split", today),
               ("INE062A01020", "Split", old + dt.timedelta(days=3)))         # old and excluded: excluded
    for isin, kind, ex in actions:
        roles_db.execute("INSERT INTO quant_app.corporate_actions VALUES (%s,%s,%s,NULL,NULL,NULL,'Upstox',"
                         "now(),'{}'::jsonb)", (isin, kind, ex))
    for policy in m.POLICIES:
        _label(roles_db, seeds["done"], policy)
        _label(roles_db, seeds["stale"], policy)        # labelled in a run whose disposition write was lost
        _label(roles_db, seeds["norowlab"], policy)     # labelled where the first write was lost: no row
    _label(roles_db, seeds["one"], m.INCUMBENT)         # one policy only: still expires
    repo = SqlRepo(roles_db)
    m.save_dispositions(repo, [m._disposition_row(seeds["done"], "window_problem", {"window_problem": 1}, [])],
                        None)
    rows = [m._disposition_row(seeds["done"], "labelled", {"stored": 2}, []),
            m._disposition_row(seeds["stale"], "no_benchmark", {"no_benchmark": 1}, []),
            m._disposition_row(seeds["again"], "window_problem", {"window_problem": 1},
                               [{"observation_id": seeds["again"], "error_kind": "TouchDisagreement",
                                 "message": "day 5"}]),
            (seeds["done"], "some-older-label-version", "no_fill", "{}")]
    rows += [m._disposition_row(seeds[name], reason, {reason: 1}, []) for name, reason in (
        ("split", "corporate_action"), ("dividend", "corporate_action"), ("gone", "no_fill"),
        ("edge", "no_fill"), ("before", "no_fill"), ("later", "no_fill"), ("sameday", "no_fill"),
        ("splittoday", "no_fill"), ("one", "invalid_levels"), ("oldsplit", "no_fill"))]
    m.save_dispositions(repo, rows, None)
    report = {(r[0], r[1]): (r[2], r[3], r[7], list(r[8])) for r in roles_db.execute(DISPOSITION_REPORT).fetchall()}
    assert report == {
        ("labelled", "final"): (3, 3, "no_benchmark:1, window_problem:1",
                                [f"DONE {recent} x2", f"NOROWLAB {recent} x0", f"STALE {recent} x1"]),
        ("no_record", "retrying"): (2, 0, None, [f"D22 {today - dt.timedelta(days=22)} x0", f"NOROW {recent} x0"]),
        ("no_record", "open"): (1, 0, None, [f"D21 {today - dt.timedelta(days=21)} x0"]),          # early checks
        ("corporate_action", "excluded"): (1, 1, None, [f"INE002A01018 {recent} x1"]),
        ("corporate_action", "retrying"): (1, 1, None, [f"INE467B01029 {recent} x1"]),   # a dividend: retried
        ("no_fill", "excluded"): (2, 2, None, [f"INE030A01027 {recent} x1",              # ex-dated today
                                               f"INE062A01020 {old} x1"]),                # excluded wins
        ("no_fill", "expired"): (1, 1, None, [f"OLD {old} x1"]),
        ("no_fill", "retrying"): (4, 4, None, [f"INE009A01021 {recent} x1", f"INE040A01034 {recent} x1",
                                               f"INE154A01025 {recent} x1", f"EDGE {edge} x1"]),
        ("invalid_levels", "expired"): (1, 1, None, [f"ONE {old} x1"]),
        ("window_problem", "retrying"): (1, 1, None, [f"RETRY {recent} x1 - TouchDisagreement: day 5"]),
    }
    assert "('bonus', 'split', 'rights issue')" in DISPOSITION_REPORT
    # The universe is the maturation's (shadow passes with levels); ages are PENDING_SQL's (22-60 days).
    assert f"'{s2.STAGE2_SHADOW_VERSION}' AND o.stage2_pass" in DISPOSITION_REPORT
    assert f"::date - {m.FIRST_ELIGIBLE_DAYS} THEN 'open'" in DISPOSITION_REPORT
    assert f"::date - {m.RETRY_DAYS} THEN" in DISPOSITION_REPORT
    assert tuple(m.KNOWN_ACTIONS) == ("bonus", "split", "rights issue")      # same list as PENDING_SQL


# ---------- production close-mode label (shared engine, TARGET_VERSION) ----------

def _app_payload(horizon=15, cost=20.0, **inputs_over):
    """An app decision's DECISION_EVALUATED payload (only the fields the production label reads)."""
    inputs = {"atr_val": 2.0, "levels": {"resistance20": 103.0, "resistance60": 103.0},
              "latest_indicators": {"Open": 100.0, "High": 100.0, "Low": 100.0, "Close": 100.0}}
    inputs.update(inputs_over)
    return {"decision_at": EVALUATED.astimezone(dt.timezone.utc).isoformat(),
            "identifiers": {"target_version": TARGET_VERSION, "horizon_sessions": horizon},
            "costs": {"round_trip_bps": cost},
            "features": {"raw_values_used": {"equity_capture": {"inputs": inputs}}}}


def _app_observation(stop=80.0, target=128.0):
    """A pending app decision row as ProductionRepository.pending_observations returns it."""
    return {"observation_id": "app-1", "as_of_date": D0, "instrument_key": "NSE_EQ|SYN",
            "trading_symbol": "SYN", "entry": 100.0, "stop": stop, "target": target, "horizon_sessions": 15}


def _produce(decision, daily, minutes, *, nifty=None, today=TODAY, actions=(), repo=None):
    """label_production_decision with fake fetchers: (label, daily, notes, fetched keys)."""
    nifty_daily, nifty_minutes = nifty or (daily, minutes)
    fetched = []

    def fetch_daily(_c, _t, key, _f, _to):
        """Fake daily fetcher: NIFTY's or the stock's bars, each request recorded."""
        fetched.append(("daily", key))
        return nifty_daily if key == m.NIFTY_KEY else daily

    def fetch_minutes(_c, _t, key, _f, _to):
        """Fake minute fetcher: NIFTY's or the stock's bars, each request recorded."""
        fetched.append(("minutes", key))
        return nifty_minutes if key == m.NIFTY_KEY else minutes

    notes = {}
    label, hist = m.label_production_decision(
        repo, decision, cache={}, client=None, token="t", today=today, benchmark=m._before(nifty_daily, today),
        fetch_daily=fetch_daily, fetch_minutes=fetch_minutes, notes=notes,
        fetch_actions=lambda _c, _t, _k: list(actions), sleep=lambda _s: None)
    return label, hist, notes, fetched


def test_production_decision_reads_the_app_payload():
    """Decision time, cost, horizon, anchor and entry window come from the DECISION_EVALUATED payload."""
    timing = {"entry_valid_until": "2026-11-02T10:24:00+05:30"}
    decision = m.production_decision(_app_observation(), _app_payload(horizon=5, cost=14.1, timing=timing))
    assert decision["horizon_sessions"] == 5 and decision["cost_bps"] == 14.1
    assert decision["evaluated_at"] == pd.Timestamp(EVALUATED) and decision["as_of_date"] == D0
    assert decision["anchor"] == {"Open": 100.0, "High": 100.0, "Low": 100.0}
    assert decision["entry_valid_until"] == pd.Timestamp("2026-11-02T10:24:00+05:30")
    assert m.production_decision(_app_observation(), {**_app_payload(), "costs": {}})["cost_bps"] == m.DEFAULT_COST_BPS
    with pytest.raises(KeyError):
        m.production_decision(_app_observation(), {**_app_payload(), "features": {}})


def test_production_label_is_the_shared_label_under_target_version():
    """Same decision, same levels: the production label equals the shadow incumbent's, version aside."""
    daily, minutes = _path(jump_day=5)
    label, _, notes, _ = _produce(m.production_decision(_app_observation(), _app_payload()), daily, minutes)
    shadow = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY)[m.INCUMBENT]
    assert label == {**shadow, "target_version": TARGET_VERSION} and notes == {}
    assert label["target_version"] == "net-excess-app-contract-v2" != INC


def test_production_label_benchmark_is_the_minute_window_not_the_day_open():
    """NIFTY +1% at 09:45, before the 10:10 entry: the old label charged it; the new one does not."""
    daily, minutes = _path()
    label, _, _, _ = _produce(m.production_decision(_app_observation(), _app_payload()), daily, minutes,
                              nifty=_nifty((0, 30)))
    assert label["benchmark_return"] == 0.0 and label["outcome"] == "horizon"
    assert label["exit_timestamp"] == f"{label['label_end_date']}T15:15:00"


def test_production_label_uses_the_recorded_horizon():
    """Horizon 5: the time exit is 15:15 on the 5th session after the decision day."""
    daily, minutes = _path()
    label, _, _, _ = _produce(m.production_decision(_app_observation(), _app_payload(horizon=5)), daily, minutes)
    assert label["horizon_sessions"] == 5
    assert label["label_end_date"] == _days(D0, 6)[5].isoformat()
    assert label["exit_timestamp"] == f"{_days(D0, 6)[5].isoformat()}T15:15:00"


def test_production_label_waits_for_the_full_horizon_without_any_request():
    """Before the 15th session has completed: deferred, nothing fetched, even if the target was hit."""
    daily, minutes = _path(jump_day=1, jump_to=130.0)
    early_today = _days(D0, 8)[7]
    label, hist, notes, fetched = _produce(m.production_decision(_app_observation(), _app_payload()),
                                           daily, minutes, today=early_today)
    assert (label, hist, notes, fetched) == (None, None, {"deferred": 1}, [])
    # No completed session after the decision day at all ("awaiting"): also a quiet deferral.
    label, hist, notes, fetched = _produce(m.production_decision(_app_observation(), _app_payload()),
                                           daily, minutes, today=D0)
    assert (label, hist, notes, fetched) == (None, None, {"deferred": 1}, [])


def test_production_label_full_window_only_in_label_decision():
    """early=False: an exit before the window completed is not stored (no early labels in production)."""
    daily, minutes = _path(jump_day=1, jump_to=130.0)
    decision = m.production_decision(_app_observation(), _app_payload())
    notes = {}
    out = m.label_decision(decision, daily=daily, minutes=minutes, benchmark=daily, benchmark_minutes=minutes,
                           today=_days(D0, 12)[11], notes=notes, levels={m.PRODUCTION: (80.0, 128.0)},
                           versions={m.PRODUCTION: TARGET_VERSION}, early=False)
    assert out == {m.PRODUCTION: None} and notes == {}


def test_production_label_holds_back_a_corporate_action_before_any_history_request():
    """A bonus ex-dated after the decision day: held back, archived, no history fetched."""
    archived = []

    class Repo:
        def archive_corporate_actions(self, isin, actions):
            archived.append((isin, len(actions)))

    daily, minutes = _path()
    bonus = {"name": "Bonus", "ex_date": (D0 + dt.timedelta(days=3)).isoformat(), "ratio": "1:1"}
    observation = {**_app_observation(), "instrument_key": "NSE_EQ|INE002A01018"}
    label, _, notes, fetched = _produce(m.production_decision(observation, _app_payload()), daily, minutes,
                                        actions=[bonus], repo=Repo())
    assert label is None and notes == {"corporate_action": 1}
    assert fetched == [] and archived == [("INE002A01018", 1)]


def test_production_label_counts_an_unreadable_action_once_and_an_empty_history_as_no_history():
    """An unreadable action is unreadable_action only (retried, not the final corporate_action); an
    empty daily answer after the requests is no_history (an attempt), not a free deferral."""
    class Repo:
        def archive_corporate_actions(self, isin, actions):
            """Best-effort archive."""

    daily, minutes = _path()
    odd = {"name": "Dividend", "amt": 5, "expiry_date": (D0 + dt.timedelta(days=4)).strftime("%d %b %Y")}
    observation = {**_app_observation(), "instrument_key": "NSE_EQ|INE467B01029"}
    label, _, notes, fetched = _produce(m.production_decision(observation, _app_payload()), daily, minutes,
                                        actions=[odd], repo=Repo())
    assert label is None and fetched == [] and notes["unreadable_action"] == 1 and "corporate_action" not in notes
    label, _, notes, fetched = _produce(m.production_decision(_app_observation(), _app_payload()),
                                        daily.iloc[0:0], minutes, nifty=(daily, minutes))
    assert label is None and notes == {"no_history": 1} and ("daily", "NSE_EQ|SYN") in fetched


def test_close_mode_maturation_end_to_end_with_the_real_label(monkeypatch):
    """update_matured_targets with the real label_production_decision on fake bars: the shared label is
    stored, then its OUTCOME_MATURED event on the stock's 15 sessions, and the labelled disposition."""
    import scheduled_collector as collector
    from test_prospective_collection import MemoryRepository   # the in-memory ledger the collector tests use
    daily, minutes = _path(jump_day=5)

    class Repo(MemoryRepository):
        def __init__(self):
            """One pending app decision and its DECISION_EVALUATED event."""
            super().__init__()
            self.saved = []
            self.ledger.append({"aggregate_id": "decision:app-1", "event_type": "DECISION_EVALUATED",
                                "idempotency_key": "app-1-evaluated", "payload": _app_payload()})

        def pending_observations(self, **_kwargs):
            """The one pending row."""
            return [_app_observation()]

        def save_prediction_target(self, observation_id, target):
            """Record the label."""
            self.saved.append((observation_id, target))

        def archive_corporate_actions(self, isin, actions):
            """Best-effort archive."""

    repo, written = Repo(), []
    monkeypatch.setattr(collector, "production_payload",
                        lambda _repo, oid: next(e["payload"] for e in repo.ledger if e["aggregate_id"] == f"decision:{oid}"))
    monkeypatch.setattr(collector, "save_dispositions", lambda _repo, rows, _lease: written.extend(rows))
    real_outcome = collector.DecisionEvidenceSpine.outcome
    # The synthetic TODAY is after the real clock; the spine checks the outcome is not in the future.
    monkeypatch.setattr(collector.DecisionEvidenceSpine, "outcome", lambda self, **kw: real_outcome(
        self, now=dt.datetime.combine(TODAY, dt.time(), tzinfo=dt.timezone.utc), **kw))
    summary = collector.update_matured_targets(
        repo, None, "t", today=TODAY, fetch_daily=lambda _c, _t, _k, _f, _to: daily,
        fetch_minutes=lambda _c, _t, _k, _f, _to: minutes, fetch_actions=lambda _c, _t, _k: [],
        sleep=lambda _s: None)
    expected, _, _, _ = _produce(m.production_decision(_app_observation(), _app_payload()), daily, minutes)
    assert summary["failures"] == [] and (summary["status"], summary["attempted"], summary["stored"]) == ("SUCCESS", 1, 1)
    assert repo.saved == [("app-1", expected)] and expected["target_version"] == TARGET_VERSION
    matured = next(e for e in repo.ledger if e["event_type"] == "OUTCOME_MATURED")["payload"]
    assert len(matured["completed_session_closes"]) == 15 and matured["actual_forward_return"] == expected["net_return"]
    assert [(r[0], r[2]) for r in written] == [("app-1", "labelled")]


@pytest.mark.parametrize("stop,target", [(101.0, 128.0), (80.0, 99.0), (128.0, 80.0)])
def test_production_label_outside_levels_gives_no_label(stop, target):
    """An entry not strictly between the recorded stop and target (or stop above target): no label."""
    daily, minutes = _path()
    label, _, notes, _ = _produce(m.production_decision(_app_observation(stop, target), _app_payload()),
                                  daily, minutes)
    assert label is None and notes == {"outside_levels": 1}


def test_production_label_reports_a_basis_mismatch():
    """The fetched history is off the recorded price basis (a halved history): no label, listed."""
    daily, minutes = _path()
    label, _, notes, _ = _produce(m.production_decision(_app_observation(), _app_payload()),
                                  _scaled(daily, 0.5), _scaled(minutes, 0.5), nifty=(daily, minutes))
    assert label is None and notes["basis_mismatch"] == 1
    assert notes["basis_problems"][0]["observation_id"] == "app-1"


def test_production_payload_needs_exactly_one_decision_event():
    """The DECISION_EVALUATED payload is read from the ledger; zero or two events is an error."""
    class Conn:
        def __init__(self, rows):
            self.rows = rows

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params):
            """The payload query must ask for this decision's DECISION_EVALUATED event."""
            assert "DECISION_EVALUATED" in sql and params == ("decision:app-1",)
            return self

        def fetchall(self):
            return self.rows

    class Repo:
        def __init__(self, rows):
            self.rows = rows

        def connect(self):
            return Conn(self.rows)

    assert m.production_payload(Repo([(json.dumps({"a": 1}),)]), "app-1") == {"a": 1}
    assert m.production_payload(Repo([({"a": 2},)]), "app-1") == {"a": 2}
    for rows in ([], [({},), ({},)]):
        with pytest.raises(ValueError, match="DECISION_EVALUATED"):
            m.production_payload(Repo(rows), "app-1")
    with pytest.raises(m.DuplicateDecision):          # two events: final, never retried
        m.production_payload(Repo([({},), ({},)]), "app-1")
    assert "duplicate_decision" in m.PRODUCTION_FINAL


def _app_decision(pg, obs, *, version=TARGET_VERSION, horizon=15, passed=True, matured=False):
    """One app decision: a passed scanner row and its DECISION_EVALUATED event (and an outcome)."""
    pg.execute("INSERT INTO quant_app.scanner_observations VALUES (%s,%s,%s::timestamptz,%s,%s,%s,%s,true,%s,"
               "NULL,72,100,80,128,'{}'::jsonb)",
               (obs, D0, EVALUATED.isoformat(), "NSE_EQ|SYN", "SYN", "equity-scanner-v19.0", D0, passed))
    payload = {**_app_payload(horizon=horizon), "decision_id": obs}
    payload["identifiers"]["target_version"] = version
    events = [("DECISION_EVALUATED", payload)] + ([("OUTCOME_MATURED", {"decision_id": obs})] if matured else [])
    for kind, body in events:
        pg.execute("INSERT INTO quant_app.evidence_ledger_events VALUES (gen_random_uuid(),%s,1,%s,now(),now(),"
                   "'t','a',%s,%s::jsonb,'p',%s,'sha256',1,NULL)",
                   (f"decision:{obs}", kind, f"{obs}-{kind}", json.dumps(body), f"{obs}-{kind}"))


class _RepoSelf(SqlRepo):
    """Enough of ProductionRepository to run its own SQL methods on the harness."""

    configured = True

    def ensure_schema(self):
        """The harness built the tables."""


@needs_sql
def test_production_pending_query_selects_unmatured_passes_of_the_current_version(roles_db):
    """pending_observations (the real SQL): passes stamped TARGET_VERSION without an outcome, by default."""
    from production_repository import ProductionRepository
    _app_decision(roles_db, "new")
    _app_decision(roles_db, "legacy", version="net-excess-execution-v2")
    _app_decision(roles_db, "watch", passed=False)
    _app_decision(roles_db, "done", matured=True)
    _app_decision(roles_db, "five", horizon=5)
    roles_db.execute("INSERT INTO quant_app.evidence_ledger_events VALUES (gen_random_uuid(),%s,2,%s,now(),now(),"
                     "'t','a',%s,%s::jsonb,'p',%s,'sha256',1,NULL)",
                     ("decision:five", "DECISION_EVALUATED", "five-again", json.dumps(_app_payload()), "five-again"))
    rows = ProductionRepository.pending_observations(_RepoSelf(roles_db))
    assert sorted(row["observation_id"] for row in rows) == ["five", "new"]   # one row per decision
    assert {row["observation_id"]: row["horizon_sessions"] for row in rows} == {"new": 15, "five": 5}
    legacy = ProductionRepository.pending_observations(_RepoSelf(roles_db), target_version="net-excess-execution-v2")
    assert [row["observation_id"] for row in legacy] == ["legacy"]
    payload = m.production_payload(SqlRepo(roles_db), "new")
    decision = m.production_decision(next(r for r in rows if r["observation_id"] == "new"), payload)
    assert (decision["horizon_sessions"], decision["cost_bps"], decision["evaluated_at"]) == (15, 20.0, pd.Timestamp(EVALUATED))


@needs_sql
def test_production_stats_count_only_current_version_labels(db):
    """stats() (the real SQL) counts TARGET_VERSION labels, not the legacy or shadow versions."""
    from production_repository import ProductionRepository
    db.send({"script": "CREATE TABLE quant_app.universe_snapshots (x int); CREATE TABLE quant_app.mf_nav (x int);"
                       "CREATE TABLE quant_app.collection_runs (finished_at timestamptz, status text);"})
    for obs, version in (("a", TARGET_VERSION), ("b", "net-excess-execution-v2"), ("c", m.INCUMBENT)):
        _app_decision(db, obs)
        _label(db, obs, version)
    assert ProductionRepository.stats(_RepoSelf(db))["targets"] == 1


@needs_sql
def test_production_pending_query_age_and_final_disposition_filters(roles_db):
    """exit_since runs from the estimated exit day (decision day + horizon in weekdays + a week), so a
    long horizon is kept until it can mature; a final reason for TARGET_VERSION leaves the decision
    out (another version's row, or a retryable reason, does not); never-tried decisions come first;
    a stored label (its outcome event missing) comes back with the row."""
    from production_repository import ProductionRepository
    for obs in ("old", "final", "retry", "shadow-row", "fresh"):
        _app_decision(roles_db, obs)
    _app_decision(roles_db, "long", horizon=60)
    roles_db.execute("UPDATE quant_app.scanner_observations SET as_of_date = %s WHERE observation_id IN ('old','long')",
                     (D0 - dt.timedelta(days=1),))
    _label(roles_db, "fresh", TARGET_VERSION)
    m.save_dispositions(SqlRepo(roles_db), [("final", TARGET_VERSION, "no_fill", "{}"),
                                            ("retry", TARGET_VERSION, "basis_mismatch", "{}"),
                                            ("shadow-row", "other-version", "no_fill", "{}")], None)
    repo = _RepoSelf(roles_db)
    exit_15 = D0 + dt.timedelta(days=(15 * 7 + 4) // 5 + 7)      # D0's estimated exit + slack
    rows = ProductionRepository.pending_observations(repo, exit_since=exit_15,
                                                     final_dispositions=list(m.PRODUCTION_FINAL))
    assert sorted(r["observation_id"] for r in rows) == ["fresh", "long", "retry", "shadow-row"]
    assert rows[-1]["observation_id"] == "retry"                  # tried before: after the never-tried
    stored = {r["observation_id"]: r["stored_label"] for r in rows}
    assert stored["fresh"]["outcome"] == "target" and stored["fresh"]["outcome_date"] == "2026-11-10"
    assert stored["retry"] is None
    everything = ProductionRepository.pending_observations(repo)
    assert len(everything) == 6
    # Never tried: the earliest estimated exit first (D0's 15 sessions before the 60-session decision).
    ids = [r["observation_id"] for r in everything]
    assert ids[0] == "old" and ids[3] == "long" and set(ids[4:]) == {"final", "retry"}
    # ready_before: a decision that cannot have completed (fewer calendar days than sessions) is not read.
    ready = ProductionRepository.pending_observations(repo, ready_before=D0 + dt.timedelta(days=16))
    assert sorted(r["observation_id"] for r in ready) == ["final", "fresh", "old", "retry", "shadow-row"]


def test_production_precheck_answers_weekend_and_late_decisions_without_any_request():
    """A decision after 15:15 or on a day NSE was closed has no entry window: final no_entry_window, no
    request; a recorded time off its decision day, or an open day missing from NIFTY's bars, is a
    reported window problem, retried."""
    daily, minutes = _path()
    late = {**_app_payload(), "decision_at": "2026-11-02T10:20:00+00:00"}            # 15:50 IST
    label, _, notes, fetched = _produce(m.production_decision(_app_observation(), late), daily, minutes)
    assert (label, notes, fetched) == (None, {"no_entry_window": 1}, [])
    saturday = D0 - dt.timedelta(days=2)
    weekend = {**_app_payload(), "decision_at": "2026-10-31T04:40:00+00:00"}
    label, _, notes, fetched = _produce(m.production_decision({**_app_observation(), "as_of_date": saturday}, weekend),
                                        daily, minutes)
    assert (label, notes, fetched) == (None, {"no_entry_window": 1}, [])
    off_day = {**_app_payload(), "decision_at": "2026-11-03T04:40:00+00:00"}
    label, _, notes, fetched = _produce(m.production_decision(_app_observation(), off_day), daily, minutes)
    assert label is None and fetched == [] and notes["window_problem"] == 1
    assert "not on the decision day" in notes["basis_problems"][0]["message"]
    # An open weekday missing from this run's NIFTY bars is a gap, not a closed day: retried.
    gap = daily.loc[daily.index.normalize() != pd.Timestamp(D0)]
    label, _, notes, fetched = _produce(m.production_decision(_app_observation(), _app_payload()), daily, minutes,
                                        nifty=(gap, minutes))
    assert label is None and fetched == [] and notes["window_problem"] == 1 and "no_entry_window" not in notes
    assert "no_entry_window" in m.PRODUCTION_FINAL and "window_problem" not in m.PRODUCTION_FINAL
    # A special session is not in the regular calendar the label uses: no regular entry, final.
    assert m._closed_day(dt.date(2024, 1, 20)) and not m._closed_day(D0)
    # A year the reviewed calendar does not cover yet: weekends are closed, weekdays are not assumed so.
    assert m._closed_day(dt.date(2031, 1, 4)) and not m._closed_day(dt.date(2031, 1, 6))


def test_history_cache_keys_on_the_horizon():
    """Two decisions on one stock and day with different horizons fetch their own windows."""
    daily, minutes = _path()
    windows = []

    def fetch_minutes(_c, _t, key, start, end):
        """Records the stock's requested window."""
        if key != m.NIFTY_KEY:
            windows.append((start, end))
        return minutes

    cache = {}
    for horizon in (5, 15):
        decision = m.production_decision(_app_observation(), _app_payload(horizon=horizon))
        m._history(cache, decision, client=None, token="t", today=TODAY, fetch_daily=lambda *a: daily,
                   fetch_minutes=fetch_minutes, sleep=lambda _s: None, benchmark=m._before(daily, TODAY))
    assert windows == [(D0, _days(D0, 6)[5]), (D0, _days(D0, 16)[15])]


def test_only_the_legacy_label_and_its_historical_cohort_name_the_old_production_version():
    """Every production reader follows TARGET_VERSION: the old string may appear only where it means the
    legacy label or data recorded under it (and in tests and docs)."""
    import model_training_pipeline as mtp
    allowed = {"prediction_validation.py",            # LEGACY_TARGET_VERSION
               "equity_research_observations.py"}     # the approved 89-decision cohort recorded under it
    # The shared engine names it only as history: in its module docstring or a comment, never in code.
    lines = (ROOT / "equity_stage2_maturation.py").read_text().splitlines()
    first_import = next(i for i, line in enumerate(lines) if line.startswith(("import ", "from ")))
    assert all(i < first_import or line.lstrip().startswith("#")
               for i, line in enumerate(lines) if "net-excess-execution-v2" in line)
    allowed.add("equity_stage2_maturation.py")
    found = set()
    for path in ROOT.rglob("*"):
        if (path.suffix in {".py", ".yml", ".yaml", ".sql", ".ts"} and "tests" not in path.parts
                and ".git" not in path.parts and "node_modules" not in path.parts
                and "net-excess-execution-v2" in path.read_text(errors="ignore")):
            found.add(path.relative_to(ROOT).as_posix())
    assert found <= allowed, found - allowed
    workflow = (ROOT / ".github/workflows/model-training-readiness.yml").read_text()
    assert f"--target-version {TARGET_VERSION}" in workflow
    assert mtp.production_smoke.__kwdefaults__["target_version"] == TARGET_VERSION


# ---------- NSE tick size (label v2) ----------

def _month_end_close(daily, close):
    """The same bars with the last pre-decision-month bar's Close set (Close is not an anchor field)."""
    daily = daily.copy()
    last = daily.index[daily.index < pd.Timestamp(D0.replace(day=1))][-1]
    daily.loc[last, "Close"] = close
    return daily


@pytest.mark.parametrize("close,tick", [
    (0.5, "0.01"), (249.99, "0.01"), (250.0, "0.05"), (1000.0, "0.05"), (1000.05, "0.10"),
    (5000.0, "0.10"), (5000.5, "0.50"), (10000.0, "0.50"), (10001.0, "1.00"), (20000.0, "1.00"),
    (20005.0, "5.00")])
def test_tick_size_follows_the_nse_bands_on_the_previous_month_close(close, tick):
    """NSE/CMTR/67133 bands: below 250 strict, the others' upper bounds inclusive."""
    daily, _ = _path()
    assert m.tick_size(_month_end_close(daily, close), D0) == Decimal(tick)


def test_tick_size_reads_the_previous_month_not_the_decision_month():
    """A decision on 9 Nov after November closes above 250 still has October's band."""
    daily, _ = _path()
    daily.loc[daily.index >= pd.Timestamp(D0), "Close"] = 300.0
    later = D0 + dt.timedelta(days=7)
    assert daily.index[daily.index < pd.Timestamp(later)][-1] >= pd.Timestamp(D0)   # a November bar precedes it
    assert m.tick_size(daily, later) == Decimal("0.01")
    assert m.tick_size(_month_end_close(daily, 300.0), later) == Decimal("0.05")


def test_tick_size_without_a_usable_reference_close():
    """No bar before the decision month, an invalid close, or a date before the table: no tick."""
    daily, _ = _path()
    assert m.tick_size(daily.loc[daily.index >= pd.Timestamp(D0)], D0) is None
    assert m.tick_size(daily.iloc[0:0], D0) is None
    for bad in (float("nan"), float("inf"), 0.0, -1.0):
        assert m.tick_size(_month_end_close(daily, bad), D0) is None
    with pytest.raises(ValueError):
        m.tick_size(daily, dt.date(2025, 4, 14))


def test_on_tick_rounds_every_exit_down():
    """Sells round down; a level already on the tick stays; nothing positive is None."""
    assert m.on_tick(99.95, Decimal("0.05")) == 99.95
    for level in (104.85, 4.35, 1.15, 0.15):          # floats stored just below their tick
        assert m.on_tick(level, Decimal("0.05")) == level
    assert m.on_tick(10.01, Decimal("0.01")) == 10.01
    assert m.on_tick(104.87, Decimal("0.05")) == 104.85
    assert m.on_tick(97.004, Decimal("0.05")) == 97.0
    assert m.on_tick(1234.56, Decimal("0.10")) == 1234.5
    assert m.on_tick(20004.0, Decimal("5.00")) == 20000.0
    assert m.on_tick(0.03, Decimal("0.05")) is None
    assert m._tick_levels((0.03, 104.87), Decimal("0.05")) is None
    assert m._tick_levels(None, Decimal("0.05")) is None
    assert m._tick_levels(("x", 1.0), Decimal("0.05")) is None
    assert m._tick_levels((101.0, 99.0), Decimal("0.05")) == (101.0, 99.0)   # left to _walk


def test_label_executes_the_levels_on_the_tick():
    """Tick 0.05 (October close 300): target 104.87 -> 104.85 is hit and filled there; stop 97.04 -> 97.00."""
    daily, minutes = _path(jump_day=5)
    daily = _month_end_close(daily, 300.0)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY,
                              levels={m.CHALLENGER: (97.04, 104.87)})
    ch = labels[m.CHALLENGER]
    assert (ch["stop"], ch["target"]) == (97.0, 104.85)
    assert ch["outcome"] == "target" and ch["exit"] == 104.85
    assert ch["net_return"] == pytest.approx(104.85 / 100 - 1 - 0.002)
    daily, minutes = _path(drop_day=3)
    daily = _month_end_close(daily, 300.0)
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY,
                              levels={m.CHALLENGER: (97.04, 104.87)})
    assert labels[m.CHALLENGER]["outcome"] == "stop" and labels[m.CHALLENGER]["exit"] == 97.0


def test_label_without_a_tick_reference_is_a_reported_problem():
    """No daily bar before the decision month: nothing stored, reported, retried next run."""
    daily, minutes = _path(jump_day=5)
    daily = daily.loc[daily.index >= pd.Timestamp(D0) - pd.Timedelta(days=1)]
    notes = {}
    # the basis anchor (30 Oct) goes with it; that guard has its own tests
    with mock.patch.object(m, "_basis_problem", return_value=None):
        labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                                  benchmark_minutes=minutes, today=TODAY, notes=notes)
    assert labels == {m.INCUMBENT: None, m.CHALLENGER: None}
    assert notes["window_problem"] == 1
    assert "tick size" in notes["basis_problems"][0]["message"]


def test_a_level_that_rounds_to_nothing_is_invalid():
    """A stop below one tick is not a price: invalid_levels for that policy only."""
    daily, minutes = _path(jump_day=5)
    daily = _month_end_close(daily, 300.0)
    notes = {}
    labels = m.label_decision(_decision(), daily=daily, minutes=minutes, benchmark=daily,
                              benchmark_minutes=minutes, today=TODAY, notes=notes,
                              levels={m.INCUMBENT: (80.0, 128.0), m.CHALLENGER: (0.02, 104.87)})
    assert labels[m.CHALLENGER] is None and labels[m.INCUMBENT]["outcome"] == "horizon"
    assert notes["invalid_levels"] == 1


def test_production_label_executes_the_levels_on_the_tick():
    """The production path rounds too: October close 300 (tick 0.05), target 104.87 -> 104.85 hit."""
    daily, minutes = _path(jump_day=5)
    daily = _month_end_close(daily, 300.0)
    label, _, notes, _ = _produce(m.production_decision(_app_observation(stop=97.04, target=104.87),
                                                        _app_payload()), daily, minutes)
    assert (label["stop"], label["target"], label["exit"]) == (97.0, 104.85, 104.85)
    assert label["outcome"] == "target" and label["target_version"] == TARGET_VERSION and notes == {}


def test_the_superseded_app_contract_label_is_named_only_as_history():
    """net-excess-app-contract-v1 never labelled anything: production code names it only in a comment."""
    for path in ROOT.rglob("*"):
        if (path.suffix not in {".py", ".yml", ".yaml", ".sql", ".ts"} or "tests" in path.parts
                or ".git" in path.parts or "node_modules" in path.parts):
            continue
        for line in path.read_text(errors="ignore").splitlines():
            if "net-excess-app-contract-v1" in line:
                name = path.relative_to(ROOT).as_posix()
                assert line.lstrip().startswith("#"), (name, line)


# ---------- PREREG3 rows (sql/stage2_forward_test_rows.sql) on the local PGlite harness ----------

def _stage1_batch(pg, aggregate, key, average_volume):
    """A Stage-1 ledger batch holding one candidate's 20-day average volume."""
    payload = {"candidates": [{"instrument_key": key, "inputs_used": {"average_volume_20d": average_volume}}]}
    pg.execute("INSERT INTO quant_app.evidence_ledger_events VALUES (gen_random_uuid(),%s,1,"
               "'DECISION_BATCH_EVALUATED',now(),now(),'t','a',%s,%s::jsonb,'p',%s,'sha256',1,NULL)",
               (aggregate, aggregate, json.dumps(payload), aggregate))


def _point_at_stage1(pg, run, obs, entry, stage1):
    """Record the entry and the Stage-1 batch on one decision of the run's Stage-2 batch."""
    aggregate = f"scan:{run}{s2.STAGE2_RUN_SUFFIX}"
    (payload,), = pg.execute("SELECT payload FROM quant_app.evidence_ledger_events WHERE aggregate_id=%s",
                             (aggregate,)).fetchall()
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    for candidate in payload["candidates"]:
        if candidate["decision_id"] == obs:
            candidate["inputs_used"].update(entry=entry, stage1_decision_scan=stage1)
    pg.execute("UPDATE quant_app.evidence_ledger_events SET payload=%s::jsonb WHERE aggregate_id=%s",
               (json.dumps(payload), aggregate))


@needs_sql
def test_forward_rows_query_keeps_the_report_population_and_marks_settled_decisions(roles_db):
    """PREREG3 rows: the report's first scan of each stock-day only (22+ days, passes, shadow); scan time in
    IST; incumbent and atr15 excess; settled (v1.2) = both policies labelled, or older than 60 days (a
    disposition never settles: it can be overwritten); traded value = entry x the Stage-1 batch's 20-day
    average volume; one query timestamp."""
    pg = roles_db
    today = _ist_today()
    _scan_days(pg, today - dt.timedelta(days=70), today)
    d30, d61, d60 = (today - dt.timedelta(days=n) for n in (30, 61, 60))
    a = _seed(pg, run="f1", symbol="A", day=d30, score=72.0, action="Watch")             # 04:37Z = 10:07 IST
    _seed(pg, run="f2", symbol="A", day=d30, observed=f"{d30}T09:07:57Z", score=80.0)    # later scan: not a decision
    b = _seed(pg, run="f2", symbol="B", day=d30, observed=f"{d30}T09:07:57Z", score=55.0, action="Watch")
    c = _seed(pg, run="f3", symbol="C", day=d61, score=61.0)                             # beyond the retry window
    edge = _seed(pg, run="f5", symbol="G", day=d60, score=61.0)                           # still retried at 60 days
    d = _seed(pg, run="f1", symbol="D", day=d30, score=50.0)
    one = _seed(pg, run="f1", symbol="H", day=d30, score=50.0)                            # incumbent label only
    _seed(pg, run="f4", symbol="E", day=today - dt.timedelta(days=21))                    # too young
    _seed(pg, run="f1", symbol="R", day=d30, passed=False)                                # rejected
    _label(pg, a, m.INCUMBENT, "horizon", 0.012, 0.01)
    _label(pg, a, m.CHALLENGER, "stop", -0.03, -0.02)
    _label(pg, b, m.CHALLENGER, "target", 0.05, 0.04)                                     # no incumbent label
    _label(pg, one, m.INCUMBENT, "stop", -0.02, -0.03)
    _label(pg, d, TARGET_VERSION, "target", 0.05, 0.04)                                   # production: ignored
    m.save_dispositions(SqlRepo(pg), [m._disposition_row(b, "no_fill", {}, []),
                                      m._disposition_row(d, "corporate_action", {}, [])], None)
    _stage1_batch(pg, "scan:f1", "NSE_EQ|A", 1000.0)
    _point_at_stage1(pg, "f1", a, 12.5, "scan:f1")
    _point_at_stage1(pg, "f1", d, 20.0, "scan:f1")                                        # D not in the Stage-1 batch
    fetched = pg.execute((ROOT / "sql/stage2_forward_test_rows.sql").read_text()).fetchall()
    rows = {r[0]: r[1:-2] for r in fetched}
    assert set(rows) == {a, b, c, d, edge, one}
    assert len({r[-2] for r in fetched}) == 1 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", fetched[0][-2])
    assert {r[-1] for r in fetched} == {len(fetched)}                                     # total_rows
    # day, eligible, scan_time, score, action, incumbent outcome / excess, atr15 excess, disposition, settled, traded value
    assert rows[a] == (str(d30), True, "10:07", 72.0, "Watch", "horizon", 0.01, -0.02, None, True, 12500.0)
    assert rows[b] == (str(d30), True, "14:37", 55.0, "Watch", None, None, 0.04, "no_fill", False, None)
    assert rows[c][-2] is True and rows[edge][-2] is False                                # 61 days settled, 60 not
    assert rows[d][8:] == ("corporate_action", False, None)                               # 30 days, no labels
    assert rows[one][5:7] == ("stop", -0.03) and rows[one][-2] is False                   # atr15 still retried
    assert [r[0] for r in fetched] == sorted(rows, key=lambda o: (rows[o][0], o))         # day, then id


@needs_sql
def test_forward_rows_flag_an_earlier_day_that_is_not_eligible_yet(roles_db):
    """A later day can become eligible first (a full-window label) while an earlier day still lacks 15
    sessions: both rows come back, the earlier one with eligible = false, so the tool can hold the look."""
    pg = roles_db
    today = _ist_today()
    early, late = today - dt.timedelta(days=24), today - dt.timedelta(days=22)
    first = _seed(pg, run="w1", symbol="EARLY", day=early)
    second = _seed(pg, run="w2", symbol="LATE", day=late)
    _label(pg, second, m.INCUMBENT, end=str(late + dt.timedelta(days=21)))
    rows = {r[0]: r for r in pg.execute((ROOT / "sql/stage2_forward_test_rows.sql").read_text()).fetchall()}
    assert (rows[first][2], rows[second][2]) == (False, True)

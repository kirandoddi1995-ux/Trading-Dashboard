import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import regime_collection as rc
import scheduled_collector as collector
from prospective_collection import ProspectiveFeatureWriter
from test_prospective_collection import MemoryRepository

IST = rc.IST
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 11, 0, tzinfo=UTC)  # 16:30 IST on Tuesday 15 Dec 2026


def frame(values, end=dt.date(2026, 12, 14)):
    """Daily frame of `values` ending on `end`, one row per calendar day (dates only matter for alignment)."""
    days = [end - dt.timedelta(days=len(values) - 1 - i) for i in range(len(values))]
    return pd.DataFrame({"Close": values}, index=pd.DatetimeIndex(days))


def rising(n, start=100.0):
    """n gently rising closes with some wobble so volatility has spread."""
    return [start * (1 + 0.001 * i) * (1 + 0.004 * ((i * 7) % 5 - 2)) for i in range(n)]


class Fetch:
    """Fake `fetch_daily_history`: returns the frame configured per key, or raises it if it is an Exception."""

    def __init__(self, nifty, vix):
        self.by_key, self.calls = {rc.NIFTY_KEY: nifty, rc.VIX_KEY: vix}, []

    def __call__(self, client, token, key, start, end):
        """Record the request and return or raise the configured frame."""
        self.calls.append((key, start, end))
        value = self.by_key[key]
        if isinstance(value, Exception):
            raise value
        return value


def run(nifty, vix, *, now=NOW, writer=None, repo=None):
    """Run collect_regime against fakes; return (result, repo, fetch)."""
    repo = repo or MemoryRepository()
    writer = writer or ProspectiveFeatureWriter(repo)
    fetch = Fetch(nifty, vix)
    return rc.collect_regime(repo, writer, object(), "t", fetch, now=now), repo, fetch


def codes(repo):
    """Quality-event codes recorded so far."""
    return [args[2] for args, _ in repo.quality_events]


def test_a_complete_history_stores_one_label_with_vix_and_correct_times():
    """VIX covers the last 253 sessions: label OK, vol_source VIX, effective 15:30 IST of the last candle, available at receipt."""
    result, repo, fetch = run(frame(rising(400)), frame(rising(400, 15.0)))
    assert result["status"] == "SUCCESS" and result["stored"] == 1 and result["vol_source"] == "VIX" and result["asof"] == "2026-12-14"
    row = repo.features[0]
    assert row["instrument_key"] == rc.NIFTY_KEY and row["feature_name"] == "market_regime_label@trend50-vol252-v1"
    assert row["effective_at"] == dt.datetime(2026, 12, 14, 15, 30, tzinfo=IST) and row["available_at"] == NOW
    assert row["value"]["consumed_by_scoring"] is False and row["value"]["label"] == result["label"] and row["value"]["sessions_used"] == 400
    assert [c[0] for c in fetch.calls] == [rc.NIFTY_KEY, rc.VIX_KEY]
    assert all(c[1] == dt.date(2026, 12, 15) - dt.timedelta(days=520) and c[2] == dt.date(2026, 12, 15) for c in fetch.calls)
    assert codes(repo) == []


def test_a_vix_gap_in_the_window_falls_back_to_realised_volatility():
    """One missing VIX day among the last 253 sessions: use realised volatility instead of a gapped VIX series."""
    vix = frame(rising(400, 15.0)).drop(frame(rising(400)).index[-100])
    result, _, _ = run(frame(rising(400)), vix)
    assert result["status"] == "SUCCESS" and result["vol_source"] == "REALISED"


def test_a_vix_fetch_error_warns_and_uses_realised_volatility():
    """The VIX request failing is a warning event, not a failure: the label is still stored from realised volatility."""
    result, repo, _ = run(frame(rising(400)), RuntimeError("HTTP 500"))
    assert result["status"] == "SUCCESS" and result["vol_source"] == "REALISED" and codes(repo) == ["REGIME_VIX_FETCH_FAILED"]


def test_index_fetch_error_is_contained_loud_and_stores_nothing():
    """A failed Nifty request returns FAILED with an error event and does not even ask for VIX."""
    result, repo, fetch = run(ValueError("bad"), frame(rising(400)))
    assert result == {"status": "FAILED", "stored": 0, "reason": "REGIME_INDEX_FETCH_FAILED"}
    assert repo.features == [] and codes(repo) == ["REGIME_INDEX_FETCH_FAILED"] and len(fetch.calls) == 1


@pytest.mark.parametrize("nifty", [pd.DataFrame(), None, frame(rising(60))])
def test_missing_or_too_short_index_history_is_not_computed(nifty):
    """No candles or fewer than the 70 closes the trend needs: NOT_COMPUTED with a loud event, nothing stored."""
    result, repo, _ = run(nifty, frame(rising(400, 15.0)))
    assert result["status"] == "NOT_COMPUTED" and repo.features == [] and codes(repo) == ["REGIME_NOT_COMPUTED"]


def test_a_stale_last_candle_is_not_labelled():
    """The newest candle is 10 days old (feed gap): no label is written for a market that has moved on."""
    result, repo, _ = run(frame(rising(400), end=dt.date(2026, 12, 5)), frame(rising(400, 15.0), end=dt.date(2026, 12, 5)))
    assert result == {"status": "NOT_COMPUTED", "stored": 0, "reason": "REGIME_INDEX_HISTORY_STALE"}
    assert repo.features == [] and codes(repo) == ["REGIME_INDEX_HISTORY_STALE"]


def test_the_boundary_of_five_days_is_still_fresh():
    """A last candle exactly 5 days before today (a long weekend) is labelled; 6 days is stale."""
    ok, _, _ = run(frame(rising(400), end=dt.date(2026, 12, 10)), None)
    stale, _, _ = run(frame(rising(400), end=dt.date(2026, 12, 9)), None)
    assert ok["status"] == "SUCCESS" and stale["status"] == "NOT_COMPUTED"


def test_a_rejected_write_is_reported_as_failed():
    """If the feature writer refuses the record (quality or storage), the stage fails loudly instead of claiming success."""
    class Refusing:
        def record(self, **kwargs):
            return {"stored": False}
    result, repo, _ = run(frame(rising(400)), frame(rising(400, 15.0)), writer=Refusing())
    assert result["status"] == "FAILED" and codes(repo) == ["REGIME_STORE_REJECTED"]


def test_the_label_is_point_in_time_only_through_its_receipt_time():
    """The stored row is available at receipt time: a reader before it sees nothing (effective time alone is not enough)."""
    _, repo, _ = run(frame(rising(400)), frame(rising(400, 15.0)))
    assert repo.features[0]["effective_at"] < repo.features[0]["available_at"] == NOW


def test_post_close_stage_failure_is_contained_and_marks_the_run_partial(monkeypatch):
    """collect_regime raising or reporting NOT_COMPUTED makes the close stage PARTIAL with an event; the other stages still run."""
    repo = MemoryRepository()
    monkeypatch.setattr(collector, "require_licence_acknowledgement", lambda: None)
    monkeypatch.setattr(collector, "fetch_institutional_flows", lambda *a: [{}])
    monkeypatch.setattr(collector, "store_institutional_flows", lambda w, r: {"stored": 2, "rejected": 0})
    monkeypatch.setattr(collector, "_global_cue_shadow", lambda *a, **k: {"status": "SUCCESS", "stored": 1})
    monkeypatch.setattr(collector, "collect_company_profiles", lambda *a, **k: {"checked": 1, "stored": 1, "failed": 0})

    def boom(*a, **k):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(collector, "collect_regime", boom)
    out = collector._post_close_shadow(repo, object(), "t")
    assert out["status"] == "PARTIAL" and out["market_regime"] == {"status": "FAILED", "stored": 0, "error_kind": "RuntimeError"}
    assert out["company_profiles"]["status"] == "SUCCESS" and "REGIME_STAGE_FAILED" in codes(repo)
    assert "secret detail" not in repr(repo.quality_events)

    monkeypatch.setattr(collector, "collect_regime", lambda *a, **k: {"status": "NOT_COMPUTED", "stored": 0})
    assert collector._post_close_shadow(repo, object(), "t")["status"] == "PARTIAL"
    monkeypatch.setattr(collector, "collect_regime", lambda *a, **k: {"status": "SUCCESS", "stored": 1})
    ok = collector._post_close_shadow(repo, object(), "t")
    assert ok["status"] == "SUCCESS" and ok["market_regime"]["stored"] == 1


def test_the_stage_uses_the_collectors_own_daily_history_function(monkeypatch):
    """The close stage passes `fetch_daily_history` (the same reviewed candle reader the collector uses elsewhere)."""
    seen = {}
    monkeypatch.setattr(collector, "require_licence_acknowledgement", lambda: None)
    monkeypatch.setattr(collector, "fetch_institutional_flows", lambda *a: [])
    monkeypatch.setattr(collector, "store_institutional_flows", lambda w, r: {"stored": 0, "rejected": 0})
    monkeypatch.setattr(collector, "_global_cue_shadow", lambda *a, **k: {"status": "SUCCESS"})
    monkeypatch.setattr(collector, "collect_company_profiles", lambda *a, **k: {"failed": 0})
    monkeypatch.setattr(collector, "collect_regime", lambda repo, writer, client, token, fetch, **k: seen.update(fetch=fetch) or {"status": "SUCCESS", "stored": 0})
    collector._post_close_shadow(MemoryRepository(), object(), "t")
    assert seen["fetch"] is collector.fetch_daily_history


def test_a_zero_or_nan_vix_candle_falls_back_and_warns():
    """A bad VIX level in the window is not fed to the labeller: realised volatility is used and a warning event is written."""
    vix = frame(rising(400, 15.0))
    vix.iloc[-5, 0] = 0.0
    result, repo, _ = run(frame(rising(400)), vix)
    assert result["status"] == "SUCCESS" and result["vol_source"] == "REALISED" and codes(repo) == ["REGIME_VIX_NOT_USED"]
    vix.iloc[-5, 0] = float("nan")
    assert run(frame(rising(400)), vix)[0]["vol_source"] == "REALISED"


@pytest.mark.parametrize("bad", [0.0, float("nan"), -3.0])
def test_a_bad_index_close_is_not_computed_with_its_own_code(bad):
    """A zero, negative or NaN Nifty close anywhere in the history gives NOT_COMPUTED (no exception, nothing stored)."""
    values = rising(400)
    values[10] = bad
    result, repo, _ = run(frame(values), None)
    assert result["status"] == "NOT_COMPUTED" and repo.features == [] and codes(repo) == ["REGIME_NOT_COMPUTED"]


def test_an_in_progress_candle_before_the_close_is_ignored():
    """At 11:00 IST a candle dated today is dropped; the label describes yesterday. After 15:30 IST it is used."""
    early = dt.datetime(2026, 12, 15, 5, 30, tzinfo=UTC)   # 11:00 IST
    late = dt.datetime(2026, 12, 15, 10, 30, tzinfo=UTC)   # 16:00 IST
    nifty, vix = frame(rising(400), end=dt.date(2026, 12, 15)), frame(rising(400, 15.0), end=dt.date(2026, 12, 15))
    assert run(nifty, vix, now=early)[0]["asof"] == "2026-12-14"
    assert run(nifty, vix, now=late)[0]["asof"] == "2026-12-15"


def test_live_run_stamps_availability_after_the_fetches_not_before(monkeypatch):
    """Without an injected clock, available_at/observed_at are taken after both network calls, never at entry."""
    ticks = iter([NOW, NOW + dt.timedelta(seconds=2)])

    class Clock(dt.datetime):
        """datetime whose now() walks through a scripted sequence."""

        @classmethod
        def now(cls, tz=None):
            """Next scripted instant."""
            return next(ticks)

    monkeypatch.setattr(rc.dt, "datetime", Clock)
    nifty, vix = frame(rising(300)), frame([15 + (i % 7) for i in range(300)])
    result, repo, _ = run(nifty, vix, now=None)
    assert result["status"] == "SUCCESS"
    assert repo.features[0]["available_at"] == NOW + dt.timedelta(seconds=2)


def test_scan_stores_the_regime_label_and_contains_every_failure(monkeypatch):
    """The scan-time regime stage stores via collect_regime, reports DISABLED without a licence, and never raises."""
    repo = MemoryRepository()
    monkeypatch.setenv("PROSPECTIVE_DATA_LICENSE_ACK", "true")
    monkeypatch.setattr(collector, "collect_regime", lambda *args: {"status": "SUCCESS", "stored": 1})
    assert collector._scan_regime_label(repo, object(), "t") == {"status": "SUCCESS", "stored": 1}

    def boom(*args):
        """Simulated stage failure."""
        raise RuntimeError("history down")

    monkeypatch.setattr(collector, "collect_regime", boom)
    assert collector._scan_regime_label(repo, object(), "t") == {"status": "FAILED", "stored": 0}
    assert codes(repo) == ["REGIME_STAGE_FAILED"]
    monkeypatch.delenv("PROSPECTIVE_DATA_LICENSE_ACK")
    assert collector._scan_regime_label(repo, object(), "t") == {"status": "DISABLED", "stored": 0}


def test_run_in_scan_mode_calls_the_regime_stage_and_counts_its_row(monkeypatch):
    """Static guard: run() wires _scan_regime_label into scan mode and adds its stored count to record_count."""
    import inspect
    source = inspect.getsource(collector.run)
    assert "_scan_regime_label(repo, client, token)" in source
    assert 'result["market_regime"] = regime_result' in source and 'record_count += int(regime_result.get("stored", 0))' in source

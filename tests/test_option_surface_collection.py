import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import option_surface_collection as osc
import scheduled_collector as collector
from iv_surface import black_scholes_greeks, black_scholes_price
from prospective_collection import ProspectiveFeatureWriter
from test_prospective_collection import MemoryRepository

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 5, 0, tzinfo=UTC)  # 10:30 IST on Tuesday 15 Dec 2026
EXPIRY = "2026-12-22"
SPOT = 25000.0


def side(strike, option_type, oi, prev_oi, spot=SPOT, sigma=0.15):
    """One option leg with a model-consistent bid/ask and greeks so the surface validates."""
    years = (pd.Timestamp(EXPIRY + " 15:30", tz="Asia/Kolkata") - pd.Timestamp(NOW)).total_seconds() / (365 * 86400)
    price = black_scholes_price(spot, strike, years, sigma, option_type=option_type)
    greeks = black_scholes_greeks(spot, strike, years, sigma, option_type=option_type)
    return {
        "instrument_key": f"NSE_FO|{option_type}{strike}",
        "market_data": {"bid_price": price - 0.05, "ask_price": price + 0.05, "volume": 1000, "oi": oi, "prev_oi": prev_oi},
        "option_greeks": {"iv": sigma, **greeks},
    }


def chain(oi=1200, prev_oi=1000, spot=SPOT):
    """Five-strike chain around spot; every strike carries the same OI so totals are easy to reason about."""
    return [{"strike_price": strike, "underlying_spot_price": spot,
             "call_options": side(strike, "CE", oi, prev_oi, spot), "put_options": side(strike, "PE", oi, prev_oi, spot)}
            for strike in (24800, 24900, 25000, 25100, 25200)]


def daily(close):
    """One-row daily frame dated the previous session."""
    return pd.DataFrame({"Close": [close]}, index=pd.DatetimeIndex([dt.date(2026, 12, 14)]))


class Provider:
    """Fake fetch_json: contract list, chain, or an exception for either path."""

    def __init__(self, contracts=None, rows=None):
        """Defaults: a past, the target and a later expiry, and the standard five-strike chain."""
        self.contracts = [{"expiry": "2026-12-12"}, {"expiry": EXPIRY}, {"expiry": "2026-12-29"}] if contracts is None else contracts
        self.rows, self.calls = chain() if rows is None else rows, []

    def __call__(self, path, params):
        """Record the call and return or raise the configured payload."""
        self.calls.append((path, dict(params)))
        value = self.contracts if path.endswith("contract") else self.rows
        if isinstance(value, Exception):
            raise value
        return value


def run(provider=None, close=24900.0, fetch_daily=None, now=NOW):
    """Run collect_option_features against fakes; return (result, repo, provider)."""
    repo, provider = MemoryRepository(), provider or Provider()
    fetch = fetch_daily or (lambda client, token, key, start, end: daily(close))
    result = osc.collect_option_features(repo, ProspectiveFeatureWriter(repo), provider, object(), "t", fetch, now=now)
    return result, repo, provider


def codes(repo):
    """Quality-event codes recorded so far."""
    return [args[2] for args, _ in repo.quality_events]


def test_a_full_chain_stores_all_three_features_for_the_nearest_unexpired_expiry():
    """A past expiry is skipped, the earliest remaining one is fetched, and three rows are stored at receipt time."""
    result, repo, provider = run()
    assert result["status"] == "SUCCESS" and result["stored"] == 3 and result["expiry"] == EXPIRY
    assert result["features"] == ["atm_iv_expected_move_pct", "atm_straddle_expected_move_pct", "oi_buildup_state"]
    assert provider.calls[1] == ("/v2/option/chain", {"instrument_key": osc.NIFTY_KEY, "expiry_date": EXPIRY})
    assert {row["feature_name"] for row in repo.features} == {name + "@1" for name in result["features"]}
    assert all(row["available_at"] == NOW and row["instrument_key"] == osc.NIFTY_KEY for row in repo.features) and not repo.quality_events


def test_oi_up_and_price_up_is_long_buildup_and_oi_down_is_short_covering():
    """Spot 25000 against previous close 24900 is up; OI 1200 vs 1000 is up (state 1), OI 800 vs 1000 is down (state 3)."""
    for oi, state in ((1200, 1.0), (800, 3.0)):
        result, repo, _ = run(Provider(rows=chain(oi=oi)))
        stored = {row["feature_name"]: row["value"] for row in repo.features}
        assert stored["oi_buildup_state@1"] == state, result


def test_failures_are_named_quality_events_and_store_nothing():
    """Every data problem returns a status other than SUCCESS, writes one quality event and stores no row."""
    cases = [
        (Provider(contracts=[]), "OPTION_NO_EXPIRY", "NOT_COMPUTED"),
        (Provider(contracts=RuntimeError("down")), "OPTION_FETCH_FAILED", "FAILED"),
        (Provider(rows=RuntimeError("down")), "OPTION_FETCH_FAILED", "FAILED"),
        (Provider(rows=[]), "OPTION_NO_SPOT", "NOT_COMPUTED"),
        (Provider(rows=[{"strike_price": 25000, "underlying_spot_price": "x"}]), "OPTION_NO_SPOT", "NOT_COMPUTED"),
    ]
    for provider, code, status in cases:
        result, repo, _ = run(provider)
        assert (result["status"], result["stored"], codes(repo)) == (status, 0, [code]) and not repo.features
    result, repo, _ = run(fetch_daily=lambda *args: pd.DataFrame())
    assert result["status"] == "NOT_COMPUTED" and codes(repo) == ["OPTION_NO_PREVIOUS_CLOSE"]

    def boom(*args):
        """Simulated daily-history outage."""
        raise RuntimeError("history down")

    result, repo, _ = run(fetch_daily=boom)
    assert result["status"] == "FAILED" and codes(repo) == ["OPTION_PREVIOUS_CLOSE_FETCH_FAILED"]


def test_an_unusable_surface_is_not_computed_and_a_malformed_chain_is_contained():
    """Crossed quotes leave no valid row (NOT_COMPUTED); a chain row that breaks the surface builder is a named FAILED, not a crash."""
    crossed = chain()
    for row in crossed:
        for leg in ("call_options", "put_options"):
            row[leg]["market_data"]["bid_price"], row[leg]["market_data"]["ask_price"] = 5.0, 1.0
    result, repo, _ = run(Provider(rows=crossed))
    assert result["status"] == "NOT_COMPUTED" and codes(repo) == ["OPTION_FEATURES_UNAVAILABLE"] and not repo.features
    result, repo, _ = run(Provider(rows=[{"strike_price": 25000, "underlying_spot_price": SPOT, "call_options": 5}]))
    assert result["status"] == "FAILED" and codes(repo) == ["OPTION_FEATURES_FAILED"]


def test_helpers_pick_the_expected_inputs():
    """nearest_expiry skips past and malformed dates, chain_spot skips bad rows, previous_close ignores today and non-positive closes."""
    today = dt.date(2026, 12, 15)
    assert osc.nearest_expiry([{"expiry": "2026-12-15"}, {"expiry": "bad"}, {"expiry": "2026-12-08"}, None], today) == "2026-12-15"
    assert osc.nearest_expiry([{"expiry": "2026-12-08"}], today) is None
    assert osc.chain_spot([{"underlying_spot_price": 0}, None, {"underlying_spot_price": "25000.5"}]) == 25000.5
    frame = pd.DataFrame({"Close": [24800.0, 24900.0, 25100.0]},
                         index=pd.DatetimeIndex([dt.date(2026, 12, 11), dt.date(2026, 12, 14), today]))
    assert osc.previous_close(frame, today) == 24900.0
    assert osc.previous_close(frame.iloc[2:], today) is None and osc.previous_close(None, today) is None
    assert osc.previous_close(pd.DataFrame({"Close": [0.0]}, index=pd.DatetimeIndex([dt.date(2026, 12, 14)])), today) is None


def test_store_problems_keep_the_count_of_completed_writes(monkeypatch):
    """A rejected write, a raising write and a failing event sink never erase the rows already committed."""
    real = osc.publish_research_features

    def second_rejects(writer, *, instrument_key, values, effective_at, available_at):
        """Reject only the straddle feature; store the rest through the real path."""
        if "atm_straddle_expected_move_pct" in values:
            return {"stored": 0, "rejected": 1, "consumed_by_scoring": False}
        return real(writer, instrument_key=instrument_key, values=values, effective_at=effective_at, available_at=available_at)

    monkeypatch.setattr(osc, "publish_research_features", second_rejects)
    result, repo, _ = run()
    assert (result["status"], result["stored"], result["rejected"]) == ("PARTIAL", 2, 1) and codes(repo) == ["OPTION_STORE_REJECTED"]

    def second_raises(writer, *, instrument_key, values, effective_at, available_at):
        """Raise on the second feature after the first one was committed."""
        if "atm_straddle_expected_move_pct" in values:
            raise RuntimeError("db down")
        return real(writer, instrument_key=instrument_key, values=values, effective_at=effective_at, available_at=available_at)

    monkeypatch.setattr(osc, "publish_research_features", second_raises)
    result, repo, _ = run()
    assert (result["status"], result["stored"]) == ("PARTIAL", 2) and codes(repo) == ["OPTION_STORE_FAILED", "OPTION_STORE_REJECTED"]

    def always_raises(*args, **kwargs):
        """Every write fails."""
        raise RuntimeError("db down")

    monkeypatch.setattr(osc, "publish_research_features", always_raises)
    result, _, _ = run()
    assert (result["status"], result["stored"], result["rejected"]) == ("FAILED", 0, 3)
    monkeypatch.setattr(osc, "publish_research_features", second_rejects)
    repo = MemoryRepository()

    def sink_down(*args, **kwargs):
        """The quality-event sink fails."""
        raise RuntimeError("sink down")

    repo.record_quality_event = sink_down
    result = osc.collect_option_features(repo, ProspectiveFeatureWriter(repo), Provider(), object(), "t",
                                         lambda *args: daily(24900.0), now=NOW)
    assert (result["status"], result["stored"]) == ("PARTIAL", 2)


def test_a_missing_feature_is_partial_with_its_reason_recorded():
    """No previous OI: the ATM features store, the OI label is missing, status is PARTIAL and the reason is a quality event."""
    rows = chain()
    for row in rows:
        for leg in ("call_options", "put_options"):
            row[leg]["market_data"].pop("prev_oi")
    result, repo, _ = run(Provider(rows=rows))
    assert result["status"] == "PARTIAL" and result["stored"] == 2 and result["missing"] == ["oi_buildup_state"]
    assert codes(repo) == ["OPTION_FEATURES_PARTIAL"] and "previous open interest" in repo.quality_events[0][0][3]


def test_live_receipt_time_is_stamped_after_the_fetches(monkeypatch):
    """Without an injected clock available_at is the receipt time taken after the history fetch, never the earlier start."""
    ticks = iter([NOW, NOW + dt.timedelta(seconds=2)])

    class Clock(dt.datetime):
        """datetime whose now() walks through a scripted sequence."""

        @classmethod
        def now(cls, tz=None):
            """Next scripted instant."""
            return next(ticks)

    monkeypatch.setattr(osc.dt, "datetime", Clock)
    result, repo, _ = run(now=None)
    assert result["status"] == "SUCCESS" and all(row["available_at"] == NOW + dt.timedelta(seconds=2) for row in repo.features)


def test_scan_stage_is_gated_to_market_hours_and_contains_every_failure(monkeypatch):
    """Outside hours the stage skips; in hours it stores through collect_option_features, reports DISABLED without a licence, and never raises."""
    repo = MemoryRepository()
    in_hours = dt.datetime(2026, 12, 15, 10, 30, tzinfo=osc.IST)
    assert collector._scan_option_features(repo, object(), "t", now=dt.datetime(2026, 12, 15, 19, 30, tzinfo=osc.IST)) == {"status": "OUTSIDE_WINDOW", "stored": 0}
    assert collector._scan_option_features(repo, object(), "t", now=dt.datetime(2026, 12, 19, 10, 30, tzinfo=osc.IST))["status"] == "OUTSIDE_WINDOW"
    monkeypatch.setenv("PROSPECTIVE_DATA_LICENSE_ACK", "true")
    monkeypatch.setattr(collector, "collect_option_features", lambda *args: {"status": "SUCCESS", "stored": 3})
    assert collector._scan_option_features(repo, object(), "t", now=in_hours) == {"status": "SUCCESS", "stored": 3}

    def boom(*args):
        """Simulated stage failure."""
        raise RuntimeError("chain down")

    monkeypatch.setattr(collector, "collect_option_features", boom)
    assert collector._scan_option_features(repo, object(), "t", now=in_hours) == {"status": "FAILED", "stored": 0}
    assert codes(repo) == ["OPTION_STAGE_FAILED"]
    monkeypatch.delenv("PROSPECTIVE_DATA_LICENSE_ACK")
    assert collector._scan_option_features(repo, object(), "t", now=in_hours) == {"status": "DISABLED", "stored": 0}


def test_scan_fetch_json_sends_auth_and_maps_http_errors(monkeypatch):
    """The injected GET adds the bearer header, returns the data payload, and turns 401/403 into PermissionError."""
    seen = {}

    class Response:
        """Minimal requests-like response."""

        def __init__(self, status):
            """Remember the HTTP status."""
            self.status_code = status

        def raise_for_status(self):
            """No-op for 200."""

        def json(self):
            """Provider body."""
            return {"data": [{"expiry": EXPIRY}]}

    class Client:
        """Records the GET and answers with the configured status."""

        status = 200

        def get(self, url, **kwargs):
            """Capture URL and keywords."""
            seen.update(url=url, **kwargs)
            return Response(self.status)

    def capture(repo, writer, fetch_json, client, token, fetch_daily):
        """Stand-in collector that exercises the injected GET."""
        result = fetch_json("/v2/option/contract", {"instrument_key": "K"})
        client.status = 403
        with pytest.raises(PermissionError):
            fetch_json("/v2/option/contract", {})
        return {"status": "SUCCESS", "stored": len(result)}

    monkeypatch.setenv("PROSPECTIVE_DATA_LICENSE_ACK", "true")
    monkeypatch.setattr(collector, "collect_option_features", capture)
    stage = collector._scan_option_features(MemoryRepository(), Client(), "tok", now=dt.datetime(2026, 12, 15, 10, 30, tzinfo=osc.IST))
    assert stage == {"status": "SUCCESS", "stored": 1}
    assert seen["url"].endswith("/v2/option/contract") and seen["headers"]["Authorization"] == "Bearer tok"


def test_run_in_scan_mode_calls_the_option_stage_and_counts_its_rows():
    """Static guard: run() wires _scan_option_features into scan mode after the regime stage and adds its stored count."""
    import inspect
    source = inspect.getsource(collector.run)
    assert "_scan_option_features(repo, client, token)" in source
    assert 'result["option_features"] = option_result' in source and 'record_count += int(option_result.get("stored", 0))' in source
    assert source.index("_scan_regime_label(repo") < source.index("_scan_option_features(repo")
    assert 'scan_result.get("status") == "SKIPPED"' in source


def test_run_status_is_partial_when_the_option_stage_failed_or_partial():
    """FAILED and PARTIAL option results make the run PARTIAL; DISABLED, OUTSIDE_WINDOW, SKIPPED and SUCCESS do not."""
    for status, expected in (("FAILED", "PARTIAL"), ("PARTIAL", "PARTIAL"), ("SUCCESS", "SUCCESS"),
                             ("DISABLED", "SUCCESS"), ("OUTSIDE_WINDOW", "SUCCESS"), ("SKIPPED", "SUCCESS")):
        assert collector.close_run_status({"option_features": {"status": status}}) == expected
    assert collector.close_run_status({}) == "SUCCESS"

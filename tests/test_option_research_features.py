import datetime as dt

import numpy as np
import pandas as pd
import pytest

from research_features import (
    RESEARCH_DEFINITIONS_BY_NAME,
    atm_expected_move_features,
    oi_buildup_features,
    iv_surface_shape_features,
    option_oi_skew_features,
    publish_research_features,
    unusual_option_activity_features,
)
from iv_surface import black_scholes_greeks, black_scholes_price, normalize_iv_surface


UTC = dt.timezone.utc


def option_row(*, key, available_at, option_type="CE", strike=100, years=0.05,
               log_moneyness=0.0, delta=0.5, iv=20.0, volume=100,
               open_interest=1000, valid=True, expiry="2026-09-24"):
    return {
        "instrument_key": key, "expiry": expiry, "strike": strike,
        "option_type": option_type, "years": years,
        "log_moneyness": log_moneyness, "model_iv": iv,
        "model_delta": delta, "volume": volume, "open_interest": open_interest,
        "effective_at": available_at, "available_at": available_at,
        "production_valid": valid,
    }


def test_option_research_definitions_are_registered_and_non_scoring():
    expected = {
        "option_volume_activity_robust_z", "option_oi_activity_robust_z",
        "unusual_option_activity_score", "put_call_oi_skew_near_money",
        "put_call_oi_skew_far_otm", "put_call_oi_skew_ntm_minus_fotm",
        "iv_term_structure_steepness", "iv_skew_steepness",
    }
    assert expected.issubset(RESEARCH_DEFINITIONS_BY_NAME)


def test_normalized_chain_preserves_pit_activity_inputs_without_weakening_iv_gate():
    now = pd.Timestamp("2026-09-07 10:00", tz="Asia/Kolkata")
    expiry = pd.Timestamp("2026-10-29 15:30", tz="Asia/Kolkata")
    years = (expiry - now).total_seconds() / (365 * 86400)
    price = black_scholes_price(100, 100, years, 0.25, option_type="CE")
    greeks = black_scholes_greeks(100, 100, years, 0.25, option_type="CE")
    chain = [{"strike_price": 100, "call_options": {
        "instrument_key": "NSE_FO|CALL",
        "market_data": {"bid_price": price - 0.01, "ask_price": price + 0.01,
                        "volume": 1200, "oi": 3400, "prev_oi": 3000},
        "option_greeks": {"iv": 0.25, **greeks},
    }}]
    surface = normalize_iv_surface(chain, 100, expiry, now=now)
    row = surface.iloc[0]
    assert row["instrument_key"] == "NSE_FO|CALL"
    assert row["volume"] == 1200 and row["open_interest"] == 3400
    assert bool(row["option_activity_data_valid"])
    assert bool(row["production_valid"])
    assert row["available_at"] == now.tz_convert("UTC")

    chain[0]["call_options"]["market_data"].pop("oi")
    incomplete = normalize_iv_surface(chain, 100, expiry, now=now)
    assert not bool(incomplete.iloc[0]["option_activity_data_valid"])
    assert bool(incomplete.iloc[0]["production_valid"])
    with pytest.raises(ValueError, match="cannot follow"):
        normalize_iv_surface(
            chain, 100, expiry, now=now,
            provider_observed_at=now + pd.Timedelta(seconds=1), available_at=now,
        )


def test_unusual_activity_uses_only_prior_same_context_rolling_history():
    as_of = dt.datetime(2026, 9, 21, 8, tzinfo=UTC)
    history = []
    for index in range(20):
        history.append({
            **option_row(
                key="NSE_FO|CALL", available_at=as_of - dt.timedelta(days=20-index),
                volume=100 + index * 2, open_interest=1000 + index * 10,
            ),
            "capture_context": "AFTERNOON_1437",
        })
    # A huge morning print must not contaminate an afternoon cumulative-volume baseline.
    history.append({
        **option_row(key="NSE_FO|CALL", available_at=as_of-dt.timedelta(hours=4),
                     volume=1_000_000, open_interest=1_000_000),
        "capture_context": "MORNING_1007",
    })
    current = pd.DataFrame([
        option_row(key="NSE_FO|CALL", available_at=as_of-dt.timedelta(seconds=1),
                   volume=300, open_interest=1800),
        option_row(key="NSE_FO|REJECTED", available_at=as_of-dt.timedelta(seconds=1),
                   volume=9_999_999, open_interest=9_999_999, valid=False),
    ])
    result = unusual_option_activity_features(
        current, pd.DataFrame(history), as_of=as_of,
        capture_context="AFTERNOON_1437", minimum_history=20,
    )
    assert len(result) == 1
    assert result.iloc[0]["feature_status"] == "PASS"
    assert result.iloc[0]["unusual_option_activity_score"] > 3
    assert result.attrs["validation_rejected"] == 1
    assert result.attrs["consumed_by_scoring"] is False


def test_unusual_activity_fails_closed_for_missing_oi_or_flat_baseline():
    as_of = dt.datetime(2026, 9, 21, 8, tzinfo=UTC)
    history = pd.DataFrame([{
        **option_row(key="NSE_FO|CALL", available_at=as_of-dt.timedelta(days=20-index)),
        "capture_context": "MORNING_1007",
    } for index in range(20)])
    missing = pd.DataFrame([option_row(
        key="NSE_FO|CALL", available_at=as_of-dt.timedelta(seconds=1),
        open_interest=np.nan,
    )])
    result = unusual_option_activity_features(
        missing, history, as_of=as_of, capture_context="MORNING_1007",
    )
    assert result.iloc[0]["feature_status"] == "UNAVAILABLE"
    assert pd.isna(result.iloc[0]["unusual_option_activity_score"])

    current = pd.DataFrame([option_row(
        key="NSE_FO|CALL", available_at=as_of-dt.timedelta(seconds=1), volume=200,
        open_interest=1200,
    )])
    flat = unusual_option_activity_features(
        current, history, as_of=as_of, capture_context="MORNING_1007",
    )
    assert flat.iloc[0]["feature_status"] == "UNAVAILABLE"
    assert "variation" in flat.iloc[0]["failure"]

    with pytest.raises(ValueError, match="at least 20"):
        unusual_option_activity_features(
            current, history, as_of=as_of, capture_context="MORNING_1007",
            minimum_history=19,
        )


def test_option_features_use_shared_research_publication_path_only():
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)

    class CapturingWriter:
        def __init__(self):
            self.calls = []

        def record(self, **kwargs):
            self.calls.append(kwargs)
            return {"stored": True}

    writer = CapturingWriter()
    outcome = publish_research_features(
        writer, instrument_key="NSE_INDEX|Nifty 50",
        values={
            "put_call_oi_skew_near_money": 0.25,
            "iv_skew_steepness": -30.0,
        },
        effective_at=now, available_at=now,
    )
    assert outcome == {"stored": 2, "rejected": 0, "consumed_by_scoring": False}
    assert {call["definition"].name for call in writer.calls} == {
        "put_call_oi_skew_near_money", "iv_skew_steepness",
    }
    assert all(call["observed_at"] == now for call in writer.calls)


def test_put_call_oi_skew_separates_delta_buckets_and_rejects_missing_oi():
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    rows = [
        option_row(key="near-c", available_at=now, option_type="CE", delta=0.50,
                   open_interest=100),
        option_row(key="near-p", available_at=now, option_type="PE", delta=-0.50,
                   open_interest=300),
        option_row(key="far-c", available_at=now, option_type="CE", delta=0.15,
                   log_moneyness=0.10, open_interest=400),
        option_row(key="far-p", available_at=now, option_type="PE", delta=-0.15,
                   log_moneyness=-0.10, open_interest=100),
        option_row(key="bad", available_at=now, option_type="PE", delta=-0.50,
                   open_interest=99_999, valid=False),
    ]
    result = option_oi_skew_features(pd.DataFrame(rows), as_of=now)
    assert result["status"] == "PASS"
    assert result["values"]["put_call_oi_skew_near_money"] == pytest.approx(0.5)
    assert result["values"]["put_call_oi_skew_far_otm"] == pytest.approx(-0.6)
    assert result["values"]["put_call_oi_skew_ntm_minus_fotm"] == pytest.approx(1.1)
    assert result["diagnostics"]["validation_rejected"] == 1

    rows[1]["open_interest"] = np.nan
    unavailable = option_oi_skew_features(pd.DataFrame(rows), as_of=now)
    assert unavailable["status"] == "UNAVAILABLE"
    assert unavailable["values"] == {}

    rows[1]["open_interest"] = 300
    rows[3]["open_interest"] = 0
    illiquid = option_oi_skew_features(pd.DataFrame(rows), as_of=now)
    assert illiquid["status"] == "UNAVAILABLE"
    assert any("positive" in failure for failure in illiquid["failures"])


def test_iv_surface_shape_uses_valid_rows_and_blocks_future_or_calendar_invalid_data():
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    rows = []
    for years, expiry, base_iv in ((0.05, "2026-09-24", 20.0),
                                   (0.20, "2026-11-26", 24.0)):
        for log_moneyness in (-0.10, -0.05, 0.0, 0.05, 0.10):
            side = "PE" if log_moneyness < 0 else "CE"
            rows.append(option_row(
                key=f"{expiry}|{side}|{log_moneyness}", available_at=now,
                option_type=side, years=years, expiry=expiry,
                log_moneyness=log_moneyness,
                delta=(-0.2 if side == "PE" else 0.2),
                iv=base_iv - 30 * log_moneyness,
            ))
        # Supply the opposite ATM side so term structure uses call and put evidence.
        rows.append(option_row(
            key=f"{expiry}|PE|ATM", available_at=now, option_type="PE",
            years=years, expiry=expiry, log_moneyness=0.0, delta=-0.5, iv=base_iv,
        ))
    rows.append(option_row(
        key="invalid-outlier", available_at=now, option_type="CE", years=0.05,
        log_moneyness=0.15, iv=9999, valid=False,
    ))
    result = iv_surface_shape_features(pd.DataFrame(rows), as_of=now)
    assert result["status"] == "PASS"
    assert result["values"]["iv_term_structure_steepness"] > 0
    assert result["values"]["iv_skew_steepness"] == pytest.approx(-30, rel=1e-6)
    assert result["diagnostics"]["validation_rejected"] == 1
    assert result["consumed_by_scoring"] is False

    future = pd.DataFrame(rows)
    future.loc[0, "available_at"] = now + dt.timedelta(seconds=1)
    with pytest.raises(ValueError, match="unavailable"):
        iv_surface_shape_features(future, as_of=now)

    calendar_bad = pd.DataFrame(rows)
    calendar_bad.loc[calendar_bad["years"].eq(0.20), "model_iv"] = 5.0
    blocked = iv_surface_shape_features(calendar_bad, as_of=now)
    assert "iv_term_structure_steepness" not in blocked["values"]
    assert any("calendar" in failure.lower() for failure in blocked["failures"])


def test_atm_expected_move_is_iv_times_root_years_of_the_nearest_expiry():
    """20% ATM IV over 0.05 years is a 4.47% one-sigma move; a later expiry, invalid rows and a missing side are not used."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    rows = [
        option_row(key="near-ce", available_at=now, option_type="CE", years=0.05, iv=21.0, log_moneyness=0.01),
        option_row(key="near-pe", available_at=now, option_type="PE", years=0.05, iv=19.0, log_moneyness=-0.01, delta=-0.5),
        option_row(key="far-ce", available_at=now, option_type="CE", years=0.20, iv=30.0, expiry="2026-11-26"),
        option_row(key="far-pe", available_at=now, option_type="PE", years=0.20, iv=30.0, expiry="2026-11-26"),
        option_row(key="bad", available_at=now, option_type="CE", years=0.05, iv=900.0, valid=False),
    ]
    result = atm_expected_move_features(pd.DataFrame(rows), as_of=now)
    assert result["status"] == "PASS" and result["consumed_by_scoring"] is False
    assert result["values"]["atm_iv_expected_move_pct"] == pytest.approx(20.0 * 0.05 ** 0.5)
    assert result["diagnostics"]["validation_rejected"] == 1
    assert result["values"]["atm_iv_expected_move_pct"] <= RESEARCH_DEFINITIONS_BY_NAME["atm_iv_expected_move_pct"].maximum


def test_atm_expected_move_needs_both_sides_atm_and_never_future_data():
    """No put near the money, a wing-only expiry or a row first known after as_of gives no value (or an error), not a guess."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    call_only = pd.DataFrame([option_row(key="ce", available_at=now, option_type="CE")])
    assert atm_expected_move_features(call_only, as_of=now)["status"] == "UNAVAILABLE"
    wings = pd.DataFrame([
        option_row(key="ce", available_at=now, option_type="CE", log_moneyness=0.2),
        option_row(key="pe", available_at=now, option_type="PE", log_moneyness=-0.2, delta=-0.2)])
    assert atm_expected_move_features(wings, as_of=now)["values"] == {}
    future = pd.DataFrame([option_row(key="ce", available_at=now + dt.timedelta(seconds=1), option_type="CE")])
    with pytest.raises(ValueError, match="unavailable at feature time"):
        atm_expected_move_features(future, as_of=now)
    with pytest.raises(ValueError, match="empty"):
        atm_expected_move_features(pd.DataFrame(), as_of=now)


def test_atm_expected_move_publishes_through_the_registered_feature_path():
    """publish_research_features accepts the new name and stores it as non-scoring through the shared writer."""
    calls = []

    class Writer:
        """Records each call and reports it stored."""
        def record(self, **kwargs):
            """Return a stored result and remember the call."""
            calls.append(kwargs)
            return {"stored": True}

    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    out = publish_research_features(Writer(), instrument_key="NSE_INDEX|Nifty 50",
                                    values={"atm_iv_expected_move_pct": 4.47},
                                    effective_at=now, available_at=now)
    assert out == {"stored": 1, "rejected": 0, "consumed_by_scoring": False}
    assert calls[0]["definition"].name == "atm_iv_expected_move_pct"


def test_atm_straddle_form_uses_same_strike_mids_as_percent_of_spot():
    """Call mid 130 + put mid 120 at strike 25000 with spot 25000 is a 1.0% straddle; split strikes or missing mids give no straddle value."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    ce = option_row(key="ce", available_at=now, option_type="CE", strike=25000, years=0.05)
    pe = option_row(key="pe", available_at=now, option_type="PE", strike=25000, years=0.05, delta=-0.5)
    ce["mid"], pe["mid"] = 130.0, 120.0
    out = atm_expected_move_features(pd.DataFrame([ce, pe]), as_of=now)
    assert out["values"]["atm_straddle_expected_move_pct"] == pytest.approx(1.0)
    assert "atm_straddle_expected_move_pct" in RESEARCH_DEFINITIONS_BY_NAME
    split = {**pe, "strike": 25050}
    assert "atm_straddle_expected_move_pct" not in atm_expected_move_features(pd.DataFrame([ce, split]), as_of=now)["values"]
    nomid = {**ce, "mid": None}
    assert "atm_straddle_expected_move_pct" not in atm_expected_move_features(pd.DataFrame([nomid, pe]), as_of=now)["values"]


def test_oi_buildup_maps_price_and_oi_direction_to_the_four_labels():
    """Up/up long buildup, down/up short buildup, up/down short covering, down/down long unwinding; zero change gives state 0."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)

    def surface(now_oi, before_oi):
        """Two near-expiry rows plus a far-expiry row that must be ignored."""
        rows = [option_row(key=f"k{i}", available_at=now, open_interest=now_oi) for i in range(2)]
        rows.append(option_row(key="far", available_at=now, years=0.3, open_interest=1))
        for row in rows:
            row["previous_open_interest"] = before_oi if row["years"] < 0.2 else 5000
        return pd.DataFrame(rows)

    expected = {(0.01, 1200): ("LONG_BUILDUP", 1), (-0.01, 1200): ("SHORT_BUILDUP", 2),
                (0.01, 800): ("SHORT_COVERING", 3), (-0.01, 800): ("LONG_UNWINDING", 4)}
    for (ret, oi), (label, code) in expected.items():
        out = oi_buildup_features(surface(oi, 1000), as_of=now, underlying_return=ret)
        assert out["values"]["oi_buildup_state"] == code and out["diagnostics"]["label"] == label
        assert out["diagnostics"]["oi_change_pct"] == pytest.approx((oi / 1000 - 1) * 100)
        assert out["consumed_by_scoring"] is False
    flat = oi_buildup_features(surface(1000, 1000), as_of=now, underlying_return=0.01)
    assert flat["values"]["oi_buildup_state"] == 0.0
    assert "oi_buildup_state" in RESEARCH_DEFINITIONS_BY_NAME


def test_oi_buildup_refuses_missing_inputs_and_future_data():
    """No previous OI column, a non-finite return, zero previous OI or a future row never yields a label."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    base = pd.DataFrame([{**option_row(key="a", available_at=now), "previous_open_interest": 1000}])
    assert oi_buildup_features(base.drop(columns="previous_open_interest"), as_of=now, underlying_return=0.01)["status"] == "UNAVAILABLE"
    assert oi_buildup_features(base, as_of=now, underlying_return=float("nan"))["status"] == "UNAVAILABLE"
    zero = base.assign(previous_open_interest=0)
    assert oi_buildup_features(zero, as_of=now, underlying_return=0.01)["values"] == {}
    with pytest.raises(ValueError, match="unavailable at feature time"):
        oi_buildup_features(base.assign(available_at=now + dt.timedelta(seconds=1)), as_of=now, underlying_return=0.01)


def test_atm_straddle_picks_the_strike_nearest_spot():
    """With two complete call/put strikes inside the bound, the one closest to spot sets the straddle."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    rows = []
    for strike, lm, mid in ((25000, 0.0, 100.0), (25100, 0.004, 50.0)):
        for side in ("CE", "PE"):
            row = option_row(key=f"{side}{strike}", available_at=now, option_type=side, strike=strike, log_moneyness=lm)
            row["mid"] = mid
            rows.append(row)
    out = atm_expected_move_features(pd.DataFrame(rows), as_of=now)
    assert out["values"]["atm_straddle_expected_move_pct"] == pytest.approx(200.0 / 25000 * 100)


def test_oi_buildup_refuses_incomplete_nearest_expiry_totals_and_never_falls_back():
    """One nearest-expiry row without previous OI makes the label unavailable; the complete far expiry is not substituted."""
    now = dt.datetime(2026, 9, 7, 8, tzinfo=UTC)
    rows = [{**option_row(key="a", available_at=now, open_interest=120), "previous_open_interest": 100},
            {**option_row(key="b", available_at=now, open_interest=10), "previous_open_interest": float("nan")},
            {**option_row(key="far", available_at=now, years=0.3, open_interest=100), "previous_open_interest": 100}]
    out = oi_buildup_features(pd.DataFrame(rows), as_of=now, underlying_return=0.01)
    assert out["status"] == "UNAVAILABLE" and out["values"] == {}
    assert "finite non-negative" in out["failures"][0]
    rows[1]["previous_open_interest"] = 100
    complete = oi_buildup_features(pd.DataFrame(rows), as_of=now, underlying_return=0.01)
    assert complete["values"]["oi_buildup_state"] == 3.0 and complete["diagnostics"]["rows"] == 2


def test_registered_eligibility_text_matches_the_collector_rules():
    """The versioned definitions must say what the collector actually admits: local ATM validity for ATM IV, no quote validity for OI."""
    from research_features import RESEARCH_FEATURE_DEFINITIONS
    text = {item.name: item.availability_rule for item in RESEARCH_FEATURE_DEFINITIONS}
    assert "local ATM validity" in text["atm_iv_expected_move_pct"]
    assert "no IV or quote validity" in text["oi_buildup_state"]

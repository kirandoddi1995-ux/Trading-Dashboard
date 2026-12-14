"""Tests for the model-free forward/basis reference built from option-capture rows (synthetic data only)."""
import copy
import math

import pytest

from option_forward_reference import MIN_PAIRS, ForwardReferenceError, forward_reference


def _row(role, *, kind=None, strike=None, expiry=None, bid=None, ask=None, reference=None):
    """One capture-shaped row (the `_row_json` fields the module reads)."""
    return {"role": role, "bid": bid, "ask": ask, "reference": reference,
            "contract": {"instrument_type": kind, "strike_price": strike, "expiry_date": expiry}}


def _chain(expiry, forward, strikes, *, half_spread=0.5, put_extra=0.0):
    """CE/PE rows whose parity forward (K + C - P) is exactly `forward`: C = max(F-K,0)+20, P = C - (F-K)."""
    rows = []
    for k in strikes:
        call = max(forward - k, 0) + 20
        put = call - (forward - k) + put_extra
        for kind, mid in (("CE", call), ("PE", put)):
            rows.append(_row("OPTION", kind=kind, strike=k, expiry=expiry, bid=mid - half_spread, ask=mid + half_spread))
    return rows


STRIKES = [25800.0, 25850.0, 25900.0, 25950.0, 26000.0]


def test_recovers_each_expiry_forward_and_gap_to_spot():
    """Two expiries with different forwards come back exactly, with zero dispersion and the gap to spot."""
    rows = [_row("SPOT", reference=25905.0)] + _chain("2026-12-15", 25921.5, STRIKES) + _chain("2026-12-22", 25946.0, STRIKES)
    out = forward_reference(rows)
    assert out["spot"] == 25905.0 and out["skipped_legs"] == 0
    near, far = out["expiries"]["2026-12-15"], out["expiries"]["2026-12-22"]
    assert (near["pairs"], near["status"]) == (5, "OK") and math.isclose(near["forward"], 25921.5)
    assert math.isclose(near["forward_minus_spot"], 16.5) and near["range_pts"] == pytest.approx(0, abs=1e-9)
    assert math.isclose(far["forward"], 25946.0) and math.isclose(far["forward_minus_spot"], 41.0)


def test_median_resists_one_bad_pair_and_range_shows_it():
    """One mispriced strike does not move the median; range_pts exposes it to the caller."""
    rows = _chain("E", 26000.0, STRIKES[:4]) + _chain("E", 26000.0, STRIKES[4:], put_extra=30.0)
    near = forward_reference(rows)["expiries"]["E"]
    assert math.isclose(near["forward"], 26000.0) and math.isclose(near["range_pts"], 30.0)


def test_unusable_quotes_are_skipped_counted_and_drop_the_pair():
    """One-sided, crossed, zero, NaN, boolean and missing quotes give no mid; the strike pair is dropped."""
    rows = _chain("E", 26000.0, STRIKES)  # CE legs sit at even indexes, PE legs at odd ones
    bad = [dict(bid=None, ask=10.0), dict(bid=10.0, ask=9.0), dict(bid=0.0, ask=5.0),
           dict(bid=float("nan"), ask=5.0), dict(bid=True, ask=5.0), dict(bid=float("inf"), ask=float("inf"))]
    for index, quote in zip([0, 2, 4, 6, 8, 1], bad):
        rows[index]["bid"], rows[index]["ask"] = quote["bid"], quote["ask"]
    out = forward_reference(rows)
    assert out["skipped_legs"] == 6 and out["expiries"]["E"]["pairs"] == 0 and out["expiries"]["E"]["status"] == "NO_PAIRS"
    assert out["expiries"]["E"]["forward"] is None and out["expiries"]["E"]["range_pts"] is None


def test_thin_and_empty_books_are_flagged_not_hidden():
    """Fewer than MIN_PAIRS pairs is THIN; calls only is NO_PAIRS; neither is silently reported as OK."""
    assert MIN_PAIRS == 3
    exactly_enough = forward_reference(_chain("E", 26000.0, STRIKES[:3]))["expiries"]["E"]
    assert (exactly_enough["pairs"], exactly_enough["status"]) == (3, "OK")
    thin = forward_reference(_chain("E", 26000.0, STRIKES[:2]))["expiries"]["E"]
    assert (thin["pairs"], thin["status"]) == (2, "THIN") and math.isclose(thin["forward"], 26000.0)
    calls_only = [r for r in _chain("E", 26000.0, STRIKES) if r["contract"]["instrument_type"] == "CE"]
    assert forward_reference(calls_only)["expiries"]["E"]["status"] == "NO_PAIRS"
    assert forward_reference([])["expiries"] == {}


def test_locked_book_has_a_mid_but_crossed_book_does_not():
    """bid == ask is a valid (locked) quote and gives a mid; bid > ask never does."""
    locked = _chain("E", 26000.0, STRIKES[:3], half_spread=0.0)
    out = forward_reference(locked)
    assert out["skipped_legs"] == 0 and out["expiries"]["E"]["pairs"] == 3 and math.isclose(out["expiries"]["E"]["forward"], 26000.0)
    locked[0]["bid"] = locked[0]["ask"] + 1.0
    assert forward_reference(locked)["skipped_legs"] == 1


def test_futures_use_mid_when_two_sided_else_reference_and_basis_needs_spot():
    """Future price is the book mid when valid, otherwise the reference; basis is None without a spot."""
    futures = [_row("FUTURE", kind="FUT", strike=0.0, expiry="2026-12-29", bid=25990.0, ask=25992.0, reference=25991.5),
               _row("FUTURE", kind="FUT", strike=0.0, expiry="2027-01-25", bid=None, ask=None, reference=26158.0)]
    with_spot = forward_reference([_row("SPOT", reference=25900.0)] + futures)["futures"]
    assert with_spot == [{"expiry": "2026-12-29", "price": 25991.0, "price_source": "mid", "basis": 91.0},
                         {"expiry": "2027-01-25", "price": 26158.0, "price_source": "reference", "basis": 258.0}]
    assert [f["basis"] for f in forward_reference(futures)["futures"]] == [None, None]
    assert forward_reference(futures)["spot"] is None


@pytest.mark.parametrize("rows", [
    [_row("SPOT", reference=1.0), _row("SPOT", reference=2.0)],
    [_row("SPOT", reference=None), _row("SPOT", reference=25900.0)],
    [_row("OPTION", kind="CE", strike=0.0, expiry="E", bid=1.0, ask=2.0)],
    [_row("OPTION", kind="CE", strike=1.0, expiry="", bid=1.0, ask=2.0)],
    [_row("OPTION", kind="CE", strike=1.0, expiry="E"), _row("OPTION", kind="CE", strike=1.0, expiry="E", bid=1.0, ask=2.0)],
    _chain("E", 26000.0, STRIKES[:1]) * 2,
    [_row("OPTION", kind="XX", strike=1.0, expiry="E", bid=1.0, ask=2.0)],
    [_row("OPTION", kind="CE", strike=None, expiry="E", bid=1.0, ask=2.0)],
    [_row("OPTION", kind="CE", strike=1.0, expiry=None, bid=1.0, ask=2.0)],
    [{"role": "SPOT", "reference": 1.0}],
    ["not a row"],
])
def test_ambiguous_or_malformed_rows_raise_without_echoing_the_row(rows):
    """Duplicates and rows that are not capture-shaped stop the run loudly; the message has no row contents."""
    with pytest.raises(ForwardReferenceError) as info:
        forward_reference(rows)
    assert not any(ch.isdigit() for ch in str(info.value))


def test_input_rows_are_not_modified_and_other_roles_are_ignored():
    """The helper reads rows only; a row with an unrelated role changes nothing."""
    rows = [_row("SPOT", reference=25900.0), _row("OTHER", reference=1.0)] + _chain("E", 25920.0, STRIKES)
    before = copy.deepcopy(rows)
    out = forward_reference(rows)
    assert rows == before and out["expiries"]["E"]["pairs"] == 5
    assert out["futures"] == [] and out["spot"] == 25900.0


def test_zero_or_negative_reference_is_missing_not_a_price():
    """A reference of 0 or less (spot or future) is treated as absent, so no basis or forward gap is invented."""
    out = forward_reference([_row("SPOT", reference=0.0), _row("FUTURE", kind="FUT", strike=0.0, expiry="F", reference=-5.0)])
    assert out["spot"] is None and out["futures"][0]["price"] is None and out["futures"][0]["basis"] is None


def test_even_pair_count_uses_the_middle_of_the_two_central_forwards():
    """With four distinct forwards the median is their midpoint, not the lower or upper central value."""
    rows = (_chain("E", 26000.0, [25800.0]) + _chain("E", 26000.0, [25850.0])
            + _chain("E", 26010.0, [25900.0]) + _chain("E", 26010.0, [25950.0]))
    assert math.isclose(forward_reference(rows)["expiries"]["E"]["forward"], 26005.0)


def test_one_bad_put_leg_drops_only_its_strike():
    """A single unusable put removes that strike's pair; the other four pairs still give the same forward."""
    rows = _chain("E", 26000.0, STRIKES)
    rows[5]["bid"] = None  # PE leg of the third strike
    out = forward_reference(rows)
    near = out["expiries"]["E"]
    assert (near["pairs"], near["status"], out["skipped_legs"]) == (4, "OK", 1) and math.isclose(near["forward"], 26000.0)


def test_gap_to_spot_is_none_when_no_pair_exists_and_future_without_price_has_no_basis():
    """With a spot present, no pairs gives no forward gap; a future with neither mid nor reference gives no basis."""
    calls_only = [r for r in _chain("E", 26000.0, STRIKES) if r["contract"]["instrument_type"] == "CE"]
    out = forward_reference([_row("SPOT", reference=25900.0)] + calls_only
                            + [_row("FUTURE", kind="FUT", strike=0.0, expiry="F", reference=None)])
    assert out["expiries"]["E"]["forward_minus_spot"] is None
    assert out["futures"] == [{"expiry": "F", "price": None, "price_source": "reference", "basis": None}]


def test_expiries_are_reported_in_date_order():
    """Rows given latest-expiry first still come back earliest expiry first."""
    rows = _chain("2026-12-22", 26000.0, STRIKES) + _chain("2026-12-15", 26000.0, STRIKES)
    assert list(forward_reference(rows)["expiries"]) == ["2026-12-15", "2026-12-22"]


def _tag(rows, **extra):
    """Copies of the rows with extra capture keys (underlying, reasons) added."""
    return [{**r, **extra} for r in rows]


def test_two_underlyings_need_a_selector_and_each_gives_its_own_forward():
    """A multi-underlying snapshot is refused without `underlying`; with it each underlying is read on its own."""
    a = _tag([_row("SPOT", reference=25900.0)] + _chain("E", 25920.0, STRIKES), underlying="NIFTY")
    b = _tag([_row("SPOT", reference=1000.0)] + _chain("E", 1010.0, [990.0, 1000.0, 1010.0]), underlying="RELIANCE")
    with pytest.raises(ForwardReferenceError):
        forward_reference(a + b)
    assert math.isclose(forward_reference(a + b, underlying="NIFTY")["expiries"]["E"]["forward"], 25920.0)
    out = forward_reference(a + b, underlying="RELIANCE")
    assert out["spot"] == 1000.0 and math.isclose(out["expiries"]["E"]["forward"], 1010.0)
    with pytest.raises(ForwardReferenceError):  # a duplicate SPOT inside one underlying still raises
        forward_reference(a + [_row("SPOT", reference=1.0) | {"underlying": "NIFTY"}], underlying="NIFTY")


def test_numeric_string_strike_is_accepted_but_junk_strings_are_not():
    """The producer casts strikes with float(), so "25900" is a valid strike; "abc" and "" are malformed."""
    rows = _chain("E", 26000.0, STRIKES)
    for r in rows:
        r["contract"]["strike_price"] = str(r["contract"]["strike_price"])
    assert forward_reference(rows)["expiries"]["E"]["pairs"] == 5
    for bad in ("abc", "", "nan", "-5"):
        with pytest.raises(ForwardReferenceError):
            forward_reference([_row("OPTION", kind="CE", strike=bad, expiry="E", bid=1.0, ask=2.0)])


def test_huge_quotes_do_not_overflow_into_an_infinite_mid():
    """Two finite quotes whose sum overflows give no mid, so no infinite forward is reported."""
    big = 1.7e308
    out = forward_reference(_chain("E", 26000.0, STRIKES[:2]) + [_row("OPTION", kind="CE", strike=1.0, expiry="E", bid=big, ask=big),
                                                                  _row("OPTION", kind="PE", strike=1.0, expiry="E", bid=1.0, ask=2.0)])
    near = out["expiries"]["E"]
    assert near["pairs"] == 2 and math.isfinite(near["forward"]) and out["skipped_legs"] == 1


@pytest.mark.parametrize("reason", ["STALE_OR_FUTURE_PACKET", "CROSS_INSTRUMENT_SKEW", "CROSSED_BOOK", "BOOK_INCOMPLETE"])
def test_flagged_rows_give_no_price_but_data_gap_reasons_do_not_block(reason):
    """A stale/skewed/broken-book leg is dropped and counted; a missing-IV or missing-Greek flag does not matter."""
    rows = _chain("E", 26000.0, STRIKES)
    rows[0]["reasons"] = [reason]
    out = forward_reference(rows)
    assert (out["expiries"]["E"]["pairs"], out["skipped_legs"]) == (4, 1)
    rows[0]["reasons"] = ["MISSING_IV", "MISSING_DELTA", "MISSING_OI"]
    assert forward_reference(rows)["expiries"]["E"]["pairs"] == 5


def test_flagged_spot_and_future_give_no_reference():
    """A spot or future the capture marked stale is not used as a reference, so no basis is invented."""
    rows = [_row("SPOT", reference=25900.0) | {"reasons": ["STALE_INDEX_VALUE"]},
            _row("FUTURE", kind="FUT", strike=0.0, expiry="F", bid=25990.0, ask=25992.0, reference=25991.0) | {"reasons": ["STALE_OR_FUTURE_PACKET"]}]
    out = forward_reference(rows)
    assert out["spot"] is None and out["futures"][0]["price"] is None and out["futures"][0]["basis"] is None


def test_two_underlyings_without_spot_rows_are_still_refused():
    """The refusal comes from the underlying check itself, not from the duplicate-SPOT check."""
    rows = _tag(_chain("E", 26000.0, STRIKES), underlying="A") + _tag(_chain("E", 1010.0, [990.0, 1000.0, 1010.0]), underlying="B")
    with pytest.raises(ForwardReferenceError):
        forward_reference(rows)

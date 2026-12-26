"""commodity_view: order and closing hours (invented contracts)."""
import datetime as dt

import pandas as pd

import commodity_view as cv


def test_known_names_with_their_nearest_expiry_come_first_and_old_ones_are_gone():
    """Crude's nearest, then gold's, then the rest by name; later expiries follow; one that has ended is left out."""
    rows = [("ZINC FUT 31 DEC 26", "2026-12-31"), ("GOLD FUT 05 FEB 27", "2027-02-05"), ("CRUDEOIL FUT 19 FEB 27", "2027-02-19"), ("CRUDEOIL FUT 19 JAN 27", "2027-01-19"), ("CRUDEOIL FUT 18 DEC 26", "2026-12-18"), ("ALUMINIUM FUT 31 DEC 26", "2026-12-31")]
    frame = pd.DataFrame(rows, columns=["tradingsymbol", "expiry"])
    out = cv.ordered(frame, dt.date(2026, 12, 26))
    assert [s.split(" FUT")[0] + s[-9:-3] for s in out["tradingsymbol"]] == ["CRUDEOIL19 JAN", "GOLD05 FEB", "ALUMINIUM31 DEC", "ZINC31 DEC", "CRUDEOIL19 FEB"]
    assert list(out.columns) == ["tradingsymbol", "expiry"] and cv.ordered(frame.iloc[:0], dt.date(2026, 12, 26)).empty


def test_a_day_trade_ends_before_that_commodity_stops():
    """Metals and energy late in the evening; farm goods and unknown names in the afternoon."""
    assert {cv.last_exit(s) for s in ("CRUDEOIL FUT 19 JAN 27", "GOLDPETAL27JANFUT", "NATGASMINI27JANFUT", "MCXBULLDEX27JANFUT")} == {cv.NIGHT}
    assert {cv.last_exit(s) for s in ("COTTONCNDY27JANFUT", "MENTHAOIL FUT", "NEWTHING")} == {cv.DAY}

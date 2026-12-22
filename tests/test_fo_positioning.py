"""Participant positions: invented contracts worked out by hand."""
import datetime as dt

import pandas as pd

import fo_positioning as fop
from tests.test_safety_filter import Repo

D1, D2, D3 = dt.date(2026, 12, 18), dt.date(2026, 12, 21), dt.date(2026, 12, 22)


def rows(day, who, stem, long, short):
    """The two stored rows of one group in one instrument."""
    return [{"symbol": who, "trade_date": day, "key": stem + "LONG", "value": long}, {"symbol": who, "trade_date": day, "key": stem + "SHORT", "value": short}]


SAMPLE = rows(D1, "FII", "FUTUREINDEX", 10, 90) + rows(D2, "FII", "FUTUREINDEX", 40, 60) + rows(D3, "FII", "FUTUREINDEX", 45, 55) + rows(D3, "CLIENT", "FUTUREINDEX", 60, 40) + rows(D3, "FII", "OPTIONINDEXPUT", 5, 1)


def test_net_and_long_share():
    """45 long, 55 short: net -10, 45% long. A group with nothing open has no share. A missing side, an unknown group and an unknown key are left out."""
    t = fop.net(SAMPLE).set_index(["day", "who", "instrument"])
    assert t.loc[(D3, "FII", "Index futures"), ["net", "long_share"]].tolist() == [-10.0, 45.0]
    odd = fop.net(rows(D3, "PRO", "FUTURESTOCK", 0, 0) + rows(D3, "FII", "FUTUREINDEX", 1, 1)[:1] + rows(D3, "XYZ", "FUTUREINDEX", 1, 1) + rows(D3, "FII", "TOTAL", 1, 1)
                  + [{"symbol": "DII", "trade_date": D3, "key": "FUTUREINDEXLONG", "value": None}, {"symbol": "DII", "trade_date": D3, "key": "FUTUREINDEXSHORT", "value": 3}])
    assert odd["who"].tolist() == ["Pro"] and odd["long_share"].isna().all() and odd["net"].tolist() == [0.0]


def test_latest_shows_the_change_since_the_stored_day_before():
    """FII -20 on the 21st, -10 on the 22nd: change +10. Client and index puts have no earlier day, so their change is blank, not zero. Instruments keep a fixed order."""
    table, day, before = fop.latest(fop.net(SAMPLE))
    assert (day, before) == (D3, D2) and list(zip(table["instrument"], table["who"])) == [("Index futures", "FII"), ("Index futures", "Client"), ("Index puts", "FII")]
    assert table["net_contracts"].tolist() == [-10.0, 20.0, 4.0] and table["change"].iloc[0] == 10.0 and table["change"].iloc[1:].isna().all()


def test_one_day_and_no_day():
    """One stored day: no change and no earlier date. Nothing stored: empty."""
    table, day, before = fop.latest(fop.net(rows(D3, "FII", "FUTUREINDEX", 1, 2)))
    assert day == D3 and before is None and table["change"].isna().all()
    assert fop.latest(fop.net([])) [1:] == (None, None) and fop.index_long_share(fop.net([])).empty


def test_the_share_history_is_index_futures_only():
    """One row per day, one column per group, FII first; option rows play no part."""
    s = fop.index_long_share(fop.net(SAMPLE))
    assert list(s.columns) == ["FII", "Client"] and s["FII"].tolist() == [10.0, 40.0, 45.0] and pd.isna(s["Client"].iloc[0]) and s["Client"].iloc[-1] == 60.0


def test_the_reader_is_checked_and_read_only():
    """Role check, READ ONLY, one SELECT for the last 70 days."""
    repo = Repo()
    fop.read_rows(repo, D3)
    assert repo.log == ["checked", ("SET TRANSACTION READ ONLY", None), (fop.SQL, (dt.date(2026, 10, 13),))] and fop.SQL.startswith("SELECT")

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


def stored(n_iv=20, **figures):
    """Newest-day figures for AAA, NIFTY and an underlying with nothing worked out, plus `n_iv` earlier AAA volatilities of 1, 2, 3..."""
    return {"chain": [{"symbol": "AAA", "trade_date": D3, "detail": {"pcr": 0.5, "atm_iv": 5.5, **figures}}, {"symbol": "NIFTY", "trade_date": D3, "detail": {"max_pain": 26000.0}}, {"symbol": "ZZZ", "trade_date": D3, "detail": None}],
            "iv": [{"symbol": "AAA", "trade_date": D3 - dt.timedelta(days=i + 1), "iv": float(i + 1)} for i in range(n_iv)] + [{"symbol": "AAA", "trade_date": D3, "iv": 0.1}],
            "cash": [{"symbol": w, "trade_date": D3, "value": v} for w, v in (("DII", 5), ("FII", -7))]}


def test_the_chain_table_puts_indices_first_and_ranks_volatility_on_earlier_days_only():
    """5.5 is above 5 of the 20 earlier days: rank 25; today's own reading is not counted. With 19 days the rank is blank. Missing figures are blank."""
    table, day = fop.chain_table(stored())
    t = table.set_index("underlying")
    assert day == D3 and list(t.index) == ["NIFTY", "AAA", "ZZZ"] and t.loc["AAA", "volatility rank"] == 25.0 and t.loc["AAA", "put/call"] == 0.5
    assert pd.isna(t.loc["NIFTY", "volatility %"]) and pd.isna(t.loc["NIFTY", "volatility rank"]) and t.loc["ZZZ"].isna().all()
    assert fop.chain_table(stored(19))[0]["volatility rank"].isna().all() and fop.chain_table({"chain": [], "iv": [], "cash": []})[1] is None


def test_on_the_day_of_an_expiry_there_is_no_build_up():
    """All contracts move to the next month that day: the word is left out, the other figures stay. On any other day, or without the day before, it stays."""
    given = stored(buildup="short build-up", future_expiry="2027-01-25")
    word = lambda: fop.chain_table(given)[0].set_index("underlying").loc["AAA"]          # noqa: E731
    assert word()["futures"] == "short build-up"
    given["chain"][0]["expiry_before"] = "2027-01-25"
    assert word()["futures"] == "short build-up"
    given["chain"][0]["expiry_before"] = "2026-12-29"
    assert word()["futures"] is None and word()["put/call"] == 0.5 and given["chain"][0]["detail"]["buildup"] == "short build-up"


def test_every_index_keeps_its_future_vs_spot():
    """Nifty's FPI index has futures too and closes by no auction (seen 31 December 2026: taken for a stock, its figure was blanked). The programs that name the indices name the same ones."""
    import ranked_lists
    import span_margin
    assert set(fop.INDICES) == set(span_margin.INDICES) == set(ranked_lists.INDEX_NAMES)
    given = stored(basis_pct=0.9)
    given["chain"][0]["symbol"] = "NIFTYFPI"
    assert fop.chain_table(given)[0].set_index("underlying").loc["NIFTYFPI", "future vs spot %"] == 0.9


def test_the_future_is_compared_with_the_last_normal_price():
    """30 December 2026: 435 in normal trading, 426 in the auction, future 434.2. The file said +1.9%. A push of 2% leaves the figure blank; one of 0.5% gives future against the normal price. Without the auction's row, or with another day's, blank; an index keeps the file's."""
    given = stored(future=101.0, basis_pct=9.0)
    given["chain"][1]["detail"]["basis_pct"] = 0.6
    row = lambda name="AAA": fop.chain_table(given)[0].set_index("underlying").loc[name]          # noqa: E731
    assert pd.isna(row()["future vs spot %"]) and row("NIFTY")["future vs spot %"] == 0.6
    given["auction"] = [{"trade_date": D3, "detail": {"AAA": [99.0, 100.0, 99.5, 1.0, 2.0]}}]
    assert round(row()["future vs spot %"], 6) == 1.0 and round(row()["closing auction %"], 6) == -0.5
    given["auction"][0]["detail"]["AAA"][2] = 98.0
    assert pd.isna(row()["future vs spot %"]) and round(row()["closing auction %"], 6) == -2.0
    given["auction"][0]["trade_date"] = D2
    assert pd.isna(row()["closing auction %"]) and given["chain"][0]["detail"]["basis_pct"] == 9.0


def test_cash_flows_side_by_side():
    """FII -7, DII +5; with one group missing there is no table."""
    t = fop.cash_table(stored())
    assert list(t.columns) == ["FII", "DII"] and t.loc[D3].tolist() == [-7.0, 5.0] and fop.cash_table({"cash": stored()["cash"][:1]}).empty and fop.cash_table({"cash": []}).empty


def test_the_chain_reader_is_checked_and_read_only():
    """Role check, READ ONLY, four SELECTs: the newest day, its closing auction, a year of volatility, ten weeks of flows."""
    repo = Repo()
    fop.read_chain(repo, D3)
    assert repo.log == ["checked", ("SET TRANSACTION READ ONLY", None), (fop.CHAIN_SQL, ()), (fop.AUCTION_SQL, ()), (fop.IV_SQL, (dt.date(2025, 12, 22),)), (fop.CASH_SQL, (dt.date(2026, 10, 13),))]
    assert all(q.startswith(("SELECT", "WITH newest AS (SELECT")) for q in (fop.CHAIN_SQL, fop.AUCTION_SQL, fop.IV_SQL, fop.CASH_SQL))

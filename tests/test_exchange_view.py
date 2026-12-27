"""Filings and deals tables: invented rows worked out by hand."""
import datetime as dt
from decimal import Decimal

import exchange_view as xv
from tests.test_safety_filter import Repo

D1, D2 = dt.date(2026, 12, 21), dt.date(2026, 12, 22)


def fact(kind, symbol="AAA", day=D2, value=None, qty=None, detail=None):
    """One stored row."""
    return {"kind": kind, "symbol": symbol, "trade_date": day, "value": value, "qty": qty, "detail": detail}


def test_the_reader_is_read_only_with_bound_dates():
    """Role check, READ ONLY, five SELECTs: 45 days of filings, 200 days of macro series, 14 of loud company news."""
    repo = Repo()
    out = xv.read(repo, D2)
    assert repo.log[:2] == ["checked", ("SET TRANSACTION READ ONLY", None)] and list(out) == ["rows", "deals", "lists", "macro", "news"]
    assert [p for _, p in repo.log[2:]] == [(dt.date(2026, 11, 7),), (), (), (dt.date(2026, 6, 5),), (dt.date(2026, 12, 8),)] and all(sql.startswith("SELECT") for sql, _ in repo.log[2:])


def test_holder_filings_keep_sign_and_kind():
    """A promoter sale, another holder's purchase; a row without a size and other kinds are left out."""
    t = xv.holder_table([fact("holder_filing", value=Decimal("-2.7"), detail={"after": 33.48, "promoter": True, "mode": "Open Market"}), fact("holder_filing", "BBB", D1, 0.05, detail=None), fact("holder_filing", "DDD", D1, 1, detail={"after": 9.0, "promoter": False}),
                         fact("holder_filing", "CCC"), fact("index_add", value=1)])
    assert t["held after %"].isna().tolist() == [False, True, False] and t.loc[0, "held after %"] == 33.48
    assert t.drop(columns="held after %").values.tolist() == [[D2, "AAA", -2.7, "promoter", "Open Market"], [D1, "BBB", 0.05, "large holder", ""], [D1, "DDD", 1.0, "large holder", ""]]
    assert xv.holder_table([]).empty


def test_index_changes_name_the_direction():
    """One in, one out; a filing is not a change."""
    t = xv.index_table([fact("index_add"), fact("index_drop", "BBB", D1), fact("holder_filing", value=1)])
    assert t.values.tolist() == [[D2, "AAA", "joined"], [D1, "BBB", "left"]]


def test_deals_show_shares_price_and_crore():
    """2 million shares at 50 are 10 crore. A deal without a price or size is left out. Each kind keeps its own newest day."""
    t = xv.deals_table([fact("block_deal", value=Decimal("50"), qty=2_000_000, detail={"side": "BUY", "client": "FUND X"}), fact("bulk_deal", "BBB", value=10, qty=None), fact("bulk_deal", "CCC", value=None, qty=5), fact("bulk_deal", "DDD", D1, value=1, qty=5)])
    assert t.values.tolist() == [["AAA", D2, "block", "BUY", "FUND X", 2_000_000, 50.0, 10.0], ["DDD", D1, "bulk", "", "", 5, 1.0, 0.0]]
    assert xv.deals_table([]).empty and "GROUP BY kind" in xv.DEALS_SQL


def test_stock_lists_join_by_name_and_a_missing_stock_is_blank_not_zero():
    """AAA is sold short and lent, BBB only lent; no auction list is stored, so no such column. Each list keeps its own day."""
    t, days = xv.stock_table([fact("lending", "*", D2, detail={"BBB": 7, "AAA": 5}), fact("short_sale", "*", D1, detail={"AAA": 3}), fact("mwpl", "*", detail={"ZZZ": 1})])
    assert list(t.columns) == ["stock", "shares sold short", "shares on loan"] and t["stock"].tolist() == ["AAA", "BBB"] and t["shares on loan"].tolist() == [5, 7]
    assert t["shares sold short"].isna().tolist() == [False, True] and days == {"shares sold short": D1, "shares on loan": D2}
    only, _ = xv.stock_table([fact("lending", "*", detail={"BBB": 7, "AAA": 5}), fact("short_sale", "*", detail=None)])
    assert only["stock"].tolist() == ["AAA", "BBB"] and only["shares sold short"].isna().all()
    assert xv.stock_table([])[0].empty and xv.stock_table([fact("lending", "*", detail={})])[0].empty and xv.stock_table([fact("lending", "*", detail=None)])[0].empty


def test_macro_shows_the_newest_value_and_the_newest_one_at_least_four_weeks_older():
    """28 days older counts, 27 does not; of two older ones the newer is taken; a series with one value has no comparison; an unknown series is not shown."""
    row = lambda series, back, value: {"series_id": series, "obs_date": D2 - dt.timedelta(days=back), "value": Decimal(str(value))}
    t = xv.macro_table([row("DEXINUS", 40, 80), row("DEXINUS", 28, 81), row("DEXINUS", 27, 99), row("DEXINUS", 0, 84.126), row("INDIRLTLT01STM", 50, 6.5), row("OTHER", 0, 1)])
    assert t["figure"].tolist() == ["Rupees per US dollar", "India 10-year government yield (%)"] and t["latest"].tolist() == [84.13, 6.5] and t["of"].tolist() == [D2, D2 - dt.timedelta(days=50)]
    assert t.loc[0, "a month before"] == 81.0 and t["a month before"].isna().tolist() == [False, True] and xv.macro_table([]).empty


def test_company_news_shows_the_words_and_the_filing():
    """The company's own words and the filing's address where stored, blanks where not; a row without a kind is left out. One stock is read with its name as a parameter."""
    t = xv.news_table([fact("notice", detail={"what": "won an order", "at": "20:31", "said": "Rs 5 crore", "file": "https://nsearchives.nseindia.com/x.pdf"}), fact("notice", "BBB", D1, detail={"what": "forensic audit"}), fact("notice")])
    assert t.values.tolist() == [[D2, "20:31", "AAA", "won an order", "Rs 5 crore", "https://nsearchives.nseindia.com/x.pdf"], [D1, "", "BBB", "forensic audit", "", None]]
    assert xv.news_table([]).empty
    repo = Repo()
    assert xv.read_stock_news(repo, "AAA", D2) == [{"a": 1, "b": 2}] and repo.log[2:] == [(xv.STOCK_NEWS_SQL, ("AAA", dt.date(2026, 10, 23)))]


def test_promoters_trades_count_once_and_are_summed_up():
    """Newest first; told again on a later day: once, from the first time; one day of trade is written once; without a price no worth; a row without shares is left out."""
    row = lambda day, key, value, **d: {"trade_date": day, "key": key, "value": Decimal(value) if value else None, "detail": {"at": "18:00", "from": "2026-12-01", "to": "2026-12-02", "after": 0.513, **d}}
    t = xv.owner_table([row(D2, "a", "2000000"), row(D1, "a", "2000000"), row(D1, "b", "-500000", at="09:00", to="2026-12-01"), row(D2, "c", None), {"trade_date": D2, "key": "d", "value": Decimal(7), "detail": None}])
    assert t["told on"].tolist() == [D2, D1, D1] and t["side"].tolist() == ["bought", "bought", "sold"] and t["shares"].tolist() == [7, 2000000, 500000]
    assert t["that holder has now %"].tolist()[1:] == [51.3, 51.3] and t["that holder has now %"].isna().tolist() == [True, False, False]
    assert t["traded on"].tolist() == ["", "2026-12-01 to 2026-12-02", "2026-12-01"]
    assert xv.owner_words(t.iloc[1:], 200.0) == "In the last 6 months promoters bought 2,000,000 and sold 500,000 shares in the market, more bought: about 30.0 crore rupees at the last close."
    assert xv.owner_words(t.iloc[2:], None).endswith("bought 0 and sold 500,000 shares in the market.") and "more sold: about 10.0" in xv.owner_words(t.iloc[2:], 200.0)
    assert xv.owner_table([]).empty and "No purchase or sale" in xv.owner_words(xv.owner_table([]), 200.0)
    repo = Repo()
    assert xv.read_owner_trades(repo, "AAA", D2) == [{"a": 1, "b": 2}] and repo.log[2:] == [(xv.OWNERS_SQL, ("AAA", D2 - dt.timedelta(days=183)))]


def test_an_old_trade_told_again_does_not_come_back():
    """The query itself, on a small table: told on 26 and 28 June with the window from the 27th: gone; first told on the 27th: both its rows; another stock and another kind: never."""
    import re
    import sqlite3
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE exchange_daily_facts (kind, symbol, trade_date, key, value, detail)")
    db.executemany("INSERT INTO exchange_daily_facts VALUES (?, ?, ?, ?, ?, '{}')", [("owner_trade", "AAA", "2026-06-26", "old", 1), ("owner_trade", "AAA", "2026-06-28", "old", 1), ("owner_trade", "AAA", "2026-06-29", "new", 2),
                   ("owner_trade", "AAA", "2026-06-27", "new", 2), ("owner_trade", "BBB", "2026-06-28", "b", 3), ("notice", "AAA", "2026-06-28", "n", 4)])
    ask = re.sub(r"quant_app\.", "", xv.OWNERS_SQL).replace("%s", "?")
    assert [r[:2] for r in db.execute(ask, ("AAA", "2026-06-27"))] == [("2026-06-27", "new"), ("2026-06-29", "new")]

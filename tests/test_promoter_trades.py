"""Promoters' own market trades as plain facts, on invented disclosures."""
import datetime as dt
import json

import pytest

import exchange_daily as ed
import exchange_extras as ex
import promoter_trades as pt
from tests.test_exchange_extras import DAY, NOW, told

WEEK = (DAY - dt.timedelta(days=6), DAY)


def answer(*lines):
    """The exchange's answer with these disclosures."""
    return json.dumps({"acqNameList": [], "data": list(lines)}).encode()


def read(*lines):
    """The rows of these disclosures."""
    return pt.parse(answer(*lines), *WEEK, observed_at=NOW)


def test_a_purchase_and_a_sale():
    """Shares with their sign, when it was told, the days of the trade, the share held after; neither the person nor the typed rupees."""
    up, down = read(told(), told(acqMode="Market Sale", tdpTransactionType="Sell", personCategory="Promoter  Group", afterAcqSharesPer="Nil", acqtoDt="-"))
    assert (up["kind"], up["symbol"], up["trade_date"], up["value"]) == ("owner_trade", "AAA", dt.date(2026, 12, 22), 1000.0)
    assert json.loads(up["detail"]) == {"at": "18:05", "from": "2026-12-18", "to": "2026-12-21", "after": 51.3}
    assert down["value"] == -1000.0 and json.loads(down["detail"]) == {"at": "18:05", "from": "2026-12-18", "to": None, "after": None}
    assert "Person" not in str(up) and "secVal" not in str(up)


@pytest.mark.parametrize("other", [{"personCategory": "Director"}, {"personCategory": "-"}, {"personCategory": None}, {"acqMode": "Gift"}, {"acqMode": "Off Market"}, {"tdpTransactionType": "Sell"}, {"secType": "Warrants"}, {"secAcq": "Nil"},
                                   {"secAcq": "0"}, {"secAcq": "-5"}, {"secAcq": "inf"}, {"date": "soon"}, {"date": None}, {"symbol": None}, {"symbol": "a b"}])
def test_everything_else_is_left_out(other):
    """Another person, another way, another paper, or a line that cannot be read."""
    assert read(told(**other)) == []


def test_a_trade_told_twice_has_one_key():
    """The same day: one row. A day later: a second row with the same key, so that a reader counts it once. Another person, size or day of trade: another key."""
    assert len(read(told(), told(acqName=" a  person"))) == 1
    first, again = read(told(), told(date="23-Dec-2026 09:00"))
    assert first["key"] == again["key"] and first["trade_date"] != again["trade_date"]
    assert len({r["key"] for r in read(told(), told(acqName="B"), told(secAcq="7"), told(acqfromDt="17-Dec-2026"), told(symbol="BBB"))}) == 5


def test_a_broken_answer_is_no_quiet_week():
    """Nothing at all, an error or a page: refused. A week in which only others traded is a quiet one."""
    for raw in (b"[]", b'{"data": []}', b'{"error": "x"}', b"<html>"):
        with pytest.raises(ed.FactError):
            pt.parse(raw, *WEEK, observed_at=NOW)
    assert read(told(personCategory="Other")) == []


def test_the_plan_reads_whole_weeks_up_to_today():
    """7 days: one address; 8 days: two that join without a gap."""
    one, = pt.plan(DAY, 7, observed_at=NOW)
    assert one[0] == "owner_trades" and one[1].endswith("corporates-pit?index=equities&from_date=16-12-2026&to_date=22-12-2026") and len(one[2](answer(told()))) == 1
    assert pt.plan(DAY, 8, observed_at=NOW)[1][1].endswith("from_date=09-12-2026&to_date=15-12-2026")
    assert sum(name == "owner_trades" for name, _, _ in ex.latest_plan(DAY, observed_at=NOW, owner_days=70)) == 10


def test_the_same_words_as_the_registered_test():
    """PREREG22 and the app speak of the same trades."""
    import owner_trades as ot
    assert (set(pt.WHO), set(pt.WHAT), pt.HOW) == (ot.WHO, ot.WHAT, ot.HOW)

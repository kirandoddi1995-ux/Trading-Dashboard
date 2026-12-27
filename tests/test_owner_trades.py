"""PREREG22 on invented disclosures: which trades count and once, nothing before it was told, the day's own price, a month without enough names, a planted edge on each side, none without one, and the refusals."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import month_model as mm
import owner_trades as ot
import results_hold as rh
from tests.test_month_model import market

RULES = Path(ot.__file__).with_name("PREREG22_OWNERS_TRADE_2026-12-27.md")


def told(symbol="AAA", date="10-Aug-2016 12:00", shares="1,000", who="Promoters", how="Market Purchase", kind="Buy", what="Equity Shares", name="X", **more):
    """One line of the exchange's list."""
    return {"symbol": symbol, "date": date, "secAcq": shares, "personCategory": who, "acqMode": how, "tdpTransactionType": kind, "secType": what, "acqName": name, "acqfromDt": "08-Aug-2016", "acqtoDt": "09-Aug-2016", **more}


def test_which_trades_count():
    """Promoters, market, equity, in the direction the words say; everything else is left out without a word, a line that cannot be read is counted."""
    good = [told(), told(who="Promoter Group", how="Market Sale", kind="Sell", what="EQUITY  SHARES", shares="50")]
    bad = [told(who="Director"), told(who="-"), told(who=None), told(how="Off Market"), told(how="Gift"), told(kind="Sell"), told(how="Market Sale", kind="Pledge Invoke"), told(what="Warrants"), told(what=None)]
    unreadable = [told(shares="Nil"), told(shares="0"), told(date="soon"), told(symbol=None)]
    found, left = ot.trades(good + bad + unreadable)
    assert found["shares"].tolist() == [1000.0, -50.0] and left == {"unreadable": 4}


def test_a_trade_told_twice_counts_once_from_the_first_time():
    """The list gives the newest line first. Another quantity is another trade."""
    found, left = ot.trades([told(date="12-Aug-2016 09:00"), told(date="10-Aug-2016 12:00", name=" x "), told(shares="7")])
    assert left == {"repeated": 1} and sorted(found["shares"]) == [7.0, 1000.0]
    assert found.loc[found["shares"] == 1000.0, "at"].tolist() == [pd.Timestamp("2016-08-10 12:00")]


class Known:
    """AAA was called OLD before 12 August 2016."""

    def find(self, record):
        """The company of a symbol on a day."""
        return {"AAA": "A", "OLD": "A", "BBB": "B"}.get(record["symbol"])


def test_nothing_counts_before_it_was_told_and_at_the_price_of_that_day():
    """15:00 is in time, 15:01 counts for the next session, a Saturday for Monday at Friday's price; a day the stock did not trade has its last close; an unknown company is counted as unknown."""
    days = pd.bdate_range("2016-08-08", "2016-08-16")          # Monday to Tuesday of the week after
    close = pd.DataFrame({"A": [10.0, 11, 12, np.nan, 14, 5, 6], "B": 1.0}, index=days)
    lines = [("AAA", "10-Aug-2016 15:00"), ("OLD", "10-Aug-2016 15:01"), ("AAA", "11-Aug-2016 10:00"), ("AAA", "13-Aug-2016 10:00"), ("ZZZ", "11-Aug-2016 10:00"), ("AAA", "16-Aug-2016 15:30")]
    found, _ = ot.trades([told(symbol=s, date=d, shares=str(100 + i)) for i, (s, d) in enumerate(lines)])
    net, shares = ot.worth(found, Known(), close, {}, set())
    assert net["A"].round(6).to_dict() == {days[0]: 0, days[1]: 0, days[2]: 100 * 12.0, days[3]: 101 * 12.0 + 102 * 12.0, days[4]: 0, days[5]: 103 * 14.0, days[6]: 0}
    assert shares == {"known": {"2016": 5 / 6}, "explained": {"2016": 5 / 6}} and not net["B"].any()


def test_a_renamed_company_is_found_and_the_small_board_is_explained():
    """NEWER was NEW was OLD; an older rename helps only when the symbol is unknown; two names that point at each other end; SMALL is rightly unknown, ODD is not."""
    at = pd.Timestamp
    renames = {"NEWER": [(at("2026-05-01"), "NEW")], "NEW": [(at("2025-06-01"), "OLD")], "LATE": [(at("2024-08-09"), "BBB")], "AAA": [(at("2020-01-01"), "BBB")],
               "ROUND": [(at("2026-01-01"), "ABOUT")], "ABOUT": [(at("2026-01-01"), "ROUND")]}
    assert [ot.whose(s, "2016-08-10", Known(), renames) for s in ("NEWER", "LATE", "AAA", "ROUND", "ODD")] == ["A", "B", "A", None, None]
    close = pd.DataFrame({"A": 10.0, "B": 1.0}, index=pd.bdate_range("2016-08-08", "2016-08-12"))
    found, _ = ot.trades([told(symbol=s) for s in ("NEWER", "SMALL", "ODD", "BBB")])
    net, shares = ot.worth(found, Known(), close, renames, {"SMALL"})
    assert net.loc["2016-08-10"].tolist() == [10000.0, 1000.0] and shares == {"known": {"2016": 0.5}, "explained": {"2016": 0.75}}


def test_a_symbol_that_changed_hands_does_not_give_the_trade_to_its_older_owner():
    """S was the first company's until 2018, the second's from 2024, who was T before and is NEW since 2026: a trade of 2023 is the second's. The same when S was taken only after the price files end."""
    who = mm.Companies()
    for n, day in enumerate(pd.bdate_range("2017-01-02", "2025-03-07", freq="20B")):
        first = "S" if day < pd.Timestamp("2018-06-01") else "S1"
        second = "T" if day < pd.Timestamp("2024-06-01") else "S"
        who.day(str(day.date()), [(first, "INE1"), (second, "INE2")])
        assert n < 200
    assert who.find({"symbol": "S", "day": "2017-05-05"}) == "INE1" and who.find({"symbol": "S", "day": "2025-01-31"}) == "INE2"
    assert ot.whose("NEW", "2023-05-05", who, {"NEW": [(pd.Timestamp("2026-01-05"), "S")]}) == "INE2"
    late = mm.Companies()
    for day in pd.bdate_range("2017-01-02", "2025-03-07", freq="20B"):
        late.day(str(day.date()), [("S" if day < pd.Timestamp("2018-06-01") else "S1", "INE1"), ("T", "INE2")])
    assert ot.whose("NEW", "2023-05-05", late, {"NEW": [(pd.Timestamp("2026-01-05"), "S")], "S": [(pd.Timestamp("2025-06-02"), "T")]}) == "INE2"


def lists(main=1200, day="06-OCT-2008", renamed="NAME OF THE COMPANY,OLD SYMBOL,NEW SYMBOL,EFFECTIVE DATE"):
    """The exchange's three lists."""
    head = "SYMBOL,NAME, SERIES, DATE OF LISTING\n"
    return {ot.RENAMED: renamed + "\n" + "Old Company, OLD ,NEW,01-JAN-2026\nOld Company,OLDER,NEW,01-JAN-2020\n" + "X,Y,Z,02-JAN-2019\n" * 600,
            ot.SMALL: head + "".join(f"SM{i},Small,ST,24-Dec-26\n" for i in range(150)),
            ot.MAIN: head + "LATER,Later Limited,EQ,17-JUL-2025\nEDGE,Edge Limited,EQ,07-MAR-2025\nNODAY,No Day,EQ,-\n" + "".join(f"M{i},Main,EQ,{day}\n" for i in range(main))}


def test_the_exchanges_lists_of_names():
    """Renamed (oldest first), small, and listed after the files end; one line without a day explains nothing. A list that is missing, short, lacks a column or has other days is refused; exchanged columns are read by name."""
    get = lambda found: lambda url: (200, found[url].encode("latin-1")) if url in found else (404, b"")
    renames, outside = ot.names(get(lists()))
    assert renames["NEW"] == [(pd.Timestamp("2020-01-01"), "OLDER"), (pd.Timestamp("2026-01-01"), "OLD")]
    assert {"LATER", "SM0", "SM149"} <= outside and not {"EDGE", "M0", "SYMBOL", "NODAY"} & outside
    assert "OLD" in ot.names(get(lists(renamed="NAME OF THE COMPANY,NEW SYMBOL,OLD SYMBOL,EFFECTIVE DATE")))[0]
    for broken in (lists(main=10), lists(day="2008/10/06"), lists(renamed="NAME,OLD,NEW,DATE"), {k: v for k, v in lists().items() if k != ot.RENAMED}):
        with pytest.raises(RuntimeError, match="nseindia"):
            ot.names(get(broken))


def test_the_two_sides(monkeypatch):
    """Half a year of sessions, 1 crore more one way than the other, only stocks of the month; fewer than LEAST: nobody."""
    monkeypatch.setattr(ot, "LEAST", 2)
    days = pd.bdate_range("2016-01-01", periods=200)
    net = pd.DataFrame(0.0, index=days, columns=list("ABCDE"))
    net.loc[days[10], ["A", "B", "C"]] = [1e7, 2e7, 5e7]
    net.loc[days[20], ["B", "D", "E"]] = [-1.5e7, -1e7, -3e7]
    ranking = pd.DatetimeIndex([days[9], days[30], days[10 + ot.WINDOW - 1], days[10 + ot.WINDOW]])
    inside = pd.DataFrame(True, index=ranking, columns=net.columns)
    inside.loc[days[30], "E"] = False
    held = ot.sides(net, inside)
    names = lambda side: [list(held[side].columns[row]) for row in held[side].to_numpy()]
    assert names("bought") == [[], ["A", "C"], ["A", "C"], []]          # B: only half a crore; then the window has passed
    assert names("sold") == [[], [], ["D", "E"], ["B", "D", "E"]]       # E was no stock of the month, so D alone was too few; B's purchase has left the window


def test_a_month_without_names_counts_as_nothing_but_the_cost_of_getting_out():
    """Two stocks, one month apart: in, out, in again and out at the end."""
    index, columns = pd.date_range("2016-01-31", periods=4, freq="ME"), list("AB")
    after = pd.DataFrame([[0.10, 0.0], [0.2, 0.2], [0.0, 0.04], [0.0, 0.0]], index=index, columns=columns)
    hold = pd.DataFrame([[True, False], [False, False], [True, True], [False, True]], index=index, columns=columns)
    months = ot.against(hold, after, pd.DataFrame(True, index=index, columns=columns))
    assert np.allclose(months["ahead"], [5.0, 0.0, 0.0, 0.0]) and months["stocks"].tolist() == [1, 0, 2, 1]
    assert np.allclose(months["traded"], [1.0, 1.0, 1.0, 0.5 / 1.02 + (1 - 0.52 / 1.02) + 1.0])


def test_the_cost_counts_against_both_sides():
    """1% ahead every month and everything traded twice: 0.5 off; the sold side must be behind by more than its cost."""
    days = mm.rankings(pd.bdate_range("2015-12-01", "2025-03-07"))[:mm.MONTHS]
    months = pd.DataFrame({"ahead": 1.0, "traded": 2.0, "stocks": 12}, index=days)
    up, down = ot.look(months, 1), ot.look(months.assign(ahead=-1.0), -1)
    assert up == down and round(up["after_cost"], 9) == round(up["low"], 9) == 0.5 and up["status"] == "CANDIDATE"
    assert ot.look(months, -1)["after_cost"] == -1.5
    late = months.assign(ahead=np.where(days < mm.HALF, 3.0, 0.4))
    assert ot.look(late, 1)["low"] > 0 and ot.look(late, 1)["status"] == "NOT SHOWN"          # all of it before July 2020


def plant(edge):
    """(prices, net trades): promoters of the first quarter of the stocks buy every month, those of the last quarter sell; the first half drifts up by `edge` a day, the rest down."""
    t = market(edge=edge)
    net = pd.DataFrame(0.0, index=t["close"].index, columns=t["close"].columns)
    net.iloc[::20, :20], net.iloc[::20, -20:] = 2e6, -2e6
    return t, net


@pytest.mark.parametrize("edge,status", [(0.0006, "CANDIDATE"), (0.0, "NOT SHOWN"), (-0.0006, "NOT SHOWN")])
def test_a_planted_edge_is_found_on_both_sides_and_only_then(edge, status):
    """The whole study on an invented market."""
    t, net = plant(edge)
    step = rh.returns(t["close"], {})
    inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index))
    out = ot.study(net, step, t, inside)
    assert out["bought"]["status"] == out["sold"]["status"] == status and out["bought"]["months"] == mm.MONTHS
    for side in ("bought", "sold"):
        seen = out[side]["described"]
        assert np.sign(round(seen["before_cost"], 1)) in ((np.sign(edge),) if edge else (-1, 0, 1)) and seen["before_cost"] > out[side]["after_cost"] and seen["stocks"] == 20
        assert (seen["stocks_that_went_the_way"] - 50) * np.sign(edge) >= 0
    json.dumps(out)


def test_the_check_tells_no_return_and_says_whether_the_look_may_run():
    """Counts, months with enough names; a year with too many unknown companies or a side without names: not ready."""
    t, net = plant(0.0)
    inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index))
    found, left = ot.trades([told()])
    told_by = lambda share: {"known": {"2016": 0.5}, "explained": {"2016": share}}
    out = ot.check(found, left, told_by(0.95), net, inside)
    assert out["ready"] and out["months"] == mm.MONTHS and out["stocks"]["sold"]["2018"] == 20.0 and out["trades"] == {"2016": 1}
    assert not ot.check(found, left, told_by(0.8996), net, inside)["ready"]          # shown as 0.9, still too few
    assert not ot.check(found, left, told_by(0.89), net, inside)["ready"] and not ot.check(found, left, told_by(1.0), net.clip(lower=0), inside)["ready"]
    assert not {"after_cost", "low", "before_cost"} & set(json.dumps(out).replace('"', " ").split())


def test_a_missing_week_is_no_quiet_week():
    """An empty or broken answer is asked again and then refused; before December 2015 an empty week is real."""
    answers = [(200, b"[]"), (200, b"<html>"), (503, b""), (200, json.dumps({"data": [told()]}).encode())]
    get = lambda url: answers.pop(0)
    waits = []
    assert len(ot.asked(get, dt.date(2016, 8, 1), dt.date(2016, 8, 7), waits.append)) == 1 and waits == list(ot.WAITS)
    with pytest.raises(RuntimeError, match="2016-08-01"):
        ot.asked(lambda url: (200, b"[]"), dt.date(2016, 8, 1), dt.date(2016, 8, 7), lambda s: None)
    assert ot.asked(lambda url: (200, b'{"data": []}'), dt.date(2015, 11, 1), dt.date(2015, 11, 7), lambda s: None) == []


def test_the_command_line(monkeypatch, capsys):
    """The check prints its counts; the look refuses when the data are not ready; a list that cannot be read is exit 1."""
    t, _ = plant(0.0)
    step = rh.returns(t["close"], {})
    inside = mm.members(t["close"], t["value"], mm.rankings(t["close"].index))

    class Same:
        """Every symbol is its own company."""

        def find(self, record):
            """The symbol."""
            return record["symbol"]
    monkeypatch.setattr(ot.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(ot.mm, "ready", lambda get, folder: (Same(), t, step, inside, {}))
    monkeypatch.setattr(ot, "names", lambda get: ({}, set()))
    monkeypatch.setattr(ot, "asked", lambda get, a, b: [told(who="Director")])
    assert ot.main(["--check"]) == 1
    lines = lambda get, a, b: [told(symbol=f"S{i:03d}", date=f"{a:%d-%b-%Y} 10:00", shares="10000", how=how, kind=kind, acqfromDt=str(a)) for i in range(80) for how, kind in ([("Market Purchase", "Buy")] if i < 20 else [("Market Sale", "Sell")] if i >= 60 else [])]
    monkeypatch.setattr(ot, "asked", lines)
    assert ot.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["known"]["2016"] == 1.0
    monkeypatch.setattr(ot, "LEAST", 21)
    assert ot.main(["--study"]) == 1 and not capsys.readouterr().out
    monkeypatch.setattr(ot, "LEAST", 5)
    monkeypatch.setattr(ot, "LEAST_NET", 1e5)
    assert ot.main(["--study"]) == 0 and set(json.loads(capsys.readouterr().out)) == {"version", "bought", "sold"}


def test_the_program_keeps_to_the_rules():
    """The numbers of the rules file are those of the program."""
    rules = RULES.read_text(encoding="utf-8")
    assert (ot.WINDOW, ot.LEAST_NET, ot.LEAST, ot.TOLD_BY, ot.SEED, ot.POINTS[0]) == (126, 1e7, 10, dt.time(15, 0), 20270103, 0.3125)
    for words in ("last 126 sessions", "at least 1 crore", "fewer than 10", "up to 15:00", "seed 20270103", "0.3125%", "10,000 draws", "110 months", "at least 90%", "1 November 2015"):
        assert words in rules, words
    assert ot.rl.DRAWS == 10_000 and mm.MONTHS == 110 and ot.POINTS[1] == 100 - ot.POINTS[0] and ot.TOLD == (dt.date(2015, 11, 1), dt.date(2025, 1, 31))

"""What the ended practice trades show, on invented trades: groups, runs, the plan kept or not, one large bet, and the page with them."""
import datetime as dt

import pytest

import equity_positions as journal
import practice as pr
import practice_review as rev
from tests import test_practice
from tests.test_practice import NOW, Book, trade

page = test_practice.page          # the fixture that opens the page


def done(result, entry=100, stop=None, days=0, **more):
    """An ended share trade of ten that left `result` rupees a share higher."""
    return trade(entry=entry, leave=entry + result, days=days, stop=stop, target=None, **more)


def test_the_name_behind_a_trade():
    assert rev.name_of(trade(label="M&M")) == "M&M" and rev.name_of(trade("option", label="NIFTY 50 25000 call 29 Dec 2026")) == "NIFTY 50" and rev.name_of(trade("option", label="AAA 102.5 put 29 Dec 2026")) == "AAA"
    assert rev.name_of(trade("future", label="BAJAJ-AUTO future 25 Jan 2027")) == "BAJAJ-AUTO" and rev.name_of(trade("future", label="NIFTY25JANFUT")) == "NIFTY" and rev.name_of(trade("future", label="NIFTYNXT5027JANFUT")) == "NIFTYNXT50"


def test_groups_add_up_and_small_ones_are_called_luck():
    ended = [done(10), done(-10, label="BBB", days=3, instrument_key="L"), done(5)]
    found = rev.groups(ended)
    total = sum(rev.after(t) for t in ended)
    for way, table in found.items():
        assert table["trades"].sum() == 3 and table["after costs, ₹"].sum() == pytest.approx(total) and set(table["what it says"]) == {"mostly luck"}, way
    assert found["Stock"]["Stock"].tolist() == ["AAA", "BBB"] and found["Weekday"]["Weekday"].tolist() == ["Monday", "Friday"] and found["Hour it began"]["Hour it began"].tolist() == ["11:00"]
    assert rev.line([10.0, -5.0])["gains for each rupee lost"] == 2.0 and rev.line([10.0])["gains for each rupee lost"] is None and rev.line([0.0])["gains for each rupee lost"] is None and rev.line([1.0] * 30)["what it says"] == "worth a look"


def test_a_share_its_future_and_its_option_are_one_stock():
    """Two months of one index stand on one line too, with the shortest name."""
    of = {"behind_key": "NSE_EQ|X", "stop": None, "target": None}
    ended = [done(5, instrument_key="NSE_EQ|X"), trade("option", leave=90, label="AAA 105 call 29 Dec 2026", **of), *(trade("future", leave=101, label=x, behind_key="NSE_INDEX|Nifty 50", stop=None, target=None) for x in ("NIFTY26DECFUT", "NIFTY27JANFUT"))]
    assert rev.groups(ended)["Stock"][["Stock", "trades"]].to_numpy().tolist() == [["AAA", 2], ["NIFTY", 2]]


def test_how_long_it_was_held_and_whether_it_followed_a_loss():
    """Ten minutes and more is the next line; a loss taken 30 minutes before counts, one taken later or a gain does not; two at once are not "after" each other."""
    span = lambda **x: done(5) | {"entered_at": NOW - dt.timedelta(**x)}          # noqa: E731
    assert [rev.held(span(**x)) for x in ({"minutes": 9}, {"minutes": 10}, {"hours": 1}, {"days": 1}, {"days": 7}, {"days": 8})] == ["under 10 minutes", "10 minutes to an hour", "longer, the same day", "1 to 7 days", "1 to 7 days", "over a week"]
    lost, won = done(-5), done(5)
    later = lambda n: won | {"entered_at": NOW + dt.timedelta(minutes=n), "left_at": NOW + dt.timedelta(minutes=n + 5)}          # noqa: E731
    assert rev.after_loss(later(30), [lost]) == rev.RUSHED and rev.after_loss(later(31), [lost]) == rev.CALM and rev.after_loss(later(-1), [lost]) == rev.CALM and rev.after_loss(later(5), [won]) == rev.CALM and rev.after_loss(lost, [lost]) == rev.CALM
    assert rev.groups([lost, later(5)])["After a loss"]["After a loss"].tolist() == [rev.CALM, rev.RUSHED]


def test_what_cost_the_most_needs_enough_trades():
    """Six losers in BBB against six winners in AAA: BBB is named, with the sum without it. Four are too few, and a table of one line says nothing."""
    good, bad = [done(10) for _ in range(6)], [done(-10, label="BBB", instrument_key="L") for _ in range(6)]
    said = rev.costliest({"Stock": rev.groups(good + bad)["Stock"]})
    assert "stock, BBB" in said and "6 of 12 trades" in said and pr.rupees(6 * rev.after(good[0])) in said and "bad luck" in said
    assert rev.costliest({"Stock": rev.groups(good + bad[:4])["Stock"]}) == "" and rev.costliest({"Kind": rev.groups(bad)["Kind"]}) == "" and rev.costliest(rev.groups(good)) == ""


def test_the_run_goes_by_the_time_of_leaving():
    ended = [done(r) | {"left_at": NOW + dt.timedelta(hours=n)} for n, r in enumerate([20, -5, -5, -5, 20, -5])]
    found = rev.run(list(reversed(ended)))
    loss, gain = -rev.after(done(-5)), rev.after(done(20))
    assert found["longest"] == 3 and found["now"] == 1 and found["fall"] == pytest.approx(4 * loss - gain) and found["deepest"] == pytest.approx(max(3 * loss, 4 * loss - gain)) and found["usual"] >= 1
    assert rev.run([])["longest"] == 0 and rev.run([done(5)])["usual"] is None


def test_was_the_plan_kept():
    assert rev.plan_kept(done(-5), 500) == [rev.NO_STOP] and rev.plan_kept(done(-5, stop=95), 500) == [rev.KEPT] and rev.plan_kept(done(8, stop=95), 500) == [rev.KEPT]
    assert rev.plan_kept(done(-20, stop=95), 500) == [rev.LOST_MORE] and rev.plan_kept(done(-20, stop=95), 20) == [rev.TOO_LARGE, rev.LOST_MORE] and rev.plan_kept(done(8, stop=95), 0) == [rev.KEPT]
    short = trade("future", long=False, leave=103, stop=102, target=None)
    assert rev.planned_loss(short) > 20 and rev.plan_kept(short, 0) in ([rev.KEPT], [rev.LOST_MORE])
    bought = trade("option", entry=5, leave=0, stop=None, target=None)
    assert rev.planned_loss(bought) == pytest.approx(-rev.after(bought)) and rev.plan_kept(bought, 1000) == [rev.NO_STOP] and rev.plan_kept(bought, 20) == [rev.NO_STOP, rev.TOO_LARGE]
    said = rev.plan_words([done(-20, stop=95), done(5, stop=95), done(5)], 500)
    assert "**1 of 3** went by the plan." in said and "it lost more than planned (1)" in said and "cost you ₹" in said and rev.plan_words([], 1) == ""


def test_three_the_same_way_in_one_sector_are_one_bet():
    sector = {"K": "Power", "NSE_EQ|X": "Power"}
    going = [trade(), trade("future"), trade("option")]
    assert "**3 of your 3 open trades need Power to rise**" in rev.one_bet(going, sector)[0]
    assert rev.one_bet(going[:2], sector) == [] and rev.one_bet([*going[:2], trade("option", is_call=False)], sector) == [] and rev.one_bet(going, {}) == []


def test_a_plan_on_the_wrong_side_is_refused():
    assert pr.plan(100.0, True, 95.0, 0.0) == {"stop": 95.0, "target": None} and pr.plan(100.0, False, 105.0, 90.0) == {"stop": 105.0, "target": 90.0}
    for bad in ((True, 100.0, 0.0), (True, 0.0, 99.0), (False, 99.0, 0.0), (False, 0.0, 101.0)):
        with pytest.raises(ValueError, match="must be"):
            pr.plan(100.0, *bad)


def test_the_page_keeps_the_plan_and_shows_the_review(page):
    """The stop is stored with the trade; a wrong one begins nothing; the review stands once a trade has ended."""
    out = page()
    out.number_input(key="share_stop").set_value(150.0).run()
    out.button(key="share_go").click().run()
    assert not out.exception and Book.done == [] and "must be below" in out.warning[0].value
    out.number_input(key="share_stop").set_value(90.0).run()
    out.button(key="share_go").click().run()
    assert not out.exception and Book.done[0]["stop"] == 90.0 and Book.done[0]["target"] is None and any("If your stop is reached you lose about ₹" in i.value for i in [*out.info, *out.warning])
    assert out.number_input(key="share_stop").value == 0.0
    shown = page([trade(stop=99.5), done(-20, stop=95), done(5)])
    assert not shown.exception and any("Your stop of ₹99.50 is reached" in e.value for e in shown.error) and {"Did I follow my plan?", "What my trades show"} <= {s.value for s in shown.subheader}
    assert any("stop ₹99.50" in m.value for m in shown.markdown) and not any("Did I follow" in s.value for s in page([trade()]).subheader)


def test_the_store_knows_the_plan():
    assert journal.PRACTICE[-2:] == ("stop", "target")


def test_how_many_trades_tell_skill_from_luck():
    """(2.8 x swing / average) squared, by hand; nothing for a few trades, an average of nothing or no swing."""
    import statistics
    results = [100.0, -50.0, 80.0, -40.0, 60.0]
    need = rev.trades_needed(results)
    assert need == -int(-(2.8 * statistics.stdev(results) / 30.0) ** 2 // 1) and need == rev.trades_needed([-r for r in results])
    assert rev.trades_needed([5.0]) is None and rev.trades_needed([5.0, 5.0]) is None and rev.trades_needed([5.0, -5.0]) is None
    assert rev.needed_words(results[:4]) == "" and f"about {need} trades" in rev.needed_words(results) and "you have 5" in rev.needed_words(results)
    assert "probably not luck alone" in rev.needed_words(results * 20) and "thousands of trades" in rev.needed_words([100.0, -99.9] * 5)


def test_the_page_says_how_many_trades_are_needed(page):
    """It stands above the groups once five trades have ended."""
    app = page([done(x) for x in (10, -5, 8, -4, 6)])
    assert not app.exception and any("Skill or luck?" in m.value for m in app.markdown)

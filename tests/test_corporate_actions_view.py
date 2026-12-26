"""Corporate actions beside a price history: every number here is invented and worked out by hand."""
import datetime as dt

import pandas as pd
import pytest

import corporate_actions_view as cav

DAYS = pd.bdate_range("2026-11-02", periods=20)        # Mon 2 Nov to Fri 27 Nov 2026
EX = DAYS[10].date()                                    # 16 Nov 2026


def history(before, after):
    """Ten flat bars at `before`, then ten at `after`."""
    close = pd.Series([before] * 10 + [after] * 10, index=DAYS, dtype=float)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": 1000.0})


def action(kind, day=EX, **kw):
    """One stored row."""
    return {"action_type": kind, "ex_date": day, "ratio": None, "amount": 0, "details": [], **kw}


def split(old, new, day=EX):
    """A stored split with its face values, as the provider writes them."""
    return action("Split", day, ratio=f"{new}:{old}", details=[{"name": "Old face value", "value": str(old)}, {"name": "New face value", "value": str(new)}])


def checks(rows, bars, as_of="2026-11-27"):
    """(list of check texts, missed)."""
    table, missed = cav.review(rows, bars, as_of)
    return list(table["check"]), missed


def test_an_unadjusted_bonus_is_missed_and_corrected_and_an_adjusted_one_is_left_alone():
    """1:1 halves the price. History 100 then 50: missed, and the correction makes every close 50 (volume before doubles). History 50 then 50: already in."""
    text, missed = checks([action("Bonus", ratio="1:1")], history(100, 50))
    assert text == ["MISSED by the price history: corrected on this page"] and len(missed) == 1
    fixed = cav.correct(history(100, 50), missed, "2026-11-27")
    assert (fixed["Close"] == 50).all() and fixed["Volume"].iloc[0] == 2000 and fixed["Volume"].iloc[-1] == 1000
    text, missed = checks([action("Bonus", ratio="1:1")], history(50, 50))
    assert text == ["already in the price history"] and missed == []
    same = history(50, 50)
    assert cav.correct(same, [], "2026-11-27") is same


def test_the_tolerance_is_ten_percent_of_the_uncorrected_price():
    """1:1 on 100: 55 is exactly 10% above 50 and counts as missed; 56 does not; 45 does; 44 does not."""
    for after, hit in ((55, True), (56, False), (45, True), (44, False)):
        assert bool(checks([action("Bonus", ratio="1:1")], history(100, after))[1]) is hit


def test_split_and_consolidation_read_the_stored_face_values():
    """10 to 2 gives a factor of 0.2 (100 to 20 is missed); 1 to 10 is a consolidation, factor 10; a split without face values is not checked."""
    table, missed = cav.review([split(10.0, 2.0)], history(100, 20), "2026-11-27")
    assert table["price_factor"].iloc[0] == pytest.approx(0.2) and len(missed) == 1
    table, missed = cav.review([split(1.0, 10.0)], history(10, 100), "2026-11-27")
    assert table["price_factor"].iloc[0] == pytest.approx(10.0) and "Consolidation" in table["action"].iloc[0] and len(missed) == 1
    assert checks([action("Split", ratio="2:10")], history(100, 20)) == (["not checked by this page"], [])


def test_two_actions_on_one_day_are_judged_together():
    """Bonus 1:1 and split 10 to 5 on one day: together 0.25. 100 to 25 misses both, and correcting both gives 25 throughout; 100 to 50 matches neither, so nothing is changed."""
    rows = [action("Bonus", ratio="1:1"), split(10.0, 5.0)]
    text, missed = checks(rows, history(100, 25))
    assert len(missed) == 2 and all(t.startswith("MISSED") for t in text)
    assert cav.correct(history(100, 25), missed, "2026-11-27")["Close"].tolist() == [25.0] * 20
    assert checks(rows, history(100, 50))[1] == []


def test_a_small_bonus_is_never_judged():
    """1:10 moves the price by 9%, inside a normal bad day: said so, never corrected. 1:4 (factor exactly 0.8) is judged."""
    assert checks([action("Bonus", ratio="1:10")], history(110, 100)) == (["too small to tell from a normal day"], [])
    assert len(checks([action("Bonus", ratio="1:4")], history(100, 80))[1]) == 1


def test_the_two_percent_dividend_rule_uses_the_close_before_the_ex_date():
    """2 on a close of 100 is exactly 2%: strikes adjusted. 1.99 is not. The close after the ex-date plays no part."""
    text, missed = checks([action("Dividend", amount=2)], history(100, 60))
    assert text == ["2.00% of the close before: F&O strikes are adjusted (2% rule)"] and missed == []
    assert checks([action("Dividend", amount=1.99)], history(100, 60))[0] == ["1.99% of the close before: below 2%, F&O strikes are not adjusted"]


def test_future_old_and_unreadable_actions_are_named_and_never_applied():
    """A future bonus is still to come even when bars exist after it; one before the history is left out; a rights issue is not checked. Newest first."""
    rows = [action("Rights Issue", DAYS[5].date(), ratio="3:4"), action("Bonus", dt.date(2026, 12, 7), ratio="1:1"), action("Bonus", dt.date(2026, 1, 5), ratio="1:1")]
    table, missed = cav.review(rows, history(100, 50), "2026-11-27")
    assert list(table["check"]) == ["still to come", "not checked by this page"] and missed == [] and list(table["ex_date"]) == ["2026-12-07", DAYS[5].date().isoformat()]
    text, missed = checks([action("Bonus", ratio="1:1")], history(100, 50), as_of=DAYS[9])
    assert text == ["still to come"] and missed == []
    assert len(checks([action("Bonus", ratio="1:1")], history(100, 50), as_of=EX)[1]) == 1      # on the ex-date itself it is judged


def test_a_past_ex_date_with_no_price_after_it_is_unjudged_not_still_to_come():
    """A suspended stock whose last bar is 13 Nov and a bonus on 16 Nov: judged on 27 Nov it has no price to judge by; judged on 13 Nov it is still to come."""
    bars = history(100, 50).iloc[:10]
    assert checks([action("Bonus", ratio="1:1")], bars) == (["no price since the ex-date, so it cannot be judged"], [])
    assert checks([action("Bonus", ratio="1:1")], bars, as_of=DAYS[9]) == (["still to come"], [])


def test_no_rows_give_an_empty_table_with_its_columns():
    """Nothing stored: an empty table, nothing missed."""
    table, missed = cav.review([], history(100, 100), "2026-11-27")
    assert table.empty and list(table.columns) == cav.COLUMNS and missed == []


def test_an_index_with_a_time_zone_is_read_by_its_own_day():
    """IST midnight stamps keep their own calendar day."""
    bars = history(100, 50)
    bars.index = bars.index.tz_localize("Asia/Kolkata")
    assert len(cav.review([action("Bonus", ratio="1:1")], bars, "2026-11-27")[1]) == 1


def test_an_unreadable_action_on_the_same_day_leaves_the_day_unjudged():
    """Bonus 1:1 beside a split with no face values, 100 to 50: the split's effect is unknown, so nothing is called missed or corrected."""
    text, missed = checks([action("Bonus", ratio="1:1"), action("Split", ratio="2:10")], history(100, 50))
    assert text == ["not judged: another action that day could not be read", "not checked by this page"] and missed == []


def test_a_dividend_still_to_come_or_without_a_later_price_gets_no_percentage():
    """The close just before the ex-date is not known yet, so no share and no strike decision is stated."""
    assert checks([action("Dividend", dt.date(2026, 12, 7), amount=5)], history(100, 100))[0] == ["still to come"]
    assert checks([action("Dividend", amount=5)], history(100, 100).iloc[:10])[0] == ["no price since the ex-date, so it cannot be judged"]


def test_a_dividend_before_a_later_bonus_is_compared_with_the_price_of_its_own_day():
    """Traded at 100 when 1.50 went ex; a later 1:1 bonus already in the history shows that close as 50. The share is 1.5% (below 2%), not 3%. If the history MISSED the bonus the close is still 100: 1.5% again.
    A later split that could not be read leaves the dividend unjudged; a later one still to come changes nothing."""
    early = DAYS[5].date()
    dividend = action("Dividend", early, amount=1.5)
    for bars in (history(50, 50), history(100, 50)):
        table, _ = cav.review([dividend, action("Bonus", ratio="1:1")], bars, "2026-11-27")
        assert table.set_index("ex_date").loc[early.isoformat(), "check"].startswith("1.50% of the close before: below 2%")
    assert checks([dividend, action("Split", ratio="2:10")], history(50, 50))[0][1].startswith("not judged: another action")
    assert checks([dividend, action("Bonus", dt.date(2026, 12, 7), ratio="1:1")], history(100, 100))[0][1].startswith("1.50%")
    two = [dividend, action("Bonus", DAYS[8].date(), ratio="1:1"), action("Bonus", ratio="1:1")]
    assert checks(two, history(25, 25))[0][2].startswith("1.50%")


def test_a_dividend_before_a_split_without_a_price_yet_is_not_judged():
    """Seen live on 23 Dec 2026: the provider had already divided Bosch's older prices by 20 on the split day, before its first new bar. Whether it has is not known from the bars, so an older dividend gets no percentage.
    The dividend of a day still to come, or one with only a dividend after it, is judged as before."""
    early, today = action("Dividend", DAYS[5].date(), amount=2.7), dt.date(2026, 11, 30)          # the Monday after the last bar
    text, _ = checks([early, split(10.0, 2.0, today)], history(100, 100), as_of="2026-11-30")
    assert text == ["no price since the ex-date, so it cannot be judged", "not judged: another action that day or later could not be checked"]
    assert checks([early, split(10.0, 2.0, today)], history(100, 100))[0] == ["still to come", "2.70% of the close before: F&O strikes are adjusted (2% rule)"]
    assert checks([early, action("Dividend", today, amount=1)], history(100, 100), as_of="2026-11-30")[0][1].startswith("2.70%")


def test_a_dividend_before_a_bonus_too_small_to_check_is_not_judged():
    """2.10 on a shown close of 100 is 2.1%; if the later 1:10 bonus is already in the history the real close was 110 and the share 1.9%. Which side of 2% it fell cannot be told, so nothing is claimed. A second dividend later on changes nothing."""
    early = action("Dividend", DAYS[5].date(), amount=2.1)
    assert checks([early, action("Bonus", ratio="1:10")], history(100, 100))[0][1].startswith("not judged: another action")
    assert checks([early, action("Dividend", amount=1)], history(100, 100))[0][1].startswith("2.10%")


def test_a_dividend_on_the_same_day_as_a_bonus_uses_the_price_before_both():
    """Traded at 200, then a 1:1 bonus and 3 rupees a share on one day; the history already shows 100. The share is 3 / 200 = 1.5%, not 3%. If the history missed the bonus the close still reads 200: 1.5% again."""
    rows = [action("Bonus", ratio="1:1"), action("Dividend", amount=3)]
    assert checks(rows, history(100, 100))[0][1].startswith("1.50% of the close before: below 2%") and checks(rows, history(200, 100))[0][1].startswith("1.50%")
    assert checks([action("Split", ratio="2:10"), action("Dividend", amount=3)], history(100, 100))[0][1].startswith("not judged: another action")


def test_a_broken_detail_entry_is_skipped():
    """The archive may hold a null inside the detail list: the split still reads its face values."""
    row = split(10.0, 2.0)
    row["details"] = [None, *row["details"], "x"]
    assert cav.purpose(row) == "Face Value Split From Rs 10.0 To Rs 2.0"


def nse(words, day=EX, seen=1):
    """One row of NSE's own list."""
    return {"symbol": "AAA", "ex_date": day, "purpose": words, "observed_at": seen}


def words(rows):
    """What `combine` keeps, as text."""
    return sorted(cav.purpose(r) for r in rows)


def test_one_action_told_by_two_sources_counts_once_and_nse_wins():
    """Same kind the same day (even with another ratio), or the same action up to 7 days apart: the provider's row goes. Eight days apart, another ratio on another day, or another kind: both stay."""
    listed = nse("Bonus 1:1")
    for row in (action("Bonus", ratio="1:1"), action("Bonus", ratio="2:1"), action("Bonus", EX + dt.timedelta(days=7), ratio="1:1"), action("Bonus", EX - dt.timedelta(days=7), ratio="1:1")):
        assert words(cav.combine([row], [listed])) == ["Bonus 1:1"], row
    for row in (action("Bonus", EX + dt.timedelta(days=8), ratio="1:1"), action("Bonus", EX + dt.timedelta(days=1), ratio="2:1"), action("Dividend", amount=2)):
        assert len(cav.combine([row], [listed])) == 2, row
    assert words(cav.combine([action("Rights", ratio="1:4")], [nse("Rights 1:4 @ Premium Rs 5/-")])) == ["Rights 1:4 @ Premium Rs 5/-"]          # neither can be read: same day and same first word
    assert len(cav.combine([action("Rights", ratio="1:4")], [nse("Demerger")])) == 2          # two different things on one day
    assert len(cav.combine([action("Rights", EX + dt.timedelta(days=1))], [nse("Demerger")])) == 2
    assert cav.combine([action("Bonus", ratio="1:1")], []) == [action("Bonus", ratio="1:1")]


def test_a_corrected_bonus_replaces_the_first_and_a_buy_back_is_left_out():
    """NSE rewrote 1:1 as 2:1: the later reading counts, whatever the order read. A bonus and a split on one day are two actions. Two dividends stay two. A buy-back moves no price basis."""
    assert words(cav.combine([], [nse("Bonus 2:1", seen=2), nse("Bonus 1:1")])) == ["Bonus 2:1"]
    split_words = "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"
    assert words(cav.combine([], [nse("Bonus 3:1"), nse(split_words)])) == ["Bonus 3:1", split_words]
    assert len(cav.combine([], [nse("Dividend - Rs 1 Per Share"), nse("Special Dividend - Rs 2 Per Share")])) == 2 and cav.combine([], [nse("Buy Back"), nse("Buyback")]) == [] and cav.combine([action("Buy Back"), action("BuyBack")], []) == []


def test_a_rewritten_dividend_is_one_payment_and_equal_ones_on_other_days_stay():
    """Rs 1.50 rewritten as Rs. 1.50, or corrected to 1, is one payment, the later reading; a special one beside it is another. The provider's equal dividend two days later is its own payment."""
    for later in ("Dividend - Rs. 1.50 Per Share", "Dividend - Re 1/- Per Share"):
        assert words(cav.combine([], [nse(later, seen=2), nse("Dividend - Rs 1.50 Per Share")])) == [later]
    assert len(cav.combine([], [nse("Dividend - Rs 1.50 Per Share"), nse("Special Dividend - Rs 1.50 Per Share")])) == 2
    assert len(cav.combine([action("Dividend", EX + dt.timedelta(days=2), amount=1.5)], [nse("Dividend - Rs 1.50 Per Share")])) == 2


def test_a_bonus_and_a_split_on_one_day_are_judged_together():
    """3:1 bonus and 10 to 2: one share becomes 20. 2,000 then 100 is missed on both rows and corrected to 100 throughout."""
    rows = cav.combine([], [nse("Bonus 3:1"), nse("Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share")])
    text, missed = checks(rows, history(2000, 100))
    assert len(missed) == 2 and all(t.startswith("MISSED") for t in text) and cav.correct(history(2000, 100), missed, "2026-11-27")["Close"].round(6).eq(100).all()


def test_the_two_percent_rule_takes_the_days_dividends_together():
    """One and a half and 1 on a close of 100 are 2.5%: strikes are adjusted, though neither reaches 2% alone. A dividend of another day is not added."""
    rows = [nse("Dividend - Rs 1.50 Per Share"), nse("Special Dividend - Re 1 Per Share"), nse("Dividend - Re 1 Per Share", DAYS[5].date())]
    text, _ = checks(cav.combine([], rows), history(100, 100))
    assert [t.split(" ")[0] for t in text] == ["2.50%", "2.50%", "1.00%"] and "are adjusted" in text[0] and "not adjusted" in text[2]

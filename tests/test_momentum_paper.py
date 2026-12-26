"""Paper portfolio of the PREREG4 momentum list (momentum_paper.py) and its page (pages/Momentum_List.py)."""
from __future__ import annotations

import ast
import datetime as dt
import math
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import momentum_list as ml
import momentum_paper as paper

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "Momentum_List.py"
SESSIONS = list(pd.bdate_range("2026-11-02", "2028-02-29"))
COSTS = {"brokerage": 20.0, "slippage": 0.0005, "dp_charge": 20.0}


def report(cutoff: str, top: list[str], f1: bool | None = True, members: dict[str, str] | None = None,
           checked: str = "", basis: str = "announcement") -> dict:
    """A frozen rank report as momentum_list writes it (only the fields the paper portfolio reads). F1 runs on
    `checked` (default C + 30 days, so the switch is at the next close: 31 Dec / 1 Jul in this fixture), from NSE's
    announcement by default: a constituent-file F1 can run only from C + 31 days (momentum_list.F1_WAIT_DAYS)."""
    section = {"top": top, "rows": [{"symbol": s, "score": 2.0, "r6": 0.1, "r12": 0.2, "sigma": 0.3}
                                    for s in top], "rank": {s: i + 1 for i, s in enumerate(top)}, "next": []}
    if f1 is not None:
        section["f1"] = {"overlap": 30 if f1 else 10, "pass": f1, "missed": {}, "extra": []}
    members = members or {s: f"NSE_EQ|{s}" for s in ["A", "B", "C", "D", "E"]}
    frozen = {"cutoff": cutoff, "status": "COMPLETE", "ranked": 180, "jump_guarded": [],
              "members_list": [[s, k] for s, k in members.items()], "variant_A": section}
    if f1 is not None:
        frozen["f1_run"] = checked or (dt.date.fromisoformat(cutoff) + dt.timedelta(days=30)).isoformat()
        frozen["official"] = {"url": "u", "symbols_sha256": "x", "basis": basis}
    return frozen


def bars(prices: dict[str, pd.Series]):
    """load(key) over flat-priced series unless a series is given (index keys included)."""
    def load(key: str) -> pd.DataFrame:
        """Bars for `key`: the given series, else a flat 100."""
        if key in prices:
            return pd.DataFrame({"Close": prices[key]})
        return pd.DataFrame({"Close": pd.Series(100.0, index=SESSIONS)})
    return load


def flat(value: float = 100.0, *, skip: str = "", until: str = "") -> pd.Series:
    """A flat price series, optionally without one day or ending at a day."""
    days = [s for s in SESSIONS if str(s.date()) != skip and (not until or str(s.date()) <= until)]
    return pd.Series(value, index=days)


def run(reports, today, prices=None, **kw):
    """review_events + simulate on the fixture sessions up to `today`."""
    reviews = paper.review_events(reports, today)
    sessions = [s for s in SESSIONS if s <= pd.Timestamp(today)]
    return paper.simulate(reviews, bars(prices or {}), sessions, **(COSTS | kw))


def held(result) -> dict[str, int]:
    """Shares held per symbol."""
    return {p["symbol"]: p["shares"] for p in result["positions"]}


def on(result, day: str) -> list[dict]:
    """Trades booked on `day`."""
    return [t for t in result["trades"] if t["date"] == day]


def row(result, day: str) -> dict:
    """The value row of `day`."""
    return next(r for r in result["nav"] if r["date"] == day)


# --- costs ---------------------------------------------------------------------------------------------------

def test_order_cost_follows_the_delivery_levies():
    """STT both sides, stamp on buy, exchange + SEBI with GST, brokerage, slippage, DP on sells; bad refused."""
    fees = (20 + 100_000 * (paper.EXCHANGE + paper.SEBI)) * 1.18
    base = {"brokerage": 20.0, "slippage": 0.0005}
    assert paper.order_cost(100_000, "BUY", **base) == round(fees + 100_000 * (0.001 + 0.0005 + 0.00015), 2)
    assert paper.order_cost(100_000, "SELL", **base) == round(fees + 100_000 * (0.001 + 0.0005), 2)
    assert paper.order_cost(100_000, "BUY", **base) == 192.34
    assert paper.order_cost(100_000, "SELL", **base, dp_charge=20) == 197.34
    assert paper.order_cost(100_000, "BUY", **base, dp_charge=20) == 192.34
    for bad in ((0, "BUY"), (-1, "SELL"), (100, "HOLD")):
        with pytest.raises(ValueError):
            paper.order_cost(*bad, **base)
    for field in ("brokerage", "slippage", "dp_charge"):
        with pytest.raises(ValueError):
            paper.order_cost(100, "BUY", **(COSTS | {field: -1}))


# --- which list, when ------------------------------------------------------------------------------------------

def test_nse_cash_charge_is_the_circular_total():
    """NSE cash charge since 1 Mar 2026 (NSE/FA/73061): 306.99 + IPFT 0.01 = 307 rupees per crore each side."""
    assert paper.EXCHANGE == pytest.approx(307 / 10_000_000)
    assert paper.order_cost(10_000_000, "BUY", brokerage=0.0, slippage=0.0) == pytest.approx(
        10_000_000 * (paper.STT + paper.STAMP_BUY) + (307 + 10) * 1.18, abs=0.01)


def test_reviews_are_30_nov_2026_then_every_31_may_and_30_nov_before_today():
    """A review on today's date is not listed yet (its rank runs the next morning)."""
    assert paper.reviews_until(dt.date(2026, 11, 30)) == []
    assert paper.reviews_until(dt.date(2027, 12, 1)) == [dt.date(2026, 11, 30), dt.date(2027, 5, 31),
                                                          dt.date(2027, 11, 30)]


def test_a_review_window_closes_no_later_than_the_next_reviews_first_check_day():
    """C + 183 <= next C + 1 for every review: switches come in review order (the later review wins a tie)."""
    cutoffs = paper.reviews_until(dt.date(2031, 1, 1))
    assert all(a + dt.timedelta(days=ml.F1_LAST_DAYS) <= b + dt.timedelta(days=1)
               for a, b in zip(cutoffs, cutoffs[1:]))


@pytest.mark.parametrize("f1, status, has_list, after", [(None, "pending", False, None),
                                                          (True, "pass", True, dt.date(2026, 12, 11)),
                                                          (False, "fail", False, dt.date(2026, 12, 11))])
def test_review_events_follow_the_f1_result_and_its_run_day(f1, status, has_list, after):
    """Pass: its list after its F1 run day; fail: cash after it; no F1 yet: pending (nothing to act on)."""
    rows = paper.review_events([report("2026-11-30", ["A"], f1=f1, checked="2026-12-11")], dt.date(2027, 2, 3))
    assert [(r["review"], r["status"], r["report"] is not None, r["after"]) for r in rows] == [
        ("2026-11-30", status, has_list, after)]
    assert rows[0]["checked"] == (None if f1 is None else "2026-12-11")


def test_review_events_say_why():
    """Each status carries a reason the page shows."""
    reason = lambda reports, today: paper.review_events(reports, today)[0]["reason"]   # noqa: E731
    assert "has not run yet (frozen report not committed yet); possible until 2027-05-31" in reason([], dt.date(2026, 12, 1))
    assert "has not run yet; possible until" in reason([report("2026-11-30", ["A"], f1=None)], dt.date(2026, 12, 2))
    assert "matched NSE's list on 30 of 30 on 2026-12-30" == reason([report("2026-11-30", ["A"])],
                                                                     dt.date(2027, 1, 2))
    assert "on 10 of 30 on 2026-12-30 (pass = 24): not shown, cash" in reason(
        [report("2026-11-30", ["A"], f1=False)], dt.date(2027, 1, 2))
    errored = report("2026-11-30", ["A"], f1=None) | {"f1_error": "RuntimeError: HTTP 503"}
    assert reason([errored], dt.date(2026, 12, 12)).startswith(
        "its last check against NSE's list failed (RuntimeError: HTTP 503); possible until")


def test_a_review_not_checked_in_time_counts_as_withdrawn():
    """F1 refuses from C + 183 days: an unchecked review then turns to cash at the first close from that day."""
    reports = [report("2026-11-30", ["A"], f1=None)]
    assert paper.review_events(reports, dt.date(2027, 5, 31))[0]["status"] == "pending"
    late = paper.review_events(reports, dt.date(2027, 6, 1))[0]
    assert (late["status"], late["after"], late["report"]) == ("unchecked", dt.date(2027, 5, 31), None)
    assert "not checked against NSE's list by 2027-06-01" in late["reason"]
    result = run(reports + [report("2027-05-31", ["D", "E"])], dt.date(2027, 7, 15), capital=200_000)
    assert result["start_session"] == "2027-07-01" and set(held(result)) == {"D", "E"}
    assert [(r["status"], r["from_close"]) for r in result["reviews"]] == [("unchecked", "2027-06-01"),
                                                                           ("pass", "2027-07-01")]


def test_an_unchecked_review_sells_a_held_list():
    """Holding the November list, an unchecked May review moves to cash at the first close on or after its
    window closes (31 May 2027 + 183 days = 30 Nov 2027)."""
    reports = [report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C"], f1=None)]
    result = run(reports, dt.date(2027, 12, 3), capital=200_000)
    assert [(t["date"], t["side"]) for t in result["trades"]] == [("2026-12-31", "BUY")] * 2 + [
        ("2027-11-30", "SELL")] * 2
    assert held(result) == {} and result["list_cutoff"] is None


def test_needed_from_is_each_keys_first_check_day():
    """Each key's history must reach back to its first list's F1 run day."""
    reviews = paper.review_events([report("2026-11-30", ["A", "B"], checked="2026-12-11"),
                                   report("2027-05-31", ["B", "C"])], dt.date(2027, 7, 2))
    assert paper.needed_from(reviews) == {"NSE_EQ|A": dt.date(2026, 12, 11), "NSE_EQ|B": dt.date(2026, 12, 11),
                                          "NSE_EQ|C": dt.date(2027, 6, 30)}


def test_needed_keys_cover_every_passed_list():
    """The page loads every stock of every passed list, by instrument key; pending and failed lists add none."""
    reviews = paper.review_events([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["B", "C"])],
                                  dt.date(2027, 7, 2))
    assert paper.needed_keys(reviews) == {"NSE_EQ|A": "A", "NSE_EQ|B": "B", "NSE_EQ|C": "C"}
    assert paper.needed_keys(paper.review_events([report("2026-11-30", ["A"], f1=None)], dt.date(2027, 2, 1))) == {}
    later = paper.review_events([report("2026-11-30", ["A"]), report("2027-05-31", ["B"], f1=None),
                                 report("2027-11-30", ["C"], f1=False)], dt.date(2028, 1, 10))
    assert paper.needed_keys(later) == {"NSE_EQ|A": "A"}


def test_not_started_states_the_reason():
    """Before any list is bought the result says why (check pending, bought after the check day, failed)."""
    pending = run([report("2026-11-30", ["A", "B", "C"], f1=None)], dt.date(2026, 12, 20))
    assert pending["status"] == "NOT_STARTED" and "has not run yet" in pending["reason"]
    today = run([report("2026-11-30", ["A", "B", "C"], checked="2026-12-11")], dt.date(2026, 12, 11))
    assert today["status"] == "NOT_STARTED" and today["reason"] == (
        "the 2026-11-30 list is bought at the first close after 2026-12-11")
    assert today["next_switches"] == [{"after": "2026-12-11", "list": "2026-11-30"}]
    fail_today = run([report("2026-11-30", ["A"], f1=False, checked="2026-12-11")], dt.date(2026, 12, 11))
    assert fail_today["reason"] == "matched NSE's list on 10 of 30 on 2026-12-11 (pass = 24): not shown, cash"
    assert fail_today["next_switches"] == [{"after": "2026-12-11", "list": None}]
    failed = run([report("2026-11-30", ["A", "B", "C"], f1=False)], dt.date(2027, 1, 20))
    assert failed["status"] == "NOT_STARTED" and "not shown, cash" in failed["reason"]
    assert [r["from_close"] for r in failed["reviews"]] == ["2026-12-31"] and not failed.get("trades")
    assert run([], dt.date(2026, 11, 30))["reason"] == "the first NSE review is 2026-11-30"


def test_an_announcement_check_buys_at_the_next_close_not_the_same_day():
    """F1 from NSE's announcement on Fri 11 Dec: bought at Mon 14 Dec's close (the run's time is unknown)."""
    result = run([report("2026-11-30", ["A", "B"], checked="2026-12-11")], dt.date(2027, 1, 5), capital=200_000)
    assert result["start_session"] == "2026-12-14" and on(result, "2026-12-11") == []
    assert {t["date"] for t in result["trades"]} == {"2026-12-14"} and result["nav"][0]["date"] == "2026-12-14"
    assert result["reviews"] == [{"review": "2026-11-30", "status": "pass", "checked": "2026-12-11",
                                  "from_close": "2026-12-14", "reason": "matched NSE's list on 30 of 30 on 2026-12-11"}]


def test_two_switches_on_one_session_keep_only_the_later_review():
    """An unchecked review's cash day and the next review's list day on one close: no round trip through cash."""
    reports = [report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C"], f1=None),
               report("2027-11-30", ["A", "D"], checked="2027-12-01")]
    sessions = [s for s in SESSIONS if s <= pd.Timestamp("2027-12-10") and str(s.date()) not in (
        "2027-11-30", "2027-12-01")]
    reviews = paper.review_events(reports, dt.date(2027, 12, 10))
    result = paper.simulate(reviews, bars({}), sessions, capital=200_000, **COSTS)
    switch = on(result, "2027-12-02")
    assert [(t["symbol"], t["side"]) for t in switch] == [("B", "SELL"), ("D", "BUY")]
    assert set(held(result)) == {"A", "D"} and result["list_cutoff"] == "2027-11-30"
    assert [r["from_close"] for r in result["reviews"]] == ["2026-12-31", "2027-12-02", "2027-12-02"]
    before = paper.simulate(paper.review_events(reports, dt.date(2027, 12, 1)), bars({}),
                            [s for s in sessions if s <= pd.Timestamp("2027-12-01")], capital=200_000, **COSTS)
    assert before["next_switches"] == [{"after": "2027-11-29", "list": None},   # both shown: one close may
                                       {"after": "2027-12-01", "list": "2027-11-30"}]   # settle both


# --- trading -------------------------------------------------------------------------------------------------

def test_buys_equal_rupees_in_whole_shares_at_the_close_before_january():
    """First trade at the 31 Dec close: equal rupees, whole shares, costs booked, cash small and >= 0."""
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=300_000)
    assert result["status"] == "RUNNING" and result["start_session"] == "2026-12-31"
    rate = paper.STT + paper.STAMP_BUY + (paper.EXCHANGE + paper.SEBI) * 1.18 + 0.0005
    expected = math.floor((100_000 - 20 * 1.18) / (100 * (1 + rate)))
    assert held(result) == {"A": expected, "B": expected, "C": expected}
    assert [(t["date"], t["side"]) for t in result["trades"]] == [("2026-12-31", "BUY")] * 3
    assert all(t["cost"] == paper.order_cost(t["value"], "BUY", **COSTS) for t in result["trades"])
    assert result["costs"] == round(sum(t["cost"] for t in result["trades"]), 2)
    assert result["cash"] == pytest.approx(300_000 - 3 * expected * 100 - result["costs"], abs=0.01)
    assert 0 <= result["cash"] < 300_000 * 0.01 and result["notes"] == [] and result["jumps"] == []
    assert result["value"] == pytest.approx(result["cash"] + 3 * expected * 100, abs=0.01)
    assert result["nav"][0] == {"date": "2026-12-31", "portfolio": round(result["value"], 2),
                                "nifty200": 300_000.0, "official_index": 300_000.0}
    assert result["nav"][-1]["date"] == result["last_session"] == "2027-01-20"
    assert len(result["nav"]) == 1 + len([s for s in SESSIONS if "2027-01-01" <= str(s.date()) <= "2027-01-20"])


def test_each_share_leaves_room_for_the_order_charges():
    """The brokerage (with GST) comes out of each equal share before sizing: 10 shares fit only with it."""
    rate = paper.STT + paper.STAMP_BUY + (paper.EXCHANGE + paper.SEBI) * 1.18 + 0.0005
    capital = 3 * (10 * 100 * (1 + rate) + 10)          # each share: 10 shares' cost + 10 rupees < 23.60
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=capital)
    assert held(result) == {"A": 9, "B": 9, "C": 9}


def test_value_and_pnl_follow_prices_and_benchmarks_scale_to_the_same_money():
    """Marks follow closes; Nifty 200 is shown as the same capital invested at the start."""
    up = flat()
    up[up.index >= pd.Timestamp("2027-01-11")] = 150.0
    nifty = flat()
    nifty[nifty.index >= pd.Timestamp("2027-01-11")] = 110.0
    result = run([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20), capital=200_000,
                 prices={"NSE_EQ|A": up, ml.NIFTY200_KEY: nifty})
    a = next(p for p in result["positions"] if p["symbol"] == "A")
    assert a["last_price"] == 150.0 and a["value"] == a["shares"] * 150.0
    assert a["pnl"] == pytest.approx(a["value"] - a["invested"], abs=0.01) and a["pnl"] > 0
    first = on(result, "2026-12-31")[0]
    assert a["invested"] == pytest.approx(first["value"] + first["cost"])
    assert result["nav"][-1]["nifty200"] == pytest.approx(220_000.0)
    assert sum(p["weight"] for p in result["positions"]) <= 1.0


def test_a_new_review_trades_only_the_difference():
    """At a new review: dropped stocks sold, new ones bought, a kept stock near its share untouched."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000)
    switch = on(result, "2027-07-01")
    assert {t["symbol"] for t in switch if t["side"] == "SELL"} == {"B", "C"}
    assert {t["symbol"] for t in switch if t["side"] == "BUY"} == {"D", "E"}
    assert set(held(result)) == {"A", "D", "E"} and result["list_cutoff"] == "2027-05-31"
    dates = [r["date"] for r in result["nav"]]
    assert len(dates) == len(set(dates)) and dates == sorted(dates)


def test_the_switch_day_row_shows_the_value_after_the_trades():
    """The 1 Jul row is cash plus holdings after that close's trades (costs included); nothing trades on 30 Jun."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000)
    earlier = run(reports, dt.date(2027, 6, 30), capital=300_000)    # before July: no switch yet
    assert row(earlier, "2027-06-30")["portfolio"] - row(result, "2027-07-01")["portfolio"] == pytest.approx(
        sum(t["cost"] for t in on(result, "2027-07-01")), abs=0.02)
    assert row(result, "2027-07-01")["portfolio"] == row(result, "2027-07-02")["portfolio"]
    assert on(result, "2027-06-30") == []


def test_cash_after_sales_is_exact():
    """A sale adds its value minus order_cost(SELL, with the DP charge) to cash; a full sale leaves only cash."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=False)]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000)
    before = run(reports[:1], dt.date(2027, 6, 30), capital=300_000)
    sales = on(result, "2027-07-01")
    assert {t["side"] for t in sales} == {"SELL"} and len(sales) == 3
    assert all(t["cost"] == paper.order_cost(t["value"], "SELL", **COSTS) for t in sales)
    assert result["cash"] == pytest.approx(before["cash"] + sum(t["value"] - t["cost"] for t in sales), abs=0.01)
    assert held(result) == {} and result["list_cutoff"] is None
    assert result["value"] == pytest.approx(result["cash"]) and result["reviews"][-1]["status"] == "fail"
    assert row(result, "2027-07-01")["portfolio"] == pytest.approx(result["cash"])


def test_a_kept_stock_far_from_its_equal_share_is_trimmed_and_its_invested_amount_scaled():
    """A kept stock that doubled is trimmed back to about a third; its invested amount shrinks pro rata."""
    doubled = flat()
    doubled[doubled.index >= pd.Timestamp("2027-03-01")] = 200.0
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|A": doubled})
    buy = next(t for t in on(result, "2026-12-31") if t["symbol"] == "A")
    trim = [t for t in on(result, "2027-07-01") if t["symbol"] == "A"]
    assert len(trim) == 1 and trim[0]["side"] == "SELL"
    a = next(p for p in result["positions"] if p["symbol"] == "A")
    assert a["shares"] == buy["shares"] - trim[0]["shares"]
    assert a["invested"] == pytest.approx((buy["value"] + buy["cost"]) * a["shares"] / buy["shares"], abs=0.01)
    assert a["pnl"] == pytest.approx(a["value"] - a["invested"], abs=0.01)
    assert a["weight"] == pytest.approx(1 / 3, abs=0.01)


def test_a_kept_stock_more_than_five_percent_off_its_share_is_trimmed():
    """A kept stock 20% up is about 12% above its new equal share: beyond the 5% band, so it is trimmed."""
    up = flat()
    up[up.index >= pd.Timestamp("2027-03-01")] = 120.0
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|A": up})
    trim = [t for t in on(result, "2027-07-01") if t["symbol"] == "A"]
    assert len(trim) == 1 and trim[0]["side"] == "SELL" and 50 < trim[0]["shares"] < 200


def test_list_then_cash_then_list_again():
    """A withdrawn review moves to cash; the next passing review buys again."""
    reports = [report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C", "D"], f1=False),
               report("2027-11-30", ["D", "E"])]
    result = run(reports, dt.date(2028, 1, 14), capital=200_000)
    assert [(t["date"], t["side"]) for t in result["trades"]] == (
        [("2026-12-31", "BUY")] * 2 + [("2027-07-01", "SELL")] * 2 + [("2027-12-31", "BUY")] * 2)
    assert set(held(result)) == {"D", "E"} and result["list_cutoff"] == "2027-11-30"
    dates = [r["date"] for r in result["nav"]]
    assert len(dates) == len(set(dates)) and dates == sorted(dates)
    assert row(result, "2027-12-31")["portfolio"] == row(result, "2028-01-03")["portfolio"]   # after the trades
    assert [(r["status"], r["from_close"]) for r in result["reviews"]] == [
        ("pass", "2026-12-31"), ("fail", "2027-07-01"), ("pass", "2027-12-31")]


def test_a_pending_review_keeps_the_held_list_and_its_check_changes_nothing_before_it():
    """The May review not checked yet: the November list is kept and marked every day; once checked, the earlier
    rows are unchanged."""
    later = flat()
    later[later.index >= pd.Timestamp("2027-07-05")] = 300.0
    pending = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    kept = run(pending, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|A": later})
    assert kept["status"] == "RUNNING" and kept["last_session"] == "2027-07-15" and kept["next_switches"] == []
    assert on(kept, "2027-07-01") == [] and set(held(kept)) == {"A", "B", "C"}
    assert next(p for p in kept["positions"] if p["symbol"] == "A")["last_price"] == 300.0
    assert [(r["status"], r["from_close"]) for r in kept["reviews"]] == [("pass", "2026-12-31"), ("pending", None)]
    settled = run([pending[0], report("2027-05-31", ["A", "D", "E"], checked="2027-07-08")], dt.date(2027, 7, 15),
                  capital=300_000, prices={"NSE_EQ|A": later})
    assert [r for r in settled["nav"] if r["date"] <= "2027-07-08"] == [
        r for r in kept["nav"] if r["date"] <= "2027-07-08"]
    assert on(settled, "2027-07-09") and settled["list_cutoff"] == "2027-05-31"


def test_benchmarks_keep_the_first_start_as_their_base():
    """A later switch does not rebase the benchmarks: they stay the capital invested at the first start."""
    nifty = pd.Series([100.0 + i for i in range(len(SESSIONS))], index=SESSIONS)
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000, prices={ml.NIFTY200_KEY: nifty})
    base = nifty[pd.Timestamp("2026-12-31")]
    for day in ("2027-07-01", "2027-07-15"):
        assert row(result, day)["nifty200"] == pytest.approx(300_000 * nifty[pd.Timestamp(day)] / base, abs=0.01)


def test_waiting_for_the_check_date_close_is_reported():
    """Before the switch close exists: the next switch is reported; a first list not bought yet says when."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    reviews = paper.review_events(reports, dt.date(2027, 7, 1))
    result = paper.simulate(reviews, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2027-06-30")],
                            capital=300_000, **COSTS)
    assert result["next_switches"] == [{"after": "2027-06-30", "list": "2027-05-31"}]
    assert result["reviews"][-1]["from_close"] == "first close after 2027-06-30"
    failing = [reports[0], report("2027-05-31", ["A", "D", "E"], f1=False)]
    reviews = paper.review_events(failing, dt.date(2027, 7, 1))
    result = paper.simulate(reviews, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2027-06-30")],
                            capital=300_000, **COSTS)
    assert result["next_switches"] == [{"after": "2027-06-30", "list": None}]
    assert run(reports, dt.date(2027, 7, 15), capital=300_000)["next_switches"] == []


def test_a_stock_without_a_close_on_the_trade_day_is_not_bought():
    """No close on the trade day: not bought, noted, its share stays in cash."""
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=300_000,
                 prices={"NSE_EQ|C": flat(skip="2026-12-31")})
    assert result["notes"] == [{"kind": "not_bought", "date": "2026-12-31", "symbol": "C"}]
    assert set(held(result)) == {"A", "B"} and result["cash"] > 99_000


def test_a_held_kept_stock_without_a_close_on_the_trade_day_is_left_alone():
    """A kept stock with no close on the switch day is neither sold nor re-weighted, and noted as such."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    first = run(reports[:1], dt.date(2027, 6, 29), capital=300_000)
    result = run(reports, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|A": flat(skip="2027-07-01")})
    assert not [t for t in on(result, "2027-07-01") if t["symbol"] == "A"]
    assert held(result)["A"] == held(first)["A"]
    assert result["notes"] == [{"kind": "not_rebalanced", "date": "2027-07-01", "symbol": "A"}]


def test_a_dropped_stock_without_a_close_is_sold_at_its_last_close_and_noted():
    """A dropped stock with no close on the switch day is sold at its last close, marked stale."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    result = run(reports, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|B": flat(skip="2027-07-01")})
    sale = next(t for t in on(result, "2027-07-01") if t["symbol"] == "B")
    assert sale["side"] == "SELL" and sale["stale_price"] is True
    assert all(t["stale_price"] is False for t in result["trades"] if t["symbol"] != "B")
    assert {"kind": "sold_at_old_close", "date": "2027-07-01", "symbol": "B",
            "close_date": "2027-06-30"} in result["notes"]


def test_a_list_stock_dearer_than_its_equal_share_is_noted():
    """A price above the equal share gives no shares, and the page is told why."""
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=300_000,
                 prices={"NSE_EQ|C": flat(150_000.0)})
    assert "C" not in held(result) and result["cash"] > 99_000
    assert result["notes"] == [{"kind": "too_expensive", "date": "2026-12-31", "symbol": "C",
                                "price": 150_000.0, "share": round(100_000 - 20 * 1.18, 2)}]


def test_a_stock_that_stops_trading_keeps_its_last_close_and_is_marked_stale():
    """A stock with no recent close is marked at its last close and flagged stale."""
    stops = flat(until="2027-01-08")
    stops[stops.index >= pd.Timestamp("2027-01-05")] = 80.0
    result = run([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20), capital=200_000,
                 prices={"NSE_EQ|B": stops})
    b = next(p for p in result["positions"] if p["symbol"] == "B")
    assert b["stale"] is True and b["last_close"] == "2027-01-08" and b["last_price"] == 80.0
    assert next(p for p in result["positions"] if p["symbol"] == "A")["stale"] is False


def test_a_jump_while_held_is_flagged_but_not_one_before_the_purchase():
    """A one-day move beyond ln 1.35 while held is flagged; a smaller one, or one before buying, is not."""
    jump = flat()
    jump[jump.index >= pd.Timestamp("2027-01-12")] = 50.0
    result = run([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20), capital=200_000,
                 prices={"NSE_EQ|A": jump})
    assert result["jumps"] == [{"symbol": "A", "date": "2027-01-12", "move": -0.5}]
    small = flat()
    small[small.index >= pd.Timestamp("2027-01-12")] = 80.0
    early = flat()
    early[early.index >= pd.Timestamp("2026-12-15")] = 200.0
    for prices in ({"NSE_EQ|A": small}, {"NSE_EQ|A": early}):
        assert run([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20), capital=200_000,
                   prices=prices)["jumps"] == []


def test_a_jump_stays_flagged_after_the_position_is_sold():
    """The move is in the history and in the sale: selling the stock does not drop its warning."""
    jump = flat()
    jump[jump.index >= pd.Timestamp("2027-01-12")] = 50.0
    result = run([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C", "D"])], dt.date(2027, 7, 20),
                 capital=200_000, prices={"NSE_EQ|A": jump})
    assert {t["symbol"] for t in result["trades"] if t["side"] == "SELL"} == {"A", "B"}
    assert result["jumps"] == [{"symbol": "A", "date": "2027-01-12", "move": -0.5}]
    later = flat()
    later[later.index >= pd.Timestamp("2027-07-12")] = 50.0     # after A was sold: not its holding period
    assert run([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C", "D"])], dt.date(2027, 7, 20),
               capital=200_000, prices={"NSE_EQ|A": later})["jumps"] == []


def test_the_band_compares_rupees_so_a_dear_stock_within_it_is_not_traded():
    """2 shares of a 53,000 stock (106,000) against a ~102,800 equal share: 3% off, within 5%, kept. Whole-share
    sizing alone would say 1 share and sell half the position."""
    dear = flat(49_000.0)
    dear[dear.index >= pd.Timestamp("2027-07-01")] = 53_000.0
    result = run([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["A", "C"])], dt.date(2027, 7, 5),
                 capital=200_000, prices={"NSE_EQ|A": dear})
    assert [(t["symbol"], t["side"], t["shares"]) for t in result["trades"] if t["symbol"] == "A"] == [("A", "BUY", 2)]
    far = flat(49_000.0)
    far[far.index >= pd.Timestamp("2027-07-01")] = 60_000.0      # 120,000 against ~110,700: outside, trimmed
    result = run([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["A", "C"])], dt.date(2027, 7, 5),
                 capital=200_000, prices={"NSE_EQ|A": far})
    assert ("A", "SELL", 1) in [(t["symbol"], t["side"], t["shares"]) for t in result["trades"]]


def test_a_sale_costing_more_than_it_brings_is_paid_from_the_other_sales():
    """Cash ~1.40 after buying; A collapses to 0.10 (its sale costs ~43): B's sale goes first, nothing fails.
    With nothing else to sell, the deficit is refused (cash never goes negative)."""
    buy = 16_615.0 + paper.order_cost(16_615.0, "BUY", brokerage=20.0, slippage=0.0005)
    crash = flat(16_615.0)
    crash[crash.index >= pd.Timestamp("2027-06-01")] = 0.10
    prices = {"NSE_EQ|A": crash, "NSE_EQ|B": flat(16_615.0)}
    result = run([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["C"])], dt.date(2027, 7, 5),
                 capital=2 * buy + 1.40, prices=prices)
    sales = [(t["symbol"], t["date"]) for t in result["trades"] if t["side"] == "SELL"]
    assert sales == [("B", "2027-07-01"), ("A", "2027-07-01")] and result["cash"] >= 0
    with pytest.raises(AssertionError, match="cash went negative"):
        run([report("2026-11-30", ["A"]), report("2027-05-31", ["C"])], dt.date(2027, 7, 5),
            capital=buy + 1.40, prices=prices)


@pytest.mark.parametrize("checked, basis, ok", [
    ("2026-12-30", "constituents", False), ("2026-12-31", "constituents", True),
    ("2026-11-30", "announcement", False), ("2026-12-01", "announcement", True),
    ("2027-05-31", "announcement", True), ("2027-06-01", "announcement", False),
    ("2027-06-01", "constituents", False), ("2026-12-11", None, False), ("2026-12-11", "other", False),
    ("not a date", "announcement", False), ("", "announcement", False), ("2027-01-06", "announcement", False)])
def test_a_report_with_an_f1_day_the_run_cannot_write_is_refused(checked, basis, ok):
    """From NSE's announcement from C + 1, from its file from C + 31, always before C + 183 and not after today
    (5 Jan 2027 here): anything else is a hand-edited file and must not move the paper switch."""
    frozen = report("2026-11-30", ["A"], checked=checked or "x")
    frozen["official"]["basis"] = basis
    if not checked:
        del frozen["f1_run"]
    today = dt.date(2027, 6, 2) if checked.startswith("2027-0") and checked != "2027-01-06" else dt.date(2027, 1, 5)
    if ok:
        assert paper.review_events([frozen], today)[0]["after"] == dt.date.fromisoformat(checked)
    else:
        with pytest.raises(ValueError, match="is not one the F1 run can write"):
            paper.review_events([frozen], today)


def test_a_benchmark_without_a_close_on_the_start_day_is_left_out():
    """The benchmark base must be the start day's close; otherwise that benchmark is not shown."""
    result = run([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20), capital=200_000,
                 prices={ml.NIFTY200_KEY: flat(skip="2026-12-31")})
    assert all(r["nifty200"] is None for r in result["nav"])
    assert all(r["official_index"] == 200_000.0 for r in result["nav"])


def test_a_missing_benchmark_leaves_the_portfolio_running():
    """The official index is descriptive: when it fails to load, the portfolio still runs."""
    load = bars({})

    def broken(key):
        """The official index fails; everything else loads."""
        if key == ml.MOMENTUM_INDEX_KEY:
            raise RuntimeError("index unavailable")
        return load(key)
    reviews = paper.review_events([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20))
    result = paper.simulate(reviews, broken, [s for s in SESSIONS if s <= pd.Timestamp("2027-01-20")],
                            capital=200_000, **COSTS)
    assert result["status"] == "RUNNING"
    assert all(r["official_index"] is None for r in result["nav"])
    assert all(r["nifty200"] == 200_000.0 for r in result["nav"])


def test_a_new_isin_is_a_sale_of_the_old_key_and_a_purchase_of_the_new_one():
    """A face-value split gives the symbol a new ISIN: the old key is sold at its last close (no fake gain)."""
    old = {s: f"NSE_EQ|{s}" for s in "ABCDE"}
    new = old | {"A": "NSE_EQ|A2"}
    reports = [report("2026-11-30", ["A", "B"], members=old), report("2027-05-31", ["A", "B"], members=new)]
    prices = {"NSE_EQ|A": flat(1000.0, until="2027-03-12"), "NSE_EQ|A2": flat(200.0)}
    result = run(reports, dt.date(2027, 7, 15), capital=200_000, prices=prices)
    switch = on(result, "2027-07-01")
    assert [(t["key"], t["side"]) for t in switch] == [("NSE_EQ|A", "SELL"), ("NSE_EQ|A2", "BUY")]
    assert {p["key"] for p in result["positions"]} == {"NSE_EQ|A2", "NSE_EQ|B"}
    before = row(run(reports[:1], dt.date(2027, 6, 30), capital=200_000, prices=prices), "2027-06-30")
    assert result["value"] == pytest.approx(before["portfolio"] - sum(t["cost"] for t in switch), abs=0.02)


def test_a_rename_with_the_same_isin_is_not_traded():
    """ZOMATO -> ETERNAL keeps its ISIN: no trade, the position takes the new name."""
    old = {"ZOMATO": "NSE_EQ|Z", "B": "NSE_EQ|B"}
    new = {"ETERNAL": "NSE_EQ|Z", "B": "NSE_EQ|B"}
    reports = [report("2026-11-30", ["ZOMATO", "B"], members=old),
               report("2027-05-31", ["ETERNAL", "B"], members=new)]
    result = run(reports, dt.date(2027, 7, 15), capital=200_000)
    assert on(result, "2027-07-01") == [] and set(held(result)) == {"ETERNAL", "B"}


def test_no_trade_before_the_check_date_has_a_close():
    """On 1 Jul before that close exists, the May list is not traded yet; the old one is still marked."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    reviews = paper.review_events(reports, dt.date(2027, 7, 1))
    result = paper.simulate(reviews, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2027-06-30")],
                            capital=300_000, **COSTS)
    assert result["last_session"] == "2027-06-30"
    assert set(held(result)) == {"A", "B", "C"} and result["list_cutoff"] == "2026-11-30"


def test_a_check_date_on_a_holiday_trades_on_the_next_session():
    """31 Dec without a session: the first list is bought at the first January close."""
    sessions = [s for s in SESSIONS if s <= pd.Timestamp("2027-01-20") and str(s.date()) != "2026-12-31"]
    reviews = paper.review_events([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20))
    result = paper.simulate(reviews, bars({}), sessions, capital=200_000, **COSTS)
    assert result["start_session"] == "2027-01-01" and result["nav"][0]["date"] == "2027-01-01"
    assert [t["date"] for t in result["trades"]] == ["2027-01-01"] * 2
    dates = [r["date"] for r in result["nav"]]
    assert len(dates) == len(set(dates))


def test_cash_never_goes_negative_when_costs_are_large():
    """High brokerage and slippage still leave cash at or above zero."""
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=100_000,
                 brokerage=100.0, slippage=0.01)
    assert result["cash"] >= 0 and all(p["shares"] > 0 for p in result["positions"])


def test_simulate_refuses_bad_input():
    """Zero capital, and NIFTY sessions that start after a check day (the switch day would be wrong), are refused."""
    with pytest.raises(ValueError):
        run([report("2026-11-30", ["A"])], dt.date(2027, 1, 20), capital=0)
    reviews = paper.review_events([report("2026-11-30", ["A"])], dt.date(2027, 1, 20))
    with pytest.raises(ValueError, match="start after 2026-12-30"):
        paper.simulate(reviews, bars({}), [pd.Timestamp("2027-01-04")], **COSTS)
    with pytest.raises(ValueError, match="start after 2026-12-30"):
        paper.simulate(reviews, bars({}), [], **COSTS)
    assert paper.simulate(reviews, bars({}), [pd.Timestamp("2026-12-30"), pd.Timestamp("2027-01-04")],
                          **COSTS)["start_session"] == "2027-01-04"


# --- loading -------------------------------------------------------------------------------------------------

class _Response:
    """A minimal Upstox history response."""

    def __init__(self, status: int):
        self.status_code = status

    @staticmethod
    def json():
        """Two daily candles, newest first (as Upstox sends them)."""
        return {"status": "success", "data": {"candles": [
            ["2027-01-05T00:00:00+05:30", 10, 11, 9, 10.5, 100, 0],
            ["2027-01-04T00:00:00+05:30", 9, 10, 8, 9.5, 100, 0]]}}


def _session(monkeypatch, statuses: list[int]) -> list:
    """Patch requests.Session to answer with `statuses` in order; returns the calls seen."""
    import requests
    seen = []

    class Session:
        def get(self, url, headers, timeout):
            """Record the call and answer with the next status."""
            seen.append((url, headers["Authorization"]))
            return _Response(statuses[min(len(seen), len(statuses)) - 1])
    monkeypatch.setattr(requests, "Session", Session)
    return seen


def test_upstox_loader_reads_daily_bars_like_the_app(monkeypatch):
    """The loader uses the app's daily-candle request and returns IST dates, oldest first."""
    seen = _session(monkeypatch, [200])
    frame = paper.upstox_loader("test-only", today=dt.date(2027, 1, 6), days=40)("NSE_EQ|A")
    assert list(frame.index) == [pd.Timestamp("2027-01-04"), pd.Timestamp("2027-01-05")]
    assert list(frame["Close"]) == [9.5, 10.5]
    assert seen[0][1] == "Bearer test-only" and "/historical-candle/NSE_EQ%7CA/days/1/2027-01-06/" in seen[0][0]


def test_upstox_loader_retries_once_but_never_a_rejected_token(monkeypatch):
    """A 5xx is retried once (then succeeds or raises); a 401 is raised at once."""
    seen = _session(monkeypatch, [503, 200])
    assert len(paper.upstox_loader("t", today=dt.date(2027, 1, 6), days=40, pause=0)("K")) == 2 and len(seen) == 2
    seen = _session(monkeypatch, [503, 503, 200])
    with pytest.raises(Exception, match="HTTP 503"):
        paper.upstox_loader("t", today=dt.date(2027, 1, 6), days=40, pause=0)("K")
    assert len(seen) == 2
    seen = _session(monkeypatch, [401, 200])
    with pytest.raises(PermissionError):
        paper.upstox_loader("t", today=dt.date(2027, 1, 6), days=40, pause=0)("K")
    assert len(seen) == 1


class _Body:
    """A minimal raw-file response."""

    def __init__(self, status: int, content: bytes = b""):
        self.status_code, self.content = status, content


def _github(answers: dict[str, _Body]):
    """get(url, timeout) answering by cut-off (404 when not listed); returns (get, urls seen)."""
    seen = []

    def get(url, timeout, allow_redirects):
        """Record the request; answer for its cut-off."""
        assert allow_redirects is False
        seen.append((url, timeout))
        return answers.get(url.rsplit("/", 1)[1].removesuffix(".json"), _Body(404))
    return get, seen


def _json(value) -> bytes:
    """Encoded JSON body."""
    import json
    return json.dumps(value).encode()


def test_published_reports_read_every_cut_off_before_today_from_main_and_skip_missing_files():
    """The lists come from main's momentum_lists folder; a later cut-off without a file yet is left out."""
    first, second = report("2026-11-30", ["A"]), report("2027-11-30", ["B"])
    get, seen = _github({"2026-11-30": _Body(200, _json(first)), "2027-11-30": _Body(200, _json(second))})
    assert paper.published_reports(dt.date(2028, 1, 1), get=get) == [first, second]
    assert [url for url, _ in seen] == [
        "https://raw.githubusercontent.com/kirandoddi1995-ux/Trading-Dashboard/main/momentum_lists/2026-11-30.json",
        "https://raw.githubusercontent.com/kirandoddi1995-ux/Trading-Dashboard/main/momentum_lists/2027-05-31.json",
        "https://raw.githubusercontent.com/kirandoddi1995-ux/Trading-Dashboard/main/momentum_lists/2027-11-30.json"]
    assert {timeout for _, timeout in seen} == {(5, 20)}
    assert paper.MAX_REPORT_BYTES == 5_000_000   # ~160 times the first report (31 kB)
    assert paper.published_reports(dt.date(2026, 11, 30), get=get) == [] and len(seen) == 3


@pytest.mark.parametrize("body, text", [
    (_Body(404), "HTTP 404"), (_Body(301), "HTTP 301"), (_Body(500), "HTTP 500"), (_Body(403), "HTTP 403"),
    (_Body(200, b"{not json"), "Expecting"),
    (_Body(200, _json(["2026-11-30"])), "another cut-off"), (_Body(200, _json({"cutoff": "2027-05-31"})), "another"),
    (_Body(200, b" " * (paper.MAX_REPORT_BYTES + 1)), "bytes, over")])
def test_published_reports_fail_closed_on_any_other_answer(body, text):
    """An error answer, a redirect, an unreadable or oversized body, or another cut-off's report raises; so does a
    404 for the first review, whose file is on main (all 404 = repository private, folder moved: not 'no list')."""
    get, _ = _github({"2026-11-30": body})
    with pytest.raises(Exception, match=text):
        paper.published_reports(dt.date(2027, 1, 1), get=get)
    if body.status_code != 404:   # a later review's file: only 404 means "not committed yet"
        get, _ = _github({"2026-11-30": _Body(200, _json(report("2026-11-30", ["A"]))), "2027-05-31": body})
        with pytest.raises(Exception):
            paper.published_reports(dt.date(2027, 6, 1), get=get)
    get, _ = _github({"2026-11-30": _Body(200, b" " * (paper.MAX_REPORT_BYTES - 2) + b"{}")})
    with pytest.raises(ValueError, match="another"):   # at the size limit: read, then checked
        paper.published_reports(dt.date(2027, 1, 1), get=get)


@pytest.mark.parametrize("path, value", [
    (("ranked",), None), (("ranked",), "180"), (("jump_guarded",), None), (("jump_guarded",), {}),
    (("members_list",), None), (("members_list",), {}), (("variant_A",), None), (("variant_A",), []),
    (("variant_A", "top"), None), (("variant_A", "top"), "A"), (("variant_A", "rows"), None),
    (("variant_A", "rows"), {}), (("members_list",), [["A"]]), (("members_list",), ["A"]),
    (("variant_A", "top"), ["Z"]), (("variant_A", "top"), []), (("variant_A", "rows"), []),
    (("variant_A", "rows"), ["A"]), (("official",), "u"), (("f1_confirmed",), []), (("status",), None),
    (("status",), "INCOMPLETE"), (("status",), "PARTIAL")])
def test_published_reports_refuse_a_file_that_is_not_a_rank_report(path, value):
    """Each field the page reads unguarded must be there with the right shape (missing = None here)."""
    broken = report("2026-11-30", ["A"])
    holder = broken if len(path) == 1 else broken[path[0]]
    if value is None:
        del holder[path[-1]]
    else:
        holder[path[-1]] = value
    get, _ = _github({"2026-11-30": _Body(200, _json(broken))})
    with pytest.raises(ValueError, match="not a rank report"):
        paper.published_reports(dt.date(2027, 1, 1), get=get)


def test_an_incomplete_rank_is_read_as_no_check_yet_and_keeps_the_earlier_history(monkeypatch):
    """A rank run that came out INCOMPLETE has no variant_A: accepted, and the page still shows the passed list."""
    incomplete = {"cutoff": "2027-05-31", "status": "INCOMPLETE", "ranked": 90, "jump_guarded": [],
                  "members_list": [["A", "NSE_EQ|A"]], "failed": {}}
    get, _ = _github({"2026-11-30": _Body(200, _json(report("2026-11-30", ["A"]))),
                      "2027-05-31": _Body(200, _json(incomplete))})
    assert [r["status"] for r in paper.published_reports(dt.date(2027, 6, 10), get=get)] == ["COMPLETE", "INCOMPLETE"]
    top = ["A", "B", "C"]
    app = _page(monkeypatch, today=dt.date(2027, 6, 10), reports=[report("2026-11-30", top), incomplete],
                token="test-only")
    assert not app.exception and not app.error and list(app.dataframe[0].value["symbol"]) == top


def test_published_reports_use_requests_by_default(monkeypatch):
    """Without a getter the module-level requests.get is used (the page passes none)."""
    import requests
    get, seen = _github({"2026-11-30": _Body(200, _json(report("2026-11-30", ["A"])))})
    monkeypatch.setattr(requests, "get", get)
    assert [r["cutoff"] for r in paper.published_reports(dt.date(2027, 1, 1))] == ["2026-11-30"] and len(seen) == 1


def test_the_main_branch_folder_the_page_reads_holds_the_first_review():
    """REPORTS_URL names this repository's momentum_lists folder (where momentum-list.yml commits on main)."""
    assert paper.REPORTS_URL.endswith("/main/momentum_lists/{cutoff}.json")
    folder = Path(__file__).resolve().parents[1] / "momentum_lists"
    if not folder.exists():
        pytest.skip("momentum_lists lives on main only")
    assert (folder / f"{ml.FIRST_REVIEW}.json").exists()


def test_load_days_cover_the_first_possible_check_day():
    """The history loaded always reaches back before the first review's earliest F1 day (C + 1)."""
    assert paper.load_days(dt.date(2026, 12, 4)) == 30
    for today in (dt.date(2027, 9, 1), dt.date(2028, 3, 1)):
        assert today - dt.timedelta(days=paper.load_days(today)) < ml.FIRST_REVIEW
    assert paper.load_days(dt.date(2027, 9, 1)) == (dt.date(2027, 9, 1) - ml.FIRST_REVIEW).days + paper.LOAD_PAD_DAYS


# --- the page ------------------------------------------------------------------------------------------------

def test_the_page_signs_in_before_anything_else():
    """The page's first statements: streamlit, page config, the app's sign-in gate; no app import, no orders."""
    tree = ast.parse(PAGE.read_text(encoding="utf-8"))
    body = [n for n in tree.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st"
    assert ast.unparse(body[1]).startswith("st.set_page_config(")
    assert ast.unparse(body[2]) == "from deployment_security import require_streamlit_auth"
    assert ast.unparse(body[3]) == "require_streamlit_auth(st)"
    text = PAGE.read_text(encoding="utf-8")
    assert "import app\n" not in text and "place_order" not in text and "order/place" not in text


def _page(monkeypatch, *, today, reports=None, token="", auth=True, loader=None):
    """Run the page with a fixed day, optional fixture reports / token / loader, signed in or not."""
    import streamlit as st
    st.cache_data.clear()
    monkeypatch.setattr(ml, "_today", lambda: today)
    if reports is not None:
        monkeypatch.setattr(paper, "published_reports",
                            lambda day: reports if day == today else pytest.fail(f"lists read for {day}"))
    monkeypatch.setattr(paper, "upstox_loader", lambda token, today, days: loader or bars({}))
    for name in ("UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    if token:
        monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", token)
    app = AppTest.from_file(str(PAGE), default_timeout=30)
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"] = "development"
        app.secrets["APP_AUTH_MODE"] = "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"] = "production"
        app.secrets["APP_AUTH_MODE"] = "oidc"
    return app.run()


def _text(app) -> str:
    """Every text the page rendered (messages, headings, captions, metrics, table cells)."""
    parts = [e.value for group in (app.error, app.warning, app.info, app.title, app.subheader, app.caption)
             for e in group]
    parts += [f"{m.label} {m.value}" for m in app.metric]
    parts += [d.value.to_string() for d in app.dataframe]
    return "\n".join(str(p) for p in parts)


def test_the_page_shows_nothing_to_a_visitor_who_is_not_signed_in(monkeypatch):
    """Without sign-in the page stops at the gate and never reads the lists."""
    def refuse(today):
        """Fails the test if the page reads the lists."""
        raise AssertionError("read before sign-in")
    monkeypatch.setattr(paper, "published_reports", refuse)
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), auth=False)
    assert not app.exception
    assert any("Authentication is not configured" in e.value for e in app.error)
    assert not app.dataframe and not app.title


def test_the_page_fails_closed_when_the_lists_cannot_be_read(monkeypatch):
    """GitHub down or a bad file: an error naming the source, nothing else shown."""
    def broken(today):
        """The reader failing."""
        raise RuntimeError("2026-11-30 list: HTTP 503")
    monkeypatch.setattr(paper, "published_reports", broken)
    app = _page(monkeypatch, today=dt.date(2027, 2, 10))
    assert not app.exception and not app.dataframe and not app.info and len(app.error) == 1
    assert app.error[0].value == "The frozen lists on the repository's main branch could not be read or failed a check (RuntimeError)."


def test_the_page_fails_closed_when_a_report_breaks_the_review_reading(monkeypatch):
    """A report that review_events cannot read shows the controlled error, not a traceback."""
    broken = report("2026-11-30", ["A", "B", "C"])
    broken["variant_A"]["f1"] = {"overlap": 30}   # no "pass"
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[broken], token="test-only")
    assert not app.exception and not app.dataframe and len(app.error) == 1
    assert app.error[0].value.endswith("failed a check (KeyError).")


def test_the_page_fails_closed_on_an_impossible_f1_day(monkeypatch):
    """A constituent-file check dated before C + 31 (hand-edited on main): the controlled error, no portfolio."""
    early = report("2026-11-30", ["A", "B", "C"], checked="2026-12-30", basis="constituents")
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[early], token="test-only")
    assert not app.exception and not app.dataframe and len(app.error) == 1
    assert app.error[0].value.endswith("failed a check (ValueError).")


def test_the_page_waits_until_a_list_passes_its_check(monkeypatch):
    """Before a list passes F1 the page shows only the reason, no list, no table."""
    before = _page(monkeypatch, today=dt.date(2026, 11, 30), reports=[])
    assert not before.exception and not before.dataframe and "the first NSE review is 2026-11-30" in before.info[0].value
    app = _page(monkeypatch, today=dt.date(2026, 12, 4), reports=[])
    assert not app.exception and not app.error and not app.dataframe
    assert "frozen report not committed yet" in app.info[0].value
    pending = _page(monkeypatch, today=dt.date(2027, 1, 5), reports=[report("2026-11-30", ["A"], f1=None)])
    assert not pending.dataframe and "has not run yet" in pending.info[0].value


def test_the_page_shows_the_list_and_the_paper_portfolio(monkeypatch):
    """With a passed list and prices: the top list, the value metric and tables; no token = a warning."""
    top = ["A", "B", "C"]
    from_file = report("2026-11-30", top, checked="2026-12-31", basis="constituents")
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[from_file], token="test-only")
    assert not app.exception and not app.error
    assert list(app.dataframe[0].value["symbol"]) == top
    assert app.metric[0].label == "Value" and len(app.dataframe) >= 2
    assert app.number_input[0].value == 2_000_000
    assert any("checked 2026-12-31. Ranked" in c.value for c in app.caption)
    no_token = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", top)])
    assert any("token is not configured" in w.value for w in no_token.warning)


@pytest.mark.parametrize("today, confirmed, words", [
    (dt.date(2026, 12, 20), None, "from NSE's announcement; NSE's file switches around 2026-12-31, then it is "
                                  "confirmed. Ranked"),
    (dt.date(2026, 12, 31), None, "from NSE's announcement; not yet confirmed by NSE's file (due from 2026-12-31)"),
    (dt.date(2027, 1, 5), {"run": "2026-12-31", "url": "u", "same_list": True},
     "from NSE's announcement; confirmed by NSE's file on 2026-12-31. Ranked")])
def test_the_page_says_how_an_announcement_check_stands(monkeypatch, today, confirmed, words):
    """An announcement-based check: before NSE's file switches, not yet confirmed after it, or confirmed."""
    frozen = report("2026-11-30", ["A", "B", "C"], checked="2026-12-11", basis="announcement")
    if confirmed:
        frozen["f1_confirmed"] = confirmed
    app = _page(monkeypatch, today=today, reports=[frozen], token="test-only")
    assert not app.exception and any(words in c.value for c in app.caption)
    assert not any("redone" in w.value for w in app.warning)


@pytest.mark.parametrize("extra", [{"f1_confirmed": {"run": "2026-12-31", "url": "u", "same_list": False}},
                                   {"f1_history": [{"f1_run": "2026-12-11"}]}])
def test_the_page_warns_when_a_check_was_redone_with_another_list(monkeypatch, extra):
    """A replaced result rewrote the paper history from the first check: the page says so."""
    frozen = report("2026-11-30", ["A", "B", "C"], checked="2026-12-31") | extra
    app = _page(monkeypatch, today=dt.date(2027, 1, 5), reports=[frozen], token="test-only")
    assert not app.exception and any("check was redone on 2026-12-31 with a different NSE list" in w.value
                                     for w in app.warning)
    failed = report("2026-11-30", ["A", "B", "C"], f1=False, checked="2026-12-31") | extra
    gone = _page(monkeypatch, today=dt.date(2027, 1, 5), reports=[failed], token="test-only")
    assert not gone.exception and "Nothing to show yet" in gone.info[0].value      # a PASS replaced by a FAIL
    assert any("check was redone on 2026-12-31 with a different NSE list" in w.value for w in gone.warning)


def test_the_page_hides_a_list_that_failed_its_check(monkeypatch):
    """Failed latest review: no list table or heading, a warning, the portfolio history."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=False)]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="test-only")
    assert not app.exception and not app.error
    assert not any("List of the" in s.value for s in app.subheader)
    assert any("the paper portfolio holds cash from the first close after 2027-06-30" in w.value
               for w in app.warning)
    assert all("rank" not in d.value.columns for d in app.dataframe) and app.metric[0].label == "Value"


def test_the_page_keeps_the_old_list_while_the_new_review_is_pending(monkeypatch):
    """A newer review without F1 yet: the older passed list stays shown, with a note; the portfolio runs on."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="test-only")
    assert not app.exception and not app.error and not app.warning
    assert any("List of the 2026-11-30 review" in s.value for s in app.subheader)
    assert any("The 2027-05-31 review: its check against NSE's list has not run yet" in i.value
               and "the 2026-11-30 review stays in force" in i.value for i in app.info)


def test_the_page_says_when_the_next_switch_happens(monkeypatch):
    """F1 ran today: the new list is shown and the paper portfolio switches at the next close."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], checked="2027-07-09")]
    app = _page(monkeypatch, today=dt.date(2027, 7, 9), reports=reports, token="test-only")
    assert not app.exception and not app.error
    assert any("List of the 2027-05-31 review" in s.value for s in app.subheader)
    assert any("switches to the 2027-05-31 list at the first close after 2027-07-09" in i.value for i in app.info)
    reports[1] = report("2027-05-31", ["A", "D", "E"], f1=False, checked="2027-07-09")
    failed = _page(monkeypatch, today=dt.date(2027, 7, 9), reports=reports, token="test-only")
    assert any("switches to cash at the first close after 2027-07-09" in i.value for i in failed.info)


def test_the_page_shows_every_warning_of_a_running_portfolio(monkeypatch):
    """Notes, jumps and stale prices are all shown; the token never is."""
    jump = flat()
    jump[jump.index >= pd.Timestamp("2027-02-10")] = 160.0
    prices = {"NSE_EQ|A": jump, "NSE_EQ|B": flat(until="2027-06-25"), "NSE_EQ|C": flat(skip="2026-12-31")}
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="secret-token-value",
                loader=bars(prices))
    assert not app.exception and not app.error
    warnings = "\n".join(w.value for w in app.warning)
    for words in ("C had no price on 2026-12-31 and was not bought", "A moved +60% on 2027-02-10",
                  "No price on the last day for B"):
        assert words in warnings
    assert app.metric[0].label == "Value" and "secret-token-value" not in _text(app)


def test_the_page_shows_only_the_latest_trade_days_notes_on_top(monkeypatch):
    """A note from an older trade day moves to the expander once a newer trade day exists."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="test-only",
                loader=bars({"NSE_EQ|C": flat(skip="2026-12-31"), "NSE_EQ|E": flat(skip="2027-07-01")}))
    assert not app.exception and not app.error
    warnings = "\n".join(w.value for w in app.warning)
    assert "E had no price on 2027-07-01 and was not bought" in warnings and "C had no price" not in warnings


def test_the_page_names_a_stock_whose_prices_failed_and_never_shows_provider_text(monkeypatch):
    """A failed load is named by symbol and exception type only; the token never appears."""
    good = bars({})

    def loader(key):
        """B's history fails with a message that echoes the token."""
        if key == "NSE_EQ|B":
            raise RuntimeError("request with secret-token-value failed")
        return good(key)
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", ["A", "B", "C"])],
                token="secret-token-value", loader=loader)
    assert not app.exception
    assert any("B (RuntimeError)" in e.value for e in app.error)
    assert "secret-token-value" not in _text(app) and not app.metric


@pytest.mark.parametrize("failure, words", [("empty", "B (no data)"), ("token", "rejected the server's token"),
                                            ("late", "B (history starts 2027-02-01, needed from 2026-12-30)")])
def test_the_page_stops_at_the_first_failed_or_empty_load(monkeypatch, failure, words):
    """An empty or truncated answer counts as a failure (history is never rewritten); a rejected token says so;
    the page stops at the first failure instead of retrying every stock."""
    good, calls = bars({}), []

    def loader(key):
        """B answers empty or with a rejected token; every call is recorded."""
        calls.append(key)
        if key == "NSE_EQ|B":
            if failure == "token":
                raise PermissionError("Upstox rejected the Analytics Token")
            if failure == "late":
                return pd.DataFrame({"Close": flat()[pd.Timestamp("2027-02-01"):]})
            return pd.DataFrame({"Close": pd.Series(dtype=float)})
        return good(key)
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", ["A", "B", "C"])],
                token="test-only", loader=loader)
    assert not app.exception and any(words in e.value for e in app.error)
    assert "NSE_EQ|C" not in calls and not app.metric


# --- comparison line: cash while NIFTY is below its 200-day average (pre-registered 6 Dec 2026) -------------

def test_gated_plan_checks_each_switch_and_each_months_first_close():
    """List in force while NIFTY is up at a check close, cash when down; a check close without a regime reading
    refuses the line (a non-check day may be missing)."""
    days = [pd.Timestamp(d) for d in ("2027-01-29", "2027-02-01", "2027-02-02", "2027-03-01", "2027-03-02")]
    listing = {"cutoff": "2026-11-30"}
    plan = {days[0]: listing}
    up = {days[0]: True, days[1]: False, days[3]: False}
    assert paper.gated_plan(plan, days, up) == {days[0]: listing, days[1]: None, days[3]: None}
    with pytest.raises(ValueError, match="2027-03-01"):
        paper.gated_plan(plan, days, {days[0]: True, days[1]: False, days[2]: True})
    assert paper.gated_plan(plan, days, {d: True for d in days}) == {days[0]: listing, days[1]: listing,
                                                                     days[3]: listing}


def test_nifty_regime_is_false_until_200_sessions():
    """A steadily rising NIFTY is above its average from its 200th session on, never before."""
    from daily_candles import NIFTY_KEY
    index = pd.bdate_range("2025-01-01", periods=260)
    closes = pd.Series([100 + i for i in range(260)], index=index, dtype=float)
    regime = paper.nifty_regime(bars({NIFTY_KEY: closes}))
    assert not any(regime[d] for d in index[:199]) and all(regime[d] for d in index[199:])
    flat = paper.nifty_regime(bars({NIFTY_KEY: pd.Series(100.0, index=index)}))
    assert not any(flat.values())       # a close equal to its average is not above it


def test_the_comparison_goes_to_cash_in_a_down_month_and_back():
    """Down at February's first close: everything sold there; up at March's first close: the list bought back."""
    regime = {s: not (s.month == 2 and s.year == 2027) for s in SESSIONS}
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 3, 10), regime=regime)
    assert {t["side"] for t in on(result, "2027-02-01")} == {"SELL"}
    assert {t["side"] for t in on(result, "2027-03-01")} == {"BUY"}
    assert set(held(result)) == {"A", "B", "C"} and result["costs"] > run([report("2026-11-30", ["A", "B", "C"])],
                                                                        dt.date(2027, 3, 10))["costs"]
    always_down = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 3, 10),
                      regime={s: False for s in SESSIONS})
    assert always_down["status"] == "NOT_STARTED"


def test_the_page_shows_the_comparison_line(monkeypatch):
    """The page names the comparison as pre-registered and not the PREREG4 measure (flat fixture: all cash)."""
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", ["A", "B", "C"])],
                token="test-only")
    assert not app.exception
    assert any(c.value.startswith("Comparison (pre-registered 6 Dec 2026, not the PREREG4 measure)")
               and "₹2,000,000 (+0.00%)" in c.value for c in app.caption)


def test_the_page_comparison_line_running_and_unavailable(monkeypatch):
    """NIFTY always up: the comparison holds the same lists, so it ends at the portfolio's value. A failure
    hides only the line, with a caption that blames nothing in particular."""
    reports = [report("2026-11-30", ["A", "B", "C"])]
    monkeypatch.setattr(paper, "nifty_regime", lambda load: {pd.Timestamp(d): True for d in pd.bdate_range("2026-01-01", "2027-12-31")})
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=reports, token="test-only")
    value = app.metric[0].value
    assert not app.exception and any(c.value.startswith("Comparison (pre-registered") and value in c.value
                                     for c in app.caption)
    def broken(load):
        """NIFTY's longer history unreadable."""
        raise RuntimeError("HTTP 500")
    monkeypatch.setattr(paper, "nifty_regime", broken)
    down = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=reports, token="test-only")
    assert not down.exception and down.metric[0].value == value
    assert any(c.value.startswith("Comparison line unavailable: it could not be computed now") for c in down.caption)


def test_a_stock_that_split_is_priced_under_its_new_code(monkeypatch):
    """The provider refuses the old code. With today's code the portfolio runs; without it (no database) the page names the stock."""
    import page_stocks
    old, new = "NSE_EQ|INE323A01026", "NSE_EQ|INE323A01034"
    frozen = report("2026-11-30", ["BOSCH", "B", "C"], members={"BOSCH": old, "B": "NSE_EQ|B", "C": "NSE_EQ|C"})

    def loader(key):
        """No history under the old code."""
        if key == old:
            raise RuntimeError("no candles")
        return bars({})(key)
    monkeypatch.setattr(page_stocks, "codes", lambda url: {"BOSCH": new.removeprefix("NSE_EQ|")})
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[frozen], token="test-only", loader=loader)
    assert not app.exception and not app.error and app.metric[0].label == "Value"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {})
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[frozen], token="test-only", loader=loader)
    assert any("could not be loaded for BOSCH" in e.value for e in app.error)

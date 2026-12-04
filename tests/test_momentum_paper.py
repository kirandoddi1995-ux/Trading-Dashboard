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


def report(cutoff: str, top: list[str], f1: bool | None = True, members: dict[str, str] | None = None) -> dict:
    """A frozen rank report as momentum_list writes it (only the fields the paper portfolio reads)."""
    section = {"top": top, "rows": [{"symbol": s, "score": 2.0, "r6": 0.1, "r12": 0.2, "sigma": 0.3}
                                    for s in top], "rank": {s: i + 1 for i, s in enumerate(top)}, "next": []}
    if f1 is not None:
        section["f1"] = {"overlap": 30 if f1 else 10, "pass": f1, "missed": {}, "extra": []}
    members = members or {s: f"NSE_EQ|{s}" for s in ["A", "B", "C", "D", "E"]}
    return {"cutoff": cutoff, "status": "COMPLETE", "ranked": 180, "jump_guarded": [],
            "members_list": [[s, k] for s, k in members.items()], "variant_A": section}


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
    """month_lists + simulate on the fixture sessions up to `today`."""
    months = paper.month_lists(reports, today)
    sessions = [s for s in SESSIONS if s <= pd.Timestamp(today)]
    return paper.simulate(months, bars(prices or {}), sessions, **(COSTS | kw))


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
    assert paper.order_cost(100_000, "BUY", **base) == 192.22
    assert paper.order_cost(100_000, "SELL", **base, dp_charge=20) == 197.22
    assert paper.order_cost(100_000, "BUY", **base, dp_charge=20) == 192.22
    for bad in ((0, "BUY"), (-1, "SELL"), (100, "HOLD")):
        with pytest.raises(ValueError):
            paper.order_cost(*bad, **base)
    for field in ("brokerage", "slippage", "dp_charge"):
        with pytest.raises(ValueError):
            paper.order_cost(100, "BUY", **(COSTS | {field: -1}))


# --- which list, which month ---------------------------------------------------------------------------------

def test_first_month_is_january_2027():
    """30 Nov 2026 + 31 days = 31 Dec, so January 2027 is the first month in force."""
    assert paper.first_month() == dt.date(2027, 1, 1)


def test_month_lists_before_january_is_empty():
    """No month is listed before the first one a list can be in force."""
    assert paper.month_lists([report("2026-11-30", ["A"])], dt.date(2026, 12, 31)) == []


@pytest.mark.parametrize("f1, has_list, missing", [(None, False, True), (True, True, False), (False, False, False)])
def test_month_lists_use_f2s_rule(f1, has_list, missing):
    """Each month takes current_list's answer: F1 missing = unsettled, F1 fail = withdrawn, pass = the list."""
    months = paper.month_lists([report("2026-11-30", ["A"], f1=f1)], dt.date(2027, 2, 3))
    assert [m["month"] for m in months] == ["2027-01", "2027-02"]
    assert all((m["report"] is not None) is has_list and m["missing"] is missing for m in months)
    assert months[0]["reason"] == ml.current_list([report("2026-11-30", ["A"], f1=f1)], "2027-01")[1]


def test_month_lists_include_a_month_that_starts_today():
    """On the first day of a month that month is already listed (its list traded at the previous close)."""
    assert [m["month"] for m in paper.month_lists([report("2026-11-30", ["A"])], dt.date(2027, 2, 1))] == [
        "2027-01", "2027-02"]


def test_an_unsettled_month_can_never_precede_a_later_list():
    """F1's window closes before the next review's list can be in force (needed_keys relies on it)."""
    assert ml.F1_LAST_DAYS < 182 + ml.F1_WAIT_DAYS


def test_needed_from_is_each_keys_first_trade_day():
    """Each key's history must reach back to its first list's check date."""
    months = paper.month_lists([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["B", "C"])],
                               dt.date(2027, 7, 2))
    assert paper.needed_from(months) == {"NSE_EQ|A": dt.date(2026, 12, 31), "NSE_EQ|B": dt.date(2026, 12, 31),
                                         "NSE_EQ|C": dt.date(2027, 7, 1)}


def test_a_review_not_checked_in_time_counts_as_withdrawn():
    """F1 refuses from C + 183 days: an unchecked review then counts as withdrawn (cash), never a forever stop."""
    reports = [report("2026-11-30", ["A"], f1=None)]
    assert all(m["missing"] for m in paper.month_lists(reports, dt.date(2027, 5, 31)))
    late = paper.month_lists(reports, dt.date(2027, 6, 1))
    assert not any(m["missing"] or m["report"] for m in late) and "not checked against NSE's list in time" in (
        late[0]["reason"])
    result = run(reports + [report("2027-05-31", ["D", "E"])], dt.date(2027, 7, 15), capital=200_000)
    assert result["start_session"] == "2027-07-01" and set(held(result)) == {"D", "E"}
    assert [m["list"] for m in result["months"]] == ["cash"] * 6 + ["2027-05-31"]


def test_needed_keys_cover_every_list_held():
    """The page loads every stock of every list in force, by instrument key."""
    months = paper.month_lists([report("2026-11-30", ["A", "B"]), report("2027-05-31", ["B", "C"])],
                               dt.date(2027, 7, 2))
    assert paper.needed_keys(months) == {"NSE_EQ|A": "A", "NSE_EQ|B": "B", "NSE_EQ|C": "C"}
    assert paper.needed_keys(paper.month_lists([report("2026-11-30", ["A"], f1=None)], dt.date(2027, 2, 1))) == {}
    unsettled = paper.month_lists([report("2026-11-30", ["A"]), report("2027-05-31", ["B"], f1=None)],
                                  dt.date(2027, 8, 10))
    assert paper.needed_keys(unsettled) == {"NSE_EQ|A": "A"}


def test_not_started_states_the_reason():
    """Before any list is in force the result says why (too early, F1 pending, withdrawn)."""
    early = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2026, 12, 20))
    assert early["status"] == "NOT_STARTED" and "January 2027" in early["reason"]
    pending = run([report("2026-11-30", ["A", "B", "C"], f1=None)], dt.date(2027, 1, 20))
    assert pending["status"] == "NOT_STARTED" and "no F1 result" in pending["reason"]
    failed = run([report("2026-11-30", ["A", "B", "C"], f1=False)], dt.date(2027, 1, 20))
    assert failed["status"] == "NOT_STARTED" and "withdrawn" in failed["reason"]


# --- trading -------------------------------------------------------------------------------------------------

def test_buys_equal_rupees_in_whole_shares_at_the_close_before_january():
    """First trade at the 31 Dec close: equal rupees, whole shares, costs booked, cash small and >= 0."""
    result = run([report("2026-11-30", ["A", "B", "C"])], dt.date(2027, 1, 20), capital=300_000)
    assert result["status"] == "RUNNING" and result["start_session"] == "2026-12-31" and not result["halted"]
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
    assert result["value"] == pytest.approx(result["cash"]) and result["months"][-1]["list"] == "cash"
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
    assert [m["list"] for m in result["months"]] == ["2026-11-30"] * 6 + ["cash"] * 6 + ["2027-11-30"]


def test_an_unsettled_month_stops_the_portfolio_and_never_rewrites_history():
    """F1 of the May review not committed: no trade on 1 Jul, values stop at 30 Jun; once committed, the earlier
    rows are unchanged."""
    pending = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    halted = run(pending, dt.date(2027, 7, 15), capital=300_000)
    assert halted["status"] == "RUNNING" and halted["halted"]["month"] == "2027-07"
    assert "no F1 result" in halted["halted"]["reason"] and halted["last_session"] == "2027-06-30"
    assert on(halted, "2027-07-01") == [] and halted["nav"][-1]["date"] == "2027-06-30"
    assert halted["months"][-1]["list"] == "pending" and set(held(halted)) == {"A", "B", "C"}
    settled = run([pending[0], report("2027-05-31", ["A", "D", "E"])], dt.date(2027, 7, 15), capital=300_000)
    assert [r for r in settled["nav"] if r["date"] < "2027-07-01"] == halted["nav"]
    assert on(settled, "2027-07-01")


def test_a_halted_portfolio_is_valued_on_its_last_marked_day():
    """After a stop the positions keep the halt day's closes, not later ones."""
    later = flat()
    later[later.index >= pd.Timestamp("2027-07-05")] = 300.0
    pending = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    result = run(pending, dt.date(2027, 7, 15), capital=300_000, prices={"NSE_EQ|A": later})
    a = next(p for p in result["positions"] if p["symbol"] == "A")
    assert a["last_price"] == 100.0 and a["last_close"] == "2027-06-30" and a["stale"] is False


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
    months = paper.month_lists(reports, dt.date(2027, 7, 1))
    result = paper.simulate(months, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2027-06-30")],
                            capital=300_000, **COSTS)
    assert result["next_switch"] == {"date": "2027-07-01", "list": "2027-05-31"}
    months = paper.month_lists(reports[:1], dt.date(2027, 1, 1))
    first = paper.simulate(months, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2026-12-30")],
                           capital=300_000, **COSTS)
    assert first["status"] == "NOT_STARTED" and "bought at the first close on or after 2026-12-31" in (
        first["reason"])
    assert run(reports, dt.date(2027, 7, 15), capital=300_000)["next_switch"] is None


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
    months = paper.month_lists([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20))
    result = paper.simulate(months, broken, [s for s in SESSIONS if s <= pd.Timestamp("2027-01-20")],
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
    """On 1 Jul before that close exists, the May list is not traded yet and nothing is halted."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"])]
    months = paper.month_lists(reports, dt.date(2027, 7, 1))
    result = paper.simulate(months, bars({}), [s for s in SESSIONS if s <= pd.Timestamp("2027-06-30")],
                            capital=300_000, **COSTS)
    assert result["halted"] is None and result["last_session"] == "2027-06-30"
    assert set(held(result)) == {"A", "B", "C"} and result["list_cutoff"] == "2026-11-30"


def test_a_check_date_on_a_holiday_trades_on_the_next_session():
    """31 Dec without a session: the first list is bought at the first January close."""
    sessions = [s for s in SESSIONS if s <= pd.Timestamp("2027-01-20") and str(s.date()) != "2026-12-31"]
    months = paper.month_lists([report("2026-11-30", ["A", "B"])], dt.date(2027, 1, 20))
    result = paper.simulate(months, bars({}), sessions, capital=200_000, **COSTS)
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
    """Zero capital and a missing session before the first month are refused."""
    with pytest.raises(ValueError):
        run([report("2026-11-30", ["A"])], dt.date(2027, 1, 20), capital=0)
    months = paper.month_lists([report("2026-11-30", ["A"])], dt.date(2027, 1, 20))
    with pytest.raises(ValueError):
        paper.simulate(months, bars({}), [pd.Timestamp("2027-01-04")], **COSTS)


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


def test_load_days_cover_the_first_trade_day():
    """The history loaded always reaches back before the 31 Dec trade day."""
    assert paper.load_days(dt.date(2026, 12, 4)) == 30
    assert dt.date(2027, 9, 1) - dt.timedelta(days=paper.load_days(dt.date(2027, 9, 1))) < dt.date(2026, 12, 31)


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
        monkeypatch.setattr(ml, "frozen_reports", lambda folder: reports)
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
    def refuse(folder):
        """Fails the test if the page reads the lists."""
        raise AssertionError("read before sign-in")
    monkeypatch.setattr(ml, "frozen_reports", refuse)
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), auth=False)
    assert not app.exception
    assert any("Authentication is not configured" in e.value for e in app.error)
    assert not app.dataframe and not app.title


def test_the_page_waits_until_a_list_passes_its_check(monkeypatch):
    """Before a list passes F1 the page shows only the reason, no list, no table."""
    app = _page(monkeypatch, today=dt.date(2026, 12, 4))
    assert not app.exception and not app.error and not app.dataframe
    assert "January 2027" in app.info[0].value
    pending = _page(monkeypatch, today=dt.date(2027, 1, 5), reports=[report("2026-11-30", ["A"], f1=None)])
    assert not pending.dataframe and "no F1 result" in pending.info[0].value


def test_the_page_shows_the_list_and_the_paper_portfolio(monkeypatch):
    """With a passed list and prices: the top list, the value metric and tables; no token = a warning."""
    top = ["A", "B", "C"]
    app = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", top)], token="test-only")
    assert not app.exception and not app.error
    assert list(app.dataframe[0].value["symbol"]) == top
    assert app.metric[0].label == "Value" and len(app.dataframe) >= 2
    assert app.number_input[0].value == 2_000_000
    no_token = _page(monkeypatch, today=dt.date(2027, 2, 10), reports=[report("2026-11-30", top)])
    assert any("token is not configured" in w.value for w in no_token.warning)


@pytest.mark.parametrize("f1, words", [(False, "the paper portfolio is in cash"),
                                       (None, "stops at the last close before this month")])
def test_the_page_hides_a_list_that_is_no_longer_in_force(monkeypatch, f1, words):
    """Withdrawn or unsettled current review: no list table or heading, a warning, the portfolio history."""
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=f1)]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="test-only")
    assert not app.exception and not app.error
    assert not any("List of the" in s.value for s in app.subheader)
    assert any(words in w.value for w in app.warning)
    assert all("rank" not in d.value.columns for d in app.dataframe)


def test_the_page_shows_every_warning_of_a_running_portfolio(monkeypatch):
    """Notes, jumps, stale prices and a stop are all shown; the token never is."""
    jump = flat()
    jump[jump.index >= pd.Timestamp("2027-02-10")] = 160.0
    prices = {"NSE_EQ|A": jump, "NSE_EQ|B": flat(until="2027-06-25"), "NSE_EQ|C": flat(skip="2026-12-31")}
    reports = [report("2026-11-30", ["A", "B", "C"]), report("2027-05-31", ["A", "D", "E"], f1=None)]
    app = _page(monkeypatch, today=dt.date(2027, 7, 10), reports=reports, token="secret-token-value",
                loader=bars(prices))
    assert not app.exception and not app.error
    warnings = "\n".join(w.value for w in app.warning)
    for words in ("C had no price on 2026-12-31 and was not bought", "A moved +60% on 2027-02-10",
                  "No price on the last day for B", "Stopped at the close of 2027-06-30"):
        assert words in warnings
    assert app.metric[0].label == "Value" and "secret-token-value" not in _text(app)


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
                                            ("late", "B (history starts 2027-02-01, needed from 2026-12-31)")])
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

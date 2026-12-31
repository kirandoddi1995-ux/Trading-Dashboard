"""Extra tables of the Risk page: invented numbers worked out by hand (no network)."""
import ast
import datetime as dt
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import risk_lab as lab
from tests.test_risk_view import pick_two, run_page, stock_bars


def closes(returns, start=100.0):
    """Closes that follow `returns` on business days."""
    return pd.Series(start * np.cumprod(1 + np.concatenate([[0.0], returns])), index=pd.bdate_range("2026-01-01", periods=len(returns) + 1))


MARKET = np.tile([0.01, -0.01, 0.02, -0.015], 40)


def test_beta_is_the_slope_against_the_benchmark():
    """A stock that moves exactly twice the market has beta 2; the market against itself 1; a benchmark that never moves is refused."""
    got = lab.betas({"A": closes(2 * MARKET), "B": closes(MARKET)}, closes(MARKET))
    assert got["A"] == pytest.approx(2.0) and got["B"] == pytest.approx(1.0) and set(got) == {"A", "B"}
    with pytest.raises(ValueError, match="did not move"):
        lab.betas({"A": closes(MARKET)}, closes(np.zeros(160)))


def test_the_stress_table_works_out_each_loss_and_flags_the_limit():
    """600 in A (beta 2) and 400 in B (beta 0.5): book beta 1.4. Down 5% is -7% = -70; down 10% -14%; down 20% -28%; sectors: 1.4 x -3% - 15% = -19.2%; gap -10%. A 14% limit flags only what is beyond it."""
    t = lab.stress_table({"A": 2.0, "B": 0.5}, {"A": "IT", "B": "Metals"}, {"A": 600.0, "B": 400.0}, 14.5).set_index("scenario")
    assert t["change_pct"].round(6).tolist() == [-7.0, -14.0, -28.0, -19.2, -10.0]
    assert t.loc["Market falls 5%", "change_inr"] == pytest.approx(-70.0) and t["above_limit"].tolist() == [False, False, True, True, False]
    with pytest.raises(ValueError, match="no sector"):
        lab.stress_table({"A": 1.0}, {}, {"A": 1.0}, 10.0)
    with pytest.raises(ValueError, match="no value"):
        lab.stress_table({}, {}, {}, 10.0)


def test_book_returns_weight_by_rupees_in_column_order():
    """300 in A and 100 in B: 0.75 x 4% + 0.25 x -8% = 1%, whatever order the amounts come in."""
    r = pd.DataFrame({"A": [0.04], "B": [-0.08]})
    assert lab.book_returns(r, {"B": 100.0, "A": 300.0}).iloc[0] == pytest.approx(0.01)


def test_the_forward_range_is_repeatable_and_a_constant_history_has_one_outcome():
    """Every day +1%: ten sessions always give 1.01^10 - 1, no chance of loss. 100 days are too few."""
    out = lab.forward_range(pd.Series([0.01] * 200), 10)
    assert out["status"] == "OK" and out["terminal"]["0.05"] == pytest.approx(1.01 ** 10 - 1) and out["probability_of_loss"] == 0 and out["paths"] == lab.PATHS
    assert lab.forward_range(pd.Series([0.01] * 100), 10)["status"] == "INSUFFICIENT_HISTORY"


def test_weight_ideas_lean_to_the_calm_stock_and_keep_the_cap():
    """Two unrelated stocks, one three times as volatile: both mixes hold more of the calm one, columns sum to 100, lowest volatility is lowest. Cap: 2 names 100%, 4 names 50%, 8 or more 25%."""
    rng = np.random.default_rng(5)
    r = pd.DataFrame({"CALM": rng.normal(0, 0.01, 500), "WILD": rng.normal(0, 0.03, 500)})
    w, vol, notes = lab.weight_ideas(r, {"CALM": 100.0, "WILD": 100.0})
    assert notes == [] and list(w["Your book"]) == [50.0, 50.0] and w.sum().round(6).tolist() == [100.0] * 4
    assert w.loc["CALM", "Lowest volatility"] > w.loc["CALM", "Equal risk from each"] > 70 and vol["Lowest volatility"] < vol["Equal risk from each"] < vol["Your book"]
    assert vol["Your book"] == pytest.approx(math.sqrt(0.01 ** 2 + 0.03 ** 2) / 2 * math.sqrt(252) * 100, rel=0.08)
    assert [lab.weight_cap(n) for n in (2, 4, 8, 15)] == [1.0, 0.5, 0.25, 0.25]


def test_a_method_with_no_answer_is_named_and_the_others_stay(monkeypatch):
    """The solver fails for one method: a note names it, the other mix is still in the table."""
    real = lab.portfolio_opt.optimise
    monkeypatch.setattr(lab.portfolio_opt, "optimise", lambda r, m, cap, **k: {"status": "SOLVER_FAILED"} if m == "min_variance" else real(r, m, cap=cap, **k))
    r = pd.DataFrame(np.random.default_rng(2).normal(0, 0.01, (200, 2)), columns=["A", "B"])
    w, _, notes = lab.weight_ideas(r, {"A": 1.0, "B": 1.0})
    assert list(w.columns) == ["Your book", "Equal risk from each", "Split by similar groups"] and notes == ["Lowest volatility: no answer (SOLVER_FAILED)"]


def trade_bars(after):
    """30 bars at 100 with a range of 2 (ATR 2), then the (open, high, low, close) bars of `after`."""
    rows = [(100.0, 101.0, 99.0, 100.0)] * 30 + list(after)
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=pd.bdate_range("2026-09-01", periods=len(rows))).assign(Volume=1000.0)


def test_exit_replay_buys_at_the_close_and_starts_the_next_session():
    """Entry 100, 2 ATR stop 96. Next bar falls through 96: every rule set loses exactly 1 R in one session, less the cost (0.4% of 100 = 0.1 R)."""
    b = trade_bars([(99.0, 99.5, 95.0, 95.5)])
    out = lab.exit_replay(b, b.index[29], 2.0, cost_pct=0.4)
    assert out["entry"] == 100.0 and out["stop"] == pytest.approx(96.0) and out["entry_fill"] == "OK" and out["entry_date"] == b.index[29].date().isoformat()
    t = out["table"]
    late = t["rules"].str.contains("at the close")
    assert len(t) == 9 and t.loc[~late, "result_R"].tolist() == pytest.approx([-1.1] * 7) and set(t.loc[~late, "ended"]) == {"stop"} and set(t["sessions"]) == {1}
    assert t.loc[late, "result_R"].tolist() == pytest.approx([(95.5 - 100) / 4 - 0.1] * 2) and t.loc[late, "ended"].tolist() == ["closed below stop"] * 2      # its hard stop is at 94: the close, 95.5, is the sale
    assert set(t["last_day"]) == {b.index[30].date().isoformat()} and set(t["exit_possible"]) == {"OK"}


def test_the_rule_sets_part_ways_on_a_rise_that_fails():
    """Up to 110 (2.5 R), then down to 95. First stop only: -1 R at 96. The ladder books half at 2 R (108) and the rest at the locked 1 R stop (104), 1.5 R. The plain trail ends between them."""
    b = trade_bars([(101.0, 110.0, 100.5, 109.0), (108.0, 108.0, 95.0, 95.0)])
    t = lab.exit_replay(b, b.index[29], 2.0)["table"].set_index("rules")["result_R"]
    assert t["First stop only"] == pytest.approx(-1.0) and t["Full ladder (half at 2R, then trail)"] == pytest.approx(1.5)
    assert -1.0 < t["Trail 3 ATR below the high"] < 1.5


def test_the_time_stop_only_ends_the_variant_that_has_one():
    """Six flat bars with a three-session time stop: that variant ends on session 3, the one-night trade on session 1, the rest are still open and their sale is not judged."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 6)
    t = lab.exit_replay(b, b.index[29], 2.0, time_stop_bars=3)["table"].set_index("rules")
    assert t.loc["Full ladder + out after 3 flat bars", ["ended", "sessions", "exit_possible"]].tolist() == ["time", 3, "OK"]
    night = "One night only: sell at the next close, or at the stop"
    assert t.loc[night, ["result_R", "ended", "sessions"]].tolist() == [0.0, "time", 1]
    up = trade_bars([(101.0, 130.0, 101.0, 128.0), (128.0, 140.0, 127.0, 139.0)])
    assert lab.exit_replay(up, up.index[29], 2.0)["table"].set_index("rules").loc[night, ["result_R", "sessions"]].tolist() == [pytest.approx(7.0), 1]          # however far it ran, out on day one
    others = t.drop(["Full ladder + out after 3 flat bars", night])
    assert set(others["ended"]) == {"still open at the last bar"} and set(others["exit_possible"]) == {"n/a"} and set(others["sessions"]) == {6}


def test_a_day_that_opens_past_the_stop_is_kept_for_a_second_look():
    """Stop 96, open 94: the rule sets that act at once are listed with their stop and that open; a hard stop at 94 is not opened past. A short is the mirror image. A stop hit during the day is no gap."""
    down = trade_bars([(94.0, 95.0, 93.0, 94.5)])
    gaps = lab.exit_replay(down, down.index[29], 2.0)["gaps"]
    assert len(gaps) == 7 and gaps[0] == ("First stop only", down.index[30].date(), pytest.approx(96.0), 94.0) and not any("hard stop" in name for name, *_ in gaps)
    up = trade_bars([(106.0, 107.0, 105.0, 105.5)])
    assert lab.exit_replay(up, up.index[29], 2.0, short=True)["gaps"][0][2:] == (pytest.approx(104.0), 106.0)
    touched = trade_bars([(99.0, 99.5, 95.0, 95.5)])
    assert lab.exit_replay(touched, touched.index[29], 2.0)["gaps"] == []


def test_the_swing_plan_sells_half_at_two_r_and_judges_the_rest_at_the_close():
    """Up to 110: half goes at 108 (2R), the trail stands 2.5 ATR under 110. The next day dips under it and closes back above: the trade goes on, where the plain ladder's higher stop has already sold."""
    b = trade_bars([(101.0, 110.0, 100.5, 109.0), (108.0, 109.0, 102.5, 108.0), (108.0, 109.0, 107.0, 108.5)])
    t = lab.exit_replay(b, b.index[29], 2.0)["table"].set_index("rules")
    plan = t.loc[[n for n in t.index if n.startswith("Swing plan")][0]]
    assert plan["ended"] == "still open at the last bar" and plan["average_exit"] == pytest.approx((108.0 + 108.5) / 2) and t.loc["Full ladder (half at 2R, then trail)", "ended"] == "stop"


def test_the_exit_tab_compares_a_gap_with_waiting(monkeypatch):
    """A stock that opens 10% lower: the minutes of that day are read once and the wait is shown beside the open; a failed read is named by its class, the replay stays."""
    import opening_range as orb
    from tests.test_opening_range import day
    daily = with_open(stock_bars())
    cut = daily.index[-20]
    daily.loc[cut:, ["Open", "High", "Low", "Close"]] *= 0.8
    opened, asked = float(daily.at[cut, "Open"]), []

    def minutes(client, token, key, when, *, now):
        """The quiet day, moved to this price."""
        asked.append(when)
        quiet = day()
        quiet.index = quiet.index + (pd.Timestamp(when) - quiet.index[0].normalize())
        return quiet / 100.5 * opened
    monkeypatch.setattr(orb, "fetch_minutes", minutes)

    def replay():
        """The tab after one replay entered shortly before the fall."""
        out = run_page(monkeypatch, loader=lambda k: daily)
        out.date_input(key="exit_day").set_value(daily.index[-23].date()).run()
        press(out, "Replay the trade")
        return out
    out = replay()
    table = next(d.value for d in out.dataframe if "better than the open by %" in d.value.columns)
    assert not out.exception and set(table["day"]) == {cut.date().isoformat()} and (table["out at the open"] == round(opened, 2)).all() and set(asked) == {cut.date()} and len(asked) == 1
    monkeypatch.setattr(orb, "fetch_minutes", lambda *a, **k: 1 / 0)
    out = replay()
    assert not out.exception and any(f"Not worked out: {cut.date()}: ZeroDivisionError." in c.value for c in out.caption) and any("result_R" in d.value.columns for d in out.dataframe)


def test_a_locked_circuit_is_named_on_either_side():
    """5% band. Entry day stuck at 105 all day: that buy could not fill. Exit day stuck at the lower limit 95: the sale could not fill. With no band both pass."""
    up = trade_bars([(105.0, 105.0, 105.0, 105.0), (104.0, 105.0, 103.0, 104.0)])
    assert lab.exit_replay(up, up.index[30], 2.0, band_pct=5)["entry_fill"] == "UPPER_LOCK" and lab.exit_replay(up, up.index[30], 2.0)["entry_fill"] == "OK"
    down = trade_bars([(95.0, 95.0, 95.0, 95.0)])
    assert set(lab.exit_replay(down, down.index[29], 2.0, band_pct=5)["table"]["exit_possible"]) == {"LOWER_LOCK"}
    assert set(lab.exit_replay(down, down.index[29], 2.0)["table"]["exit_possible"]) == {"OK"}


def test_exit_replay_uses_the_last_session_before_a_holiday_and_refuses_impossible_input():
    """A Sunday entry means Friday's close. The last bar has no session after it; day 5 has no ATR; a huge or zero multiple is refused."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 10)
    friday = next(d for d in b.index[25:] if d.weekday() == 4)
    assert lab.exit_replay(b, friday + pd.Timedelta(days=2), 2.0)["entry_date"] == friday.date().isoformat()
    for day, mult, text in ((b.index[-1], 2.0, "no session after"), (b.index[4], 2.0, "too few bars"), (b.index[0] - pd.Timedelta(days=9), 2.0, "too few bars"),
                            (b.index[29], 60.0, "at or below zero"), (b.index[29], 0.0, "above zero"), (b.index[29], float("nan"), "above zero")):
        with pytest.raises(ValueError, match=text):
            lab.exit_replay(b, day, mult)


def test_a_half_sold_on_a_day_without_trades_is_named_even_when_the_last_sale_is_fine():
    """The ladder books half on a bar with zero volume, then closes on a normal one: NO_VOLUME for every rule set that sells half, and for the one-night trade sold that day, OK for the others. A trade still open after such a half sale is flagged too."""
    b = trade_bars([(101.0, 110.0, 100.5, 109.0), (108.0, 108.0, 95.0, 95.0)])
    b.iloc[30, b.columns.get_loc("Volume")] = 0.0
    t = lab.exit_replay(b, b.index[29], 2.0)["table"].set_index("rules")["exit_possible"]
    halves = t.index.str.contains("ladder|close only|Swing plan|One night")
    quick = t.index.str.startswith("Sell all")
    assert set(t[halves]) == {"NO_VOLUME"} and set(t[~halves]) == {"OK"} and quick.sum() == 1 and halves[quick].all()       # selling everything at 2R falls on the same day without trades
    still = lab.exit_replay(b.iloc[:31], b.index[29], 2.0)["table"].set_index("rules")
    assert still["ended"].value_counts().to_dict() == {"still open at the last bar": 7, "quick profit": 1, "time": 1} and still["exit_possible"].value_counts().to_dict() == {"NO_VOLUME": 6, "n/a": 3}


def test_a_trade_older_than_a_year_is_followed_to_its_real_end():
    """260 quiet sessions, then a fall through the stop: the first-stop trade ends on session 261, not 'still open' at an earlier cut."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 260 + [(97.0, 97.0, 90.0, 91.0)])
    row = lab.exit_replay(b, b.index[29], 2.0)["table"].set_index("rules").loc["First stop only"]
    assert row["ended"] == "stop" and row["sessions"] == 261 and row["result_R"] == pytest.approx(-1.0)


def test_only_a_real_date_column_is_dropped_and_repeated_names_are_refused():
    """Text in front is refused by name, not dropped. A 'Date' column of compact dates (all digits) is dropped; one holding anything else is refused. The same name twice is refused."""
    good = noise(2)
    text = good.copy()
    text.insert(0, "bad", "hello")
    with pytest.raises(ValueError, match="infinite values in: bad"):
        lab.parse_variants(csv(text))
    compact = good.copy()
    compact.insert(0, "Date", pd.bdate_range("2025-01-01", periods=300).strftime("%Y%m%d").astype(int))
    assert list(lab.parse_variants(csv(compact)).columns) == ["v0", "v1"]
    with pytest.raises(ValueError, match="'Date' column holds something"):
        lab.parse_variants(csv(compact.assign(Date="soon")))
    with pytest.raises(ValueError, match="used twice: v0"):
        lab.parse_variants(csv(good).replace("v0,v1", "v0,v0", 1))


def test_the_low_stop_sits_under_the_recent_low_with_a_buffer():
    """The lowest low of the last 20 sessions is 99 and the ATR 2: stop 99 - 0.4 = 98.6. A deeper low 21 sessions back is not used."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)])
    b.iloc[9, b.columns.get_loc("Low")] = 90.0
    out = lab.exit_replay(b, b.index[29], None)
    assert out["stop"] == pytest.approx(99.0 - 0.2 * _atr(b), abs=1e-9)


def _atr(b):
    """The 14-day ATR on the entry day."""
    import indicator_library as il
    return float(il.atr(b["High"], b["Low"], b["Close"], 14).iloc[29])


def test_a_short_replay_is_sold_at_the_close_and_bought_back():
    """Entry 100, 2 ATR stop 104. A rise through it loses 1 R plus the cost in every set but the closing stop. The rule names say above, not below."""
    b = trade_bars([(101.0, 105.0, 100.5, 104.5)])
    out = lab.exit_replay(b, b.index[29], 2.0, short=True, cost_pct=0.4)
    t = out["table"].set_index("rules")["result_R"]
    assert out["stop"] == pytest.approx(104.0) and out["entry_fill"] == "OK" and t["First stop only"] == pytest.approx(-1.1) and t["Trail 3 ATR above the low"] == pytest.approx(-1.1)
    assert "Out above the 20-day average after 1R" in t and "Buy back all at 2R if reached within 3 days, else ladder" in t and not any("below" in name for name in t.index)
    down = trade_bars([(99.0, 99.5, 90.0, 91.0), (92.0, 105.0, 92.0, 105.0)])
    won = lab.exit_replay(down, down.index[29], 2.0, short=True)["table"].set_index("rules")["result_R"]
    assert won["Full ladder (half at 2R, then trail)"] == pytest.approx(1.5) and won["First stop only"] == pytest.approx(-1.0)


def test_a_short_stop_over_the_recent_high_and_fills_on_the_other_side():
    """The highest high of 20 sessions is 101.5 (a 110 is older): stop a fifth of an ATR over it. A short cannot be entered at a lower lock nor bought back at an upper one."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)])
    b.iloc[9, b.columns.get_loc("High")] = 110.0
    b.iloc[15, b.columns.get_loc("High")] = 101.5
    assert lab.exit_replay(b, b.index[29], None, short=True)["stop"] == pytest.approx(101.5 + 0.2 * _atr(b), abs=1e-9)
    down = trade_bars([(95.0, 95.0, 95.0, 95.0), (96.0, 97.0, 95.0, 96.0)])
    assert lab.exit_replay(down, down.index[30], 2.0, short=True, band_pct=5)["entry_fill"] == "LOWER_LOCK"
    up = trade_bars([(105.0, 105.0, 105.0, 105.0)])
    assert set(lab.exit_replay(up, up.index[29], 2.0, short=True, band_pct=5)["table"]["exit_possible"]) == {"UPPER_LOCK"}


def black_scholes(price, days, vol, kind="CE", strike=100.0):
    """A second, separate pricing (error function, 6% rate) to check against."""
    t, s = days / 365.0, vol / 100.0
    d1 = (math.log(price / strike) + (0.06 + s * s / 2) * t) / (s * math.sqrt(t))
    n = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))          # noqa: E731
    call = price * n(d1) - strike * math.exp(-0.06 * t) * n(d1 - s * math.sqrt(t))
    return call if kind == "CE" else call - price + strike * math.exp(-0.06 * t)


def test_a_bought_call_is_stopped_on_the_share_price_and_priced_with_the_days_left():
    """Entry 100, stop 96, hit the next session: the call is sold at its worth at 96 with 29 days left (bars 1 calendar day apart), less 3% of the premium. With volatility a fifth lower it is worth less."""
    b = trade_bars([(99.0, 99.5, 95.0, 95.5)])
    gone = (b.index[30] - b.index[29]).days
    out = lab.option_replay(b, b.index[29], 2.0, kind="CE", days=30, volatility_pct=25.0, cost_pct=3.0)
    t = out["table"].set_index("rules")
    paid, back, hurt = black_scholes(100, 30, 25), black_scholes(96, 30 - gone, 25), black_scholes(96, 30 - gone, 20)
    assert out["strike"] == 100.0 and out["premium"] == pytest.approx(paid) and out["settles"] == (b.index[29] + pd.Timedelta(days=30)).date().isoformat() and len(t) == 10
    row = t.loc["First stop only"]
    assert row["option_out"] == pytest.approx(back) and row["result_pct"] == pytest.approx((back / paid - 1) * 100 - 3) and row["if_volatility_hurts_pct"] == pytest.approx((hurt / paid - 1) * 100 - 3)
    assert row["share_result_R"] == pytest.approx(-1.0) and row["ended"] == "stop" and row["last_day"] == b.index[30].date().isoformat()
    assert t.loc[lab.PREMIUM_RULE, "ended"] == "stop"          # hit during the day, before the close is judged


def test_each_option_has_its_side_and_a_sold_one_earns_what_the_buyer_loses():
    """A put bought or a call sold is a view on a fall: stop 104. A sold option's result is the bought one's with the sign turned, volatility hurts it upwards, and it has no premium rule."""
    b = trade_bars([(101.0, 105.0, 100.5, 104.5)])
    kw = {"days": 30, "volatility_pct": 25.0}
    stops = {(k, s): lab.option_replay(b, b.index[29], 2.0, kind=k, sold=s, **kw)["stop"] for k in ("CE", "PE") for s in (False, True)}
    assert stops == pytest.approx({("CE", False): 96.0, ("PE", True): 96.0, ("PE", False): 104.0, ("CE", True): 104.0})
    sold = lab.option_replay(b, b.index[29], 2.0, kind="CE", sold=True, **kw)["table"].set_index("rules").loc["First stop only"]
    gone = (b.index[30] - b.index[29]).days
    paid = black_scholes(100, 30, 25)
    assert sold["result_pct"] == pytest.approx(-(black_scholes(104, 30 - gone, 25) / paid - 1) * 100) and sold["if_volatility_hurts_pct"] == pytest.approx(-(black_scholes(104, 30 - gone, 30) / paid - 1) * 100)
    assert lab.PREMIUM_RULE not in set(lab.option_replay(b, b.index[29], 2.0, kind="PE", sold=True, **kw)["table"]["rules"])
    put = lab.option_replay(b, b.index[29], 2.0, kind="PE", **kw)
    assert put["premium"] == pytest.approx(black_scholes(100, 30, 25, "PE"))


def test_an_option_ends_at_its_expiry_for_what_it_is_in_the_money():
    """Ten quiet sessions closing at 101. Expiry falls on the weekend after: settled at Friday's close for exactly 1, and nothing later is read. A share price that never moved gives nothing back."""
    b = trade_bars([(100.0, 101.5, 99.5, 101.0)] * 10 + [(101.0, 160.0, 101.0, 160.0)])
    monday = next(i for i in range(31, 36) if b.index[i].weekday() == 0)
    days = (b.index[monday] - b.index[29]).days - 1          # the Sunday before
    out = lab.option_replay(b, b.index[29], 5.0, kind="CE", days=days, volatility_pct=60.0)
    row = out["table"].set_index("rules").loc["First stop only"]
    assert out["settles"] == b.index[monday - 1].date().isoformat() == row["last_day"] and row["option_out"] == pytest.approx(1.0) and row["ended"] == "expired"
    assert out["premium"] == pytest.approx(black_scholes(100, (b.index[monday - 1] - b.index[29]).days, 60))
    lost = lab.option_replay(b, b.index[29], 5.0, kind="PE", days=days, volatility_pct=60.0)["table"].set_index("rules").loc["First stop only"]
    assert lost["option_out"] == 0.0 and lost["result_pct"] == pytest.approx(-100.0)
    exact = lab.option_replay(b.iloc[:33], b.index[29], 5.0, kind="CE", days=(b.index[32] - b.index[29]).days, volatility_pct=60.0)          # the history ends on the expiry day itself
    assert set(exact["table"]["ended"]) >= {"expired"} and exact["settles"] == b.index[32].date().isoformat()
    still = lab.option_replay(b.iloc[:33], b.index[29], 5.0, kind="CE", days=60, volatility_pct=60.0)["table"].set_index("rules").loc["First stop only"]
    assert still["ended"] == "still open at the last bar" and still["option_out"] == pytest.approx(black_scholes(101, 60 - (b.index[32] - b.index[29]).days, 60))


def test_a_half_sold_early_is_priced_on_its_own_day_and_the_time_stop_is_the_typed_one():
    """2R is 108: half the call is sold that day at its worth at 108, the rest at the locked stop of 104 a session later. A flat share with a three-session time stop ends on session 3."""
    b = trade_bars([(101.0, 110.0, 100.5, 109.0), (108.0, 108.0, 95.0, 95.0)])
    row = lab.option_replay(b, b.index[29], 2.0, kind="CE", days=30, volatility_pct=25.0)["table"].set_index("rules").loc["Full ladder (half at 2R, then trail)"]
    left = [30 - (b.index[i] - b.index[29]).days for i in (30, 31)]
    assert row["option_out"] == pytest.approx(0.5 * black_scholes(108, left[0], 25) + 0.5 * black_scholes(104, left[1], 25)) and row["share_result_R"] == pytest.approx(1.5)
    flat = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 6)
    ended = lab.option_replay(flat, flat.index[29], 2.0, kind="CE", days=30, volatility_pct=25.0, time_stop_bars=3)["table"].set_index("rules")
    assert ended.loc["Full ladder + out after 3 flat bars", ["ended", "sessions"]].tolist() == ["time", 3]


def test_a_stop_before_the_expiry_keeps_its_name_and_the_last_close_is_the_expiry():
    """The stop is hit two sessions before the expiry: 'stop', not 'expired'. A one-session option that loses everything has expired; the premium rule does not claim it."""
    b = trade_bars([(99.0, 99.5, 95.0, 95.5)] + [(95.0, 96.0, 94.0, 95.0)] * 3)
    days = (b.index[32] - b.index[29]).days
    t = lab.option_replay(b, b.index[29], 2.0, kind="CE", days=days, volatility_pct=25.0)["table"].set_index("rules")
    assert t.loc["First stop only", "ended"] == "stop" and t.loc["First stop only", "sessions"] == 1
    flat = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 3)
    t = lab.option_replay(flat, flat.index[29], 2.0, kind="CE", days=(flat.index[30] - flat.index[29]).days, volatility_pct=25.0)["table"].set_index("rules")
    assert t.loc[lab.PREMIUM_RULE, "ended"] == "expired" and t.loc[lab.PREMIUM_RULE, "result_pct"] == pytest.approx(-100.0)


def test_the_expiry_comes_from_the_calendar_not_from_where_the_prices_end():
    """An expiry on Sunday is Friday's, whether or not Monday's bar is there yet: same premium, same result. 20 Oct 2026 is a holiday: the 19th. A missing expiry-day bar is refused, and an unloaded year knows weekends."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 8)
    friday = next(i for i in range(31, 36) if b.index[i].weekday() == 4)
    kw = {"kind": "CE", "days": (b.index[friday] - b.index[29]).days + 2, "volatility_pct": 25.0}
    before, after = (lab.option_replay(b.iloc[:friday + n], b.index[29], 2.0, **kw) for n in (1, 2))
    assert before["settles"] == after["settles"] == b.index[friday].date().isoformat() and before["premium"] == after["premium"]
    pd.testing.assert_frame_equal(before["table"], after["table"])
    assert before["table"].set_index("rules").loc["First stop only", "ended"] == "expired"
    assert lab._session_on_or_before(dt.date(2026, 10, 20)) == dt.date(2026, 10, 19) and lab._session_on_or_before(dt.date(2031, 6, 1)) == dt.date(2031, 5, 30)
    with pytest.raises(ValueError, match="no bar for the expiry day"):
        lab.option_replay(b.drop(b.index[friday]), b.index[29], 2.0, **kw)


def test_the_premium_rule_sells_on_lost_time_and_keeps_half_a_gain():
    """A flat share: waiting alone costs a quarter of the premium, so it is sold at the first close that shows it, never earlier. A jump to 108 then back to 104: sold at that close because half the gain is gone."""
    flat = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 20)
    out = lab.option_replay(flat, flat.index[29], 2.0, kind="CE", days=30, volatility_pct=25.0)
    row, paid = out["table"].set_index("rules").loc[lab.PREMIUM_RULE], black_scholes(100, 30, 25)
    worth = [black_scholes(100, 30 - (d - flat.index[29]).days, 25) for d in flat.index[30:]if (d - flat.index[29]).days < 30]
    first = next(i for i, w in enumerate(worth, 1) if w <= 0.75 * paid)
    assert row["ended"] == "premium down 25%" and row["sessions"] == first and row["option_out"] == pytest.approx(worth[first - 1]) and row["share_result_R"] == pytest.approx(0.0)
    jump = trade_bars([(100.0, 108.0, 100.0, 108.0), (107.0, 107.0, 103.0, 103.0), (103.0, 104.0, 102.0, 103.0)])
    row = lab.option_replay(jump, jump.index[29], 2.0, kind="CE", days=30, volatility_pct=25.0)["table"].set_index("rules").loc[lab.PREMIUM_RULE]
    assert row["ended"] == "half the gain given back" and row["sessions"] == 2 and row["share_result_R"] == pytest.approx(0.75)
    small = trade_bars([(100.0, 100.8, 100.0, 100.8), (100.8, 100.8, 99.9, 100.0)])          # never up 30%: a small gain given back is not a reason
    assert lab.option_replay(small, small.index[29], 2.0, kind="CE", days=300, volatility_pct=25.0)["table"].set_index("rules").loc[lab.PREMIUM_RULE, "ended"] == "still open at the last bar"


def test_an_option_that_makes_no_sense_is_refused():
    """A strike of another stock, a worthless option, no days, no volatility, an unknown kind, and an expiry before the next session."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 5)
    good = {"kind": "CE", "days": 30, "volatility_pct": 25.0}
    friday = next(d for d in b.index[25:32] if d.weekday() == 4)
    for day, change, text in ((b.index[29], {"strike": 201.0}, "far from the entry"), (b.index[29], {"strike": 49.0}, "far from the entry"), (b.index[29], {"strike": 199.0, "days": 5}, "almost nothing"), (b.index[29], {"days": 0}, "above zero"),
                              (b.index[29], {"volatility_pct": 0.0}, "above zero"), (b.index[29], {"volatility_pct": float("nan")}, "above zero"), (b.index[29], {"kind": "FUT"}, "a call"), (friday, {"days": 1}, "no session between")):
        with pytest.raises(ValueError, match=text):
            lab.option_replay(b, day, 2.0, **{**good, **change})
    assert lab.option_replay(b, b.index[29], 2.0, **good, strike=200.0 / 2)["strike"] == 100.0


def test_a_view_moves_money_towards_its_stock_and_only_when_given():
    """Two alike, unrelated stocks held equally. A strong good view on A puts more in A; a bad one less. Without a view the mix is not there."""
    r = pd.DataFrame(np.random.default_rng(4).normal(0, 0.01, (400, 2)), columns=["A", "B"])
    held = {"A": 1.0, "B": 1.0}
    good, bad = (lab.weight_ideas(r, held, ("A", v, 80.0))[0].loc["A", "With your view"] for v in (40.0, -10.0))
    assert good > 60 > 40 > bad and "With your view" not in lab.weight_ideas(r, held)[0]


def csv(frame, **kw):
    """The frame as CSV text."""
    return frame.to_csv(index=False, **kw)


def noise(cols, n=300, seed=0):
    """Pure-luck variants."""
    return pd.DataFrame(np.random.default_rng(seed).normal(0, 0.01, (n, cols)), columns=[f"v{i}" for i in range(cols)])


def test_a_date_column_is_dropped_and_bad_files_are_refused_with_the_reason():
    """Dates in front go, numbers stay. One variant, a blank cell, text, infinity, 59 days, a flat column, 51 columns and an empty file are each refused by name."""
    good = noise(2)
    dated = good.copy()
    dated.insert(0, "day", pd.bdate_range("2025-01-01", periods=300).astype(str))
    assert list(lab.parse_variants(csv(dated)).columns) == ["v0", "v1"] and len(lab.parse_variants(csv(good))) == 300
    blank, text, inf, flat = (good.astype(object) for _ in range(4))
    blank.iloc[3, 1], text.iloc[3, 1], inf.iloc[3, 1] = None, "x", "inf"
    flat["v1"] = 0.0
    for bad, why in ((good[["v0"]], "found 1"), (blank, "infinite values in: v1"), (text, "infinite values in: v1"), (inf, "infinite values in: v1"), (good.head(59), "only 59 days"),
                     (flat, "never change in: v1"), (noise(51), "found 51")):
        with pytest.raises(ValueError, match=why):
            lab.parse_variants(csv(bad))
    with pytest.raises(ValueError, match="not a readable CSV"):
        lab.parse_variants("")
    assert len(lab.parse_variants(csv(good.head(60)))) == 60


def test_luck_fails_the_check_and_a_real_edge_passes_until_many_tries_are_admitted():
    """20 pure-noise rules do not pass. One rule with a strong daily edge beside noise passes and is named; the count of tries never drops below the file's columns, and more tries lower the first number."""
    assert not lab.check_backtest(noise(20), 2)["passes"]
    edge = noise(5, 600, seed=3)
    edge["v2"] += 0.004
    out = lab.check_backtest(edge, 2)
    assert out["passes"] and out["best"] == "v2" and out["trials"] == 5 and out["days"] == 600 and out["pbo"] == 0
    assert out["sharpe_annual"] == pytest.approx(edge["v2"].mean() / edge["v2"].std() * math.sqrt(252))
    weak = noise(5, 600, seed=3)
    weak["v2"] += 0.001
    assert lab.check_backtest(weak, 10_000)["dsr"] < lab.check_backtest(weak, 5)["dsr"]


def test_missing_sectors_names_the_stock():
    """Blank or absent industry."""
    assert lab.missing_sectors(["A", "B", "C"], {"A": "IT", "B": ""}) == ["B", "C"]


def test_the_module_never_reaches_a_network_database_or_order():
    """Only the standard library, numpy, pandas and the project's own pure modules."""
    names = {a.name.split(".")[0] for n in ast.walk(ast.parse(Path(lab.__file__).read_text(encoding="utf-8"))) if isinstance(n, ast.Import) for a in n.names}
    assert not names & {"requests", "psycopg", "streamlit", "urllib", "socket"}


# ---- on the page ----------------------------------------------------------------------------------------------------------------------
def test_the_portfolio_tab_shows_stress_range_and_other_weights(monkeypatch):
    """Two identical stocks that move exactly with NIFTY: beta 1, so a 20% market fall is -20% and passes the 10% limit warning; the range and the weights appear."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    a, b = pick_two(out)
    assert not out.exception and not out.error
    stress = next(d.value for d in out.dataframe if "scenario" in d.value.columns).set_index("scenario")
    assert stress.loc["Market falls 20%", "change_pct"] == pytest.approx(-20.0) and any("scenarios lose more than your 10% limit" in w.value for w in out.warning)
    assert any(m.label == "Chance of a loss" for m in out.metric) and any("Your book" in d.value.columns for d in out.dataframe)


def test_nifty_failing_hides_only_the_stress_table(monkeypatch):
    """NIFTY's read fails: the reason is shown and the range and weights are still there."""
    def loader(key):
        """Serve stocks, fail the index."""
        if key.startswith("NSE_INDEX"):
            raise ConnectionError("down")
        return stock_bars()
    out = run_page(monkeypatch, loader=loader)
    pick_two(out)
    assert not out.exception and any("NIFTY could not be read (ConnectionError)" in i.value for i in out.info)
    assert not any("scenario" in d.value.columns for d in out.dataframe) and any(m.label == "Chance of a loss" for m in out.metric)


def with_open(bars):
    """The page helper's bars plus an open price."""
    return bars.assign(Open=bars["Close"], Volume=1000.0)


def press(out, label):
    """Click the button with this label."""
    next(b for b in out.button if b.label == label).click().run()


def test_the_exit_tab_replays_a_trade_and_explains_a_bad_one(monkeypatch):
    """A click gives the nine-row table; a stop 10 ATRs wide on a 20% daily range is refused in words, not a traceback."""
    out = run_page(monkeypatch, loader=lambda k: with_open(stock_bars()))
    press(out, "Replay the trade")
    assert not out.exception and not out.error and len(next(d.value for d in out.dataframe if "result_R" in d.value.columns)) == 9
    out = run_page(monkeypatch, loader=lambda k: with_open(stock_bars(spread=10.0)))
    out.number_input(key="exit_atr").set_value(10.0).run()
    press(out, "Replay the trade")
    assert not out.exception and any("at or below zero" in e.value for e in out.error)


def test_the_exit_tab_replays_a_short_and_an_option(monkeypatch):
    """The short says futures are needed; the option table has the premium rule and says its prices are estimates; selling one warns about losses. A far strike is refused in words."""
    out = run_page(monkeypatch, loader=lambda k: with_open(stock_bars()))
    out.radio(key="exit_trade").set_value("Short the stock").run()
    press(out, "Replay the trade")
    assert not out.exception and not out.error and any(m.value.startswith("Sold short at") for m in out.markdown) and any("selling the stock's future" in c.value for c in out.caption)
    assert any("above" in r for r in next(d.value for d in out.dataframe if "result_R" in d.value.columns)["rules"])
    out.radio(key="exit_trade").set_value("Option").run()
    assert out.selectbox(key="exit_band").disabled
    press(out, "Replay the trade")
    table = next(d.value for d in out.dataframe if "option_out" in d.value.columns)
    assert not out.exception and not out.error and len(table) == 10 and any("ESTIMATE" in c.value for c in out.caption) and not any("many times its premium" in c.value for c in out.caption)
    out.selectbox(key="exit_option").set_value("Sell a put").run()
    press(out, "Replay the trade")
    assert not out.exception and len(next(d.value for d in out.dataframe if "option_out" in d.value.columns)) == 9 and any("many times its premium" in c.value for c in out.caption)
    out.number_input(key="exit_strike").set_value(1_000_000.0).run()
    press(out, "Replay the trade")
    assert not out.exception and any("far from the entry price" in e.value for e in out.error)


def test_the_option_choices_reach_the_replay(monkeypatch):
    """Each of the four choices, the strike (0 = none), days, volatility and cost arrive as typed; so does the short flag."""
    seen = []
    def stop(*a, **kw):
        """Record and end."""
        seen.append(kw)
        raise ValueError("enough")
    monkeypatch.setattr(lab, "option_replay", stop)
    monkeypatch.setattr(lab, "exit_replay", stop)
    out = run_page(monkeypatch, loader=lambda k: with_open(stock_bars()))
    press(out, "Replay the trade")
    out.radio(key="exit_trade").set_value("Short the stock").run()
    press(out, "Replay the trade")
    assert [kw["short"] for kw in seen] == [False, True] and seen[0]["cost_pct"] == 0.3
    out.radio(key="exit_trade").set_value("Option").run()
    for choice, kind, sold in (("Buy a call", "CE", False), ("Buy a put", "PE", False), ("Sell a call", "CE", True), ("Sell a put", "PE", True)):
        out.selectbox(key="exit_option").set_value(choice).run()
        press(out, "Replay the trade")
        assert (seen[-1]["kind"], seen[-1]["sold"], seen[-1]["strike"]) == (kind, sold, None)
    out.number_input(key="exit_strike").set_value(120.0).run()
    out.number_input(key="exit_days").set_value(12).run()
    press(out, "Replay the trade")
    assert (seen[-1]["strike"], seen[-1]["days"], seen[-1]["volatility_pct"], seen[-1]["cost_pct"], seen[-1]["time_stop_bars"]) == (120.0, 12, 25.0, 3.0, 10)


def test_the_exit_tab_names_a_failed_read_and_a_rejected_token(monkeypatch):
    """TimeoutError by class name; PermissionError as the token message."""
    def fail(exc):
        """A loader that raises."""
        def load(key):
            """Raise."""
            raise exc
        return load
    for exc, text in ((TimeoutError("x"), "TimeoutError"), (PermissionError("x"), "rejected the server's token")):
        out = run_page(monkeypatch, loader=fail(exc))
        press(out, "Replay the trade")
        assert not out.exception and any(text in e.value for e in out.error)


def test_the_backtest_tab_checks_a_file_and_refuses_a_bad_one(monkeypatch):
    """Noise: the not-better-than-luck warning. One column: the reason. Neither reads a price."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    out.file_uploader(key="luck_file").upload("r.csv", csv(noise(20)).encode(), "text/csv").run()
    assert not out.exception and any("not clearly better than luck" in w.value for w in out.warning) and any(m.label.startswith("Best rule: v") for m in out.metric)
    figures = {m.label: float(m.value.rstrip("%")) for m in out.metric if m.label in ("Return a year", "Return a year after tax", "Biggest fall")}
    assert len(figures) == 3 and figures["Return a year after tax"] <= figures["Return a year"] and figures["Biggest fall"] < 0 and any(w.value.startswith("Too little data: ") for w in out.warning)
    out.file_uploader(key="luck_file").upload("one.csv", csv(noise(1)).encode(), "text/csv").run()
    assert not out.exception and any("found 1" in e.value for e in out.error) and out.calls == []


def test_a_year_before_and_after_tax_by_hand():
    """Year 1 loses 10%, year 2 doubles: the loss is taken off the gain before the tax. The deepest fall runs from a top, the start included. A day that loses everything is refused."""
    days = np.zeros(2 * lab.TRADING_DAYS)
    days[5], days[lab.TRADING_DAYS + 5] = -0.1, 1.0
    out = lab.yearly(days, 20.0)
    assert out["worst"] == pytest.approx(-10.0) and out["gross"] == pytest.approx((1.8 ** 0.5 - 1) * 100) and out["net"] == pytest.approx(((1.8 - 0.8 * 0.2) ** 0.5 - 1) * 100)
    assert lab.yearly(days, 0.0)["net"] == pytest.approx(out["gross"])
    for bad in ((np.array([0.1, -1.0]), 20.0), (days, 101.0)):
        with pytest.raises(ValueError):
            lab.yearly(*bad)


def test_a_loss_is_forgotten_after_eight_years():
    """10% lost in year 1 and gained in year 9 is not taxed; in year 10 it is."""
    def net(year):
        days = np.zeros(year * lab.TRADING_DAYS)
        days[0], days[-1] = -0.1, 1 / 0.9 - 1
        return (lab.yearly(days, 20.0)["net"] / 100 + 1) ** year
    assert net(9) == pytest.approx(1.0) and net(10) == pytest.approx(0.98)


def test_too_little_data_is_named():
    """Two years with two trades: both reasons. Five years traded every day: none."""
    few = np.zeros(2 * lab.TRADING_DAYS)
    few[:2] = 0.01
    assert [w.split(":")[0] for w in lab.too_little(few)] == ["2.0 years of days", "only 2 days with a gain or a loss"] and lab.too_little(np.full(5 * lab.TRADING_DAYS, 0.001)) == []


def test_the_low_stop_choice_reaches_the_replay(monkeypatch):
    """Choosing the low disables the ATR box and the replay names a stop under the 20-day low."""
    out = run_page(monkeypatch, loader=lambda k: with_open(stock_bars()))
    out.radio(key="exit_stop_kind").set_value("Just past the 20-day low (high for a short)").run()
    assert out.number_input(key="exit_atr").disabled
    press(out, "Replay the trade")
    assert not out.exception and not out.error and any("first stop" in m.value for m in out.markdown)


def test_a_view_on_the_page_adds_its_column(monkeypatch):
    """Ticking the box and computing shows the extra mix."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars(list(np.random.default_rng(len(k) + ord(k[-1])).normal(0, 0.01, 200))))
    a, b = lab_symbols()
    out.multiselect[0].select(a).select(b).run()
    out.checkbox(key="view_on").check().run()
    next(b for b in out.button if b.label.startswith("Read daily closes")).click().run()
    assert not out.exception and any("With your view" in d.value.columns for d in out.dataframe)


def lab_symbols():
    """Two real symbols."""
    from tests.test_risk_view import two_symbols
    return two_symbols()


def test_the_option_tab_works_out_the_default_spread(monkeypatch):
    """Buy the 100 call at 3, sell the 105 call at 1, 100 units: pays 200, can make 300, can lose 200, breaks even at 102. No price is read."""
    out = run_page(monkeypatch, loader=lambda k: stock_bars())
    values = {m.label: m.value for m in out.metric}
    assert (values["Premium paid"], values["Most it can make"], values["Most it can lose"], values["Breaks even at"]) == ("200", "300", "200", "102.00") and out.calls == []


def announced(day, clock):
    """An IST time on `day` as the database gives it (UTC)."""
    return pd.Timestamp(f"{day.date()} {clock}", tz="Asia/Kolkata").tz_convert("UTC").to_pydatetime()


def test_the_last_close_before_results_is_the_session_before_an_announcement_in_market_hours():
    """Announced at 13:00: the session before. At 15:30 or in the evening: that day. On a Sunday: Friday. Before the first session: nothing."""
    index = pd.bdate_range("2026-09-01", periods=10)          # Tuesday 1 September to Monday 14
    for when, expected in ((announced(index[3], "13:00"), [2]), (announced(index[3], "15:30"), [3]), (announced(index[3], "19:30"), [3]), (announced(pd.Timestamp("2026-09-06"), "12:00"), [3]), (announced(pd.Timestamp("2026-08-30"), "12:00"), []), (announced(pd.Timestamp("2026-10-30"), "12:00"), [9])):
        assert [i for i, x in enumerate(lab.before_results(index, [when])) if x] == expected


def test_results_during_the_trade_add_two_rule_sets():
    """Two quiet sessions, results that evening, then a fall through both stops. Out before: 0 R. Tighter stop (1.5 ATR under 100 = about 97): a smaller loss than the first stop's 1 R. Results outside the trade add nothing; an entry just before them is said."""
    b = trade_bars([(100.0, 100.5, 99.5, 100.0)] * 2 + [(99.0, 99.5, 95.0, 95.5)])
    evening = announced(b.index[31], "19:00")
    out = lab.exit_replay(b, b.index[29], 2.0, announced=[evening])
    t = out["table"].set_index("rules")["result_R"]
    assert out["results"] == [b.index[31].date()] and len(t) == 11 and not out["into_results"] and t["First stop only"] == pytest.approx(-1.0)
    assert t["First stop, out at the last close before results"] == pytest.approx(0.0) and -0.8 < t["First stop, moved to 1.5 ATR at the last close before results"] < -0.6
    for when, into in ((announced(b.index[10], "19:00"), False), (announced(b.index[29], "19:00"), True)):
        other = lab.exit_replay(b, b.index[29], 2.0, announced=[when])
        assert other["results"] == [] and len(other["table"]) == 9 and other["into_results"] is into

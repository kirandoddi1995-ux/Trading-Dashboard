"""Where a move of the day came from and how far a stock moves around its results, on invented prices."""
import datetime as dt

import pandas as pd
import pytest

import intraday_view as iv
import stock_days as sd

KINDS = {**{f"P{k}": "Power" for k in range(6)}, **{f"B{k}": "Banks" for k in range(12)}, "ME": "Power", "LONE": "Textiles"}


def moved(power=0.0, banks=0.0, **more):
    """The day's change of every stock."""
    return {s: power if k == "Power" else banks for s, k in KINDS.items() if s not in ("ME", "LONE")} | more


@pytest.mark.parametrize(("day", "me", "usual", "words"), [
    (moved(0.1, 0.1), 4.0, 1.0, "Mostly the stock itself"), (moved(3.0, 0.1), 3.2, 1.0, "Mostly its sector"), (moved(-2.0, -2.0), -2.1, 1.0, "Mostly the whole market"),
    (moved(0.1, 0.1), 0.8, 1.0, "An ordinary day"), (moved(-3.0, 0.5), 2.0, 1.0, "Mostly the stock itself"), (moved(0.1, 0.1), 4.0, None, "Mostly the stock itself"),
])
def test_where_the_move_came_from(day, me, usual, words):
    found = sd.parts("ME", day | {"ME": me}, KINDS, usual)
    assert words in found["says"] and found["sector"] == day["P0"] and found["others"] == 6 and found["stock"] == me


def test_too_few_companies_are_no_sector_and_no_price_is_no_answer():
    found = sd.parts("LONE", moved(0.1, 0.1, LONE=5.0), KINDS, 1.0)
    assert found["sector"] is None and "too few companies here" in found["says"] and found["market"] == pytest.approx(0.1)
    assert sd.parts("ME", moved(), KINDS, 1.0) is None and sd.parts("ME", {"ME": 1.0}, KINDS, 1.0) is None


def quote(last, before, when):
    """Upstox's quote of one stock."""
    return {"last_price": last, "average_price": last, "volume": 10, "net_change": last - before, "ohlc": {"open": last, "high": last, "low": last}, "last_trade_time": str(int(when.timestamp() * 1000))}


def test_only_the_newest_day_counts():
    """A stock that did not trade on it has no change; a broken quote is left out."""
    now, old = (dt.datetime(2027, 1, d, 11, 0, tzinfo=iv.IST) for d in (4, 1))
    quotes = {"A": quote(102.0, 100.0, now), "B": quote(99.0, 100.0, old), "C": {}, "D": {"last_trade_time": "x"}}
    assert sd.newest_day(quotes) == dt.date(2027, 1, 4) and sd.changes(quotes, dt.date(2027, 1, 4)) == {"A": pytest.approx(2.0)} and sd.newest_day({"C": {}}) is None


def bars(steps, end="2026-12-31"):
    """Daily closes that move by these %."""
    close = 100.0 * (1 + pd.Series([0.0, *steps]) / 100.0).cumprod()
    return pd.DataFrame({"Close": close.to_numpy()}, index=pd.bdate_range(end=end, periods=len(close)))


def test_the_usual_day_leaves_out_the_day_itself():
    found = bars([1.0, -1.0] * 40 + [9.0])
    assert sd.usual_day(found, found.index[-1].date()) == pytest.approx(1.0) and sd.usual_day(bars([1.0] * 30), dt.date(2027, 1, 1)) is None and sd.usual_day(pd.DataFrame(), dt.date(2027, 1, 1)) is None


def at(day, hour, minute=0):
    """A filing's time."""
    return dt.datetime.combine(pd.Timestamp(day).date(), dt.time(hour, minute), iv.IST).astimezone(dt.timezone.utc)


def test_results_told_by_day_and_by_night_are_both_found():
    """Moves of 1% on all days but the four after or on results, 5% up or down. Evening files: the next session (or that of the same day); a morning file: the same day; a Saturday: Friday and Monday."""
    steps = [1.0, -1.0] * 60
    for place, size in ((20, 5.0), (45, -5.0), (70, 5.0), (95, -5.0)):
        steps[place] = size
    found = bars(steps)
    days = found.index
    friday = next(k for k in range(90, 100) if days[k].weekday() == 4)
    told = [at(days[20], 19), at(days[46], 19), at(days[71], 7, 40), at(days[96], 21)]          # steps[k] is the move into days[k + 1]
    out = sd.results_days(found, [*told, at("2020-01-01", 19), at(days[-1], 19)])          # before the prices, and the next session still to come
    table = out["table"]
    assert len(table) == 4 and out["results"] == pytest.approx(5.0) and out["usual"] == pytest.approx(1.0) and (out["up"], out["down"]) == (2, 2)
    assert table["filed"].iloc[0].startswith(f"{days[96]:%d %b %Y}") and table["larger move %"].tolist() == pytest.approx([-5.0, 5.0, -5.0, 5.0])
    assert table["session after %"].iloc[3] == pytest.approx(5.0) and table["session before %"].iloc[0] == pytest.approx(-5.0) and table["session after %"].iloc[1] == pytest.approx(5.0)
    weekend = sd.results_days(found, [at(days[friday] + pd.Timedelta(days=1), 18)])
    assert weekend["results"] is None and weekend["table"][["session before %", "session after %"]].iloc[0].tolist() == pytest.approx([steps[friday - 1], steps[friday]])
    assert sd.results_days(found, [])["table"].empty


def test_almost_nothing_has_no_minus():
    assert [sd.percent(v) for v in (-0.004, 0.004, -0.02, 1.256)] == ["+0.00%", "+0.00%", "-0.02%", "+1.26%"]

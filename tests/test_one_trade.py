"""One trade played many times, on invented days: every ending by hand, the fair game, and the risk page with it."""
import numpy as np
import pandas as pd
import pytest

import one_trade as ot
from tests import test_risk_view as page_of


def day(opens=0.0, high=0.0, low=0.0, close=0.0):
    """The same past session, many times, from % moves."""
    return np.log1p(np.array([[opens, high, low, close]] * 10) / 100.0)


def one(past, stop, target, sessions):
    """The single way such a trade ends."""
    found = ot.play(past, 100.0, stop, target, sessions, times=4)
    assert all(len(set(v.tolist())) == 1 for v in found.values())
    return round(float(found["leave"][0]), 4), int(found["how"][0]), bool(found["gap"][0]), bool(found["both"][0])


@pytest.mark.parametrize(("past", "stop", "target", "sessions", "ends"), [
    (day(high=1, low=-3, close=-1), 98, 110, 5, (98.0, -1, False, False)),          # the stop during the day
    (day(opens=-4, low=-5, high=-3, close=-4), 98, 110, 5, (96.0, -1, True, False)),          # opened beyond it
    (day(high=6, low=-1, close=5), 90, 110, 5, (110.0, 1, False, False)),          # the target on the second day: 105, then up to 111.3
    (day(opens=12, high=13, low=11, close=12), 90, 110, 5, (112.0, 1, False, False)),          # opened beyond the target
    (day(high=12, low=-12), 90, 110, 5, (90.0, -1, False, True)),          # both on one day: the stop
    (day(high=1, low=-1, close=1), 90, 110, 2, (102.01, 0, False, False)),          # time was up
    (day(high=3, low=-1, close=2), 102, 90, 5, (102.0, -1, False, False)),          # sold first: a rise reaches the stop
    (day(opens=4, high=5, low=3, close=4), 102, 90, 5, (104.0, -1, True, False)),
    (day(opens=-11, high=-10, low=-12, close=-11), 102, 90, 5, (89.0, 1, False, False)),
])
def test_every_way_a_trade_can_end(past, stop, target, sessions, ends):
    assert one(past, stop, target, sessions) == ends


def prices(n=400, rise=0.002, seed=1):
    """A stock that rises every day on average."""
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(rise, 0.015, n)))
    opens = np.r_[100.0, close[:-1]] * np.exp(rng.normal(0, 0.004, n))
    return pd.DataFrame({"Open": opens, "High": np.maximum(opens, close) * 1.004, "Low": np.minimum(opens, close) * 0.996, "Close": close}, index=pd.bdate_range(end="2026-12-31", periods=n))


def test_a_past_rise_does_not_make_the_trade_good():
    """Without the average gain a purchase and a sale both earn about nothing before costs, far from the 2% a rise of 0.2% a day would bring in ten sessions."""
    for same_day in (False, True):
        past = ot.moves(prices(), same_day)
        assert np.exp(past[:, 3]).mean() == pytest.approx(1.0) and (past[:, 1] >= past[:, 2]).all() and (not same_day or (past[:, 0] == 0).all())
    for stop, target in ((95.0, 110.0), (105.0, 90.0)):
        found = ot.play(ot.moves(prices(), False), 100.0, stop, target, 10)
        assert abs(found["leave"].mean() - 100.0) < 0.35
    assert len(ot.moves(prices(900), False)) == ot.LAST
    with pytest.raises(ValueError, match="Only 99 past sessions"):
        ot.moves(prices(100), False)


def test_the_figures_by_hand():
    """Two of four reach 110, one the stop at 95, one opened at 90: ten shares, ₹1 a share of costs."""
    played = {"leave": np.array([110.0, 110.0, 95.0, 90.0]), "how": np.array([1, 1, -1, -1]), "gap": np.array([False, False, False, True]), "both": np.zeros(4, bool)}
    found = ot.told(played, 100.0, True, 10, lambda leave: 1.0)
    assert (found["won"], found["win"], found["loss"], found["each"], found["gap"], found["stop"], found["target"], found["time"]) == (0.5, 90.0, -85.0, 2.5, 0.25, 0.5, 0.5, 0.0)
    assert found["needed"] == pytest.approx(85 / 175) and found["row"] >= 3
    short = ot.told(played, 100.0, False, 10, lambda leave: 0.0)
    assert short["won"] == 0.5 and short["each"] == -12.5
    none = ot.told(played | {"leave": np.full(4, 110.0)}, 100.0, True, 10, lambda leave: 0.0)
    assert none["won"] == 1.0 and none["loss"] == 0.0 and none["row"] is None and none["needed"] == 0.0


def test_a_cost_that_jumps_at_a_price_is_not_smoothed():
    """18 paise of gain against a cost of 30 from ₹250 on, 10 below it: a loss stays a loss."""
    played = {"leave": np.array([249.0, 250.01, 260.0]), "how": np.zeros(3, int), "gap": np.zeros(3, bool), "both": np.zeros(3, bool)}
    asked = []
    found = ot.told(played, 249.83, True, 1, lambda leave: asked.append(leave) or (0.1 if leave < 250 else 0.3))
    assert found["won"] == pytest.approx(1 / 3) and asked == [249.0, 250.01, 260.0]


@pytest.mark.parametrize("plan", [(100.0, 101.0, 110.0, 5), (100.0, 95.0, 99.0, 5), (100.0, 0.0, 110.0, 5), (100.0, 95.0, 110.0, 0)])
def test_a_plan_that_is_none_is_refused(plan):
    with pytest.raises(ValueError, match="between"):
        ot.play(day(), *plan)


def opened(monkeypatch, bars, **plan):
    """The risk page with a plan for one stock."""
    from streamlit.testing.v1 import AppTest
    kept, name = AppTest.from_file, page_of.lab_name()
    state = {"size_symbol": name, "size_entry": 100.0, "size_stop": 95.0} | plan
    monkeypatch.setattr(AppTest, "from_file", staticmethod(lambda *a, **kw: page_of._with(kept(*a, **kw), state)))
    return page_of.run_page(monkeypatch, loader=lambda key: bars)


def test_the_risk_page_plays_the_trade_once_asked(monkeypatch):
    bars = prices(rise=0.0)
    bars = bars * 100.0 / bars["Close"].iloc[-1]
    out = opened(monkeypatch, bars)
    assert not out.exception and not any(m.label == "Stop first" for m in out.metric)
    out.button(key="play_go").click().run()
    shares = [m for m in out.metric if m.label in ("Stop first", "Target first", "Time was up")]
    assert not out.exception and len(shares) == 3 and any("10,000 replays" in c.value and "not a tested forecast" in c.value for c in out.caption)
    out.number_input(key="size_stop").set_value(94.0).run()          # another plan: the old figures must go
    assert not out.exception and not any(m.label == "Stop first" for m in out.metric)
    far = opened(monkeypatch, bars, size_entry=200.0, size_stop=190.0)
    far.button(key="play_go").click().run()
    assert not far.exception and any("far from the entry of 200.00" in w.value for w in far.warning)
    few = opened(monkeypatch, bars.tail(60))
    few.button(key="play_go").click().run()
    assert not few.exception and any("Not played: Only" in w.value for w in few.warning)

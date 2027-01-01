"""The straddle, the frontier, the Q-Q plot, the comparison, and the words on what moves each industry, on invented figures."""
import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import business_drivers as bd
import nse_industry
import one_company as oc
import portfolio_opt as opt
import risk_more as more
import straddle


def minutes(closes, start="2026-12-31 09:15"):
    """Minute bars with these closes; None: no trade in that minute."""
    return pd.DataFrame({"Close": closes}, index=pd.date_range(start, periods=len(closes), freq="min"), dtype=float).dropna()


def chain():
    """Three strikes; the middle one lacks its put."""
    both = lambda k: {"strike_price": k, "call_options": {"instrument_key": f"C{k}"}, "put_options": {"instrument_key": f"P{k}"}}
    return [both(90), {"strike_price": 100, "call_options": {"instrument_key": "C100"}, "put_options": None}, both(110)]


def test_every_industry_of_the_exchange_has_its_words():
    """A new name at NSE must be written, not shown with another one's words."""
    assert {m["industry"] for m in nse_industry.members().values()} == set(bd.ABOUT)
    assert all(about and len(points) >= 2 and all(side in (bd.UP, bd.DOWN, bd.BOTH) and what and why for what, side, why in points) for about, points in bd.ABOUT.values())
    assert not any(ch.isdigit() for about, points in bd.ABOUT.values() for ch in about + "".join(w + y for w, _, y in points))          # no figure that grows old


def test_the_straddle_is_never_half():
    found = straddle.together(minutes([5, 6, *[None] * 8, 7]), minutes([4, *[3] * 10]))
    assert found["straddle"].iloc[0] == 9 and found["straddle"].iloc[1] == 9 and len(found) == 2 + straddle.STALE + 1 and found["straddle"].iloc[-1] == 10
    assert straddle.together(minutes([1]), minutes([])).empty and straddle.nearest(chain(), 99.0) == (90.0, "C90", "P90") and straddle.nearest([], 1.0) is None
    said = straddle.words(found, 100.0, 100.0)
    assert "₹10.00** at 09:25" in said and "+11.1%" in said and "90.00 or 110.00" in said


def test_the_straddle_on_the_page(monkeypatch):
    """Nothing is read before the button; the asked strike stays when the price moves; a failure keeps its text."""
    asked = []
    state = {"price": 92.0, "fails": False}

    def read(key):
        """The minutes of one contract."""
        asked.append(key)
        if state["fails"]:
            raise RuntimeError("secret")
        return minutes([5.0, 6.0])
    monkeypatch.setattr(straddle, "GIVEN", (chain(), state, read), raising=False)

    def part():
        """The part alone."""
        import datetime
        import streamlit
        import straddle as s
        s.show(streamlit, s.GIVEN[0], "AAA", s.GIVEN[1]["price"], "2027-01-25", datetime.date(2026, 12, 31), s.GIVEN[2])
    out = AppTest.from_function(part, default_timeout=30).run()
    assert not out.exception and asked == []
    out.button(key="straddle_go").click().run()
    assert not out.exception and asked == ["C90", "P90"] and "The 90 call and put" in out.markdown[0].value
    state["price"] = 109.0
    out.run()
    assert "The 90 call and put" in out.markdown[0].value and "110" in out.button(key="straddle_go").label
    state["fails"] = True
    out.run()
    assert not out.exception and "could not be read" in out.warning[0].value and "secret" not in out.warning[0].value


def returns(days=300, seed=3):
    """Three invented shares."""
    draw = np.random.default_rng(seed)
    return pd.DataFrame(draw.normal([0.0002, 0.0006, 0.001], [0.008, 0.012, 0.02], (days, 3)), columns=["A", "B", "C"])


def test_the_frontier_rises_and_no_mix_beats_it():
    rets = returns()
    found = opt.frontier(rets, cap=0.6, held=(1, 1, 2))
    line = np.array(found["line"])
    assert found["status"] == "OK" and len(line) >= 12 and (np.diff(line[:, 1]) > 0).all() and (np.diff(line[:, 0]) > -1e-3).all() and set(found["stocks"]) == {"A", "B", "C"}
    assert found["held"][0] >= line[0, 0] and found["held"][1] == pytest.approx(float(rets.mean() @ [0.25, 0.25, 0.5]) * 25200) and opt.frontier(rets, cap=0.6)["held"] is None and opt.frontier(rets, cap=0.6, held=(0, 0, 0))["status"] == "BAD_INPUT"
    cov, _ = opt.shrunk_covariance(rets)
    mean = rets.mean().to_numpy()
    for w in np.random.default_rng(1).dirichlet([1, 1, 1], 300):
        ret = w @ mean * 25200
        if w.max() <= 0.6 and line[0, 1] <= ret <= line[-1, 1]:
            assert np.sqrt(w @ cov @ w * 252) * 100 >= np.interp(ret, line[:, 1], line[:, 0]) - 0.15
    assert opt.frontier(rets.iloc[:20], cap=0.6)["status"] == "INSUFFICIENT_HISTORY" and opt.frontier(rets, cap=0.2)["status"] == "BAD_INPUT" and opt.frontier(rets[["A"]], cap=1.0)["status"] == "BAD_INPUT" and opt.frontier(rets[["A", "B", "B"]], cap=0.6)["status"] == "BAD_INPUT"


def test_bad_days_beside_the_normal_curve():
    draw = np.random.default_rng(2)
    calm = more.against_normal(pd.Series(draw.normal(0, 0.01, 2000)))
    wild = more.against_normal(pd.Series(draw.standard_t(3, 2000) * 0.01))
    assert wild["worst"] < wild["worst_normal"] * 1.5 and wild["beyond"] > 3 * wild["beyond_normal"] and calm["beyond"] < 10 and calm["beyond_normal"] == pytest.approx(2.7, abs=0.01)
    assert np.corrcoef(calm["points"].T)[0, 1] > 0.995 and more.against_normal(pd.Series([0.01] * 50)) is None and more.against_normal(pd.Series([0.01] * 200)) is None


def test_shares_compared_from_the_same_day():
    days = pd.bdate_range("2026-01-01", periods=200)
    old, young = pd.Series(np.linspace(100, 200, 200), index=days), pd.Series(np.linspace(50, 25, 60), index=days[-60:])
    side, short = oc.compared({"OLD": old, "YOUNG": young}, oc.SPANS["1 year"])
    table = oc.compared_table(side).set_index("name")
    assert side.iloc[0].tolist() == [100.0, 100.0] and len(side) == 60 and short == ["OLD", "YOUNG"] and table.loc["YOUNG", "change %"] == pytest.approx(-50) and table.loc["YOUNG", "deepest fall %"] == pytest.approx(-50) and table.loc["OLD", "deepest fall %"] == 0
    side, short = oc.compared({"OLD": old, "SAME": old}, oc.SPANS["1 month"])
    assert short == [] and side.index[0] >= days[-1] - pd.DateOffset(months=1) and oc.compared({"A": old.iloc[:5], "B": old.iloc[10:]}, oc.SPANS["1 month"])[0].empty


def test_the_two_new_drawings(monkeypatch):
    def draw():
        """Both, on the page."""
        import pandas
        import streamlit
        import page_charts
        page_charts.against_line(streamlit, pandas.DataFrame({"normal curve %": [-1.0, 0.0, 1.0], "real %": [-2.0, 0.0, 1.5]}))
        page_charts.frontier(streamlit, [(10.0, 5.0), (12.0, 9.0)], {"Your mix": (11.0, 6.0), "A": (15.0, 9.0)}, "Your mix")
    assert not AppTest.from_function(draw, default_timeout=30).run().exception

"""Volume by price on invented minutes: shares spread by hand, the value area grown towards the busier side, refusals, the two requests, the page."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import nse_industry
import opening_range as orb
import volume_profile as vp
from daily_candles import HistoryUnavailable

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def minutes(*rows, day="2026-12-23"):
    """One-minute bars of (low, high, shares)."""
    low, high, shares = (np.asarray(x, dtype=float) for x in zip(*rows))
    return pd.DataFrame({"Open": low, "High": high, "Low": low, "Close": high, "Volume": shares}, index=pd.date_range(f"{day} 09:15", periods=len(rows), freq="min"))


def test_shares_are_spread_over_each_minutes_range():
    """Ten steps of 1 from 100 to 110: 100 shares over all ten, 90 over 104 to 107, 10 in a minute that never moved at 110 and 10 at 100. Nothing is lost."""
    out = vp.profile(minutes((100, 110, 100), (104, 107, 90), (110, 110, 10), (100, 100, 10)), steps=10)
    held = out["table"]["% of shares"].to_numpy() * 210 / 100
    assert held == pytest.approx([20, 10, 10, 10, 40, 40, 40, 10, 10, 20]) and out["table"]["price"].iloc[0] == 100.5 and out["last"] == 100


def test_the_value_area_grows_towards_the_busier_side():
    """Steps of 10, 30, 40, 15 and 5%: from 40 it takes 30 below and stops at exactly 70%. With 5, 15, 40, 30, 10 it goes up instead."""
    def steps(*shares):
        """One minute a step."""
        return vp.profile(minutes(*[(100 + i, 101 + i, s) for i, s in enumerate(shares)]), steps=5)
    out, mirror = steps(10, 30, 40, 15, 5), steps(5, 15, 40, 30, 10)
    assert (out["busiest"], out["low"], out["high"]) == pytest.approx((102.5, 101, 103)) and (mirror["low"], mirror["high"]) == pytest.approx((102, 104))
    edge = steps(80, 5, 5, 5, 5)
    assert (edge["low"], edge["high"]) == pytest.approx((100, 101))
    wide = steps(60, 0, 0, 0, 40)
    assert (wide["low"], wide["high"]) == pytest.approx((100, 105))
    assert "inside" in vp.words(out | {"last": 102}) and "above" in vp.words(out | {"last": 104}) and "below" in vp.words(out | {"last": 100})


@pytest.mark.parametrize("bars, words", [(pd.DataFrame(), "no traded volume"), (minutes((100, 101, 0)), "no traded volume"), (minutes((100, 100, 5), (100, 100, 5)), "did not move")])
def test_nothing_to_draw_is_refused(bars, words):
    """No minutes, no shares, no movement."""
    with pytest.raises(ValueError, match=words):
        vp.profile(bars)


def test_the_newest_sessions_are_read_in_two_requests(monkeypatch):
    """History to yesterday (30 days) and today: the newest five of seven sessions. Before the open today adds nothing."""
    days = pd.bdate_range("2026-12-15", "2026-12-23")[-7:]
    asked = []
    monkeypatch.setattr(orb, "candles", lambda client, token, path: asked.append(path) or pd.concat([minutes((100, 101, 5), day=str(d.date())) for d in days]))
    monkeypatch.setattr(orb, "fetch_minutes", lambda client, token, key, day, *, now: minutes((102, 103, 5), day="2026-12-24") if now.hour > 9 else pd.DataFrame())
    out = vp.read(None, "t", "NSE_EQ|X", 5, now=dt.datetime(2026, 12, 24, 12, tzinfo=IST))
    assert asked == ["NSE_EQ%7CX/minutes/1/2026-12-23/2026-11-24"] and sorted({d.day for d in out.index}) == [18, 21, 22, 23, 24]
    assert sorted({d.day for d in vp.read(None, "t", "NSE_EQ|X", 1, now=dt.datetime(2026, 12, 24, 8, tzinfo=IST)).index}) == [23]
    monkeypatch.setattr(orb, "candles", lambda *a: pd.DataFrame())
    assert vp.read(None, "t", "NSE_EQ|X", 1, now=dt.datetime(2026, 12, 24, 8, tzinfo=IST)).empty
    with pytest.raises(ValueError, match="one of"):
        vp.read(None, "t", "NSE_EQ|X", 3, now=dt.datetime(2026, 12, 24, 12, tzinfo=IST))


@pytest.mark.parametrize("answer, where, words", [(None, None, None), (ValueError("no traded volume in these minutes"), "info", "no traded volume"), (PermissionError("x"), "error", "rejected"), (HistoryUnavailable("minute candles returned HTTP 429"), "error", "too many requests")])
def test_the_page_draws_it_on_a_click_or_says_why_not(monkeypatch, answer, where, words):
    """Nothing is read before the button; the index has none."""
    from tests.test_technical_view import fresh_bars, run_page
    asked = []

    def read(client, token, key, sessions, *, now):
        """The invented minutes or the failure."""
        asked.append(sessions)
        if answer:
            raise answer
        return minutes((100, 110, 100), (104, 107, 900))
    monkeypatch.setattr(vp, "read", read)
    out = run_page(monkeypatch, loader=lambda key: fresh_bars())
    assert any("no shares of its own" in i.value for i in out.info)
    out.selectbox[0].set_value(sorted(nse_industry.members())[0]).run()
    assert asked == [] and "Busiest price" not in {m.label for m in out.metric}
    out.button(key="vp_run").click().run()
    assert not out.exception and set(asked) == {5}
    if answer:
        assert any(words in x.value for x in getattr(out, where)) and "Busiest price" not in {m.label for m in out.metric}
    else:
        assert "Busiest price" in {m.label for m in out.metric} and any("1 session(s): 23 Dec" in c.value for c in out.caption) and any("where 70% of the shares" in m.value for m in out.markdown)
        out.selectbox(key="vp_sessions").set_value(20).run()
        assert "Busiest price" not in {m.label for m in out.metric}          # another question

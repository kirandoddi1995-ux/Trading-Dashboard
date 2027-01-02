"""PREREG44 on invented prices: a planted pattern is found and passes, noise does not, nothing is read ahead, the account a second time by loops, the judging years stay shut for all but one idea, and a night can be repeated."""
import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import idea_lab as lab
import small_money as sm
from tests.test_small_money import world

NIGHT = dt.date(2027, 1, 3)
RULES = Path(lab.__file__).with_name("PREREG44_IDEA_TESTER_2027-01-02.md")


def market(names=60, sessions=900, seed=1, pays=0.0, start="2012-06-01", cut=None):
    """(Panel, bars) of wandering stocks; after a day with three times the usual volume a stock makes `pays` more on each of the next five days. `cut`: only the first sessions."""
    rng, days = np.random.default_rng(seed), pd.bdate_range(start, periods=sessions)
    busy = rng.random((sessions, names)) < 0.02
    move = rng.normal(0, .012, (sessions, names))
    for k in range(2, 7):
        move[k:] += pays * busy[:-k]
    close = 100 * np.exp(np.cumsum(move, axis=0))
    opens = np.vstack([np.full((1, names), 100.0), close[:-1]]) * (1 + rng.normal(0, .006, (sessions, names)))
    size = np.exp(rng.normal(0, .25, (sessions, names)))
    wide = 1 + np.abs(rng.normal(0, .004, (2, sessions, names)))
    bars = {f"S{i:02d}": pd.DataFrame({"Open": opens[:, i], "High": np.maximum(opens, close)[:, i] * wide[0, :, i], "Low": np.minimum(opens, close)[:, i] / wide[1, :, i], "Close": close[:, i], "Volume": np.where(busy[:, i], 3e6, 1e6) * size[:, i]}, index=days)[:cut] for i in range(names)}
    made = cl.Market(bars)
    inside = pd.DataFrame(True, index=made.index[:1], columns=made.f["C"].columns)
    return lab.Panel(made, sm.settle(made, inside)), bars


@pytest.fixture(scope="module")
def plain():
    """One market for the tests that only read."""
    return market()[0]


def number(family, text):
    """The place of a condition in its family."""
    return next(i for i, (say, _) in enumerate(lab.conditions()[family]) if say == text)


def test_every_condition_and_measure_speaks_and_knows_nothing_after_its_evening():
    """Cutting the last 100 sessions off, or changing them, leaves every earlier evening as it was; none is always or never true."""
    whole, short = market()[0], market(cut=800)[0]
    for family, all_of in lab.conditions().items():
        for say, where in all_of:
            a, b = whole.holds(say, where)[:800], short.holds(say, where)
            assert (a == b).all(), say
            share = whole.holds(say, where)[300:].mean()
            assert share < 1 and (share > 0 or "at least 4 times its usual" in say), (family, say)          # invented prices are too calm for that one
    for name, of in lab.MEASURES.items():
        a, b = whole.rank(f"measure {name}", of(whole)).to_numpy()[:800], short.rank(f"measure {name}", of(short)).to_numpy()
        assert np.allclose(a, b, equal_nan=True) and np.isfinite(a[300:]).any(), name
    idea = {"kind": "mix", "of": [("RSI(14)", 1), ("change over 20 days", -2)], "hold": 5, "places": 20}
    assert (lab.bought(whole, idea)[:799] == lab.bought(short, idea)[:799]).all()


def test_conditions_by_hand(plain):
    """A few of them again from the prices of one stock."""
    s, c, v = 3, plain.c.iloc[:, 3].to_numpy(), plain.v.iloc[:, 3].to_numpy()
    holds = lambda family, text: plain.holds(*lab.conditions()[family][number(family, text)])[:, s]          # noqa: E731
    for d in (400, 555, 701):
        assert holds("average", "price above its 50-day average")[d] == (c[d] > c[d - 49:d + 1].mean())
        assert holds("level", "close above every price of the last 20 days")[d] == (c[d] > plain.h.iloc[d - 20:d, s].max())
        assert holds("volume", "volume at least 2 times the usual")[d] == (v[d] >= 2 * v[d - 20:d].mean())
        place = plain.c.iloc[d] / plain.c.iloc[d - 63] - 1
        early = (plain.c.iloc[d - 20] / plain.c.iloc[d - 252]).to_numpy() - 1
        assert np.allclose(lab.MEASURES["change over 252 days without the last 20"](plain).iloc[d], early)
        assert holds("strength", "among the strongest 20% of the last 63 days")[d] == (place.rank(pct=True).iloc[s] > 0.8)


def test_a_day_that_looks_like_news(plain):
    """Its size from the 60 days before it, against the members' mean; only on heavy volume; remembered for three days."""
    step = plain.c.pct_change().to_numpy()
    assert np.nanmin(step) > lab.rl.JUMP[0] - 1 and np.nanmax(step) < lab.rl.JUMP[1] - 1
    own = step - pd.DataFrame(step).where(plain.inside).mean(axis=1).to_numpy()[:, None]
    busy, hits = plain.busy.to_numpy(), 0
    for d in range(400, 700):
        for s in range(0, own.shape[1], 7):
            size = own[d, s] / own[d - 60:d, s].std(ddof=1) if busy[d, s] >= 2 else 0.0
            assert np.isclose(plain.shock.iloc[d, s], size)
            hits += abs(size) >= 2
    assert hits > 0
    today, lately = (plain.holds(*lab.conditions()["news"][number("news", f"rose at least 2 times its usual on heavy volume {w}")]) for w in ("today", "in the last 3 days"))
    assert (lately[402:] == (today[402:] | today[401:-1] | today[400:-2])).all() and lately.sum() > today.sum() > 0


def by_loops(panel, orders, hold, cost):
    """The daily lead with plain loops: what an evening decides is earned on the next session."""
    n, m = orders.shape
    kept = [[any(orders[k, s] for k in range(max(0, d - hold + 1), d + 1)) and not panel.gone[d, s] and d < n - 2 for s in range(m)] for d in range(n)]
    out = np.zeros(n)
    for d in range(n - 1):
        now = [s for s in range(m) if kept[d][s]]
        was = [s for s in range(m) if d and kept[d - 1][s]]
        part, old = 1 / max(len(now), 20), 1 / max(len(was), 20)
        out[d + 1] = part * sum(panel.step[d, s] - panel.average[d] for s in now) - cost * (part * len(set(now) - set(was)) + old * len(set(was) - set(now)))
    return out


def test_the_account_by_loops(monkeypatch):
    """The same monthly lead, with a stock that stops; a later purchase is the same account one evening on."""
    panel, bars = market(names=25, sessions=420)
    bars["S01"] = bars["S01"][:350]
    made = cl.Market(bars)
    panel = lab.Panel(made, sm.settle(made, pd.DataFrame(True, index=made.index[:1], columns=made.f["C"].columns)))
    orders = lab.bought(panel, {"kind": "rule", "of": [("volume", number("volume", "volume at least 2 times the usual"))], "hold": 5})
    span = (str(panel.month[0]), str(panel.month[-1]))
    line, held, buys = lab.months(panel, orders, 5, span)
    days = [[any(orders[max(0, d - 4):d + 1, s]) and not panel.gone[d, s] and d < len(orders) - 2 for s in range(25)] for d in range(len(orders))]
    assert buys == sum(days[d][s] and not (d and days[d - 1][s]) for d in range(len(orders)) for s in range(25)) < orders.sum()
    hand = pd.Series(by_loops(panel, orders, 5, lab.COST), index=panel.month).groupby(level=0).sum() * 100
    assert np.allclose(line, hand) and held > 1 and orders[:, 1].any()
    later = np.vstack([np.zeros((1, 25), dtype=bool), orders[:-1]]) & panel.can
    assert np.allclose(lab.months(panel, orders, 5, span, late=1)[0], pd.Series(by_loops(panel, later, 5, lab.COST), index=panel.month).groupby(level=0).sum() * 100)
    assert lab.months(panel, orders, 5, span, cost=0.01)[0].sum() < line.sum()


@pytest.fixture
def short_years(monkeypatch):
    """Searching and judging months that fit an invented market."""
    monkeypatch.setattr(lab, "SEARCH", ("2013-06", "2015-06"))
    monkeypatch.setattr(lab, "JUDGE", ("2015-07", "2017-06"))
    monkeypatch.setattr(lab, "LEAST_MEAN", 2)


def test_a_planted_pattern_is_found_and_passes(short_years):
    """A rise after heavy volume, among ideas of which few use volume: the best of the search uses it, and the years it never saw agree."""
    panel = market(names=80, sessions=1400, pays=0.009)[0]
    found = lab.night(panel, NIGHT, 300)
    assert found["status"] == "PASSED" and "volume" in found["words"] and found["judged"]["lowest"] > 0 and found["judged"]["months"] == 24
    json.dumps(found)


def test_noise_has_a_best_idea_too_and_it_does_not_pass(short_years):
    """The best of many looks good in its own years and is not shown in the others."""
    panel = market(names=80, sessions=1400)[0]
    found = [lab.night(panel, NIGHT + dt.timedelta(days=k), 120) for k in range(3)]
    assert all(f["status"] in ("NOT SHOWN", "NOTHING TO JUDGE") for f in found)


def test_the_search_never_sees_the_judging_years(short_years):
    """With every price of the judging years changed the same idea is chosen; and only one idea is judged."""
    first, second = market(names=80, sessions=1400, pays=0.009)[1], market(names=80, sessions=1400, seed=9)[1]
    turn = pd.Timestamp("2015-07-01")
    joined = {}
    for s, b in first.items():
        late = second[s][second[s].index >= turn]
        joined[s] = pd.concat([b[b.index < turn], late.mul({"Open": 1, "High": 1, "Low": 1, "Close": 1, "Volume": 1}) * np.array([b["Close"][b.index < turn].iloc[-1] / late["Open"].iloc[0]] * 4 + [1.0])])
    got = []
    for bars in (first, joined):
        made = cl.Market(bars)
        got.append(lab.search(lab.Panel(made, sm.settle(made, pd.DataFrame(True, index=made.index[:1], columns=made.f["C"].columns))), lab.draw(NIGHT, 300)))
    assert got[0][0] == got[1][0] is not None and got[0][1]["strength"] == pytest.approx(got[1][1]["strength"])


def test_orders_for_what_is_held_already_are_no_purchases(short_years, monkeypatch):
    """A rule that always holds orders every stock every day and buys each once: not enough to be looked at."""
    panel = market(names=40, sessions=1400)[0]
    always = {"kind": "rule", "of": [("size", 0)], "hold": 60}
    monkeypatch.setattr(panel, "holds", lambda say, where: np.ones(panel.can.shape, dtype=bool))
    assert lab.search(panel, [always]) == (None, {"strength": -np.inf, "enough": 0}) and lab.bought(panel, always).sum() > 10_000


def test_a_night_is_drawn_by_its_date():
    """The same date gives the same 5,000 different ideas, another date others; half rules, half mixes; no family twice; each can be said."""
    one, again, other = lab.draw(NIGHT), lab.draw(NIGHT), lab.draw(NIGHT + dt.timedelta(days=1))
    assert one == again != other and len({json.dumps(x) for x in one}) == lab.IDEAS == 5000 and sum(x["kind"] == "mix" for x in one) == 2500
    assert all(len({f for f, _ in x["of"]}) == len(x["of"]) for x in one) and all(len(lab.words(x)) > 20 for x in one[:200])
    assert lab.words({"kind": "mix", "of": [("RSI(14)", -2), ("range of 20 days", 1)], "hold": 5, "places": 20}) == "Every 5 sessions buy the 20 stocks with the best mix of: low RSI(14) (double weight), high range of 20 days."


def test_the_rules_file_says_what_the_program_does():
    """The fixed numbers stand in both."""
    text = RULES.read_text(encoding="utf-8")
    assert "5,000" in text and "February 2014 to December 2019" in text and "January 2020 to January 2025" in text and "0.25% a side" in text and "300 purchases, 10 stocks" in text and "seed 20270144" in text and "lowest 0.1%" in text
    assert (lab.SEARCH, lab.JUDGE, lab.COST, lab.LEAST_BUYS, lab.LEAST_MEAN, lab.SEED, lab.POINTS[0], lab.BLOCKS, lab.HOLDS) == (("2014-02", "2019-12"), ("2020-01", "2025-01"), 0.0025, 300, 10, 20270144, 0.1, (3, 6, 12), (2, 5, 10, 20, 60))


def test_the_command(tmp_path, monkeypatch, capsys, caplog):
    """No key in this step; after the last night nothing is searched; a fault says its kind only."""
    out = tmp_path / "found.json"
    monkeypatch.setattr(lab, "panel_of", lambda folder: "panel")
    monkeypatch.setattr(lab, "night", lambda panel, day: {"night": day.isoformat(), "status": "NOT SHOWN"})
    monkeypatch.setattr(lab, "SEARCH_ENDS", dt.date(2027, 6, 30))
    assert lab.main(["--night", "2027-06-30", "--out", str(out)]) == 0 and json.loads(out.read_text())["status"] == "NOT SHOWN" == json.loads(capsys.readouterr().out)["status"]
    assert lab.main(["--night", "2027-07-01", "--out", str(out)]) == 0 and "OVER" in out.read_text()
    monkeypatch.setenv("DATABASE_URL", "x")
    assert lab.main(["--night", "2027-01-03", "--out", str(out)]) == 1 and "needs no key" in caplog.text
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setattr(lab, "night", lambda *a: 1 / 0)
    assert lab.main(["--night", "2027-01-03", "--out", str(out)]) == 1 and "broke off: ZeroDivisionError" in caplog.text


def test_the_panel_from_a_folder(tmp_path):
    """Members of each date, nothing after the end of the years, a stock that stopped is no longer held."""
    names = world(tmp_path)
    bars = pd.read_parquet(tmp_path / "bars.parquet")
    edge = bars[["Open", "Close"]]
    bars.assign(High=edge.max(axis=1) * 1.002, Low=edge.min(axis=1) / 1.002).to_parquet(tmp_path / "bars.parquet")
    panel = lab.panel_of(tmp_path)
    assert panel.c.shape[1] == len(names) and panel.market.index[-1] <= sm.END and panel.inside[-5].sum() == 40 and not panel.inside[0].any()
    assert panel.gone[:, 44].sum() > 1000 and panel.gone[:, 0].sum() == 1

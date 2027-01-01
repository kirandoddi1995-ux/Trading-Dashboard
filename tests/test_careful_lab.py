"""careful_lab.py: synthetic prices only, no network."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import careful_lab as cl
import careful_model as cm
import live_paper as lp
import paper_models as pm
from tests.test_careful_model import _bars, _play

SECTORS = {f"S{i}": f"I{i % 4}" for i in range(40)}


def _frame(bars, day):
    """One stock's minutes as the provider gives them."""
    start = pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15)
    return pd.DataFrame([bars[m] for m in sorted(bars)], columns=["Open", "High", "Low", "Close", "Volume"], index=[start + pd.Timedelta(minutes=m) for m in sorted(bars)])


@pytest.fixture(scope="module")
def months():
    """{stock: one month with 20 sessions}, each begun again at 1,000."""
    dates = pd.bdate_range("2023-10-02", periods=20)
    return {f"S{i}": pd.concat([_frame(_bars(1000 * n + i), d) for n, d in enumerate(dates)]) for i in range(40)}


@pytest.fixture(scope="module")
def days(months):
    """What `gather` makes of them."""
    out: dict = {}
    for s, frame in months.items():
        found, left = cl.stock_days([frame])
        assert left == 0 and len(found) == 20
        for d, x in found.items():
            out.setdefault(d, {})[s] = x
    return out


def test_the_study_enters_what_the_live_account_enters(months, days, monkeypatch):
    """Same stocks, sides and minutes on a day without the day's limit, whose exits differ a little."""
    monkeypatch.setattr(cm, "DAY_LOSS", 9.0)
    monkeypatch.setattr(cm, "SLOTS", 99)
    monkeypatch.setattr(lp, "result", lambda t, leave: (leave / t["entry"] - 1.0) * 100.0 * t["side"] - 0.20)
    book, compared = cl.account(days, SECTORS), 0
    for when in sorted(days)[-3:]:
        live = {s: {m: tuple(r) for m, r in enumerate(f[f.index.date == when].to_numpy().tolist())} for s, f in months.items()}
        earlier = {s: f[f.index.date < when] for s, f in months.items()}
        usual = {s: cm.usual_of([float((d["High"].max() - d["Low"].min()) / d["Close"].iloc[-1]) for _, d in f.groupby(f.index.date)]) for s, f in earlier.items()}
        desk = _play(live, cm.Desk(when, usual, {s: float(f["Close"].iloc[-1]) for s, f in earlier.items()}, SECTORS))
        assert {(t["s"], t["side"], t["in"], round(t["entry"], 2)) for t in desk.trades} == {(t["s"], t["side"], t["in"], round(t["entry"], 2)) for t in book[when]}
        compared += len(desk.trades)
    assert compared >= 3


def test_what_comes_after_an_entry_does_not_decide_it(months, days):
    """The last day's afternoon is changed: the entries before it stay."""
    when, book = max(days), cl.account(days, SECTORS)
    cut = pd.Timestamp(when) + pd.Timedelta(hours=11)
    changed: dict = {when: {}}
    for s, f in months.items():
        f = f.copy()
        f.loc[f.index >= cut, ["Open", "High", "Low", "Close"]] *= 1.04
        changed[when][s] = cl.stock_days([f])[0][when]
    early = lambda ts: [(t["s"], t["side"], t["in"], t["entry"]) for t in ts if t["in"] < 100]
    assert early(cl.account(changed, SECTORS)[when]) == early(book[when])


def test_leaving():
    """At the stop, at a worse opening price, at the end; both sides."""
    flat = pd.DataFrame({"Open": 100.0, "High": 100.2, "Low": 99.8, "Close": 100.0, "Volume": 1.0}, index=range(pm.MINUTES))
    assert cl.leave(flat, 50, 1, 0.01) == (pm.OUT, 0.0)
    touched = flat.copy()
    touched.loc[60, "Low"] = 98.0
    assert cl.leave(touched, 50, 1, 0.01) == (60, pytest.approx(-1.0))
    touched.loc[60, "Open"] = 98.5
    assert cl.leave(touched, 50, 1, 0.01) == (60, pytest.approx(-1.5))
    assert cl.leave(touched, 50, -1, 0.01) == (pm.OUT, 0.0)


def test_the_accounts_limits_hold(days):
    """Slots, part of the account, the day's limit from finished trades only."""
    for ts in cl.account(days, SECTORS).values():
        for t in ts:
            assert t["size"] <= cm.PART and sum(x["in"] <= t["in"] <= x["out"] for x in ts) <= cm.SLOTS
            assert sum(x["made"] for x in ts if x["out"] < t["in"]) > -cm.DAY_LOSS * 100.0
    with_guards = sum(map(len, cl.account(days, SECTORS).values()))
    for guard in ("sector", "chance"):
        assert sum(map(len, cl.account(days, SECTORS, without=guard).values())) >= with_guards


def test_an_unread_month_begins_the_usual_day_anew(months):
    """And yesterday is unknown after it."""
    found, _ = cl.stock_days([months["S0"], None, months["S1"].set_axis(months["S1"].index + pd.Timedelta(days=61))])
    late = [x for d, x in sorted(found.items()) if d >= dt.date(2023, 12, 1)]
    assert len(late) == 20 and all(x[1] is None and x[2] is None for x in late[:15])


def test_the_verdict(days, monkeypatch):
    """Too few, not shown on random prices, and every condition is needed."""
    assert cl.look(days, SECTORS)["status"] in ("TOO FEW", "NOT SHOWN")
    rng = np.random.default_rng(3)
    dates = [d.date() for d in pd.bdate_range("2022-01-03", "2023-12-29")]
    made = {d: [{"made": 0.2 + rng.normal(0, 0.05), "lot": 0.0, "pct": 1.0}] for d in dates}
    monkeypatch.setattr(cl, "account", lambda *a, **k: made)
    good = cl.look({}, {})
    assert good["status"] == "CANDIDATE" and good["chance of luck"] <= cl.LEVEL
    for d in dates[300:]:
        made[d] = [{"made": -0.1, "lot": 0.0, "pct": 1.0}]
    assert cl.look({}, {})["status"] == "NOT SHOWN"


def test_luck():
    """Nothing is no proof."""
    assert cl.luck(pd.Series([1.0])) == (0.0, 1.0) and cl.luck(pd.Series([0.0, 0.0, 0.0])) == (0.0, 1.0)
    assert cl.luck(pd.Series([1.0, -1.0]))[1] == pytest.approx(0.5)


def test_without_settings_nothing_starts(monkeypatch):
    """Exit code 2."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cl.main(["--check"]) == 2


def test_unread_months_are_counted_and_later_years_never_asked_for(months):
    """Two stocks: one is read in October only, the other never."""
    asked = []

    def read(key, a, b):
        """October of the first stock."""
        asked.append(b)
        return months["S0"] if key == "k0" and a.month == 10 else None
    days, count = cl.gather({"S0": "k0", "S1": "k1"}, read, cl.CHECK_FROM)
    assert len(days) == 20 and count == {"stocks": 1, "months": 6, "unread": 5, "days": 20, "left out": 0} and max(asked) <= cl.LAST

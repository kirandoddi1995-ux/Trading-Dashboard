"""weak_ten on invented prices: the same ten or nothing, only the bar of the minute, cost, and a trace that lives or dies."""
import json

import numpy as np
import pandas as pd
import pytest

import month_model as mm
import test_lab as lab
import weak_ten as wt

DAYS = pd.bdate_range("2022-01-03", "2025-01-31")
NAMES = [f"T{n:02d}" for n in range(40)]


def frames(ten_fall, seed=1):
    """(the ten, the large ones, bars, from open to close): the ten fall by `ten_fall` a day from each minute named, the rest stand still but for noise."""
    r = np.random.default_rng(seed)
    noise = lambda: r.normal(0, 0.004, (len(DAYS), len(NAMES)))
    ten = pd.DataFrame(False, index=DAYS, columns=NAMES)
    ten.iloc[:, :10] = True
    fall = lambda x: np.where(ten, -x, 0.0) + noise()
    bars = {wt.BACK: pd.DataFrame(100.0, index=DAYS, columns=NAMES)}
    for minute in (wt.SOLD, *wt.ALSO):
        bars[minute] = 100.0 / (1 + pd.DataFrame(fall(ten_fall[1]), index=DAYS, columns=NAMES))
    return ten, pd.DataFrame(True, index=DAYS, columns=NAMES), bars, pd.DataFrame(fall(ten_fall[0]), index=DAYS, columns=NAMES)


@pytest.mark.parametrize("fall, status", [((0.006, 0.006), "LIVES"), ((0.006, 0.0), "CLOSED"), ((0.012, 0.0045), "CLOSED"), ((0.003, 0.002), "CLOSED")])
def test_it_lives_only_when_the_fall_comes_after_the_minute(fall, status):
    """The whole fall after 9:20: lives. All in the first minutes, more than half of it there, or less than the cost: closed."""
    out = wt.study(*frames(fall))
    assert out["status"] == status and out["months"] == 37 and out["choices"] == 10 * len(DAYS)
    assert out["kept"] == pytest.approx(fall[1] / fall[0], abs=0.06)
    assert out["a_month_before_cost"] - out["a_month_after_cost"] == pytest.approx(0.20 * len(DAYS) / 37, abs=0.002)
    assert out["a_month_before_cost"] == pytest.approx(75 * fall[1] * len(DAYS) / 37, abs=0.4)          # three quarters: the ten are in the average too


def test_a_stock_without_bars_is_left_out_on_both_sides():
    """Half of the ten without the later bar: the other half carries the figure, and the cover says it."""
    ten, large, bars, opening = frames((0.006, 0.006))
    bars[wt.BACK] = bars[wt.BACK].copy()
    bars[wt.BACK].iloc[:, :5] = np.nan
    move = bars[wt.BACK] / bars[wt.SOLD] - 1
    seen = wt.coverage(ten, large, move)
    assert seen["ten"] == dict.fromkeys(("2022", "2023", "2024", "2025"), 0.5) and seen["large"]["2023"] == 0.875 and seen["ready"] is False
    opening.iloc[:, :5] = 9.0          # must not count
    assert wt.study(ten, large, bars, opening)["from_the_opening_price"] < 15


def test_only_the_bar_of_the_minute_and_the_code_that_has_it():
    """Prices at 9:20 exactly. A code that never answers leaves every month to the older one; one that begins later leaves the months before to the older code; one lost month is only that month."""
    days, asked = pd.bdate_range("2022-01-03", "2022-06-30"), []

    def read(key, first, last):
        """Minutes 9:15 to 9:21 and 15:15; the price tells the minute, a half on top the older code."""
        asked.append((key, first.month))
        if key == "UNKNOWN" or (key, first.month) == ("LATE", 5):
            return None
        at = [d + pd.Timedelta(hours=h, minutes=m) for d in days[(days >= pd.Timestamp(first)) & (days <= pd.Timestamp(last))] for h, m in [(9, k) for k in range(15, 22) if not (k == 20 and d == days[3])] + [(15, 15)]]
        bars = pd.DataFrame({"Open": [x.hour * 100.0 + x.minute + (key == "OLD") / 2 for x in at]}, index=pd.DatetimeIndex(at))
        return bars.iloc[:0] if key == "LATE" and first.month < 4 else bars
    bars = wt.prices(read, {"A": ["UNKNOWN", "OLD"], "B": ["LATE", "OLD"], "C": ["UNKNOWN"], "D": ["LATE"]}, days)
    assert [m for k, m in asked if k == "OLD"] == [6, 5, 4, 3, 2, 1, 5, 3, 2, 1]
    price = bars["09:20"].drop(days[3])
    assert price["A"].eq(920.5).all() and price["B"].groupby(price.index.month).first().tolist() == [920.5, 920.5, 920.5, 920, 920.5, 920] and bars["09:20"].iloc[3].isna().all()
    assert price["C"].isna().all() and price["D"].groupby(price.index.month).count().gt(0).tolist() == [False, False, False, True, False, True] and bars["15:15"]["A"].eq(1515.5).all() and bars["10:00"].isna().all().all()


def test_a_code_the_provider_does_not_have_is_asked_for_once():
    """Refused: one request, no waiting, never again. A fault is tried again and does not end the code. A rejected token ends everything."""
    class Answer:
        """A status and one candle."""

        def __init__(self, status):
            """As told."""
            self.status_code = status

        def json(self):
            """One bar."""
            return {"data": {"candles": [["2022-01-03T09:20:00+05:30", 1, 1, 1, 1, 1, 0]]}}
    asked, waited, plan = [], [], [404, 500, 200, 401]

    def get(url, **kw):
        """The next planned status."""
        asked.append(url)
        return Answer(plan.pop(0))
    read, first, last = wt.reader("SYNTHETIC", get, waited.append), pd.Timestamp("2022-01-01").date(), pd.Timestamp("2022-01-31").date()
    assert read("NSE_EQ|DEAD", first, last) is None and read("NSE_EQ|DEAD", first, last) is None and len(asked) == 1 and len(waited) == 1
    assert len(read("NSE_EQ|GOOD", first, last)) == 1 and len(asked) == 3
    with pytest.raises(PermissionError):
        read("NSE_EQ|GOOD", first, last)


def test_todays_code_first(monkeypatch):
    """A company with a new code since: both, the new one first. One that left the list: its own."""
    known = mm.Companies()
    known.day("2025-03-06", [("AAA", "INE001"), ("BBB", "INE002")])
    monkeypatch.setattr(wt.nse_industry, "members", lambda: {"AAA": {"isin": "INE009"}})
    assert wt.keys(known, ["INE001", "INE002"]) == {"INE001": ["NSE_EQ|INE009", "NSE_EQ|INE001"], "INE002": ["NSE_EQ|INE002"]}


def test_the_gap_rule_is_for_the_ten_only(monkeypatch):
    """A stock that opens 10% higher is not among the ten sold, but stays in the average."""
    step, t, inside, iv = lab_panel()
    monkeypatch.setitem(lab.MODELS, "decision trees", lab._sum_model)
    monkeypatch.setattr(wt, "MARGIN", dict.fromkeys(wt.WANTED, 1e6))
    ten, _, _ = wt.the_ten(step, t, inside, iv)
    day = pd.Timestamp("2023-05-10")
    name, opens = ten.columns[ten.loc[day]][0], t["open"].copy()
    opens.loc[day, name] = t["close"][name].shift().loc[day] * 1.10
    again, large, _ = wt.the_ten(step, t | {"open": opens}, inside, iv)
    assert not again.loc[day, name] and large.loc[day, name] and again.loc[day].sum() == ten.loc[day].sum() - 1


def lab_panel():
    """Invented prices of the whole time."""
    days = pd.bdate_range("2011-09-12", "2025-03-07")
    r = np.random.default_rng(7)
    night, day = r.normal(0, 0.006, (len(days), 40)), r.normal(0, 0.014, (len(days), 40)) + r.normal(0, 0.008, (len(days), 1))
    level = np.cumsum(night + day, axis=0)
    frame = lambda x: pd.DataFrame(x, index=days, columns=NAMES)
    close = frame(100 * np.exp(level))
    t = {"open": frame(100 * np.exp(level - day)), "close": close, "value": frame(r.lognormal(18, 0.5, close.shape)), "share": frame(r.uniform(0.2, 0.8, close.shape))}
    ends = pd.Series(days, index=days).groupby(days.to_period("M")).last()[12:-1]
    return close / close.shift() - 1, t, pd.DataFrame(True, index=pd.DatetimeIndex(ends), columns=NAMES), frame(r.uniform(0.2, 0.5, close.shape))


def test_the_command_wants_the_same_ten(monkeypatch, capsys):
    """Another ten: stopped before any minute is read. The same: check gives the cover, study the look; without a token or with too few bars nothing."""
    panel, read = lab_panel(), []
    monkeypatch.setitem(lab.MODELS, "decision trees", lab._sum_model)
    monkeypatch.setattr(wt.ep, "make_opener", lambda: None)
    monkeypatch.setattr(wt.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(wt.mm, "ready", lambda get, folder: (None, panel[1], panel[0], panel[2], {}))
    monkeypatch.setattr(wt.om, "table", lambda folder, companies: (panel[3], None, {}))
    monkeypatch.setattr(wt, "keys", lambda companies, names: {n: [n] for n in names})
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert wt.main(["--check"]) == 2
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "SYNTHETIC")

    def prices(ask, tries, days):
        """Bars for everyone, or for nobody."""
        read.append(len(tries))
        return {m: pd.DataFrame(np.nan if read[0] == "none" else 100.0 + n, index=days, columns=list(tries)) for n, m in enumerate((wt.SOLD, wt.BACK, *wt.ALSO))}
    monkeypatch.setattr(wt, "prices", prices)
    whole = panel[0]
    panel = (whole.iloc[:-1], *panel[1:])          # a store that ends a day early
    assert wt.main(["--check"]) == 1 and not read
    panel = (whole, *panel[1:])
    assert wt.main(["--check"]) == 1 and not read
    monkeypatch.setattr(wt, "WANTED", {"choices": 15890, "went_the_way": 50.0, "beat_the_average": 50.0})
    monkeypatch.setattr(wt, "MARGIN", {"choices": 400, "went_the_way": 5.0, "beat_the_average": 5.0})
    assert wt.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["ready"] is True and read == [40]
    assert wt.main(["--study"]) == 0 and json.loads(capsys.readouterr().out)["status"] == "CLOSED"
    read[:] = ["none"]
    assert wt.main(["--study"]) == 1 and not capsys.readouterr().out

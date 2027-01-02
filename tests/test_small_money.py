"""PREREG42 on invented prices: the account counted a second time by hand, whole shares and fees, tax, stopped and waiting stocks, no look ahead, a planted strength and pure noise, the missing companies."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import indicator_lab as il
import month_model as mm
import small_money as sm

RULES = Path(sm.__file__).with_name("PREREG42_43_SMALL_MONEY_AND_MIX_2027-01-01.md")
FREE = sm.Broker(0.0, 0.0)


@pytest.fixture(autouse=True)
def no_dividends(monkeypatch):
    """The accounts below are counted from plain prices; the dividends have a test of their own."""
    monkeypatch.setattr(sm, "YIELD", 0.0)


def market(sessions=800, names=60, drift=None, seed=3, price=100.0):
    """(step, tables) of stocks that open where they closed."""
    days, rng = pd.bdate_range("2012-01-02", periods=sessions), np.random.default_rng(seed)
    step = pd.DataFrame(rng.normal(0, .01, (sessions, names)) + (0 if drift is None else drift), index=days, columns=[f"S{i:02d}" for i in range(names)])
    step.iloc[0] = np.nan
    close = price * (1 + step.fillna(0)).cumprod()
    return step, {"open": close.shift().fillna(price), "close": close, "value": close * 0 + 5e7}


def reviews(t, first=252, every=None):
    """All stocks belong to every month."""
    days = mm.rankings(t["close"].index) if every is None else t["close"].index[first::every]
    return pd.DataFrame(True, index=days[days >= t["close"].index[first]], columns=t["close"].columns)


def made(step, t, inside=None):
    """(prices, ranks)."""
    inside = reviews(t) if inside is None else inside
    prices = sm.Prices(step, t["open"], t["close"], inside)
    return prices, sm.strongest(prices, inside)


def by_hand(t, inside, broker, money, places, slip, end):
    """The same account with share numbers and a dictionary of lots; no bonuses and no dividends, so raw prices are enough."""
    opens, close, days = t["open"], t["close"], t["close"].index
    last, cash, lots, tax, paid = days[days <= end][-1], money, {}, sm.Taxes(), 0.0          # the tax of a year has its own test by hand
    fiscal = None

    def settle():
        nonlocal cash, paid
        due = tax.due()
        cash, paid = cash - due, paid + due

    def sell(s, day):
        nonlocal cash
        units, cost, since = lots.pop(s)
        value = units * opens.at[day, s]
        fee, stt = broker.cost(value, "SELL", slip)
        cash += value - fee
        tax.sold(value - fee + stt - cost, since, day)
    for day in inside.index:
        d = days.get_loc(day)
        at = days[d + 1] if d + 1 < len(days) else last
        if at >= last:
            break
        if fiscal not in (None, at.year - (at.month < 4)):
            settle()
        whole = cash + sum(u * opens.at[at, s] for s, (u, *_) in lots.items())
        order = (close.iloc[d] / close.iloc[d - 252]).sort_values(ascending=False, kind="stable").index
        fits = [s for s in order if s in lots or opens.at[at, s] <= whole / places]
        fiscal, before = at.year - (at.month < 4), set(lots)
        for s in before - set(fits[:places]):
            sell(s, at)
        for s in fits[::-1]:
            if cash < 0 and s in lots:
                sell(s, at)
        for s in fits:
            if s in before or len(lots) == places:
                continue
            pot, units = cash / (places - len(lots)), 0
            while (units + 1) * opens.at[at, s] + broker.cost((units + 1) * opens.at[at, s], "BUY", slip)[0] <= pot:
                units += 1
            if units:
                fee, stt = broker.cost(units * opens.at[at, s], "BUY", slip)
                cash -= units * opens.at[at, s] + fee
                lots[s] = (units, units * opens.at[at, s] + fee - stt, at)
    for s in list(lots):
        sell(s, last)
    settle()
    return cash, paid


@pytest.mark.parametrize("broker", list(sm.BROKERS))
def test_the_account_counted_twice(broker):
    """Two ways of counting give the same rupees, tax included."""
    step, t = market(price=400.0)
    inside = reviews(t)
    prices, ranks = made(step, t, inside)
    end = t["close"].index[-5]
    mine = sm.play(prices, ranks, sm.BROKERS[broker], places=8, end=end)
    cash, paid = by_hand(t, inside, sm.BROKERS[broker], sm.MONEY, 8, sm.SLIP, end)
    assert mine["end"] == pytest.approx(cash, abs=1) and mine["tax"] == pytest.approx(paid, abs=1) and mine["orders"] > 40 and mine["fees"] > 0


def test_what_an_order_costs():
    """A purchase of 2,500 rupees at Upstox by hand; a tiny order pays 2.5%, not 20 rupees; only a sale pays the demat charge."""
    cost, tax = sm.BROKERS["Upstox"].cost(2500.0, "BUY", 0.0025)
    assert tax == pytest.approx(2.5) and cost == pytest.approx(20 * 1.18 + 2.5 + 2500 * .00015 + 6.25 + 2500 * (.0000307 + .000001) * 1.18)
    assert sm.BROKERS["Upstox"].cost(100.0, "BUY", 0.0)[0] < 4
    assert sm.BROKERS["Upstox"].cost(2500.0, "SELL", 0.0025)[0] - cost == pytest.approx(23.6 - 2500 * .00015)


def test_tax_of_a_year():
    """Losses first, kept ones too; a short loss lowers a long gain; long gains are free up to 1.25 lakh."""
    tax, day = sm.Taxes(), pd.Timestamp
    soon, later = (day("2019-04-01"), day("2020-04-01")), (day("2019-04-01"), day("2020-04-02"))          # twelve months to the day are short, in a leap year too
    tax.sold(-1000, *soon)
    assert tax.due() == 0 and tax.kept_short == 1000
    tax.sold(3000, *soon)
    assert tax.due() == pytest.approx(.208 * 2000) and tax.kept_short == 0
    tax.sold(-25_000, *soon)
    tax.sold(250_000, *later)
    assert tax.due() == pytest.approx(.13 * 100_000) and tax.kept_short == tax.kept_long == 0
    tax.sold(-500, *later)
    tax.sold(500, *soon)
    assert tax.due() == pytest.approx(104) and tax.kept_long == 500
    assert [sm.tax_year(pd.Timestamp(d)) for d in ("2020-03-31", "2020-04-01")] == [2019, 2020]


def test_tax_is_paid_out_of_the_account():
    """A large tax with little cash: something is sold for it, and money is never borrowed."""
    drift = np.zeros((1000, 6))
    drift[:300, 0], drift[300:, 1:3], drift[300:, 0] = .008, .006, -.01
    step, t = market(sessions=1000, names=6, drift=drift)
    prices, ranks = made(step, t)
    cash, paid = by_hand(t, reviews(t), FREE, 1e6, 2, 0, t["close"].index[-5])
    mine = sm.play(prices, ranks, FREE, money=1e6, places=2, slip=0, end=t["close"].index[-5])
    assert mine["tax"] > 1e5 and mine["end"] == pytest.approx(cash, abs=1) and mine["tax"] == pytest.approx(paid, abs=1)


def test_whole_shares_only_and_a_dear_stock_is_passed_over():
    """No share costs more than its place's money; the next in rank takes the place."""
    step, t = market(names=6, drift=np.array([.008, .003, .002, .001, 0, -.001]))
    for k in ("open", "close"):
        t[k]["S00"] *= 300
    prices, ranks = made(step, t)
    assert all(x[0] == 0 for x in ranks.values())
    rich, poor = sm.play(prices, ranks, FREE, money=1e9, places=1, slip=0), sm.play(prices, ranks, FREE, money=5e4, places=1, slip=0)
    assert rich["a_year"] > poor["a_year"] > 30
    with pytest.raises(RuntimeError, match="no review"):
        sm.play(prices, ranks, FREE, first=pd.Timestamp("2030-01-01"))


def test_bonus_is_no_loss():
    """One share becomes two: the raw price halves, the worth does not."""
    step, t = market(names=25)
    prices, ranks = made(step, t)
    before = sm.play(prices, ranks, FREE, money=1e9, slip=0)
    halved = {k: v.copy() for k, v in t.items()}
    for k in ("open", "close"):
        halved[k].iloc[500:] /= 2
    after = sm.play(*made(step, halved), FREE, money=1e9, slip=0)
    assert after["end"] == pytest.approx(before["end"], rel=1e-4)


def test_a_day_left_out_is_the_average_stocks_day():
    """A fall of half within the day or overnight: both count as the average stock's day, here and in the average month; what the others do later that day is not known at the open."""
    got, months = [], []
    for intraday in (True, False):
        for later in (1.0, 1.1):
            step, t = market(names=6)
            t["close"].iloc[500:, 0] /= 2
            t["open"].iloc[(501 if intraday else 500):, 0] /= 2
            t["close"].iloc[500:, 1:] *= later
            t["open"].iloc[501:, 1:] *= later
            step.iloc[500, 1:] = (1 + step.iloc[500, 1:]) * later - 1
            step.iloc[500, 0] = np.nan
            inside = reviews(t)
            prices = sm.Prices(step, t["open"], t["close"], inside)
            got.append((prices.at_open[500, 0] - prices.at_close[499, 0], prices.at_close[500, 0] - prices.at_open[500, 0], np.log1p(step.iloc[500, 1:].mean())))
            opens = sm.replaced(step, t["open"], t["close"], inside)
            assert opens.drop(index=opens.index[500]).equals(t["open"].drop(index=opens.index[500]))
            months.append(mm.month_returns(step, opens, t["close"], inside)["S00"].min())
    assert all(night == pytest.approx(0, abs=1e-12) and day == pytest.approx(whole) for night, day, whole in got) and got[0][2] != pytest.approx(got[1][2])
    assert months[0] == pytest.approx(months[2]) and min(months) > -.3


def test_stopped_and_waiting_stocks():
    """A stock that never trades again is settled at its last price, or at nothing in the second count; one that pauses waits and keeps its place."""
    step, t = market(names=6, drift=np.array([.004, 0, 0, 0, 0, 0]))
    inside = reviews(t)
    at = t["close"].index.get_loc(inside.index[6])
    for name, rows in (("gone", slice(at - 5, None)), ("pause", slice(at - 5, at + 30))):
        u = {k: v.copy() for k, v in t.items()}
        for k in ("open", "close"):
            u[k].iloc[rows, 0] = np.nan
        now = inside & u["close"].loc[inside.index].notna()
        s = u["close"].ffill().pct_change(fill_method=None)
        prices, ranks = made(s, u, now)
        kept, lost = (sm.play(prices, ranks, FREE, money=1e6, places=2, slip=0, lost=x) for x in (False, True))
        if name == "gone":
            assert kept["stopped"] == lost["stopped"] == 1 and lost["end"] < kept["end"] * .75
        else:
            assert kept["stopped"] == 0 and kept["waited"] >= 1 and kept["end"] == lost["end"]


def test_nothing_from_later_days():
    """Other prices after a day change neither the ranking nor the account up to it."""
    step, t = market()
    cut = 600
    s2, u = step.copy(), {k: v.copy() for k, v in t.items()}
    s2.iloc[cut:] = .05
    for k in ("open", "close"):
        u[k].iloc[cut:] *= 7
    (p1, r1), (p2, r2) = made(step, t), made(s2, u)
    assert all(np.array_equal(r1[d], r2[d]) for d in r1 if d < cut)
    end = t["close"].index[cut - 1]
    assert sm.play(p1, r1, sm.BROKERS["Upstox"], end=end) == sm.play(p2, r2, sm.BROKERS["Upstox"], end=end)


def test_planted_strength_survives_and_noise_does_not():
    """Stocks that go on rising beat a fund that does not; the same program on noise says no."""
    strong = np.r_[np.full(25, .0015), np.full(35, -.0005)]
    for drift, answer in ((strong, "SURVIVES"), (None, "DOES NOT SURVIVE")):
        step, t = market(sessions=3300, names=60, drift=drift, price=10.0)
        days = t["close"].index
        bars = pd.DataFrame({"Open": 50 * 1.0003 ** np.arange(len(days)), "Close": 50 * 1.0003 ** np.arange(len(days))}, index=days)
        inside = reviews(t)
        prices = sm.Prices(step, t["open"], t["close"], inside)
        moved = {k: reviews(t).set_axis(days[days.get_indexer(inside.index) + k]) for k in sm.SHIFTS}
        out = sm.study(prices, inside, moved, bars)
        assert {out[b]["status"] for b in sm.BROKERS} == {answer}
        assert len(out["Upstox"]["asked"]) == 8 and out["Upstox"]["asked"]["second half"]["mine"]["from"].startswith("2018-07")
        json.dumps(out)


def test_the_fund_by_hand():
    """Whole units, the same fees, tax at the end."""
    days = pd.bdate_range("2020-01-01", "2022-01-03")
    bars = pd.DataFrame({"Open": np.linspace(100, 200, len(days)), "Close": np.linspace(100, 200, len(days))}, index=days)
    out = sm.fund(bars, "2020-01-01", FREE, money=50_000, slip=0, end=days[-1])
    units = int(50_000 // (100 * (1 + .001 + .00015 + .0000317 * 1.18)))
    assert out["end"] == pytest.approx(50_000 + units * 100 - units * 100 * .00115 - units * 200 * .001 - units * 300 * .0000317 * 1.18, abs=1)
    with pytest.raises(RuntimeError):
        sm.fund(bars, "2020-01-04", FREE)


TABLE = "index_id,symbol,valid_from,valid_to\n"


def listed(rows):
    """The open list's file: (symbol, from, to)."""
    return TABLE + "".join(f"221,{s},{a},{b}\n" for s, a, b in rows) + "217,OTHERINDEX,2014-01-01,\n"


def test_who_was_a_member():
    """The last day is the day it left; an old symbol counts under its newest name; a wrong number ends the run."""
    fill = [(f"F{i:03d}", "2014-01-01", "") for i in range(498)]
    index = sm.Index(listed([*fill, ("OLD", "2014-01-01", "2020-03-27"), ("IN", "2020-03-27", "")]), json.dumps({"renames": [{"old": "OLD", "new": "MID"}, {"old": "MID", "new": "NEW"}]}))
    assert "NEW" in index.on(pd.Timestamp("2020-03-26")) and "NEW" not in index.on(pd.Timestamp("2020-03-27")) and "IN" in index.on(pd.Timestamp("2020-03-27"))
    assert "OLD" not in index.ever() and len(index.ever()) == 500 and "OTHERINDEX" not in index.ever()
    close = pd.DataFrame({"NEW": [1.0, np.nan], "IN": [1.0, 1.0], "NOBODY": [1.0, 1.0]}, index=pd.to_datetime(["2020-03-25", "2020-03-26"]))
    assert index.frame(close.index, close).to_numpy().tolist() == [[True, False, False], [False, False, False]]
    with pytest.raises(RuntimeError, match="members on"):
        sm.Index(listed(fill[:400]), '{"renames": []}').on(pd.Timestamp("2020-01-01"))


def test_dividends_are_added_evenly(monkeypatch):
    """A year of 1.2% more on every stock, whatever its price does."""
    step, t = market(names=3)
    plain = sm.Prices(step, t["open"], t["close"], reviews(t))
    monkeypatch.setattr(sm, "YIELD", 0.012)
    more = sm.Prices(step, t["open"], t["close"], reviews(t))
    years = (plain.days[600] - plain.days[300]).days / 365.25
    assert np.allclose((more.at_open - plain.at_open)[600] - (more.at_open - plain.at_open)[300], np.log(1.012) * years)


def world(tmp_path):
    """A folder as `--read` leaves it: 500 members, 45 of them with prices, the last ten of these rather falling and not on today's list."""
    rng, days = np.random.default_rng(1), pd.bdate_range("2012-06-01", "2025-02-28")
    names, drift = [f"F{i:03d}" for i in range(45)], np.r_[np.full(35, .0006), np.full(10, -.0006)]
    close = pd.DataFrame(50 * np.exp(np.cumsum(rng.normal(0, .01, (len(days), 45)) + drift, axis=0)), index=days, columns=names)
    close.loc["2020-06-10":, names[40:]] = np.nan
    bars = {s: pd.DataFrame({"Open": close[s].shift().fillna(50.0), "Close": close[s], "Volume": 1e6}).dropna() for s in names}
    (tmp_path / "index_membership_history.csv").write_text(listed([(f"F{i:03d}", "2014-01-01", "") for i in range(500)]))
    (tmp_path / "symbol_renames.json").write_text('{"renames": []}')
    pd.concat(bars, names=["stock", "day"]).to_parquet(tmp_path / "bars.parquet")
    pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=days).to_parquet(tmp_path / "fund.parquet")
    return names


def test_the_companies_not_seen(tmp_path):
    """Losers that are not on today's list are counted and lower the average stock; the chart rules run on both groups."""
    names = world(tmp_path)
    t, step, inside, index, _ = sm.inputs(tmp_path)
    out = sm.missing(t, step, inside, pd.Index(names[:35]), index)
    assert out["months"] == 109 and out["a_month_by_year"]["2016"] == {"members": 500, "seen": 35, "unseen, with prices": 10, "no price that day": 455} and out["a_month_by_year"]["2022"]["no price that day"] == 460
    assert out["average_stock_a_year"]["only those the tests saw"] > out["average_stock_a_year"]["all members with prices"] + 2
    again = sm.rules_again(t, step, inside, pd.Index(names[:35]))
    assert len(again) == 7 and all(set(x) == {"seen", "all"} and len(x["all"]) == 4 for x in again.values())
    json.dumps([out, again])
    late = inside.copy()
    late.loc[:"2023-12-31", names[:20]] = False          # a later member is not bought before it was one
    fewer = sm.rules_again(t, step, late, pd.Index(names[:35]))
    assert fewer["averages cross"]["all"][1] < again["averages cross"]["all"][1] and fewer["averages cross"]["seen"] == again["averages cross"]["seen"]


def test_a_stopped_stock_leaves_at_its_last_close():
    """After its last close the market's next night is not added: what the chart rules earn on it ends there."""
    days = pd.bdate_range("2013-01-01", "2025-02-28")
    step = pd.DataFrame(np.random.default_rng(2).normal(0, .002, (len(days), 30)) + .001, index=days, columns=[f"S{i:02d}" for i in range(30)])
    step.iloc[0] = np.nan
    close = 100 * (1 + step.fillna(0)).cumprod()
    last = days.get_loc(pd.Timestamp("2020-06-10"))
    plain = {"open": close.shift().fillna(100), "close": close, "value": close * 0 + 5e7}
    got = []
    for night in (0.0, 0.1):          # the others open 10% higher on the day after the stop
        t = {k: v.copy() for k, v in plain.items()}
        for k in ("open", "close"):
            t[k].iloc[last + 1:, 1:] *= 1 + night
        for k in t:
            t[k].iloc[last + 1:, 0] = np.nan
        now = t["close"].ffill().pct_change(fill_method=None)
        found = {}
        whole = il.returns

        def noted(market, keep=found, whole=whole):
            """The steps of the stopped stock around its stop."""
            out = whole(market)
            keep.setdefault("step", out[0][last - 1:last + 3, 0].tolist())
            return out
        il.returns = noted
        try:
            sm.rules_again(t, now, mm.members(t["close"], t["value"], mm.rankings(days)), pd.Index(close.columns))
        finally:
            il.returns = whole
        got.append(found["step"])
    assert got[0] == pytest.approx(got[1]) and got[0][0] == pytest.approx(step.iat[last, 0]) and got[0][1:] == [0, 0, 0]


def test_the_whole_program(tmp_path, monkeypatch, capsys, caplog):
    """From the folder to the printed result: the other review days are made, and a fault is told without its text."""
    names = world(tmp_path)
    import nse_industry
    monkeypatch.setattr(nse_industry, "members", lambda: {n: {"isin": n} for n in names[:35]})
    folder = ["--folder", str(tmp_path)]
    assert sm.main(["--check", *folder]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert set(seen) == {"data", "missing"} and seen["data"]["seen"] == 35 and seen["data"]["stocks_with_prices"] == 45 and seen["data"]["fund_missing"] == 0 and seen["data"]["first_review"] == "2014-01-31" and seen["data"]["jumps"] == 0
    assert sm.main(["--study", *folder]) == 0
    found = json.loads(capsys.readouterr().out)
    assert set(found) == {"data", "missing", "look", "rules_again"} and set(found["look"]) == {"version", *sm.BROKERS}
    assert len({found["look"]["Upstox"]["asked"][f"{k} sessions later"]["mine"]["from"] for k in sm.SHIFTS}) == 3
    monkeypatch.setattr(sm, "inputs", lambda folder: {}["a secret"])
    assert sm.main(["--check", *folder]) == 1 and "secret" not in capsys.readouterr().out + caplog.text and "broke off: KeyError" in caplog.text


def test_reading(tmp_path, monkeypatch, caplog):
    """The list is taken only in the state that was looked at; only members with a share code are asked for; the fund has its own file."""
    import hashlib

    import requests

    import fundamental_load as fl
    import touch_model as tm
    table, renames = listed([(f"F{i:03d}", "2014-01-01", "") for i in range(499)] + [("OLD", "2014-01-01", "")]), '{"renames": [{"old": "OLD", "new": "NEW"}]}'
    sent = {sm.LIST: table, sm.RENAMES: renames}

    class Answer:
        """A file of the open list."""

        def __init__(self, url, **_):
            """Found by the end of its address."""
            self.content, self.status_code = next(v for k, v in sent.items() if url.endswith(k)).encode(), 200
    monkeypatch.setattr(requests, "get", Answer)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    monkeypatch.setenv("DATABASE_URL", "D")
    assert sm.main(["--read", "--folder", str(tmp_path / "a")]) == 1 and "not the state" in caplog.text and not (tmp_path / "a").exists()

    class Db:
        """The share codes."""

        def __init__(self, url):
            """Nothing to open."""

        def connect(self):
            """Itself."""
            return self

        __enter__ = connect

        def __exit__(self, *_):
            """Nothing to close."""

        def execute(self, sql):
            """Read only."""
            assert sql.startswith(("SELECT", "SET TRANSACTION READ ONLY"))
            return self

        def fetchall(self):
            """Two members, one also under its old name with its old code, and a stranger."""
            return [("F001", "INE1", 5), ("NEW", "INE2", 5), ("OLD", "INE0", 3), ("STRANGER", "INE3", 5)]
    asked = {}

    def bars(keys, load):
        """Every key answers with two days."""
        asked.update(keys)
        return {k: pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0}, index=pd.DatetimeIndex(["2020-01-01", "2020-01-02"], name="Date")) for k in keys}
    monkeypatch.setattr(fl, "Db", Db)
    monkeypatch.setattr(tm, "read", bars)
    monkeypatch.setattr(sm, "LIST_SUM", hashlib.sha256(table.encode()).hexdigest())
    monkeypatch.setitem(sm.large_then.FILES, sm.RENAMES, hashlib.sha256(renames.encode()).hexdigest())
    assert sm.main(["--read", "--folder", str(tmp_path / "b")]) == 0
    assert asked == {"F001": "NSE_EQ|INE1", "NEW": "NSE_EQ|INE2", "": sm.FUND}
    assert set(pd.read_parquet(tmp_path / "b" / "bars.parquet").index.get_level_values("stock")) == {"F001", "NEW"} and len(pd.read_parquet(tmp_path / "b" / "fund.parquet")) == 2


def test_the_rules_are_those_written_down():
    """The figures in the rules file."""
    text = RULES.read_text()
    for words in ("Rs 50,000 once, 20 places", "slippage 0.25% a side", "20.8%", "13% on gains above Rs 1.25 lakh", "moved by 5, 10 and 15 sessions", "second half from July 2018", "Rs 15.34", "over the last 252 sessions"):
        assert words in text, words
    assert (sm.MONEY, sm.PLACES, sm.SLIP, sm.SHIFTS, sm.YEAR, sm.SHORT, sm.LONG, sm.FREE) == (50_000, 20, .0025, (5, 10, 15), 252, .208, .13, 125_000)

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


def test_the_companies_not_seen():
    """Losers that are not on today's list are counted and lower the average stock; the chart rules run on both groups."""
    rng, days = np.random.default_rng(1), pd.bdate_range("2013-01-01", "2025-02-28")
    names, drift = [f"S{i:02d}" for i in range(40)], np.r_[np.full(30, .0006), np.full(10, -.0006)]
    step = pd.DataFrame(rng.normal(0, .01, (len(days), 40)) + drift, index=days, columns=names)
    step.iloc[0] = np.nan
    close = 100 * (1 + step.fillna(0)).cumprod()
    t = {"open": close.shift().fillna(100), "close": close, "value": close * 0 + 5e7}
    for k in t:
        t[k].loc["2020-06-10":, names[35:]] = np.nan
    step = t["close"].ffill().pct_change(fill_method=None)
    inside = mm.members(t["close"], t["value"], mm.rankings(days))
    out = sm.missing(t, step, inside, pd.Index(names[:30]))
    assert out["companies"] == {"seen": 30, "unseen, still traded": 5, "unseen, stopped": 5} and out["months"] == 109
    assert out["a_month_by_year"]["unseen, stopped"]["2016"] == 5 and out["a_month_by_year"]["unseen, stopped"]["2022"] == 0
    assert out["average_stock_a_year"]["only those the tests saw"] > out["average_stock_a_year"]["all 500"] + 2
    again = sm.rules_again(t, step, inside, pd.Index(names[:30]))
    assert len(again) == 7 and all(set(x) == {"seen", "all"} and len(x["all"]) == 4 for x in again.values())
    json.dumps([out, again])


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
    """From the stored files to the printed result: today's list is found by share code or symbol, the other review days are made, nothing after the end is read, and a fault is told without its text."""
    rng, days = np.random.default_rng(5), pd.bdate_range("2013-01-01", "2025-03-07")
    names = [f"A{i:02d}" for i in range(30)]
    step = pd.DataFrame(rng.normal(3e-4, .01, (len(days), 30)), index=days, columns=names)
    step.iloc[0] = np.nan
    close = 50 * (1 + step.fillna(0)).cumprod()
    t = {"open": close.shift().fillna(50), "close": close, "value": close * 0 + 5e7}
    companies = mm.Companies()
    for day in days:
        companies.day(str(day.date()), [(f"SYM{n}", n) for n in names])
    import exchange_probe
    import nse_fundamental_load
    import nse_industry
    monkeypatch.setattr(exchange_probe, "make_opener", lambda: None)
    monkeypatch.setattr(nse_fundamental_load, "make_get", lambda opener: None)          # no test asks the exchange
    listed = {"SYMA00": {"isin": "A00"}, "SYMA01": {"isin": "NEWCODE"}, "LATER": {"isin": "ZZZ"}}
    monkeypatch.setattr(nse_industry, "members", lambda: listed)
    monkeypatch.setattr(mm, "ready", lambda get, folder: (companies, t, step, mm.members(close, t["value"], mm.rankings(days)), {}))
    assert list(sm.visible(companies, listed, step.columns)) == ["A00", "A01"]
    monkeypatch.setattr(nse_industry, "members", lambda: {f"SYM{n}": {"isin": n} for n in names[:25]})

    def loader(token, *, today, days):
        """The provider, in two pieces that overlap by nothing."""
        index = pd.bdate_range(today - pd.Timedelta(days=days), today)
        return lambda key: pd.DataFrame({"Open": 100.0, "Close": 100.0}, index=index)
    monkeypatch.setattr(sm.paper, "upstox_loader", loader)
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    bars = ["--bars", str(tmp_path / "fund.parquet")]
    assert sm.main(["--fund", *bars]) == 0 and pd.read_parquet(bars[1]).index[[0, -1]].tolist() == [pd.Timestamp("2012-01-02"), sm.END]
    assert sm.main(["--check", *bars]) == 0
    seen = json.loads(capsys.readouterr().out)
    assert set(seen) == {"data", "missing"} and seen["data"]["of_them_in_the_old_files"] == 25 and seen["data"]["fund_missing"] == 0
    assert sm.main(["--study", *bars]) == 0
    found = json.loads(capsys.readouterr().out)
    assert set(found) == {"data", "missing", "look", "rules_again"} and set(found["look"]) == {"version", *sm.BROKERS}
    later = [found["look"]["Upstox"]["asked"][f"{k} sessions later"]["mine"]["from"] for k in sm.SHIFTS]
    assert len(set(later)) == 3
    monkeypatch.setattr(mm, "ready", lambda get, folder: {}["a secret"])
    assert sm.main(["--check", *bars]) == 1 and "secret" not in capsys.readouterr().out + caplog.text and "broke off: KeyError" in caplog.text


def test_the_rules_are_those_written_down():
    """The figures in the rules file."""
    text = RULES.read_text()
    for words in ("Rs 50,000 once, 20 places", "slippage 0.25% a side", "20.8%", "13% on gains above Rs 1.25 lakh", "moved by 5, 10 and 15 sessions", "second half from July 2018", "Rs 15.34", "over the last 252 sessions"):
        assert words in text, words
    assert (sm.MONEY, sm.PLACES, sm.SLIP, sm.SHIFTS, sm.YEAR, sm.SHORT, sm.LONG, sm.FREE) == (50_000, 20, .0025, (5, 10, 15), 252, .208, .13, 125_000)

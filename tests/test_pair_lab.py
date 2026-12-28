"""pair_lab on invented prices: nothing from later, a trade worked out by hand, costs, a planted pair found, luck kept out."""
import json

import numpy as np
import pandas as pd
import pytest

import pair_lab as pl
import test_lab as tl

DAYS = pd.bdate_range("2011-09-12", "2025-03-07")
NAMES = [f"S{n:02d}" for n in range(48)]


def panel(tied=0, seed=1, days=DAYS):
    """(returns, tables, members at each month's end) of invented stocks; the first `tied` stocks come in twos whose gap always returns to its middle."""
    r = np.random.default_rng(seed)
    move = r.normal(0, 0.015, (len(days), len(NAMES)))
    for a in range(0, tied, 2):
        gap = np.zeros(len(days))
        for n in range(1, len(days)):
            gap[n] = 0.93 * gap[n - 1] + r.normal(0, 0.012)
        move[:, a + 1] = move[:, a] + np.diff(gap, prepend=0.0)
    day = move * 0.7
    level = np.cumsum(move, axis=0)
    frame = lambda x: pd.DataFrame(x, index=days, columns=NAMES)
    close, opens = frame(100 * np.exp(level)), frame(100 * np.exp(level - day))
    t = {"open": opens, "close": close, "value": frame(r.lognormal(18, 0.5, close.shape) * (1 + np.arange(len(NAMES))[::-1])), "share": frame(np.full(close.shape, 0.5))}
    ends = pd.Series(days, index=days).groupby(days.to_period("M")).last()[11:-1]
    return close / close.shift() - 1, t, pd.DataFrame(True, index=pd.DatetimeIndex(ends), columns=NAMES)


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """Forty large stocks, ten pairs, few draws."""
    monkeypatch.setattr(tl, "LARGE", 40)
    monkeypatch.setattr(pl.tm, "SESSIONS", (255, 262))          # invented days have no holidays
    for name, value in (("PAIRS", 10), ("LEAST_STOCKS", 30), ("DRAWS", 3000), ("RANDOM_RUNS", 4)):
        monkeypatch.setattr(pl, name, value)
    monkeypatch.setattr(pl.once_each, "__defaults__", (10,))


def test_nothing_later_decides_a_pair_or_an_entry():
    """Other prices after an evening: the same pairs, and the same trades up to that evening."""
    days = DAYS[:700]
    step, t, inside = panel(4, days=days)
    other, u, _ = panel(4, seed=2, days=days)
    cut = 640
    mixed = lambda a, b: pd.concat([a.iloc[:cut], b.iloc[cut:]])
    u = {k: u[k] * (t[k].iloc[cut - 1] / u[k].iloc[cut - 1]) if k in ("open", "close") else u[k] for k in u}
    a, b = pl.Market(step, t, inside), pl.Market(mixed(step, other), {k: mixed(t[k], u[k]) for k in t}, inside)
    evening = max(e for e in a.evenings if e < cut)
    for order in pl.RULES.values():
        assert a.pairs(evening, order) == b.pairs(evening, order)
        early = max(e for e in a.evenings if e < cut - 60)
        for pair in a.pairs(early, order):
            one, two = np.zeros(len(days)), np.zeros(len(days))
            pl.trade(a, pair, early, one, np.zeros((2, len(days))))
            pl.trade(b, pair, early, two, np.zeros((2, len(days))))
            assert np.allclose(one[:cut - 1], two[:cut - 1])


def test_only_large_stocks_with_a_whole_year_each_once():
    """Too few sessions, not large: never in a pair; a stock stands in one pair only."""
    step, t, inside = panel(days=DAYS[:700])
    t["close"].iloc[500:510, 5] = np.nan
    market = pl.Market(step, t, inside)
    evening = max(e for e in market.evenings if e < 650)
    mine = set(market.stocks(evening).tolist())
    assert 5 not in mine and {0, 1, 2, 3, 4} <= mine and len(mine) == 39 and 47 not in mine
    for order in (*pl.RULES.values(), pl.by_chance(1)):
        pairs = market.pairs(evening, order)
        assert len(pairs) == 10 and len({s for p in pairs for s in p[:2]}) == 20


class _Flat:
    """Ten sessions of two stocks: closes and opens are given."""

    def __init__(self, a, b, opened=None):
        """`a`, `b`: (opens, closes)."""
        opens, closes = np.array([a[0], b[0]], dtype=float).T, np.array([a[1], b[1]], dtype=float).T
        self.log_close, self.opened = np.log(closes), np.ones(opens.shape, dtype=bool) if opened is None else opened
        self.moves = type("M", (), {"level": opens, "open": self.opened, "day": closes / opens - 1})


def test_a_trade_by_hand(monkeypatch):
    """The first stock is 10% dearer at the second close: sold at the next open, the other bought, both left at the open after the close on which they are level again."""
    monkeypatch.setattr(pl, "HALF_YEAR", 8)
    a = ([100, 100, 110, 108, 104, 100, 100, 100, 100, 100, 100], [100, 110, 109, 105, 100, 100, 100, 100, 100, 100, 100])
    b = ([100] * 11, [100] * 11)
    gross, cost = np.zeros(11), np.zeros((2, 11))
    ended = pl.trade(_Flat(a, b), (0, 1, 0.0, 0.04), 0, gross, cost)
    assert [x[0] for x in ended] == [3] and ended[0][2] is True
    assert gross.sum() == pytest.approx((1 - 100 / 110) / 2) and np.flatnonzero(gross).tolist() == [2, 3, 4]
    assert cost.sum() == pytest.approx(3 * pl.ROLL + pl.SIDE + pl.SIDE * (100 / 110 + 1) / 2) and ended[0][1] == pytest.approx(gross.sum() - cost.sum())
    mirrored = pl.trade(_Flat(b, a), (0, 1, 0.0, 0.04), 0, np.zeros(11), np.zeros((2, 11)))
    assert mirrored == pytest.approx(ended)


def test_a_gap_that_never_closes_is_held_to_the_end_and_a_shut_stock_is_waited_for(monkeypatch):
    """No middle again: left after the half year with its whole loss. No open: no entry that day, and no exit before the last day."""
    monkeypatch.setattr(pl, "HALF_YEAR", 6)
    a = ([100, 100, 110, 120, 130, 140, 150, 160, 170], [100, 110, 120, 130, 140, 150, 160, 170, 180])
    b = ([100] * 9, [100] * 9)
    ended = pl.trade(_Flat(a, b), (0, 1, 0.0, 0.04), 0, np.zeros(9), np.zeros((2, 9)))
    assert len(ended) == 1 and ended[0][0] == 5 and ended[0][2] is False and ended[0][1] < -(160 / 110 - 1) / 2
    shut = np.ones((9, 2), dtype=bool)
    shut[2:4, 0] = False
    later = pl.trade(_Flat(a, b, shut), (0, 1, 0.0, 0.04), 0, np.zeros(9), np.zeros((2, 9)))
    assert later[0][0] == 3
    shut = np.ones((9, 2), dtype=bool)
    shut[7, 1] = False          # the open after the half year is missing: one session later
    assert pl.trade(_Flat(a, b, shut), (0, 1, 0.0, 0.04), 0, np.zeros(9), np.zeros((2, 9)))[0][0] == 6
    shut[7:, 1] = False          # never opens again: valued at the last price
    assert pl.trade(_Flat(a, b, shut), (0, 1, 0.0, 0.04), 0, np.zeros(9), np.zeros((2, 9)))[0][::2] == (6, False)
    assert pl.trade(_Flat(b, b), (0, 1, 0.0, 0.04), 0, np.zeros(9), np.zeros((2, 9))) == []


def test_an_exit_once_decided_is_kept_while_a_stock_is_shut(monkeypatch):
    """Back in the middle at a close, no open the next day, away again meanwhile: left at the next open of both all the same."""
    monkeypatch.setattr(pl, "HALF_YEAR", 8)
    a = ([100, 100, 110, 104, 100, 106, 112, 112, 112, 112, 112], [100, 110, 105, 100, 106, 112, 112, 112, 112, 112, 112])
    b = ([100] * 11, [100] * 11)
    shut = np.ones((11, 2), dtype=bool)
    shut[4, 0] = False
    ended = pl.trade(_Flat(a, b, shut), (0, 1, 0.0, 0.04), 0, np.zeros(11), np.zeros((2, 11)))
    assert ended[0][0] == 3 and ended[0][2] is True


def test_a_year_with_lost_sessions_is_not_ready():
    """Twenty sessions of 2019 are missing for all stocks."""
    lost = (DAYS >= "2019-05-06") & (DAYS < "2019-06-03")
    seen = pl.check(pl.Market(*panel(days=DAYS[~lost])))
    assert seen["sessions_by_year"][2019] < 245 and seen["months"] == 142 and not seen["ready"]


def test_pairs_are_chosen_from_october_2012_to_december_2024():
    """The months judged need no later ones."""
    market = pl.Market(*panel())
    assert market.index[market.evenings[-1]].to_period("M") == pd.Period("2024-12") and market.index[market.evenings[0]].to_period("M") == pd.Period("2012-10")


def test_pull_back_is_the_t_of_the_slope():
    """Against an ordinary regression with a constant."""
    r = np.random.default_rng(4)
    logs = np.cumsum(r.normal(0, 0.01, (252, 3)), axis=0)
    got = pl.pull_back(logs, np.array([0, 0]), np.array([1, 2]))
    for n, j in enumerate((1, 2)):
        gap = logs[:, 0] - logs[:, j]
        x, y = np.c_[np.ones(251), gap[:-1]], np.diff(gap)
        beta, *_ = np.linalg.lstsq(x, y, rcond=None)
        s2 = ((y - x @ beta) ** 2).sum() / 250 * 1.0
        assert got[n] == pytest.approx(beta[1] / np.sqrt(((y - x @ beta) ** 2).sum() / 249 * np.linalg.inv(x.T @ x)[1, 1]), rel=1e-6) and s2 > 0


@pytest.mark.parametrize("tied", [40, 0])
def test_a_planted_pull_is_found_and_luck_is_not(tied, monkeypatch):
    """Twenty tied twos: found by both rules and shown. None: not shown, and before costs about nothing."""
    monkeypatch.setattr(pl, "LEVEL", 0.01)
    market = pl.Market(*panel(tied))
    seen = pl.check(market)
    assert seen["ready"] and seen["months"] == 142 and seen["pairs_fewest"] == {"closest": 10, "returns most surely": 10}
    out = pl.study(market)
    json.dumps(out)
    for name, found in out["judged"].items():
        assert (found["status"] == "CANDIDATE") is bool(tied), name
        assert found["with_twice_the_cost_a_side"] < found["a_month"] and (found["nothing_left_at_a_side"] > 0.1) is bool(found["a_month"] > 0)
        assert found["trades"] > 200 and found["cost_a_month"] > 0
        if tied:
            assert found["better_than_random_runs"] == 1.0 and found["came_back"] > 0.6
        else:
            assert abs(found["before_cost_a_month"]) < 0.4 and found["a_month"] < found["before_cost_a_month"]


def bars_of(t, name):
    """One stock's daily bars as the provider sends them."""
    return pd.DataFrame({"Open": t["open"][name], "High": t["close"][name], "Low": t["close"][name], "Close": t["close"][name], "Volume": t["value"][name] / t["close"][name]})


def test_the_tables_come_from_the_bars():
    """Returns, prices, traded value and the stocks of a month; a jump is blank, not a fall."""
    _, t, _ = panel(days=DAYS[:700])
    bars = {s: bars_of(t, s) for s in NAMES}
    bars["S00"].loc[DAYS[400]:, ["Open", "High", "Low", "Close"]] *= 0.1
    step, got, inside = pl.tables(bars)
    assert np.isnan(step.loc[DAYS[400], "S00"]) and step.loc[DAYS[401], "S00"] == pytest.approx(t["close"]["S00"].iloc[401] / t["close"]["S00"].iloc[400] - 1)
    assert got["value"].loc[DAYS[10], "S07"] == pytest.approx(t["value"].loc[DAYS[10], "S07"]) and inside.iloc[-1].sum() == 48


def test_the_command(monkeypatch, capsys, caplog):
    """`main` with invented bars: not set up, a check, a look, too few stocks, bars past the sealed date; no address in the log."""
    import fundamental_load
    import nse_industry
    import share_codes
    _, t, _ = panel()
    bars = {s: bars_of(t, s).loc[:"2025-02-28"] for s in NAMES}
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert pl.main(["--check"]) == 2
    monkeypatch.setenv("DATABASE_URL", "postgres://secret")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "t")
    monkeypatch.setattr(fundamental_load, "Db", lambda url: None)
    monkeypatch.setattr(share_codes, "read", lambda db, day: None)
    monkeypatch.setattr(share_codes, "current", lambda members, codes: {s: {"isin": s} for s in NAMES})
    monkeypatch.setattr(nse_industry, "members", dict)
    monkeypatch.setattr(pl.tm, "read", lambda keys, load: bars)
    monkeypatch.setattr(pl, "study", lambda market: {"looked": True})
    assert pl.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["ready"] is True
    assert pl.main(["--study"]) == 0 and json.loads(capsys.readouterr().out) == {"looked": True}
    monkeypatch.setattr(pl, "LEAST_STOCKS", 45)
    assert pl.main(["--study"]) == 1 and not capsys.readouterr().out
    monkeypatch.setattr(pl.tm, "LAST", pd.Timestamp("2024-12-31").date())
    assert pl.main(["--check"]) == 1 and "sealed" in caplog.text
    monkeypatch.setattr(pl.tm, "read", lambda keys, load: (_ for _ in ()).throw(ValueError("postgres://secret")))
    assert pl.main(["--check"]) == 1 and "secret" not in caplog.text and not capsys.readouterr().out

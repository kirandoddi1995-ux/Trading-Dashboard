"""test_lab on invented prices: nothing from later, the right days and costs, luck kept out, a planted rule found."""
import json

import numpy as np
import pandas as pd
import pytest

import test_lab as lab

DAYS = pd.bdate_range("2011-09-12", "2025-03-07")
NAMES = [f"S{n:02d}" for n in range(48)]


def panel(planted=0.0, seed=1, days=DAYS):
    """(returns, tables, members at each month's end, option volatility) of invented stocks; `planted`: the share of tonight's move that tomorrow's open to close takes back."""
    r = np.random.default_rng(seed)
    night, day = r.normal(0, 0.006, (len(days), len(NAMES))), r.normal(0, 0.014, (len(days), len(NAMES))) + r.normal(0, 0.008, (len(days), 1))
    for i in range(1, len(days)):
        day[i] -= planted * (night[i - 1] + day[i - 1])
    level = np.cumsum(night + day, axis=0)
    frame = lambda x: pd.DataFrame(x, index=days, columns=NAMES)
    close, opens = frame(100 * np.exp(level)), frame(100 * np.exp(level - day))
    step = close / close.shift() - 1
    t = {"open": opens, "close": close, "value": frame(r.lognormal(18, 0.5, close.shape) * (1 + np.arange(len(NAMES)))), "share": frame(r.uniform(0.2, 0.8, close.shape))}
    ends = pd.Series(days, index=days).groupby(days.to_period("M")).last()[12:-1]
    return step, t, pd.DataFrame(True, index=pd.DatetimeIndex(ends), columns=NAMES), frame(r.uniform(0.2, 0.5, close.shape))


@pytest.fixture(autouse=True)
def small(monkeypatch):
    """The larger half is `large`; short bootstraps."""
    monkeypatch.setattr(lab, "LARGE", 40)
    monkeypatch.setattr(lab, "DRAWS", 400)


def test_nothing_later_is_known():
    """Other prices after an evening change no signal, no scenario and no group of that evening or before."""
    step, t, inside, iv = panel(days=DAYS[:700])
    cut = 600
    other, u, _, iv2 = panel(seed=2, days=DAYS[:700])
    mixed = lambda a, b: pd.concat([a.iloc[:cut], b.iloc[cut:]])
    now, now2 = (lab.groups(v, inside) for v in (t["value"], mixed(t["value"], u["value"])))
    a, b = lab.signals(step, t, iv, now["all"]), lab.signals(mixed(step, other), {k: mixed(t[k], u[k]) for k in t}, mixed(iv, iv2), now2["all"])
    assert len(a) == 44 and set(lab.FROM_OPTIONS) < set(a)
    for name in a:
        pd.testing.assert_frame_equal(a[name].iloc[:cut], b[name].iloc[:cut], obj=name)
        assert a[name].iloc[-1].notna().all(), name
    for x, y in zip(lab.scenarios(step, now["all"]).values(), lab.scenarios(mixed(step, other), now2["all"]).values()):
        assert x.iloc[:cut].equals(y.iloc[:cut])
    assert now["large"].iloc[:cut].equals(now2["large"].iloc[:cut]) and now["large"].iloc[-1].sum() == 40 and not now["all"].iloc[:200].any().any()


def test_some_signals_by_hand():
    """Three rises in a row, the last month a year ago, and the distance from the year's high."""
    step, t, inside, iv = panel(days=DAYS[:700])
    known = lab.signals(step, t, iv, lab.groups(t["value"], inside)["all"])
    s, i = "S07", 650
    run = 0
    while step[s].iloc[i - run] > 0:
        run += 1
    assert known["run_up"][s].iloc[i] == run
    assert known["month_a_year_ago"][s].iloc[i] == pytest.approx(np.log(t["close"][s].iloc[i - 231] / t["close"][s].iloc[i - 252]))
    assert known["from_high_year"][s].iloc[i] == pytest.approx(np.log(t["close"][s].iloc[i] / t["close"][s].iloc[i - 251:i + 1].max()))
    assert known["move_half_year"][s].iloc[i] == pytest.approx(np.log(t["close"][s].iloc[i - 21] / t["close"][s].iloc[i - 126]))


def tiny():
    """Six sessions of 40 stocks at 100 that only move where a test says so."""
    days = pd.bdate_range("2020-01-01", periods=8)
    flat = pd.DataFrame(100.0, index=days, columns=[f"T{n:02d}" for n in range(40)])
    return flat.copy(), flat.copy(), pd.DataFrame(True, index=days, columns=flat.columns)


def moves_of(opens, close, now):
    """Moves of these prices, no ex-dates."""
    return lab.Moves(close / close.shift() - 1, {"open": opens, "close": close}, now)


@pytest.mark.parametrize("sessions, side, wanted", [(0, 1, 2.0 - 0.2), (0, -1, -2.0 - 0.2), (1, 1, 5.06 - 0.25 * 2.0506), (1, -1, -5.06 - 0.25 * 2.0506)])
def test_the_days_and_the_cost_of_one_trade(sessions, side, wanted):
    """Chosen on evening 2, in at the open of day 3 at 100: +2% to the close, +5.06% to the next open. The rest of the market stands still but for its share."""
    opens, close, now = tiny()
    ten = opens.columns[:10]
    close.loc[close.index[3], ten], opens.loc[opens.index[4]:, ten], close.loc[close.index[4]:, ten] = 102.0, 105.06, 105.06
    moves, pick = moves_of(opens, close, now), np.zeros(opens.shape, dtype=bool)
    pick[2, :10] = True
    got = lab.sessions_result(pick, moves, {True: np.zeros(8), False: np.zeros(8)}, sessions, side, np.full(opens.shape, 0.0025)) * 100
    assert got.sum() == pytest.approx(wanted) and moves.held(sessions)[2, 0] == pytest.approx(0.02 if sessions == 0 else 0.0506) and np.isnan(moves.held(sessions)[-1]).all()
    average = lab.average_of(now.to_numpy(), moves)
    assert average[True][3] == pytest.approx(0.02 / 4) and average[False][3] == pytest.approx(0.0506 / 4)
    again = lab.hit(pick, moves.held(sessions), now.to_numpy(), side, np.ones(8, dtype=bool), moves.open)
    assert again == {"choices": 10, "went_the_way": 100.0 if side > 0 else 0.0, "beat_the_average": 100.0 if side > 0 else 0.0}


def test_five_sessions_hold_a_fifth_each_day_and_a_locked_stock_is_left_out():
    """The same ten every evening: a fifth is bought a day until all is in, and nothing more is traded. A stock that opens 5% higher or not at all is not bought."""
    opens, close, now = tiny()
    moves, pick = moves_of(opens, close, now), np.zeros(opens.shape, dtype=bool)
    pick[:, :10] = True
    paid = -lab.sessions_result(pick, moves, {True: np.zeros(8), False: np.zeros(8)}, 5, 1, np.full(opens.shape, 0.0025))
    assert paid == pytest.approx([0, *[0.0005] * 5, 0, 0], abs=1e-9)
    opens.iloc[3, :5] = [105.0, np.nan, 95.0, 95.6, 104.4]
    assert moves_of(opens, close, now).open[3].tolist() == [False, False, False, *[True] * 37]


def test_a_purchase_keeps_its_shares():
    """100, 102, 100 and flat: nothing gained, though equal weights kept up every day would show a gain. The cost of the sale is that of the money then in it."""
    opens, close, now = tiny()
    opens.iloc[4, :10] = close.iloc[3, :10] = 102.0
    pick = np.zeros(opens.shape, dtype=bool)
    pick[2, :10] = True
    nothing = {True: np.zeros(8), False: np.zeros(8)}
    got = lab.sessions_result(pick, moves_of(opens, close, now), nothing, 3, 1, np.zeros(opens.shape))
    assert got == pytest.approx([0, 0, 0, 0.02 / 3, -0.02 / 3, 0, 0, 0]) and got.sum() == pytest.approx(0)
    paid = -lab.sessions_result(pick, moves_of(opens, close, now), nothing, 1, 1, np.full(opens.shape, 0.0025)) + [0, 0, 0, 0.02, 0, 0, 0, 0]
    assert paid == pytest.approx([0, 0, 0, 0.0025, 0.0025 * 1.02, 0, 0, 0])


def test_the_search_sees_no_price_of_the_years_judged():
    """Other prices from the first open of 2019 on change no month of the search, and only sessions with a purchase are counted."""
    _, t, inside, _ = panel()
    cut = DAYS.searchsorted(pd.Timestamp("2019-01-01"))
    _, u, _, _ = panel(seed=9)
    mixed = {k: pd.concat([t[k].iloc[:cut], u[k].iloc[cut:]]) for k in t}
    seen = []
    for v in (t, mixed):
        moved = v["close"] / v["close"].shift() - 1
        member = lab.groups(v["value"], inside)
        seen.append(lab.run_all({"move_1": moved}, lab.scenarios(moved, member["all"]), member, lab.Moves(moved, v, member["all"])))
    (a, bought), (b, again) = seen
    pd.testing.assert_frame_equal(a.loc[:lab.SEARCH[1]], b.loc[:lab.SEARCH[1]])
    assert not a.loc["2019-01"].equals(b.loc["2019-01"]) and bought == again and max(bought.values()) <= int((DAYS[:cut] >= "2013-01-01").sum())


def test_the_ten_at_each_end():
    """Highest and lowest; blanks and outsiders never; nothing when too few are known."""
    x, group = np.arange(80.0).reshape(2, 40), np.ones((2, 40), dtype=bool)
    x[0, 39], group[0, 38], x[1, :15] = np.nan, False, np.nan
    assert np.flatnonzero(lab.choose(x, group, True)[0]).tolist() == list(range(28, 38)) and np.flatnonzero(lab.choose(x, group, False)[0]).tolist() == list(range(10))
    assert not lab.choose(x, group, True)[1].any()


def test_a_model_learns_only_from_what_was_sold_before_its_year():
    """The last case a year's model sees was sold before the year began, whatever the holding time."""
    seen = []

    def build(x, y):
        """Keeps the newest case it was given."""
        seen.append(int(x[:, 0].max()))
        return lambda new: new[:, 0]
    n = len(DAYS)
    ranks = np.repeat(np.arange(n, dtype=np.float32)[:, None], 3, axis=1)[:, :, None]
    for sessions in (0, 5):
        seen.clear()
        score = lab.model_scores(ranks, np.ones((n, 3), dtype=bool), np.random.default_rng(0).normal(size=(n, 3)), DAYS, sessions, build)
        starts = [DAYS.searchsorted(pd.Timestamp(y, 1, 1)) for y in range(2019, 2026)]
        assert [s + 1 + sessions for s in seen] == [s - 1 for s in starts]
        assert np.isnan(score[:starts[0]]).all() and np.isfinite(score[starts[0]:]).all()


def test_luck_is_told_from_skill():
    """Forty columns of noise: the best has no small chance; one with a real mean has."""
    r = np.random.default_rng(3)
    x = r.normal(0, 1, (73, 40))
    noise = lab.chance_of_luck(x, 400)
    x[:, 5] += 0.8
    real = lab.chance_of_luck(x, 400)
    assert noise.min() > 0.05 and real[5] <= 0.005 and np.argmin(real) == 5
    table = pd.DataFrame(x, index=pd.period_range("2019-01", periods=73, freq="M"))
    table[5] = np.where(table.index <= pd.Period(lab.HALF), table[5] + 1, -0.01)          # good only early
    assert lab.verdicts(table)[5]["status"] == "NOT SHOWN" and lab.t_of(np.zeros((5, 2))).tolist() == [0, 0]


def test_the_search_sends_on_the_best_of_each_kind():
    """One a signal, end and side; none below t 2 or with too few sessions; no more than twenty."""
    r, months = np.random.default_rng(4), pd.period_range("2013-01", periods=72, freq="M")
    good = lambda m: r.normal(m, 1, 72)
    names = {("a", "highest", "s", "1", "always"): good(1.0), ("a", "highest", "s", "1", "calm"): good(3.0), ("b", "lowest", "s", "1", "always"): good(2.0), ("c", "lowest", "s", "1", "always"): good(-1.0), ("d", "lowest", "s", "1", "always"): good(5.0)}
    search = pd.DataFrame(names, index=months)
    traded = dict.fromkeys(names, 1000) | {("d", "lowest", "s", "1", "always"): 199}
    assert lab.best_of_search(search, traded) == [("a", "highest", "s", "1", "calm"), ("b", "lowest", "s", "1", "always")]
    many = pd.DataFrame({(str(n), "highest", "s", "1", "always"): good(2.0) for n in range(30)}, index=months)
    assert len(lab.best_of_search(many, dict.fromkeys(many.columns, 1000))) == lab.CHOSEN


@pytest.fixture(scope="module")
def few():
    """Three signals only, so that a whole look takes seconds."""
    real = lab.signals
    return lambda *a: {k: v for k, v in real(*a).items() if k in ("move_1", "size", "option_swings")}


def test_a_planted_rule_is_found_and_noise_is_not(monkeypatch, few):
    """Tomorrow takes back a part of today: the day's losers bought for a day are found, by the models too. Pure noise gives no CANDIDATE."""
    monkeypatch.setattr(lab, "signals", few)
    monkeypatch.setitem(lab.MODELS, "decision trees", lab._sum_model)          # the trees have their own test
    out = lab.study(*panel(planted=0.25))
    winners = [n for n, v in out["judged"].items() if v["status"] == "CANDIDATE"]
    assert any(n.startswith("move_1 | lowest | bought") for n in winners) and "weighted sum | bought | same day" in winners and "weighted sum | short | same day" in winners
    assert out["judged"]["weighted sum | bought | same day"]["beat_the_average"] > 55 and out["tests"] == 3 * 2 * 3 * 4 * 7 and out["months"] == [72, 73]
    nothing = lab.study(*panel(seed=5))
    assert not [n for n, v in nothing["judged"].items() if v["status"] == "CANDIDATE"] and nothing["found"]["looked_good_in_search"] < 60


def test_the_trees_run():
    """They learn a simple order."""
    r = np.random.default_rng(6)
    x = r.uniform(-0.5, 0.5, (30_000, 6)).astype(np.float32)
    assert np.corrcoef(lab._tree_model(x, x[:, 0])(x[:500]), x[:500, 0])[0, 1] > 0.9


def test_the_check_and_the_command(monkeypatch, capsys):
    """Ready with whole data; not when a signal is mostly unknown, and then no look. The command prints one line of JSON."""
    import exchange_probe as ep
    step, t, inside, iv = panel()
    seen = lab.check(step, t, inside, iv)
    assert seen["ready"] and seen["signals"] == 44 and seen["months"] == {"search": 72, "judged": 73} and seen["stocks"] == {"all": 48, "large": 40}
    monkeypatch.setattr(ep, "make_opener", lambda: None)
    monkeypatch.setattr(lab.nse, "make_get", lambda opener: None)
    monkeypatch.setattr(lab.mm, "ready", lambda get, folder: (None, t, step, inside, {}))
    monkeypatch.setattr(lab.om, "table", lambda folder, companies: (iv, None, {}))
    monkeypatch.setattr(lab, "study", lambda *a: {"looked": True})
    assert lab.main(["--check"]) == 0 and json.loads(capsys.readouterr().out)["ready"] is True
    assert lab.main(["--study"]) == 0 and "looked" in capsys.readouterr().out
    monkeypatch.setattr(lab.om, "table", lambda folder, companies: (iv.rename(index={iv.index[-1]: pd.Timestamp("2025-03-10")}), None, {}))
    assert lab.main(["--check"]) == 1 and not capsys.readouterr().out          # sealed days
    monkeypatch.setattr(lab.om, "table", lambda folder, companies: (iv * np.nan, None, {}))
    assert lab.main(["--study"]) == 1 and "looked" not in capsys.readouterr().out

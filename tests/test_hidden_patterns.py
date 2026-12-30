"""Can each test program find a pattern at all? A pattern is hidden in invented prices, and the program's own look must find it; in the same prices without it, it must find nothing.

A "not shown" is only worth something from a program that has passed this. `month_model`, `test_lab`, `scans_lab`, `pair_lab`, `closing_auction` and the residual rule of `funds_lab` have the same check in their own tests; `ema_lab`, `picture_lab`, `paper_models`, `indicator_lab`, `classics_lab` and the lists of `funds_lab` have it here.
Where the hiding needs a signal, the signal is worked out here anew and not with the program's own function, except for `picture_lab`, whose signals are long stories: there only what comes AFTER the entry is changed.
"""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

import classics_lab as cl
import ema_lab as el
import funds_lab as fl
import indicator_lab as il
import paper_models as pm
import picture_lab as pl

SURE = 5.0          # t from which a pattern counts as found where many versions are tried; a rule judged alone needs less


# ---------------------------------------------------------------- within the day
def minutes(rng: np.random.Generator, days: int, start: float = 1000.0) -> np.ndarray:
    """Steps of the logarithm of the price, one row a session, one column a minute."""
    return rng.normal(0, 0.0008, (days, pl.DAY))


def as_days(step: np.ndarray, rng: np.random.Generator) -> pl.Days:
    """Open, high, low, close and volume of each minute from the steps."""
    close = 1000.0 * np.exp(np.cumsum(step).reshape(step.shape))
    opened = np.r_[1000.0, close.ravel()[:-1]].reshape(step.shape)
    wide = rng.exponential(0.0002, (2, *step.shape))
    return {"O": opened, "H": np.maximum(opened, close) * (1 + wide[0]), "L": np.minimum(opened, close) * (1 - wide[1]), "C": close, "V": np.full(step.shape, 1000.0)}


def touches(days: pl.Days) -> list[tuple[int, int, int]]:
    """(session, minute after which it is known, side) of the first time each session a 15-minute candle reaches its rising 9 average and closes above it (or the mirror): written anew."""
    c = days["C"].reshape(len(days["C"]), 25, 15)[:, :, -1].ravel()
    h, l = (days[k].reshape(len(days["C"]), 25, 15) for k in "HL")
    h, l, o = h.max(axis=2).ravel(), l.min(axis=2).ravel(), days["O"][:, ::15].ravel()
    line = [c[0]]
    for x in c[1:]:
        line.append(line[-1] + 0.2 * (x - line[-1]))
    out, seen = [], set()
    for n in range(50, len(c)):
        day, k = divmod(n, 25)
        if day in seen or not 1 <= k <= 20:
            continue
        for side in (1, -1):
            reached = l[n] <= line[n] if side > 0 else h[n] >= line[n]
            if side * (line[n] - line[n - 3]) > 0 and side * (c[n - 1] - line[n - 1]) > 0 and reached and side * (c[n] - line[n]) > 0 and side * (c[n] - o[n]) > 0:
                out.append((day, (k + 1) * 15, side))
                seen.add(day)
                break
    return out


def pushed(step: np.ndarray, found: list[tuple[int, int, int]], gain: float, length: int = 60) -> np.ndarray:
    """The steps with `gain` hidden in the `length` minutes from two minutes after each signal of every second session; the price goes back in the last minute. The session between is left alone: the averages forget the push there, so the next hidden signal is still one."""
    out = step.copy()
    for day, minute, side in found:
        if day % 2:
            continue
        end = min(minute + 2 + length, pl.OUT)
        if end > minute + 2:
            out[day, minute + 2:end] += side * gain / (end - minute - 2)
            out[day, -1] -= side * gain
    return out


@pytest.mark.parametrize("gain", [0.0, 0.012])
def test_the_nine_average_finds_a_hidden_touch(gain, monkeypatch):
    """1.2% in the hour after the 15-minute touches of every second session: the best version is one on 15-minute candles, far beyond luck. Nothing hidden: no version within the day is above zero after cost."""
    monkeypatch.setattr(el, "DRAWS", 200)
    monkeypatch.setattr(el, "MONTHS", pd.period_range("2022-04", "2022-12", freq="M"))
    monkeypatch.setattr(el, "DAILY_MONTHS", pd.period_range("2022-04", "2022-10", freq="M"))
    dates, inner, outer, prices = [d.date() for d in pd.bdate_range("2022-01-03", "2022-12-30")], {}, {}, {}
    for n in range(10):
        rng = np.random.default_rng(100 + n)
        step = minutes(rng, len(dates))
        days = as_days(pushed(step, touches(as_days(step, np.random.default_rng(n))), gain), np.random.default_rng(n))
        a, b, prices[str(n)] = el.stock([(days, dates)], str(n))
        for version, t in a.items():
            inner.setdefault(version, []).append(t.assign(stock=n))
        for version, rows in b.items():
            outer.setdefault(version, []).extend(rows)
    market = el.Market(prices)
    said = el.look({v: pd.concat(x, ignore_index=True) for v, x in inner.items()} | {v: el.against(r, market) for v, r in outer.items()})
    within = {name: x for name, x in said.items() if "t" in x and not name.startswith("daily")}
    best = max(within, key=lambda name: within[name]["t"])
    if gain:
        assert best.startswith("15 minutes | touch") and within[best]["t"] > SURE and within[best]["month_after_cost"] > 0.1
    else:
        assert len(within) > 40 and within[best]["month_after_cost"] < 0


@pytest.mark.parametrize(("rule", "stocks"), [(pl.RULES[0], 24), (pl.RULES[1], 40)])
@pytest.mark.parametrize("gain", [0.0, 0.012])
def test_both_picture_rules_find_what_follows_their_entries(gain, rule, stocks, monkeypatch):
    """1.2% hidden after the entries of every second session is found; without it the rule loses its cost. The second picture signals rarely, so it gets more stocks."""
    monkeypatch.setattr(pl, "DRAWS", 200)
    monkeypatch.setattr(pl, "LEAST_A_MONTH", 8)
    monkeypatch.setattr(pl, "LAST", dt.date(2022, 12, 31))
    monkeypatch.setattr(pl, "HALF", "2022-06")
    dates, trades = [d.date() for d in pd.bdate_range("2022-01-03", "2022-12-30")], []
    for n in range(stocks):
        step = minutes(np.random.default_rng(200 + n), len(dates)) * 1.5
        first = as_days(step, np.random.default_rng(n))
        found = [(c[0], c[1] - 1, c[3]) for c, _ in pl.chosen(first, rule, pl.cases(first)[rule])]
        days = as_days(pushed(step, found, gain), np.random.default_rng(n)) if gain else first
        trades += pl.results(days, dates, str(n))[rule]
    said = pl.look({rule: trades})[rule]
    if gain:
        assert said["t"] > 3.0 and said["month_after_cost"] > 0.05 and min(said["halves"]) > 0 and abs(said["described"]["side_by_lot"]) < said["described"]["a_trade_before_cost"]
    else:
        assert said["status"] == "NOT SHOWN" and said["month_after_cost"] < 0


@pytest.mark.parametrize("gain", [0.0, 0.012])
def test_the_paper_models_find_a_hidden_break(gain):
    """1.2% hidden after a five-minute close beyond the first quarter of an hour: the break pays and beats the coin; without it nothing is a candidate."""
    dates, by_day = [d.date() for d in pd.bdate_range("2024-01-01", periods=130)], {m: {} for m in pm.MODELS}
    for n in range(12):
        rng = np.random.default_rng(300 + n)
        step, found = minutes(rng, len(dates)), []
        calm = as_days(step, np.random.default_rng(n))
        for day in range(len(dates)):
            top, bottom, closes = calm["H"][day, :15].max(), calm["L"][day, :15].min(), calm["C"][day, 4::5]
            for k in range(5, 63):          # the first allowed candle that crosses; what crossed earlier is another signal
                side = 1 if closes[k] > top >= closes[k - 1] else -1 if closes[k] < bottom <= closes[k - 1] else 0
                if side:
                    found.append((day, (k + 1) * 5, side))
                    break
        days = as_days(pushed(step, found, gain), np.random.default_rng(n))
        index = pd.DatetimeIndex([pd.Timestamp(d) + pd.Timedelta(minutes=555 + m) for d in dates for m in range(pl.DAY)])
        bars = pd.DataFrame({name: days[k].ravel() for name, k in zip(("Open", "High", "Low", "Close", "Volume"), "OHLCV", strict=True)}, index=index)
        for when, trades in pm.stock_days([bars], str(n)):
            for model, t in (trades or {}).items():
                by_day[model].setdefault(when, []).append(t)
    said = pm.look({m: {d: v for d, ts in x.items() if (v := pm.daily_mean(ts)) is not None} for m, x in by_day.items()})
    if gain:
        assert said["range_break"]["status"] == "CANDIDATE" and said["range_break"]["mean"] > 0.1
    else:
        judged = [x for x in said.values() if "mean" in x]
        assert len(judged) >= 6 and all(x["status"] != "CANDIDATE" and x["mean"] < 0 for x in judged)


# ---------------------------------------------------------------- over days
DAYS = pd.bdate_range("2021-01-04", periods=950)


def bars(step: np.ndarray, rng: np.random.Generator) -> dict[str, pd.DataFrame]:
    """Daily bars from the steps of the closes, one column a stock."""
    out = {}
    for s in range(step.shape[1]):
        close = 100 * np.exp(np.cumsum(step[:, s]))
        opened = np.r_[100, close[:-1]] * (1 + rng.normal(0, 0.002, len(close)))
        out[f"S{s:03}"] = pd.DataFrame({"Open": opened, "High": np.maximum(opened, close) * 1.003, "Low": np.minimum(opened, close) * 0.997, "Close": close, "Volume": 1e5 * rng.integers(1000, 9000, len(close))}, index=DAYS)
    return out


def trending(drift: float, seed: int = 7) -> dict[str, pd.DataFrame]:
    """Seventy stocks, each for about 60 sessions with a drift upwards or downwards, changing by chance; on average none."""
    rng = np.random.default_rng(seed)
    change = rng.random((len(DAYS), 70)) < 1 / 60
    side = np.where(np.cumsum(change, axis=0) % 2 == rng.integers(0, 2, 70), 1.0, -1.0)
    return bars(rng.normal(0, 0.012, (len(DAYS), 70)) + drift * side, rng)


@pytest.fixture
def months(monkeypatch):
    """The judged months lie in the invented years; few draws."""
    monkeypatch.setattr(cl, "JUDGED", ("2023-01", "2024-06"))
    monkeypatch.setattr(cl, "HALF", "2023-09")
    monkeypatch.setattr(cl, "TAUGHT_FROM", "2022-02")
    monkeypatch.setattr(cl, "SHOWN", 5)
    monkeypatch.setitem(cl.MODEL, "max_iter", 30)
    for module in (cl, il, fl):
        monkeypatch.setattr(module, "DRAWS", 200)
    monkeypatch.setattr(fl, "LEAST_LONG", 200)
    monkeypatch.setattr(fl, "LONG", 300)


@pytest.mark.parametrize("drift", [0.0, 0.004])
def test_the_indicators_find_hidden_trends(drift, months):
    """Trends of 0.4% a day that last about 60 sessions: averages, Supertrend and ADX all lead the average stock after cost. Without them none does."""
    said = il.study(cl.Market(trending(drift)))["judged"]
    for rule in ("averages cross", "supertrend", "adx"):
        if drift:
            assert said[rule]["a_month"] > 0 and said[rule]["t"] > 3.5, rule
        else:
            assert said[rule]["t"] < 3.0 and said[rule]["status"] == "NOT SHOWN", rule


@pytest.mark.parametrize("drift", [0.0, 0.004])
def test_the_engulfing_candle_is_found_when_something_follows_it(drift, months):
    """0.4% a day for 20 sessions after a green body that covers a red one."""
    rng = np.random.default_rng(11)
    step = rng.normal(0, 0.012, (len(DAYS), 70))
    if drift:
        close, before = np.cumsum(step, axis=0), np.vstack([np.zeros((1, 70)), np.cumsum(step, axis=0)[:-1]])
        covers = (step[1:] > 0) & (step[:-1] < 0) & (close[1:] > before[:-1])          # opens stand near the last close here, so a rise beyond the last fall covers it
        for d, s in zip(*np.nonzero(covers), strict=True):
            step[d + 2:d + 22, s] += drift / 4          # they overlap: about four at a time
        step -= step.mean(axis=1, keepdims=True) - rng.normal(0, 0.003, (len(DAYS), 1))
    said = il.study(cl.Market(bars(step, rng)))["judged"]["engulfing candle"]
    assert (said["described"]["before_cost"] > 0.3) == bool(drift) and (said["t"] > 2.0) == bool(drift)


@pytest.mark.parametrize("drift", [0.0, 0.004])
def test_the_turtle_and_the_learning_model_find_hidden_trends(drift, months):
    """The same trends: both Turtle systems and the model that is taught lead before cost; without them the model's order is worth nothing."""
    said = cl.study(cl.Market(trending(drift)))["judged"]
    if drift:
        assert said["turtle, system 2"]["a_month"] > 0 and said["turtle, system 2"]["t"] > 3.5 and said["qlib, ten a week"]["a_month"] > 0 and said["qlib, ten a week"]["t"] > 3.5
    else:
        assert all(x["t"] < 3.0 for x in said.values())


@pytest.mark.parametrize("extra", [0.0, 0.0015])
def test_calm_stocks_are_found_when_they_earn_more(extra, months):
    """The 20 stocks with the smallest share of the market get 0.15% a day more than their share."""
    rng = np.random.default_rng(13)
    whole, share = rng.normal(0, 0.01, len(DAYS)), np.linspace(0.4, 1.6, 70)
    step = whole[:, None] * share + rng.normal(0, 0.008, (len(DAYS), 70)) + np.where(np.arange(70) < 20, extra, 0.0)
    market = fl.Market(bars(step, rng))
    ends = fl.month_ends(market.index)
    ends = ends[ends >= int(np.searchsorted(market.index, pd.Timestamp("2022-07-01"))) - 1]
    beta = fl.betas(market, ends)
    made, cost, _ = fl.few_changes(market, -beta, ends, changes=fl.HELD, beta=beta)
    net = made - cost
    t = float(net.mean() / net.std() * len(net) ** 0.5)
    assert (t > SURE and net.mean() > 1.0) if extra else abs(t) < 3.0

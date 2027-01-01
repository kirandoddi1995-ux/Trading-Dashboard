"""More arithmetic for the Risk calculators: losing streaks, the size a win rate allows, a hedge with NIFTY, all option positions together, whether VaR was right in the past, the volatility expected tomorrow, and the time to sell.

Pure (no Streamlit, network or database). Failure model (written before the code):
- A streak looks impossible until it comes: the chance is exact (a chain over the run length), not a guess from (loss rate) to the power of n.
- A win rate from a few trades is luck: the size is worked out from the low end of what the trades allow, and refused under ENOUGH trades.
- A hedge larger than the shares is a bet the other way: whole lots only, the share of the book one lot covers is said, and what NIFTY does not explain stays open.
- Options of several stocks added as units mean nothing: everything is in rupees, per 1% move, per volatility point, per day.
- Limits at expiry of two expiries cannot be netted: they are added, which is the most that can be lost, never less.
- A stale or impossible option price gives no volatility: the stored one is taken and named, or the leg is refused.
- VaR tested on the days it was made from always looks right: each day is judged by the days before it only.
- Few breaches prove nothing: the exact chance is given, and "too few to tell" is an answer.
- A volume of one busy day makes selling look quick: the median day and a quiet day are both shown.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import binomtest, chi2, norm, t as student

import option_strategy as strategy
import volatility_models as garch
from iv_surface import black_scholes_greeks, black_scholes_price, implied_volatility
from quant_foundation import PortfolioRiskPolicy, full_kelly_fraction
from risk_view import TRADING_DAYS, _need

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STREAKS, FALLS = (3, 5, 7, 10), (10, 20, 30, 50)
PATHS, SEED = 20_000, 7
MOST_GAIN = 10_000.0          # %: a gain beyond it is no plan but a slip in the figures, and is shown as "over" it
ENOUGH = 30          # trades before a win rate says anything
LOW_END = 1.2815515594600038          # one-sided 90%: 1 time in 10 the true win rate is below this end
HEDGE_MOVES = (-20, -10, -5, 5, 10)
BOOK_MOVES, VOL_FACTORS = (-10, -5, -2, 0, 2, 5, 10), {"volatility a quarter lower": 0.75, "volatility as now": 1.0, "volatility a quarter higher": 1.25}
WINDOW, REFIT = 250, 20          # days a VaR is made from, and how often the volatility model is fitted anew
SESSION_MINUTES = 375
YEAR_SECONDS = 365.0 * 86_400


# losing streaks and size
def streak_chance(loss_rate: float, trades: int, length: int) -> float:
    """The chance of at least one run of `length` losses in `trades` trades, exact."""
    p = _need("loss rate", loss_rate, low=0.0, high=1.0)
    if trades < 1 or length < 1:
        raise ValueError("trades and length must be at least 1")
    run, done = np.zeros(length), 0.0          # run[k]: chance that the last k trades were losses and no full run has come yet
    run[0] = 1.0
    for _ in range(trades):
        done += run[-1] * p
        run = np.concatenate([[run.sum() * (1.0 - p)], run[:-1] * p])
    return float(min(done, 1.0))


def usual_streak(loss_rate: float, trades: int) -> int:
    """The longest losing run one must expect: as likely as not a run of this length or more comes."""
    length = 0
    while length < trades and streak_chance(loss_rate, trades, length + 1) >= 0.5:
        length += 1
    return length


def streak_table(loss_rate: float, trades: int, capital: float, risk_pct: float, cost_share: float) -> pd.DataFrame:
    """For each run length: how likely it is, and what is left of the money after it when each trade risks the same share of what is left."""
    each = 1.0 - _need("risk", risk_pct, positive=True, high=100.0) / 100.0 * (1.0 + cost_share)
    return pd.DataFrame([{"losses in a row": k, "chance %": 100.0 * streak_chance(loss_rate, trades, k), "money left ₹": capital * max(each, 0.0) ** k, "gain needed to come back %": 100.0 * (1.0 / each ** k - 1.0) if each > 0 else math.inf}
                         for k in STREAKS if k <= trades])


def expected(win_rate: float, reward: float, cost_share: float) -> float:
    """What a trade earns on average, in parts of the amount risked, after costs."""
    return win_rate * (reward - cost_share) - (1.0 - win_rate) * (1.0 + cost_share)


def account_paths(win_rate: float, reward: float, risk_pct: float, cost_share: float, trades: int) -> dict[str, Any]:
    """PATHS seeded accounts that make `trades` trades, each risking the same share of what is left: the chance of ever standing 10, 20, 30, 50% under the start, of ending with a loss, and the usual, bad and good end in % of the start."""
    win = _need("win rate", win_rate, low=0.0, high=1.0)
    risk = _need("risk", risk_pct, positive=True, high=100.0) / 100.0
    _need("reward", reward, positive=True)
    _need("costs", cost_share, low=0.0)
    if not 1 <= trades <= 1000:
        raise ValueError("1 to 1,000 trades")
    won = np.random.default_rng(SEED).random((PATHS, trades)) < win
    with np.errstate(divide="ignore"):          # money that is all gone has the logarithm -inf, and stays there
        money = np.cumsum(np.log(np.maximum(1.0 + risk * np.where(won, reward - cost_share, -(1.0 + cost_share)), 0.0)), axis=1)          # logarithms: a thousand wins overflow a product
    lowest, last = money.min(axis=1), money[:, -1]
    end = lambda q: 100.0 * math.expm1(min(float(np.quantile(last, q, method="nearest")), math.log1p(MOST_GAIN / 100.0)))
    return {"falls": {f: float((lowest <= math.log(1.0 - f / 100.0) + 1e-12).mean()) for f in FALLS}, "loss": float((last < -1e-12).mean()), "bad": end(0.05), "middle": end(0.5), "good": end(0.95)}


def low_win_rate(wins: int, trades: int) -> float:
    """The low end of the true win rate behind `wins` of `trades` (Wilson, one-sided 90%)."""
    if not 0 <= wins <= trades or trades < 1:
        raise ValueError("wins must lie between 0 and the number of trades")
    p, z2 = wins / trades, LOW_END ** 2
    return max((p + z2 / (2 * trades) - LOW_END * math.sqrt(p * (1 - p) / trades + z2 / (4 * trades * trades))) / (1 + z2 / trades), 0.0)


def size_from_record(wins: int, trades: int, reward: float, cost_share: float) -> dict[str, Any]:
    """The share of the money per trade that a record of trades allows (the project's one formula, a quarter of it, with its cap), in % of the capital between entry and stop. {"enough": False} under ENOUGH trades."""
    policy = PortfolioRiskPolicy()
    if trades < ENOUGH:
        return {"enough": False, "trades": trades}
    low = low_win_rate(wins, trades)
    payoff = (_need("reward", reward, positive=True) - cost_share) / (1.0 + cost_share)
    if payoff <= 0:
        return {"enough": True, "low": low, "full_pct": 0.0, "used_pct": 0.0}
    lost = full_kelly_fraction(low, payoff)          # of the capital, costs in it
    planned = lambda share: 100.0 * share / (1.0 + cost_share)
    return {"enough": True, "low": low, "full_pct": planned(lost), "used_pct": planned(min(lost * policy.kelly_fraction, policy.maximum_fractional_kelly_weight))}


# a hedge with NIFTY
def explained(book: pd.Series, market: pd.Series) -> float:
    """The share of the book's daily ups and downs that go with the market (R squared)."""
    both = pd.concat([book, market], axis=1, join="inner").dropna()
    if len(both) < 60 or both.std().min() <= 0:
        raise ValueError("too few common days with NIFTY")
    return float(both.corr().iloc[0, 1]) ** 2


def hedge(amounts: Mapping[str, float], betas: Mapping[str, float], spot: float, lot: int, share_pct: float) -> dict[str, float]:
    """How many NIFTY lots stand against `share_pct` % of the book's market risk: {"moves_like" (rupees of NIFTY the book moves like), "lot_worth", "exact", "lots" (whole, never more than asked)}."""
    _need("spot", spot, positive=True)
    _need("share", share_pct, low=0.0, high=100.0)
    if lot < 1:
        raise ValueError("a lot has at least one unit")
    like = float(sum(amounts[s] * betas[s] for s in amounts))
    worth = spot * lot
    exact = max(like, 0.0) * share_pct / 100.0 / worth
    return {"moves_like": like, "lot_worth": worth, "exact": exact, "lots": int(exact + 1e-9)}


def hedge_table(moves_like: float, spot: float, lot: int, lots: int, put: tuple[float, float, int, int] | None) -> pd.DataFrame:
    """What the shares, the sold futures and the bought puts (strike, price paid, lots, units in a lot; held to expiry) make when NIFTY moves."""
    rows = []
    for m in HEDGE_MOVES:
        shares = moves_like * m / 100.0
        row = {"NIFTY moves %": m, "shares alone ₹": shares, "with futures sold ₹": shares - lots * lot * spot * m / 100.0}
        if put:
            strike, paid, n, size = put
            row["with puts ₹"] = shares + n * size * (max(strike - spot * (1 + m / 100.0), 0.0) - paid)
        rows.append(row)
    return pd.DataFrame(rows)


# all option positions together
def years_left(expiry: dt.date, now: dt.datetime) -> float:
    """Until 15:30 of the expiry day, in years; at least an hour. ValueError when it is over."""
    seconds = (dt.datetime.combine(expiry, dt.time(15, 30), IST) - now).total_seconds()
    if seconds <= 0:
        raise ValueError(f"expired on {expiry:%d %b %Y}")
    return max(seconds, 3600.0) / YEAR_SECONDS


def _leg(raw: Mapping[str, Any], n: int, market: Mapping[str, Mapping[str, Any]], now: dt.datetime) -> dict[str, Any]:
    """One typed row, checked, with its spot, volatility and time. The reason for a refusal names the row."""
    name = str(raw.get("underlying") or "").strip().upper()
    if name not in market:
        raise ValueError(f"row {n}: choose the stock or index")
    try:
        leg = strategy.clean([raw])[0]
    except ValueError as exc:
        raise ValueError(str(exc).replace("leg 1", f"row {n}")) from None
    expiry = raw.get("expiry")
    expiry = None if pd.isna(expiry) else expiry.date() if isinstance(expiry, dt.datetime) else expiry          # an empty cell is NaT; a pandas Timestamp is a datetime too
    if not isinstance(expiry, dt.date):
        raise ValueError(f"row {n}: the expiry day is missing")
    try:
        years = years_left(expiry, now)
    except ValueError as exc:
        raise ValueError(f"row {n}: {exc}") from None
    spot = float(market[name]["spot"])
    price, stored, volatility, source = raw.get("price now"), market[name].get("iv"), None, "typed price"
    if leg["kind"] != "FUT":
        if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price > 0:
            volatility = implied_volatility(float(price), spot, leg["strike"], years, option_type=leg["kind"])
        if volatility is None or not 0.01 <= volatility <= 4.0:
            if not isinstance(stored, (int, float)) or not stored > 0:
                raise ValueError(f"row {n}: no volatility is stored for {name}, so type the option's price now")
            volatility, source = float(stored) / 100.0, "stored"
        if not 0.2 <= leg["strike"] / spot <= 5:
            raise ValueError(f"row {n}: the strike is far from the price of {name}, {spot:,.2f}")
    elif not 0.5 <= leg["strike"] / spot <= 2:
        raise ValueError(f"row {n}: the traded price is far from the price of {name}, {spot:,.2f}")
    return {**leg, "name": name, "expiry": expiry, "years": years, "spot": spot, "vol": volatility, "source": source}


def _worth(leg: Mapping[str, Any], move: float, factor: float) -> float:
    """Rupees of one leg after a move of its underlying in % and a change of volatility; a future is worth its price minus what it was traded at."""
    price = leg["spot"] * (1 + move / 100.0)
    each = price - leg["strike"] if leg["kind"] == "FUT" else black_scholes_price(price, leg["strike"], leg["years"], leg["vol"] * factor, option_type=leg["kind"])
    return leg["sign"] * leg["units"] * each


def option_book(rows: Sequence[Mapping[str, Any]], market: Mapping[str, Mapping[str, Any]], now: dt.datetime) -> dict[str, Any]:
    """All legs of all underlyings together, in rupees. `market`: {name: {"spot", "iv" (% or None)}}.
    {"by_name": one row each, "total": the same summed, "grid": result of a sudden move of everything by the same % under three volatilities, "worst": (result, move, volatility), "most": the most that can be lost if all is held to expiry (None: no limit), "stored": names whose volatility is the stored one}."""
    legs = [_leg(raw, n, market, now) for n, raw in enumerate(rows, 1)]
    if not legs:
        raise ValueError("add at least one position")
    lines, most = [], 0.0
    for name in dict.fromkeys(leg["name"] for leg in legs):
        mine = [leg for leg in legs if leg["name"] == name]
        spot, sums = mine[0]["spot"], dict.fromkeys(("delta", "gamma", "vega", "theta"), 0.0)
        for leg in mine:
            size = leg["sign"] * leg["units"]
            found = {"delta": 1.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0} if leg["kind"] == "FUT" else black_scholes_greeks(spot, leg["strike"], leg["years"], leg["vol"], option_type=leg["kind"])
            for key in sums:
                sums[key] += size * found[key]
        limits = [strategy.summary([leg for leg in mine if leg["expiry"] == day])["max_loss"] for day in sorted({leg["expiry"] for leg in mine})]
        lost = None if None in limits else sum(limits)
        most = None if most is None or lost is None else most + lost
        one = spot / 100.0
        lines.append({"stock or index": name, "price": spot, "1% up ₹": sums["delta"] * one + sums["gamma"] * one * one / 2, "1% down ₹": -sums["delta"] * one + sums["gamma"] * one * one / 2,
                      "volatility 1 point up ₹": sums["vega"], "a day of waiting ₹": sums["theta"], "most to lose ₹": lost})
    base = sum(_worth(leg, 0.0, 1.0) for leg in legs)
    grid = pd.DataFrame([{"everything moves %": m, **{words: sum(_worth(leg, m, f) for leg in legs) - base for words, f in VOL_FACTORS.items()}} for m in BOOK_MOVES])
    worst = min(((float(row[words]), int(row["everything moves %"]), words) for _, row in grid.iterrows() for words in VOL_FACTORS), key=lambda w: w[0])
    table = pd.DataFrame(lines)
    return {"by_name": table, "total": {c: float(table[c].sum()) for c in table.columns[2:6]}, "grid": grid, "worst": worst, "most": most, "stored": sorted({leg["name"] for leg in legs if leg["source"] == "stored" and leg["kind"] != "FUT"})}


# was VaR right, and what volatility is expected tomorrow
def _fitted(values: np.ndarray) -> dict[str, float] | None:
    """The volatility model's parameters from daily returns, or None when it cannot be fitted."""
    moment = dt.datetime.now(dt.timezone.utc)
    out = garch.fit_student_t_garch11(values, observed_through=moment, available_at=moment, forecast_horizon=1)
    return None if out["status"] == "UNAVAILABLE" else {**out["parameters"], "next": out["volatility_forecast"][0], "status": out["status"]}


def _quantile(degrees: float, tail: float) -> float:
    """The Student-t quantile of a series with variance 1."""
    return float(student.ppf(tail, degrees)) * math.sqrt((degrees - 2.0) / degrees)


def tomorrow(book: pd.Series) -> dict[str, float] | None:
    """{"vol_pct": the volatility the model expects for the next session, "usual_pct": the long-run one, "var95_pct", "var99_pct", "checked": whether its own checks passed}; None when it cannot be fitted."""
    found = _fitted(book.to_numpy(dtype=float))
    if found is None:
        return None
    var = {f"var{level}_pct": max(-(found["mean"] + _quantile(found["student_t_degrees_of_freedom"], 1 - level / 100.0) * found["next"]) * 100.0, 0.0) for level in (95, 99)}
    return {"vol_pct": found["next"] * 100.0, "usual_pct": math.sqrt(found["unconditional_variance"]) * 100.0, **var, "checked": found["status"] == "PASS"}


def rolling_var(book: pd.Series) -> pd.DataFrame:
    """For each day after the first WINDOW: its return and the VaR 95 and 99 made from the days before it only, by past days and by the volatility model (fitted every REFIT days on the WINDOW days before; blank where it could not be). Fractions; losses negative."""
    x = book.to_numpy(dtype=float)
    if len(x) < WINDOW + 60:
        raise ValueError(f"at least {WINDOW + 60} days of prices are needed, here are {len(x)}")
    rows, model, variance = [], None, math.nan
    for i in range(WINDOW, len(x)):
        past = x[i - WINDOW:i]
        if (i - WINDOW) % REFIT == 0:
            model = _fitted(past)
            variance = model["next"] ** 2 if model else math.nan
        elif model:
            variance = model["omega"] + model["alpha"] * (x[i - 1] - model["mean"]) ** 2 + model["beta"] * variance
        row = {"day": book.index[i], "return": x[i], "past days 95": float(np.percentile(past, 5)), "past days 99": float(np.percentile(past, 1))}
        for level in (95, 99):
            row[f"model {level}"] = model["mean"] + _quantile(model["student_t_degrees_of_freedom"], 1 - level / 100.0) * math.sqrt(variance) if model else math.nan
        rows.append(row)
    return pd.DataFrame(rows).set_index("day")


def in_bunches(hits: np.ndarray) -> float:
    """The chance of breaches following each other this much if they came independently (Christoffersen 1998); 1 when nothing can be said."""
    before, after = hits[:-1].astype(bool), hits[1:].astype(bool)
    n = {(a, b): int(((before == a) & (after == b)).sum()) for a in (False, True) for b in (False, True)}
    calm, hit = n[False, False] + n[False, True], n[True, False] + n[True, True]
    if not calm or not hit or not n[False, True] + n[True, True]:
        return 1.0

    def fit(k: int, m: int, p: float) -> float:
        """Log-likelihood of k hits in m."""
        return (k * math.log(p) if k else 0.0) + ((m - k) * math.log(1 - p) if m - k else 0.0)
    both = (n[False, True] + n[True, True]) / (calm + hit)
    ratio = 2 * (fit(n[False, True], calm, n[False, True] / calm) + fit(n[True, True], hit, n[True, True] / hit) - fit(n[False, True] + n[True, True], calm + hit, both))
    return float(chi2.sf(max(ratio, 0.0), 1))


def judged(rolled: pd.DataFrame) -> pd.DataFrame:
    """One row per way and level: the days worse than the figure, how many there should be, and the verdict in words."""
    out = []
    for way in ("past days", "model"):
        for level in (95, 99):
            held = rolled[["return", f"{way} {level}"]].dropna()
            if held.empty:
                continue
            hits = (held["return"] < held[f"{way} {level}"]).to_numpy()
            days, worse, share = len(held), int(hits.sum()), 1 - level / 100.0
            chance = float(binomtest(worse, days, share).pvalue)
            verdict = "about right" if chance >= 0.05 else "too low: worse days came more often" if worse > days * share else "too high: worse days came less often"
            if chance >= 0.05 and days * share < 5:
                verdict = "too few days to tell"
            bunch = in_bunches(hits)
            out.append({"way": "from past days" if way == "past days" else "volatility model", "level": f"VaR {level}", "days": days, "worse days": worse, "expected": days * share, "verdict": verdict + ("; bad days came in bunches" if worse >= 5 and bunch < 0.05 else ""), "chance": chance, "bunches": bunch})
    return pd.DataFrame(out)


# time to sell
def time_to_sell(amount: float, bars: pd.DataFrame, share_pct: float) -> dict[str, float]:
    """How long selling `amount` rupees takes when one is at most `share_pct` % of the trading: {"of_day_pct": the position in % of a normal day's trading, "sessions", "quiet_sessions" (on one of the two quietest of the last 20 days)}."""
    _need("share", share_pct, positive=True, high=100.0)
    if "Volume" not in bars:
        raise ValueError("no traded volume is known")
    traded = (pd.to_numeric(bars["Volume"], errors="coerce") * pd.to_numeric(bars["Close"], errors="coerce")).dropna().tail(20)
    if len(traded) < 20:
        raise ValueError("fewer than 20 days with a volume")
    normal, quiet = float(traded.median()), float(traded.nsmallest(2).iloc[-1])
    if normal <= 0:
        raise ValueError("it was hardly traded")
    speed = share_pct / 100.0
    return {"of_day_pct": 100.0 * amount / normal, "sessions": amount / (normal * speed), "quiet_sessions": amount / (quiet * speed) if quiet > 0 else math.inf}


def how_long(sessions: float) -> str:
    """Sessions in words."""
    if not math.isfinite(sessions):
        return "cannot be sold"
    minutes = sessions * SESSION_MINUTES
    return "under a minute" if minutes < 1 else f"about {minutes:.0f} minutes" if minutes < 60 else f"about {minutes / 60:.1f} hours" if sessions < 1 else f"about {sessions:.1f} days"


def yearly(daily_pct: float) -> float:
    """A daily volatility as a yearly one."""
    return daily_pct * math.sqrt(TRADING_DAYS)


def against_normal(book: pd.Series) -> dict[str, Any] | None:
    """Every day of the book beside the day a normal curve would have in that place (the Q-Q plot). {"points": table of both in %, "worst": %, "worst_normal": %, "beyond": days worse than 3 usual days, "beyond_normal": how many the curve expects}; None for under 120 days or no movement."""
    day = np.sort(book.to_numpy(dtype=float)) * 100.0
    if len(day) < 120 or not np.isfinite(day).all() or (spread := float(day.std(ddof=1))) <= 1e-9:
        return None
    middle = float(day.mean())
    normal = middle + spread * norm.ppf((np.arange(1, len(day) + 1) - 0.5) / len(day))
    return {"points": pd.DataFrame({"normal curve %": normal, "real %": day}), "worst": float(day[0]), "worst_normal": float(normal[0]), "beyond": int((day < middle - 3 * spread).sum()), "beyond_normal": float(norm.cdf(-3) * len(day))}

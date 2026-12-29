"""Logic behind the extra tables of the Risk Management page: market stress, forward range, alternative weights, exit-rule replay and the backtest check.

Pure (no Streamlit, network or database). It only joins the numbers a person chose to the tested research modules (`stress_scenarios`, `monte_carlo`, `portfolio_opt`,
`exit_engine`, `price_bands`, `iv_surface`, `overfitting`). Nothing here is scored, stored or sent as an order. Bad input raises ValueError with the reason.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
from collections.abc import Collection, Mapping, Sequence

import numpy as np
import pandas as pd

import exit_engine
import indicator_library as il
import monte_carlo
import nifty_session_calendar as sessions
import overfitting
import portfolio_opt
import price_bands
import stress_scenarios
from iv_surface import black_scholes_price
from risk_view import TRADING_DAYS, returns_frame

BENCHMARK = "__benchmark__"
SCENARIO_NAMES = {"market_down_5": "Market falls 5%", "market_down_10": "Market falls 10%", "market_down_20": "Market falls 20%",
                  "sector_crash_15": "Market falls 3% and every sector 15% more", "stock_gap_down_10": "Every stock gaps down 10%"}
PATHS = 5_000
AVERAGE_DAYS, LOW_DAYS, LOW_BUFFER = 20, 20, 0.2
OFF = 1e6                       # a trigger this many R (or ATRs) away is never reached: switches that rule off
MIN_ROWS, MAX_VARIANTS, MAX_BLOCKS = 60, 50, 10
LUCK_LINE = 0.95
LOSS_YEARS = 8          # so long the law lets a capital loss be carried
ENOUGH_YEARS, ENOUGH_TRADED = 5, 100          # good and bad markets, and more than a handful of trades: the usual advice, no law
MIN_PREMIUM = 0.05              # one tick
VOLATILITY_SHOCK = 0.2          # the share by which volatility moves against an option in the second result column
LOSS_CAP, GAIN_ARMS = 0.25, 0.30          # conventions from the 20 Dec 2026 research list, not tested rules
RESULTS_ATRS = 1.5              # the same list: the stop before results, from the last close
PREMIUM_RULE = "First stop, or premium down 25%, or half the gain given back after +30%"


def betas(closes: Mapping[str, pd.Series], benchmark: pd.Series) -> dict[str, float]:
    """Beta of each stock to the benchmark on the sessions all of them share (`returns_frame` rules: no gap ever becomes a two-session return)."""
    rets = returns_frame({**closes, BENCHMARK: benchmark})
    market = rets[BENCHMARK]
    variance = float(market.var())
    if not variance > 0:
        raise ValueError("the benchmark did not move, so no beta can be computed")
    return {s: float(rets[s].cov(market)) / variance for s in closes}


def stress_table(stock_betas: Mapping[str, float], sectors: Mapping[str, str], amounts: Mapping[str, float], max_loss_pct: float, funds: Collection[str] = ()) -> pd.DataFrame:
    """Loss of the long-only book under each default scenario: columns scenario, change_pct, change_inr, above_limit (loss beyond `max_loss_pct` of the book).
    `funds` (gold, bonds, an index) only move with the market by their beta: a sector's crash or one company's gap does not hit them."""
    total = float(sum(amounts.values()))
    if not total > 0:
        raise ValueError("the book has no value")
    exposures = {s: {"beta": stock_betas[s], "sector": sectors.get(s, ""), "kind": "EQUITY"} for s in amounts}
    shocked = stress_scenarios.shocks(exposures)
    held_funds = {s: e for s, e in exposures.items() if s in funds}
    if held_funds:
        market_only = stress_scenarios.shocks(held_funds, {k: {"market": v.get("market", 0.0)} for k, v in stress_scenarios.DEFAULT_SCENARIOS.items()})
        shocked = {k: {**v, **market_only[k]} for k, v in shocked.items()}
    pnl = stress_scenarios.portfolio_pnl({s: a / total for s, a in amounts.items()}, shocked)
    over = stress_scenarios.breaches(pnl, max_loss_pct / 100.0)
    return pd.DataFrame([{"scenario": SCENARIO_NAMES[k], "change_pct": v * 100.0, "change_inr": v * total, "above_limit": k in over} for k, v in pnl.items()])


def book_returns(returns: pd.DataFrame, amounts: Mapping[str, float]) -> pd.Series:
    """Daily returns of the book at fixed rupee weights."""
    w = np.array([float(amounts[c]) for c in returns.columns])
    return pd.Series(returns.to_numpy() @ (w / w.sum()), index=returns.index)


def forward_range(portfolio: pd.Series, horizon: int) -> dict:
    """`monte_carlo.simulate` on the book's own history (seeded, so the same inputs give the same numbers)."""
    return monte_carlo.simulate(portfolio.to_numpy(), int(horizon), n_paths=PATHS)


def weight_cap(names: int) -> float:
    """Largest weight one stock may take: 25%, or twice an equal share when there are too few stocks for that to leave any choice."""
    return min(1.0, max(portfolio_opt.DEFAULT_CAP, 2.0 / names))


def weight_ideas(returns: pd.DataFrame, amounts: Mapping[str, float], view: tuple[str, float, float] | None = None) -> tuple[pd.DataFrame, dict[str, float], list[str]]:
    """(weights in % per stock, yearly volatility in % per mix, notes for a method that gave no answer). The first mix is the book as it is.
    `view` = (stock, expected yearly return in %, confidence in %) adds the mix that leans towards your own opinion (Black-Litterman)."""
    cov, _ = portfolio_opt.shrunk_covariance(returns)
    total = float(sum(amounts.values()))
    mixes = {"Your book": {s: amounts[s] / total for s in returns.columns}}
    notes = []
    asked: list[tuple[str, str, dict]] = [("Lowest volatility", "min_variance", {}), ("Equal risk from each", "risk_parity", {}), ("Split by similar groups", "hrp", {})]
    if view:
        asked.append(("With your view", "max_sharpe", {"expected_returns": portfolio_opt.with_view(returns, dict(amounts), view[0], view[1] / 100.0, confidence=view[2] / 100.0)}))
    for label, method, extra in asked:
        out = portfolio_opt.optimise(returns, method, cap=weight_cap(returns.shape[1]), **extra)
        if out["status"] == "OK":
            mixes[label] = out["weights"]
        else:
            notes.append(f"{label}: no answer ({out['status']})")
    table = pd.DataFrame(mixes).loc[list(returns.columns)]
    vol = {k: math.sqrt(float(table[k].to_numpy() @ cov @ table[k].to_numpy()) * TRADING_DAYS) * 100.0 for k in table}
    return table * 100.0, vol, notes


def exit_variants(cost_pct: float, time_stop_bars: int, short: bool = False) -> dict[str, exit_engine.ExitRules]:
    """The rule sets compared: the first stop only, a wide trail, the full ladder, the ladder with a time stop, an exit on the average, the usual swing plan, a stop that counts only at the close, a quick profit, and one night only."""
    never = {"breakeven_r": OFF, "lock_r": 2 * OFF, "tight_r": 3 * OFF, "partial_r": OFF}
    cost = cost_pct / 100.0
    return {"First stop only": exit_engine.ExitRules(chandelier_mult=OFF, cost_pct=cost, **never),
            f"Trail 3 ATR {'above the low' if short else 'below the high'}": exit_engine.ExitRules(cost_pct=cost, **never),
            "Full ladder (half at 2R, then trail)": exit_engine.ExitRules(cost_pct=cost),
            f"Full ladder + out after {time_stop_bars} flat bars": exit_engine.ExitRules(cost_pct=cost, time_stop_bars=int(time_stop_bars)),
            f"Out {'above' if short else 'below'} the {AVERAGE_DAYS}-day average after 1R": exit_engine.ExitRules(chandelier_mult=OFF, cost_pct=cost, average_exit=True, **{**never, "breakeven_r": 1.0}),
            "Swing plan: half at 2R, then 2.5 ATR trail judged at the close (hard stop 1.5R)": exit_engine.ExitRules(chandelier_mult=2.5, cost_pct=cost, hard_mult=1.5, **{**never, "partial_r": 2.0}),
            "Stop counts at the close only (hard stop 1.5R)": exit_engine.ExitRules(cost_pct=cost, hard_mult=1.5),
            f"{'Buy back' if short else 'Sell'} all at 2R if reached within 3 days, else ladder": exit_engine.ExitRules(cost_pct=cost, fast_r=2.0, fast_bars=3),
            f"One night only: {'buy back' if short else 'sell'} at the next close, or at the stop": exit_engine.ExitRules(chandelier_mult=OFF, cost_pct=cost, time_stop_bars=1, time_stop_min_r=OFF, **never)}


def results_variants(cost_pct: float) -> dict[str, exit_engine.ExitRules]:
    """Added when results were announced during the trade: the first stop with a tighter one overnight, and no position over the results at all."""
    never = {"chandelier_mult": OFF, "breakeven_r": OFF, "lock_r": 2 * OFF, "tight_r": 3 * OFF, "partial_r": OFF, "cost_pct": cost_pct / 100.0}
    return {f"First stop, moved to {RESULTS_ATRS:g} ATR at the last close before results": exit_engine.ExitRules(results_mult=RESULTS_ATRS, **never),
            "First stop, out at the last close before results": exit_engine.ExitRules(results_exit=True, **never)}


def before_results(index: pd.DatetimeIndex, announced: Sequence[dt.datetime]) -> pd.Series:
    """True on the last session that closed (15:30 IST) before each announcement. An announcement after the newest session's close, or before the first, marks nothing that could mislead: the first has no close before it, the newest is marked, its results came after it."""
    closes = pd.DatetimeIndex(index).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=15, minutes=30)
    marks = pd.Series(False, index=index)
    for when in announced:
        at = int(closes.searchsorted(pd.Timestamp(when), side="right")) - 1
        if at >= 0:
            marks.iloc[at] = True
    return marks


def _entered(bars: pd.DataFrame, entry_day, atr_multiple: float | None, short: bool) -> tuple[pd.DataFrame, int, float, float]:
    """(the bars with their ATR and average, the entry bar's position, entry, first stop) of a trade entered at the close of the last session on or before `entry_day`.
    The stop is `atr_multiple` ATRs against the trade, or (None) just past the extreme of the last 20 sessions: under the lowest low of a long trade, over the highest high of a short one."""
    if atr_multiple is not None and (not math.isfinite(atr_multiple) or atr_multiple <= 0):
        raise ValueError("the ATR multiple must be above zero")
    frame = bars[["Open", "High", "Low", "Close"] + (["Volume"] if "Volume" in bars else [])].copy()
    frame["ATR"] = il.atr(frame["High"], frame["Low"], frame["Close"], 14)
    frame["AVERAGE"] = frame["Close"].ewm(span=AVERAGE_DAYS, adjust=False).mean()
    at = int(frame.index.searchsorted(pd.Timestamp(entry_day).normalize(), side="right")) - 1
    if at < 1 or not (math.isfinite(frame["ATR"].iloc[at]) and frame["ATR"].iloc[at] > 0):
        raise ValueError("there are too few bars before that day for a 14-day ATR")
    if at + 1 == len(frame):
        raise ValueError("no session after the entry day is in the price history yet")
    side = -1.0 if short else 1.0
    entry, atr = float(frame["Close"].iloc[at]), float(frame["ATR"].iloc[at])
    recent = frame.iloc[max(at + 1 - LOW_DAYS, 0):at + 1]
    extreme = float(recent["High"].max() if short else recent["Low"].min())
    stop = entry - side * atr_multiple * atr if atr_multiple is not None else extreme - side * LOW_BUFFER * atr
    if stop <= 0:
        raise ValueError("that puts the stop at or below zero")
    return frame, at, entry, stop


def exit_replay(bars: pd.DataFrame, entry_day, atr_multiple: float | None, *, short: bool = False, band_pct: float | None = None, cost_pct: float = 0.0, time_stop_bars: int = 10, announced: Sequence[dt.datetime] = ()) -> dict:
    """One trade entered at a close (see `_entered`), bought or, with `short`, sold short, replayed under every rule set.
    Returns {"entry_date", "entry", "stop", "entry_fill", "table", "gaps", "results"}; `results`: the last sessions before the results `announced` during the trade, each a warning that a night was held over them (two rule sets more are then compared); `into_results`: the entry itself was such a close; `gaps`: (rules, day, stop, open) of every exit forced by a day that opened past the stop; `entry_fill` is OK or the reason that order could not have been filled. `exit_possible` covers every exit of the
    trade, the half booked early included."""
    frame, at, entry, stop = _entered(bars, entry_day, atr_multiple, short)
    into, out_of = ("SELL", "BUY") if short else ("BUY", "SELL")

    def fill(side: str, position: int) -> str:
        """The band check of one bar against the close before it."""
        return price_bands.fill_check(side, frame.iloc[position].to_dict(), float(frame["Close"].iloc[position - 1]), band_pct)[1]

    marks = before_results(frame.index, announced)
    held = frame.iloc[at + 1:].assign(RESULTS=marks.iloc[at + 1:])
    due = [d.date() for d in held.index[held["RESULTS"]]]
    rows, gaps = [], []
    for name, out in exit_engine.compare(held, entry, stop, exit_variants(cost_pct, time_stop_bars, short) | (results_variants(cost_pct) if due else {}), short=short).items():
        open_trade = out["reason"] == "OPEN"
        last = at + out["bars_held"]
        if "stop_level" in out:
            gaps.append((name, frame.index[last].date(), out["stop_level"], out["fills"][-1][2]))
        exits = ([at + out["partial_bar"]] if out["partial_booked"] else []) + ([] if open_trade else [last])
        blocked = [reason for reason in (fill(out_of, position) for position in exits) if reason != "OK"]
        rows.append({"rules": name, "result_R": out["r_multiple"] - cost_pct / 100.0 * entry / abs(entry - stop), "average_exit": out["exit_price"],
                     "ended": _ended(out["reason"]), "sessions": out["bars_held"],
                     "last_day": frame.index[last].date().isoformat(), "exit_possible": blocked[0] if blocked else "OK" if exits else "n/a"})
    return {"entry_date": frame.index[at].date().isoformat(), "entry": entry, "stop": stop, "entry_fill": fill(into, at), "table": pd.DataFrame(rows), "gaps": gaps, "results": due, "into_results": bool(marks.iloc[at])}


def _ended(reason: str) -> str:
    """The engine's reason in words."""
    return "still open at the last bar" if reason == "OPEN" else reason.replace("_", " ").lower()


def option_replay(bars: pd.DataFrame, entry_day, atr_multiple: float | None, *, kind: str, sold: bool = False, strike: float | None = None, days: int, volatility_pct: float,
                  cost_pct: float = 0.0, time_stop_bars: int = 10) -> dict:
    """The same exits for ONE option. Stops and targets are judged on the share price, never on the premium; the option's worth at each exit is a Black-Scholes ESTIMATE at one volatility, so lost time is counted.
    A bought call and a sold put need a rise, a bought put and a sold call a fall. `strike` None: the entry price. The option ends `days` calendar days after the entry, or at the last session before that when it is a holiday; a trade still on then is settled at that session's close.
    A bought option also gets PREMIUM_RULE, judged once a day at the close. `result_pct` is in % of the premium after `cost_pct` (also % of the premium); `if_volatility_hurts_pct` is the same trade left with
    volatility a fifth lower (bought) or higher (sold)."""
    if kind not in ("CE", "PE"):
        raise ValueError("the option must be a call (CE) or a put (PE)")
    if not (days >= 1 and math.isfinite(volatility_pct) and volatility_pct > 0):
        raise ValueError("days to expiry and volatility must be above zero")
    short = (kind == "PE") != sold
    frame, at, entry, stop = _entered(bars, entry_day, atr_multiple, short)
    strike = entry if strike is None else float(strike)
    if not entry / 2 <= strike <= entry * 2:
        raise ValueError(f"a strike of {strike:,.2f} is far from the entry price of {entry:,.2f}: type a strike of this stock (its past prices are adjusted for later splits)")
    bought_on = frame.index[at].date()
    settles = _session_on_or_before(bought_on + dt.timedelta(days=int(days)))
    held = frame.iloc[at + 1:][frame.index[at + 1:] <= pd.Timestamp(settles)]
    if held.empty:
        raise ValueError("no session between the entry and the expiry")
    expired = held.index[-1].date() == settles
    if not expired and at + 1 + len(held) < len(frame):
        raise ValueError(f"the price history has no bar for the expiry day, {settles}: choose another number of days")

    def worth(price: float, day: dt.date, volatility: float = volatility_pct) -> float:
        """The option's estimated value; on its last day only what it is in the money by."""
        left = (settles - day).days
        return max(price - strike if kind == "CE" else strike - price, 0.0) if left <= 0 else black_scholes_price(price, strike, left / 365.0, volatility / 100.0, option_type=kind)

    premium = worth(entry, bought_on)
    if premium < MIN_PREMIUM:
        raise ValueError("that option was worth almost nothing at the entry")
    sign, hurt = (-1.0, 1.0 + VOLATILITY_SHOCK) if sold else (1.0, 1.0 - VOLATILITY_SHOCK)

    def row(name: str, out: Mapping) -> dict:
        """One rule set's line."""
        exits = [(held.index[bar - 1].date(), part, price) for bar, part, price in out["fills"]]
        value, hurt_value = (sum(part * worth(price, day, volatility_pct * by) for day, part, price in exits) for by in (1.0, hurt))
        return {"rules": name, "result_pct": sign * (value / premium - 1.0) * 100.0 - cost_pct, "if_volatility_hurts_pct": sign * (hurt_value / premium - 1.0) * 100.0 - cost_pct,
                "option_out": value, "share_result_R": out["r_multiple"], "ended": "expired" if expired and out["reason"] == "OPEN" else _ended(out["reason"]), "sessions": out["bars_held"], "last_day": exits[-1][0].isoformat()}

    results = exit_engine.compare(held, entry, stop, exit_variants(0.0, time_stop_bars, short), short=short)
    rows = [row(name, out) for name, out in results.items()]
    if not sold:
        rows.append(row(PREMIUM_RULE, _premium_exit(results["First stop only"], held, entry, stop, premium, worth, expired)))
    return {"entry_date": bought_on.isoformat(), "entry": entry, "stop": stop, "strike": strike, "premium": premium, "settles": settles.isoformat(), "table": pd.DataFrame(rows)}


def _session_on_or_before(day: dt.date) -> dt.date:
    """The last regular NSE session on or before `day`: an expiry on a holiday moves back to it. In a year whose holidays are not loaded only weekends are known."""
    while True:
        try:
            open_day = sessions.cash_session(day)["kind"] == "REGULAR"
        except ValueError:
            open_day = day.weekday() < 5
        if open_day:
            return day
        day -= dt.timedelta(days=1)


def _premium_exit(first: Mapping, held: pd.DataFrame, entry: float, stop: float, premium: float, worth, expired: bool) -> Mapping:
    """PREMIUM_RULE: the first close at which the option has lost LOSS_CAP of its premium, or has given back half its best gain after being up GAIN_ARMS; else the first stop's own end (`first`). A stop hit during a day comes before that day's close."""
    best = premium
    judged = first["bars_held"] - (expired or first["reason"] != "OPEN")          # the last session's close is not judged when the trade ended during it or settles at it
    for bar, (day, price) in enumerate(held["Close"].iloc[:judged].items(), start=1):
        value = worth(float(price), day.date())
        best = max(best, value)
        reason = "PREMIUM_DOWN_25%" if value <= premium * (1.0 - LOSS_CAP) else "HALF_THE_GAIN_GIVEN_BACK" if best >= premium * (1.0 + GAIN_ARMS) and value <= (premium + best) / 2.0 else None
        if reason:
            return {"fills": [(bar, 1.0, float(price))], "r_multiple": (float(price) - entry) / (entry - stop), "reason": reason, "bars_held": bar}
    return first


def _drop_dates(frame: pd.DataFrame) -> pd.DataFrame:
    """The frame without its first column when that column is dates; any other text column is kept, so the number check refuses it by name.
    A column headed date or day must hold dates: compact dates such as 20260102 would otherwise pass for returns."""
    first, name = frame.iloc[:, 0], str(frame.columns[0]).strip().casefold()
    headed = name in ("date", "day", "trade_date")
    if not headed and pd.to_numeric(first, errors="coerce").notna().any():
        return frame
    if pd.to_datetime(first.astype(str), errors="coerce", format="mixed").notna().all():
        return frame.iloc[:, 1:]
    if headed:
        raise ValueError(f"the {frame.columns[0]!r} column holds something that is not a date")
    return frame


def parse_variants(text: str) -> pd.DataFrame:
    """A CSV of daily returns, one column per variant tried (a first column of dates is dropped). Any blank, text or infinite cell and any repeated name is refused, never filled or renamed."""
    header = [h.strip() for h in next(csv.reader(io.StringIO(text)), [])]
    twice = sorted({h for h in header if header.count(h) > 1})
    if twice:
        raise ValueError("the same column name is used twice: " + ", ".join(twice))
    try:
        frame = pd.read_csv(io.StringIO(text))
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise ValueError(f"the file is not a readable CSV ({type(exc).__name__})") from None
    if frame.shape[1] > 1:
        frame = _drop_dates(frame)
    if not 2 <= frame.shape[1] <= MAX_VARIANTS:
        raise ValueError(f"the file needs 2 to {MAX_VARIANTS} variant columns, found {frame.shape[1]}")
    numbers = frame.apply(pd.to_numeric, errors="coerce")
    bad = [str(c) for c in numbers if not np.isfinite(numbers[c].to_numpy(dtype=float)).all()]
    if bad:
        raise ValueError("blank, text or infinite values in: " + ", ".join(bad))
    if len(numbers) < MIN_ROWS:
        raise ValueError(f"only {len(numbers)} days: at least {MIN_ROWS} are needed")
    flat = [str(c) for c in numbers if not numbers[c].std() > 0]
    if flat:
        raise ValueError("returns never change in: " + ", ".join(flat))
    return numbers


def yearly(returns: np.ndarray, tax_pct: float) -> dict[str, float]:
    """{"gross", "net": return a year in % before and after income tax, "worst": deepest fall from a top in %} of daily returns. A year is TRADING_DAYS sessions; a loss is taken off the gains of the next LOSS_YEARS years, the oldest first."""
    if not 0 <= tax_pct <= 100:
        raise ValueError("the tax must be between 0 and 100%")
    if (returns <= -1).any():
        raise ValueError("a day loses everything: returns must be parts of 1 (0.01 for 1%)")
    wealth = np.concatenate([[1.0], np.cumprod(1.0 + returns)])
    money, losses = 1.0, []          # losses: [year, what is left of it], oldest first
    for year, start in enumerate(range(0, len(returns), TRADING_DAYS)):
        before = money
        money *= float(np.prod(1.0 + returns[start:start + TRADING_DAYS]))
        gain = money - before
        if gain < 0:
            losses.append([year, -gain])
            continue
        losses = [x for x in losses if year - x[0] <= LOSS_YEARS]
        for loss in losses:
            used = min(loss[1], gain)
            loss[1], gain = loss[1] - used, gain - used
        money -= gain * tax_pct / 100.0
    a_year = lambda end: (max(end, 0.0) ** (TRADING_DAYS / len(returns)) - 1.0) * 100.0
    return {"gross": a_year(float(wealth[-1])), "net": a_year(money), "worst": float((wealth / np.maximum.accumulate(wealth) - 1.0).min()) * 100.0}


def too_little(returns: np.ndarray) -> list[str]:
    """Why these days say little, or nothing."""
    years, traded = len(returns) / TRADING_DAYS, int((returns != 0).sum())
    return ([f"{years:.1f} years of days: {ENOUGH_YEARS} or more are needed to have seen good and bad markets"] if years < ENOUGH_YEARS else []) + (
        [f"only {traded} days with a gain or a loss: {ENOUGH_TRADED} or more are needed"] if traded < ENOUGH_TRADED else [])


def check_backtest(returns: pd.DataFrame, tried: int) -> dict:
    """Is the best variant better than luck? {"best", "sharpe_annual", "dsr", "pbo", "trials", "days", "passes"}.
    `tried` counts every rule tested, including ones not in the file; it can only raise the bar (never fewer than the file's columns)."""
    counter = overfitting.TrialCounter("uploaded variants")
    for name in returns:
        counter.register(str(name), returns[name].to_numpy())
    scores = {str(c): overfitting.sharpe_ratio(returns[c].to_numpy()) for c in returns}
    best = max(scores, key=scores.__getitem__)
    trials = max(int(tried), returns.shape[1])
    dsr = overfitting.deflated_sharpe_ratio(returns.loc[:, [str(c) == best for c in returns]].iloc[:, 0].to_numpy(), trials, counter.sharpe_variance())["dsr"]
    pbo = overfitting.probability_of_backtest_overfitting(returns.to_numpy(), MAX_BLOCKS)["pbo"]
    return {"best": best, "sharpe_annual": scores[best] * math.sqrt(TRADING_DAYS), "dsr": dsr, "pbo": pbo, "trials": trials, "days": len(returns),
            "passes": dsr >= LUCK_LINE and pbo < 0.5}


def missing_sectors(symbols: Sequence[str], sectors: Mapping[str, str]) -> list[str]:
    """Stocks with no industry on file (the stress table is not shown for a book that holds one)."""
    return [s for s in symbols if not sectors.get(s)]

"""Logic behind the extra tables of the Risk Management page: market stress, forward range, alternative weights, exit-rule replay and the backtest check.

Pure (no Streamlit, network or database). It only joins the numbers a person chose to the tested research modules (`stress_scenarios`, `monte_carlo`, `portfolio_opt`,
`exit_engine`, `price_bands`, `overfitting`). Nothing here is scored, stored or sent as an order. Bad input raises ValueError with the reason.
"""
from __future__ import annotations

import csv
import io
import math
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

import exit_engine
import indicator_library as il
import monte_carlo
import overfitting
import portfolio_opt
import price_bands
import stress_scenarios
from risk_view import TRADING_DAYS, returns_frame

BENCHMARK = "__benchmark__"
SCENARIO_NAMES = {"market_down_5": "Market falls 5%", "market_down_10": "Market falls 10%", "market_down_20": "Market falls 20%",
                  "sector_crash_15": "Market falls 3% and every sector 15% more", "stock_gap_down_10": "Every stock gaps down 10%"}
PATHS = 5_000
AVERAGE_DAYS, LOW_DAYS, LOW_BUFFER = 20, 20, 0.2
OFF = 1e6                       # a trigger this many R (or ATRs) away is never reached: switches that rule off
MIN_ROWS, MAX_VARIANTS, MAX_BLOCKS = 60, 50, 10
LUCK_LINE = 0.95


def betas(closes: Mapping[str, pd.Series], benchmark: pd.Series) -> dict[str, float]:
    """Beta of each stock to the benchmark on the sessions all of them share (`returns_frame` rules: no gap ever becomes a two-session return)."""
    rets = returns_frame({**closes, BENCHMARK: benchmark})
    market = rets[BENCHMARK]
    variance = float(market.var())
    if not variance > 0:
        raise ValueError("the benchmark did not move, so no beta can be computed")
    return {s: float(rets[s].cov(market)) / variance for s in closes}


def stress_table(stock_betas: Mapping[str, float], sectors: Mapping[str, str], amounts: Mapping[str, float], max_loss_pct: float) -> pd.DataFrame:
    """Loss of the long-only book under each default scenario: columns scenario, change_pct, change_inr, above_limit (loss beyond `max_loss_pct` of the book)."""
    total = float(sum(amounts.values()))
    if not total > 0:
        raise ValueError("the book has no value")
    exposures = {s: {"beta": stock_betas[s], "sector": sectors.get(s, ""), "kind": "EQUITY"} for s in amounts}
    pnl = stress_scenarios.portfolio_pnl({s: a / total for s, a in amounts.items()}, stress_scenarios.shocks(exposures))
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


def exit_variants(cost_pct: float, time_stop_bars: int) -> dict[str, exit_engine.ExitRules]:
    """The rule sets compared: the first stop only, a wide trail, the full ladder, the ladder with a time stop, an exit on the average, a stop that counts only at the close, and a quick profit."""
    never = {"breakeven_r": OFF, "lock_r": 2 * OFF, "tight_r": 3 * OFF, "partial_r": OFF}
    cost = cost_pct / 100.0
    return {"First stop only": exit_engine.ExitRules(chandelier_mult=OFF, cost_pct=cost, **never),
            "Trail 3 ATR below the high": exit_engine.ExitRules(cost_pct=cost, **never),
            "Full ladder (half at 2R, then trail)": exit_engine.ExitRules(cost_pct=cost),
            f"Full ladder + out after {time_stop_bars} flat bars": exit_engine.ExitRules(cost_pct=cost, time_stop_bars=int(time_stop_bars)),
            f"Out below the {AVERAGE_DAYS}-day average after 1R": exit_engine.ExitRules(chandelier_mult=OFF, cost_pct=cost, average_exit=True, **{**never, "breakeven_r": 1.0}),
            "Stop counts at the close only (hard stop 1.5R)": exit_engine.ExitRules(cost_pct=cost, hard_mult=1.5),
            "Sell all at 2R if reached within 3 days, else ladder": exit_engine.ExitRules(cost_pct=cost, fast_r=2.0, fast_bars=3)}


def exit_replay(bars: pd.DataFrame, entry_day, atr_multiple: float | None, *, band_pct: float | None = None, cost_pct: float = 0.0, time_stop_bars: int = 10) -> dict:
    """One long trade bought at the close of the last session on or before `entry_day`, replayed under every rule set. The first stop is `atr_multiple` ATRs below the entry, or (None) just under the lowest low of the last 20 sessions.
    Returns {"entry_date", "entry", "stop", "entry_fill", "table"}; `entry_fill` is OK or the reason that buy could not have been filled. `sale_possible` covers every sale of the
    trade, the half booked early included."""
    if atr_multiple is not None and (not math.isfinite(atr_multiple) or atr_multiple <= 0):
        raise ValueError("the ATR multiple must be above zero")
    frame = bars[["Open", "High", "Low", "Close"] + (["Volume"] if "Volume" in bars else [])].copy()
    frame["ATR"] = il.atr(frame["High"], frame["Low"], frame["Close"], 14)
    frame["AVERAGE"] = frame["Close"].ewm(span=AVERAGE_DAYS, adjust=False).mean()
    at = int(frame.index.searchsorted(pd.Timestamp(entry_day).normalize(), side="right")) - 1
    if at < 1 or not (math.isfinite(frame["ATR"].iloc[at]) and frame["ATR"].iloc[at] > 0):
        raise ValueError("there are too few bars before that day for a 14-day ATR")
    held = frame.iloc[at + 1:]
    if held.empty:
        raise ValueError("no session after the entry day is in the price history yet")
    entry = float(frame["Close"].iloc[at])
    atr = float(frame["ATR"].iloc[at])
    stop = float(frame["Low"].iloc[max(at + 1 - LOW_DAYS, 0):at + 1].min()) - LOW_BUFFER * atr if atr_multiple is None else entry - atr_multiple * atr
    if stop <= 0:
        raise ValueError("that puts the stop at or below zero")

    def fill(side: str, position: int) -> str:
        """The band check of one bar against the close before it."""
        return price_bands.fill_check(side, frame.iloc[position].to_dict(), float(frame["Close"].iloc[position - 1]), band_pct)[1]

    rows = []
    for name, out in exit_engine.compare(held, entry, stop, exit_variants(cost_pct, time_stop_bars)).items():
        open_trade = out["reason"] == "OPEN"
        last = at + out["bars_held"]
        sales = ([at + out["partial_bar"]] if out["partial_booked"] else []) + ([] if open_trade else [last])
        blocked = [reason for reason in (fill("SELL", position) for position in sales) if reason != "OK"]
        rows.append({"rules": name, "result_R": out["r_multiple"] - cost_pct / 100.0 * entry / (entry - stop), "average_exit": out["exit_price"],
                     "ended": "still open at the last bar" if open_trade else out["reason"].replace("_", " ").lower(), "sessions": out["bars_held"],
                     "last_day": frame.index[last].date().isoformat(), "sale_possible": blocked[0] if blocked else "OK" if sales else "n/a"})
    return {"entry_date": frame.index[at].date().isoformat(), "entry": entry, "stop": stop, "entry_fill": fill("BUY", at), "table": pd.DataFrame(rows)}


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

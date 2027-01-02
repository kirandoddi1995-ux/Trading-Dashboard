"""Two descriptions on old years, rules in DESCRIPTIONS_BREAKOUTS_AND_STARTS_2027-01-02.md: what was usual for breakouts, and what came back from the strongest stocks, the NIFTY fund and a fixed mix when begun in any other month. Research only: no key, no order, no verdict; prints shares and sums of pretend money, never a price or a name.

`python look_back.py --folder members`: breakouts and the strongest stocks, from the folder that `small_money.py --read` has filled.
`mixes` is called by hand, as PREREG43 itself: its gold and bank rate files may not lie in the repository, so the run on GitHub cannot have them. Its figures stand in the rules file.
Failure model (written before the code):
- A start near the end would be counted with a shorter time: only starts whose whole length lies before the end of the files.
- Money "on paper" is not money back: everything is sold and the tax paid, as in PREREG42.
- The fund from another day is another answer: same first and last day as the stocks; a fund without a price on one of them ends the run.
- A session missing in the files would make "five sessions later" the sixth: the fund's sessions are in the count too, blank, so that its windows fall out.
- Starts a month apart are nearly the same months: the share is a description, and it is said beside it.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import breakouts
import fixed_mix
import reason_guesses as rg
import small_money as sm

log = logging.getLogger("look_back")
MONTHS = (3, 6, 12, 36)


def told(back: Sequence[float], beside: Sequence[float] | None = None) -> dict[str, Any]:
    """`back`: what came back for 1 put in, one a start. Starts, how many lost, worst, middle and best in %, and how many were behind `beside`."""
    x = np.array(back)
    out = {"starts": len(x), "lost": int((x < 1).sum()), "lost %": round(float((x < 1).mean() * 100), 1), "worst %": round(float(x.min() - 1) * 100, 1), "middle %": round(float(np.median(x) - 1) * 100, 1), "best %": round(float(x.max() - 1) * 100, 1)}
    return out | ({} if beside is None else {"behind the fund %": round(float((x < np.array(beside)).mean() * 100), 1)})


def stocks(prices: sm.Prices, ranks: Mapping[int, np.ndarray], bars: pd.DataFrame) -> dict[str, Any]:
    """{broker: {months: {"stocks", "fund"}}} for the rule of PREREG42 begun at each review."""
    out: dict[str, Any] = {}
    for name, broker in sm.BROKERS.items():
        out[name] = {}
        for months in MONTHS:
            mine, fund = [], []
            for review in sorted(ranks):
                buy = prices.days[review + 1]
                end = buy + pd.DateOffset(months=months)
                if end > prices.days[-1]:
                    break
                last = prices.days[prices.days.searchsorted(end, side="right") - 1]
                if last not in bars.index:
                    raise RuntimeError("the fund has no price on the last day of a start")
                got = sm.play(prices, ranks, broker, first=prices.days[review], end=end)
                mine.append(got["end"] / sm.MONEY)
                fund.append(sm.fund(bars, got["from"], broker, end=end)["end"] / sm.MONEY)
            out[name][str(months)] = {"stocks": told(mine, fund), "fund": told(fund)}
    return out


def mixes(prices: pd.DataFrame, month: int = 1) -> dict[str, Any]:
    """The same for the mix of PREREG43, the shares with only a safe part, and shares alone, from closing prices ("shares", "gold", "safe"); bought at a cost, before tax."""
    prices = prices.dropna()
    first = prices.index[np.r_[False, prices.index[1:].month != prices.index[:-1].month]]
    mix = fixed_mix.MIXES["M2"]
    ways: dict[str, Callable[[pd.DataFrame], pd.Series]] = {"mix": lambda p: fixed_mix.line(p, mix, month), "without gold": lambda p: fixed_mix.line(p, {"shares": mix["shares"], "safe": 1 - mix["shares"]}, month), "shares alone": lambda p: p["shares"] / p["shares"].iloc[0]}
    out: dict[str, Any] = {}
    for name, way in ways.items():
        out[name] = {}
        for months in MONTHS:
            starts = [d for d in first if d + pd.DateOffset(months=months) <= prices.index[-1]]
            out[name][str(months)] = told([float(way(prices[d:d + pd.DateOffset(months=months)]).iloc[-1]) * (1 - fixed_mix.COST) for d in starts])
    return out


def usual_breakouts(folder: Path, index: sm.Index) -> dict[str, Any]:
    """`breakouts.usual` on the members of each date."""
    bars = {s: b.droplevel("stock").loc[:sm.END] for s, b in pd.read_parquet(folder / "bars.parquet").groupby(level="stock")}
    f = rg.frames(bars)
    sessions = f["C"].index.union(pd.read_parquet(folder / "fund.parquet").index)
    f = {k: w.reindex(sessions) for k, w in f.items()}
    high = pd.DataFrame({s: b["High"].astype(float) for s, b in sorted(bars.items())}).reindex(sessions)
    good = f["O"].notna() & f["C"].notna() & (high > 0)
    close = f["C"].where(good)
    days = close.index[close.index >= sm.START]
    inside = pd.DataFrame(False, index=close.index, columns=close.columns)
    inside.loc[days] = index.frame(days, close).to_numpy()
    found = breakouts.counts(f["O"].where(good), high.where(good), close, inside)
    return breakouts.usual(found[found["signal"] >= days[0]])


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("members"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        t, step, inside, index, bars = sm.inputs(args.folder)
        prices = sm.Prices(step, t["open"], t["close"], inside)
        found = {"breakouts": usual_breakouts(args.folder, index), "starts": stocks(prices, sm.strongest(prices, inside), bars)}
    except Exception as exc:
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    print(json.dumps(found, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

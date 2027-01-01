"""PREREG41: buy the NIFTY fund after a dip of the index in a rise; rules fixed in PREREG41_NIFTY_DIP_2027-01-01.md before any price was looked at. Research only: it reads nothing and stores nothing; the caller gives the daily bars.

Failure model (written before the code):
- A signal that knows its own fill: signals use NIFTY's close of day t, prices the fund's open of a later day.
- A rising market makes every purchase good: judged against random evenings of the same rise, held as long.
- A wrong opening print in a thin fund looks like a gain: an open 2% away from what the index says is replaced by that day's close.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import ranked_lists

LONG, SHORT, MOST, STOP, COST, THIN, DRAWS, SEED, HALF = 200, 5, 10, 0.08, 0.0015, 0.02, 10_000, 20270101, pd.Timestamp("2013-07-01")
LEVEL, BLOCKS = 0.01, (3, 6, 12)


def rsi(close: pd.Series, n: int = 2) -> pd.Series:
    """Wilder's RSI."""
    move = close.diff()
    up, down = (x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() for x in (move.clip(lower=0), -move.clip(upper=0)))
    return 100 - 100 / (1 + up / down.replace(0, np.nan)).fillna(np.inf)


def signals(index: pd.DataFrame) -> pd.DataFrame:
    """What is known on each evening."""
    c, span = index["Close"], index["High"] - index["Low"]
    fell = c.diff() < 0
    return pd.DataFrame({"rise": c > c.rolling(LONG).mean(), "rsi": rsi(c) < 10, "three": fell & fell.shift(1, fill_value=False) & fell.shift(2, fill_value=False),
                         "low": (c - index["Low"]) < 0.2 * span.where(span > 0), "above": c > c.rolling(SHORT).mean()})


def fills(index: pd.DataFrame, fund: pd.DataFrame) -> tuple[pd.Series, int]:
    """(the fund's price for an order of the evening before, by session; how many openings were replaced)."""
    both = fund.join(index[["Open", "Close"]].add_prefix("i"), how="left")
    told = both["Close"].shift(1) * both["iOpen"] / both["iClose"].shift(1)
    wrong = (both["Open"] / told - 1).abs() > THIN
    return both["Open"].where(~wrong, both["Close"]), int(wrong.sum())


def trades(index: pd.DataFrame, fund: pd.DataFrame, which=("rsi", "three", "low")) -> pd.DataFrame:
    """The rule's trades on the fund's sessions."""
    known = signals(index).reindex(fund.index, method="ffill", fill_value=False)
    dip = known[list(which)].any(axis=1) & known["rise"]
    price, _ = fills(index, fund)
    p, close, dip, above = price.to_numpy(), fund["Close"].to_numpy(), dip.to_numpy(), known["above"].to_numpy()
    out, held, wait = [], None, False
    for t in range(len(fund) - 1):
        if held is not None:
            stopped = close[t] <= (1 - STOP) * p[held]
            if stopped or above[t] or t - held + 1 >= MOST:
                out.append((held, t + 1, stopped))
                held, wait = None, stopped and not above[t]
            continue
        wait = wait and not above[t]
        if dip[t] and not wait:
            held = t + 1
    found = pd.DataFrame(out, columns=["in", "out", "stopped"]).astype({"in": int, "out": int, "stopped": bool})
    found["gain"] = p[found["out"]] / p[found["in"]] - 1
    found["day"] = fund.index[found["in"]]
    return found


def chance(index: pd.DataFrame, fund: pd.DataFrame, found: pd.DataFrame, draws: int = DRAWS) -> np.ndarray:
    """The mean gain of each set of random evenings of a rise, held as long as the real trades."""
    rise = signals(index)["rise"].reindex(fund.index, method="ffill", fill_value=False).to_numpy()
    price, span = fills(index, fund)[0].to_numpy(), (found["out"] - found["in"]).to_numpy()
    evenings = np.flatnonzero(rise)
    evenings = evenings[(evenings >= found["in"].min() - 1) & (evenings < found["in"].max())]
    rng, total = np.random.default_rng(SEED), np.zeros(draws)
    for n in span:
        at = rng.choice(evenings[evenings + 1 + n < len(fund)], draws) + 1
        total += price[at + n] / price[at] - 1
    return total / len(span)


def look(index: pd.DataFrame, fund: pd.DataFrame) -> dict[str, float | int | bool | str]:
    """The registered look: every figure the verdict needs, in % a trade or a month, and the verdict."""
    found = trades(index, fund)
    first = found["day"] < HALF
    if not first.any() or first.all():
        return {"trades": len(found), "verdict": "NOT SHOWN"}          # a half without a trade cannot meet the demands
    months = (found["gain"] - COST).groupby(found["day"].dt.to_period("M")).sum()
    months = months.reindex(pd.period_range(months.index[0], months.index[-1], freq="M"), fill_value=0.0)
    low = ranked_lists.interval(months.to_numpy(), BLOCKS, SEED, (1.0, 99.0))[0]
    random = chance(index, fund, found)
    mean = float(found["gain"].mean())
    halves = [(float(part["gain"].mean()), float(chance(index, fund, part).mean())) for part in (found[first], found[~first])]
    luck = float((random >= mean).mean())
    shown = luck <= LEVEL and low > 0 and all(own - COST > 0 and own > other for own, other in halves) and mean > 2 * COST
    return {"trades": len(found), "after cost %": round(100 * (mean - COST), 3), "random days, before cost %": round(100 * float(random.mean()), 3), "chance of luck": round(luck, 4), "lowest point, % a month": round(100 * low, 3),
            "halves after cost %": str([round(100 * (own - COST), 3) for own, _ in halves]), "won %": round(100 * float((found["gain"] > COST).mean()), 1), "verdict": "SHOWN" if shown else "NOT SHOWN"}

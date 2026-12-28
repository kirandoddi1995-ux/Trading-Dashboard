"""What the page "The program trades live" shows of `live_paper.py`'s pretend trades: how each trade stands, each model, and where the money of the account that changes itself is. Pure functions, no network.

Failure model (written before the code):
- An open trade without a price now is not counted as nothing won: it is left out of the sums and counted.
- The result of an open trade is what leaving now would give at the waiting orders, after all charges, not the last price.
- Nothing here sorts the models by result: the best of fourteen on one day is luck, and a ranking would hide it. They stand in the order of the rules, the coin last.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import live_paper as lp
import paper_models as pm
from paper_models_view import NAMES

LIVE_SQL = "SELECT model, trades, updated_at FROM quant_app.live_paper WHERE trade_date = %s"
NEWEST_SQL = "SELECT max(trade_date) FROM quant_app.live_paper"
WAYS = {"stop|all": "leaves at stop or target", "hold|all": "holds to 15:10", "stop|with": "leaves at stop or target, only with the market", "hold|with": "holds to 15:10, only with the market"}
WHY = {"stop": "stop", "target": "target", "15:10": "end of day"}


def _clock(minute: int) -> str:
    """Minutes after 9:15 as HH:MM."""
    return f"{(555 + minute) // 60:02d}:{(555 + minute) % 60:02d}"


def needed(trades: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[str]:
    """The stocks of the open trades."""
    return sorted({t["s"] for model in pm.MODELS for t in trades.get(model, ()) if "out" not in t})


def standing(trades: Mapping[str, Sequence[Mapping[str, Any]]], quotes: Mapping[str, Mapping[str, Any]]) -> pd.DataFrame:
    """One row a trade, the newest first. `result %` and `rupees` are after all charges; None for an open trade nobody would take now."""
    rows = []
    for model in pm.MODELS:
        for t in trades.get(model, ()):
            is_open = "out" not in t
            leave = lp.fill(quotes.get(t["s"]), t["shares"], t["side"] < 0) if is_open else t["exit"]
            pct = None if leave is None else lp.result(t, leave)
            rows.append({"in": _clock(t["in"]), "stock": t["s"], "model": NAMES[model][0], "way": "bought" if t["side"] > 0 else "sold first", "shares": t["shares"], "price in": t["entry"],
                         "price out or now": leave, "left": "open" if is_open else f"{_clock(t['out'])}, {WHY.get(t['why'], t['why'])}", "result %": pct, "rupees": None if pct is None else pct / 100.0 * t["entry"] * t["shares"], "_model": model, "_open": is_open})
    columns = ["in", "stock", "model", "way", "result %", "rupees", "left", "price in", "price out or now", "shares", "_model", "_open"]          # what matters stands first: a small screen cuts the right side off
    return pd.DataFrame(rows, columns=columns).sort_values(["in", "stock"], ascending=[False, True], kind="stable").reset_index(drop=True)


def models(rows: pd.DataFrame) -> pd.DataFrame:
    """One row a model, in the order of the rules, the coin last."""
    out = []
    for model in pm.MODELS:
        mine = rows[rows["_model"] == model]
        known = mine["result %"].astype(float).dropna()
        out.append({"model": NAMES[model][0], "trades": len(mine), "open": int(mine["_open"].astype(bool).sum()), "winning": int((known > 0).sum()), "average result %": float(known.mean()) if len(known) else None, "rupees": float(mine["rupees"].astype(float).sum()) if len(known) else None})
    return pd.DataFrame(out)


def words(rows: pd.DataFrame, when: str = "today") -> str:
    """The day in a line, `when` in words: without the coin's trades."""
    real = rows[rows["_model"] != "coin"]
    known = real["result %"].astype(float).dropna()
    if not len(real):
        return "No trade yet today. The first can come at 9:46." if when == "today" else f"No trade {when}."
    text = f"**{len(real)}** trades {when}, **{int(real['_open'].astype(bool).sum())}** of them open. **{int((known > 0).sum())}** stand or ended with a gain after costs, **{int((known <= 0).sum())}** with a loss."
    if len(known):
        text += f" The average trade: **{known.mean():+.2f}%**."
    coin = rows[rows["_model"] == "coin"]["result %"].astype(float).dropna()
    if len(coin):
        text += f" The coin toss: {coin.mean():+.2f}%."
    if missing := len(real) - len(known):
        text += f" {missing} open trades have no price now and are not counted."
    return text


def name_of(variant: str) -> str:
    """A variant in words."""
    if variant == "cash":
        return "Cash (at rest)"
    model, _, way = variant.partition("|")
    return f"{NAMES[model][0]}: {WAYS[way]}"


def money(share: Mapping[str, float], at_most: int = 12) -> pd.DataFrame:
    """Where the changing account's money is, the largest parts first; the others stand together in the last row, so that it adds up to all of it."""
    parts = sorted(share.items(), key=lambda x: (-x[1], x[0]))
    rows = [{"part": name_of(n), "share of the money %": 100.0 * w} for n, w in parts[:at_most]]
    if rest := parts[at_most:]:
        rows.append({"part": f"The other {len(rest)} parts together", "share of the money %": 100.0 * sum(w for _, w in rest)})
    return pd.DataFrame(rows)


def past_days(stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]]) -> pd.DataFrame:
    """One row a finished day, the newest first."""
    rows = []
    for day, members, stats in stored:
        found = {m["v"]: m for m in members}
        real = [m["result"] for v, m in found.items() if v.endswith("|stop|all") and not v.startswith("coin") and m["result"] is not None]
        rows.append({"day": day, "counts": "yes" if stats[0]["counts"] else "trial" if day < lp.START else "no, not whole", "trades": sum(m["trades"] for v, m in found.items() if v.endswith("|stop|all") and not v.startswith("coin")),
                     "average of the models %": float(np.mean(real)) if real else None, "coin toss %": found["coin|stop|all"]["result"], "changing account %": stats[0]["learner"]})
    return pd.DataFrame(rows).iloc[::-1].reset_index(drop=True) if rows else pd.DataFrame()


def tomorrow(stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]], day: dt.date) -> tuple[dict[str, float], int]:
    """(the account's split on `day`, how many counted days it has learnt from): only from finished days before it."""
    counted = [{m["v"]: m["result"] for m in members} for d, members, stats in stored if lp.START <= d < day and stats and stats[0].get("counts")]
    return lp.weights(counted), len(counted)

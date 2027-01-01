"""What the page "The program trades live" shows of `live_paper.py`'s pretend trades: how each trade stands, each model, and where the money of the account that changes itself is. Pure functions, no network.

Failure model (written before the code):
- An open trade without a price now is not counted as nothing won: it is left out of the sums and counted.
- The result of an open trade is what leaving now would give at the waiting orders, after all charges, not the last price.
- The observation in words is of one finished day. It says "earned" or "lost" that day, never "works" or "failed": that is judged once, after many days. A model with a few trades gets no word at all.
- Nothing here sorts the models by result: the best of fourteen on one day is luck, and a ranking would hide it. They stand in the order of the rules, the coin last.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import careful_model
import live_paper as lp
import paper_models as pm
from paper_models_view import NAMES

LIVE_SQL = "SELECT model, trades, updated_at FROM quant_app.live_paper WHERE trade_date = %s"
DAYS_SQL = "SELECT DISTINCT trade_date FROM quant_app.live_paper ORDER BY trade_date DESC"
WAYS = {"stop|all": "leaves at stop or target", "hold|all": "holds to 15:10", "stop|with": "leaves at stop or target, only with the market", "hold|with": "holds to 15:10, only with the market"}
HIDDEN = ["_model", "_open", "_with", "_why", "_held", "_price"]          # for the sums, not for the screen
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
                         "price out or now": leave, "left": "open" if is_open else f"{_clock(t['out'])}, {WHY.get(t['why'], t['why'])}", "result %": pct, "rupees": None if pct is None else pct / 100.0 * t["entry"] * t["shares"], "_model": model, "_open": is_open, "_with": t["with"], "_why": None if is_open else t["why"], "_held": lp.result(t, t["last"]) if "last" in t else None,
                         "_price": None if leave is None else (leave / t["entry"] - 1.0) * t["side"] * 100.0})
    columns = ["in", "stock", "model", "way", "result %", "rupees", "left", "price in", "price out or now", "shares", *HIDDEN]          # what matters stands first: a small screen cuts the right side off
    return pd.DataFrame(rows, columns=columns).sort_values(["in", "stock"], ascending=[False, True], kind="stable").reset_index(drop=True)


def careful(stored: Sequence[Mapping[str, Any]] | None, quotes: Mapping[str, Mapping[str, Any]]) -> tuple[pd.DataFrame, list[str], float]:
    """PREREG39's account: (one row a trade, the newest first; the stocks of its open trades; what the finished trades made in % of the account). It is no part of the thirteen models' figures."""
    trades = (stored[0].get("trades") or []) if stored else []
    rows = []
    for t in sorted(trades, key=lambda t: (-t["in"], t["s"])):
        is_open = "out" not in t
        leave = lp.fill(quotes.get(t["s"]), t["shares"], t["side"] < 0) if is_open else t["exit"]
        pct = None if leave is None else lp.result(t, leave)
        rows.append({"in": _clock(t["in"]), "stock": t["s"], "way": "bought" if t["side"] > 0 else "sold first", "result %": pct, "rupees": None if pct is None else pct / 100.0 * t["entry"] * t["shares"], "left": "open" if is_open else f"{_clock(t['out'])}, {WHY.get(t['why'], t['why'])}",
                     "price in": t["entry"], "stop": t["stop"], "shares": t["shares"]})
    made = sum(t["pct"] / 100.0 * t["entry"] * t["shares"] for t in trades if "out" in t) / careful_model.CAPITAL * 100.0
    return pd.DataFrame(rows), sorted({t["s"] for t in trades if "out" not in t}), made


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


def _mean(x: pd.Series) -> float | None:
    """The mean of enough known results, else None."""
    known = x.astype(float).dropna()
    return float(known.mean()) if len(known) >= pm.MIN_TRADES else None


def market_words(seen: Mapping[str, Any] | None) -> str:
    """How the market moved that day; nothing when it was not stored."""
    marks = (seen or {}).get("at") or []
    if not marks or marks[-1][0] != lp.OUT:
        return ""
    _, end, up, of = marks[-1]
    text = f"**The market:** the middle one of {of} stocks moved {end:+.2f}% from the open to 15:10. {up} stood higher than at the open, {of - up} did not."
    steps = [(b[1] - a[1], a[0], b[0]) for a, b in zip([[0, 0.0]] + marks[:-1], marks, strict=True)]
    move, begun, ended = max(steps, key=lambda x: abs(x[0]))
    if abs(move) >= 0.05:
        text += f" The largest move came from {_clock(begun)} to {_clock(ended)}: {move:+.2f}%."
    if seen.get("range"):          # type: ignore[union-attr]
        text += f" A usual stock went {seen['range']:.1f}% from its low to its high."          # type: ignore[index]
    return text


def observation(rows: pd.DataFrame, seen: Mapping[str, Any] | None = None) -> list[str]:
    """What the program saw on a finished day, one point each. Empty while a trade is open."""
    if rows.empty or rows["_open"].astype(bool).any():
        return []
    out = [said] if (said := market_words(seen)) else []
    results = {m: _mean(rows[rows["_model"] == m]["result %"]) for m in pm.MODELS}
    coin, said_of = results.pop("coin"), lambda some: ", ".join(f"{NAMES[m][0]} ({results[m]:+.2f}%)" for m in some)
    judged = [m for m, r in results.items() if r is not None]
    earned, lost, few = [m for m in judged if results[m] > 0], [m for m in judged if results[m] <= 0], [m for m in results if results[m] is None]          # type: ignore[operator]
    if judged:
        out.append(f"**Earned that day, after costs:** {said_of(earned)}." if earned else "**Earned that day, after costs:** no model with enough trades.")
    if lost:
        out.append(f"**Lost that day:** {said_of(lost)}.")
    if coin is not None and judged:
        better = sum(results[m] > coin for m in judged)          # type: ignore[operator]
        out.append(f"**Against luck:** the coin toss made {coin:+.2f}% a trade. {better} of {len(judged)} models did better than it.")
    if few:
        out.append(f"**Too few trades to say anything** (under {pm.MIN_TRADES}): {', '.join(NAMES[m][0] for m in few)}.")
    real = rows[rows["_model"] != "coin"]
    if (n := len(real)) < pm.MIN_TRADES:
        return out
    price, net = _mean(real["_price"]), _mean(real["result %"])
    if price is not None and net is not None:
        text = f"**Price and costs:** the prices alone gave {price:+.2f}% a trade, the costs took {price - net:.2f}%."
        if eaten := int(((real["_price"].astype(float) > 0) & (real["result %"].astype(float) <= 0)).sum()):
            text += f" {eaten} {'trade was' if eaten == 1 else 'trades were'} up on the price and lost through the costs."
        out.append(text)
    different = len(real.drop_duplicates(["in", "stock", "way"]))
    if different < n:
        out.append(f"**The same trade twice:** the {n} trades are {different} different ones; the others were chosen by more than one model in the same minute. Each model has an account of its own, so both count.")
    told: list[pd.Series] = []
    for title, one, other, a, b in (("Buying or selling first", real["way"] == "bought", real["way"] == "sold first", "purchases", "sales"),
                                    ("With or against the market", real["_with"].astype(bool), ~real["_with"].astype(bool), "trades in the market's direction", "the others")):
        left, right = _mean(real[one]["result %"]), _mean(real[other]["result %"])
        if left is not None and right is not None and not any(one.rename(None).equals(x) for x in told):          # on a day that is up from first to last, all purchases go with the market: said once
            told.append(one.rename(None))
            out.append(f"**{title}:** {a} made {left:+.2f}% each ({int(one.sum())}), {b} {right:+.2f}% ({int(other.sum())}).")
    ends = real["_why"].value_counts()
    text = f"**How they ended:** {int(ends.get('stop', 0))} of {n} at the stop, {int(ends.get('target', 0))} at the target, {int(ends.get('15:10', 0))} at the end of the day."
    both = real[real["_held"].astype(float).notna()]          # the same trades on both sides
    now, held = _mean(both["result %"]), _mean(both["_held"])
    if now is not None and held is not None:
        text += f" {'All' if len(both) == n else 'The'} {len(both)}{'' if len(both) == n else ' whose price at 15:10 is known'} made {now:+.2f}% each; held to 15:10 without stop and target they would have made {held:+.2f}%."
    return [*out, text]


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


def counted(day: dt.date, stats: Mapping[str, Any] | None) -> tuple[bool, str]:
    """(whether a finished day counts, that in a sentence with the reason); an empty sentence for the trial day and for a day that is not stored yet."""
    if not stats or day < lp.START:
        return False, ""
    if stats.get("counts"):
        return True, "This day counts."
    why, stocks = [], stats.get("stocks") or 0
    if stats["usable"] <= lp.COUNTS * stocks:          # stored rounded: the very edge is named too
        why.append(f"on average only {stats['usable']:.0f} of the {stocks} stocks could be followed ({lp.COUNTS:.0%} are needed)")
    if stats["candles"] < lp.WHOLE * (pm.UNTIL - pm.FROM + 1):
        why.append(f"the program looked at only {stats['candles']} of {pm.UNTIL - pm.FROM + 1} five-minute candles")
    if stats["left_open"] > lp.LEFT * stats["trades"]:
        why.append(f"{stats['left_open']} trades found nobody to buy or sell at the end")
    return False, f"This day does not count for the test: {' and '.join(why) or 'it was not whole'}. The trades below are shown as they were."


def past_days(stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]]) -> pd.DataFrame:
    """One row a finished day, the newest first."""
    rows = []
    for day, members, stats in stored:
        found = {m["v"]: m for m in members}
        real = [m["result"] for v, m in found.items() if v.endswith("|stop|all") and not v.startswith("coin") and m["result"] is not None]
        rows.append({"day": day, "counts": "yes" if stats[0]["counts"] else "trial" if day < lp.START else "no, not whole", "trades": sum(m["trades"] for v, m in found.items() if v.endswith("|stop|all") and not v.startswith("coin")),
                     "average of the models %": float(np.mean(real)) if real else None, "coin toss %": found["coin|stop|all"]["result"], "changing account %": stats[0]["learner"], "middle stock %": next((x[1] for x in (stats[0].get("market") or {}).get("at", []) if x[0] == lp.OUT), None)})
    return pd.DataFrame(rows).iloc[::-1].reset_index(drop=True) if rows else pd.DataFrame()


def tomorrow(stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Sequence[Mapping[str, Any]]]], day: dt.date) -> tuple[dict[str, float], int]:
    """(the account's split on `day`, how many counted days it has learnt from): only from finished days before it."""
    counted = [{m["v"]: m["result"] for m in members} for d, members, stats in stored if lp.START <= d < day and stats and stats[0].get("counts")]
    return lp.weights(counted), len(counted)

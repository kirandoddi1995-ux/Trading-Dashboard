"""One planned trade played many times on the stock's own past days: how often the stop came first, how often the target, and what was left after costs.

It describes how this stop and this target would have ended on days like the past ones. It is not a forecast and is used by no list, score or order: whether the stop or the target really comes first has not been tested (PREREG25 tested only how often one price is touched within a week).

Failure model (written before the code):
- A stock that rose for two years makes every purchase look good: the average move is taken out, so a price is as likely to gain as to lose in rupees. Then every plan loses about its costs on average, and the page says why.
- A day on which both prices were reached does not say which came first: it counts as the stop, and the share of such days is shown.
- A stop does not hold overnight: a day that opens beyond it ends the trade at that open. The same for the target.
- One wild day is followed by others: the days are drawn in short runs, not one by one.
- A same-day trade has no night: each past day begins at its open, and it lasts one session.
- Costs jump at some prices (the smallest price step is larger from ₹250 on): each ending is charged at its own price.
- A split inside the history would be a crash that never was: the caller gives bars cleaned by `one_company.usable_bars`.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

import risk_more

TIMES, RUN, LAST, LEAST, SEED = 10_000, 5, 500, 250, 0          # replays; sessions drawn in one piece; the newest sessions used; the fewest that will do
FAR = 0.2          # an entry so far from the last close belongs to another stock
COLUMNS = ("Open", "High", "Low", "Close")


def moves(bars: pd.DataFrame, same_day: bool) -> np.ndarray:
    """One row a past session: open, high, low and close as log moves from the close before (from its own open for a same-day trade), the average gain taken out. ValueError in plain words with too short a history."""
    found = np.log(bars[list(COLUMNS)].to_numpy(dtype=float))
    found = found - found[:, :1] if same_day else found[1:] - found[:-1, 3:]
    found = found[np.isfinite(found).all(axis=1)][-LAST:]
    if len(found) < LEAST:
        raise ValueError(f"Only {len(found)} past sessions can be used, {LEAST} are needed")
    fair = found - np.log(np.exp(found[:, 3]).mean())
    if same_day:
        fair[:, 0] = 0.0
    return fair


def play(past: np.ndarray, entry: float, stop: float, target: float, sessions: int, times: int = TIMES) -> dict[str, np.ndarray]:
    """{"leave": the price each replay ends at, "how": -1 stop, 1 target, 0 time was up, "gap": it opened beyond the stop, "both": stop and target on the same day}. Entered at a close (or at the open for same-day moves); bought when the stop is below the entry."""
    if not min(stop, target) < entry < max(stop, target) or min(stop, target) <= 0 or sessions < 1:
        raise ValueError("The entry must lie between the stop and the target")
    rng, run = np.random.default_rng(SEED), min(RUN, sessions)
    starts = rng.integers(0, len(past) - run + 1, size=(times, -(-sessions // run)))
    days = past[(starts[:, :, None] + np.arange(run)).reshape(times, -1)[:, :sessions]]
    ends = np.cumsum(days[:, :, 3], axis=1)
    begun = np.concatenate([np.zeros((times, 1)), ends[:, :-1]], axis=1)
    opens, highs, lows = (entry * np.exp(begun + days[:, :, k]) for k in range(3))
    bought = stop < entry
    worst, best = (lows, highs) if bought else (highs, lows)
    beyond = (lambda price, level: price <= level) if bought else (lambda price, level: price >= level)
    past_it = (lambda price, level: price >= level) if bought else (lambda price, level: price <= level)
    gap, jump, hit, won = beyond(opens, stop), past_it(opens, target), beyond(worst, stop), past_it(best, target)
    how = np.select([gap, jump, hit, won], [-1, 1, -1, 1], 0)
    price = np.select([gap | jump, hit, won], [opens, stop, target], entry * np.exp(ends))
    at = np.where((how != 0).any(axis=1), (how != 0).argmax(axis=1), sessions - 1)
    row = np.arange(times)
    return {"leave": price[row, at], "how": how[row, at], "gap": gap[row, at], "both": (hit & won & ~gap & ~jump)[row, at]}


def told(played: dict[str, np.ndarray], entry: float, bought: bool, units: int, cost: Callable[[float], float]) -> dict[str, Any]:
    """The replays in figures. `cost`: rupees for one unit when the trade ends at a price. Shares are 0 to 1; "win", "loss", "each", "bad" (the worst 1 in 100) are rupees after costs; "needed": the share of wins at which these wins and losses come out even."""
    leave = played["leave"]
    at, which = np.unique(np.round(leave, 2), return_inverse=True)
    after = ((leave - entry) * (1 if bought else -1) - np.array([cost(float(p)) for p in at])[which]) * units
    won = after > 0
    win, loss = float(after[won].mean()) if won.any() else 0.0, float(after[~won].mean()) if not won.all() else 0.0
    lost = float(1 - won.mean())
    return {"times": len(leave), "stop": float((played["how"] < 0).mean()), "target": float((played["how"] > 0).mean()), "time": float((played["how"] == 0).mean()), "gap": float(played["gap"].mean()), "both": float(played["both"].mean()),
            "won": 1 - lost, "win": win, "loss": loss, "each": float(after.mean()), "bad": float(np.quantile(after, 0.01)), "needed": -loss / (win - loss) if win > loss else None, "row": risk_more.usual_streak(lost, 100) if 0 < lost < 1 else None}


def show(st: Any, found: dict[str, Any], sessions: int, same_day: bool) -> None:
    """The figures on the page."""
    in_100 = lambda share: "under 1" if 0 < share < 0.005 else f"{share * 100:.0f}"
    a, b, c = st.columns(3)
    a.metric("Stop first", f"{in_100(found['stop'])} of 100")
    b.metric("Target first", f"{in_100(found['target'])} of 100")
    c.metric("Time was up", f"{in_100(found['time'])} of 100", "out at the close" if same_day else f"out after {sessions} session{'s' * (sessions > 1)}", delta_color="off", delta_arrow="off")
    d, e, f = st.columns(3)
    d.metric("A win, on average", f"₹{found['win']:,.0f}", "after costs", delta_color="off", delta_arrow="off")
    e.metric("A loss, on average", f"₹{-found['loss']:,.0f}", "after costs", delta_color="off", delta_arrow="off")
    f.metric("Worst 1 in 100 loses", f"₹{max(0.0, -found['bad']):,.0f}", "or more", delta_color="off", delta_arrow="off")
    text = f"It ended with a gain in **{in_100(found['won'])} of 100** replays."
    if found["needed"] is not None:
        text += f" With wins and losses of this size it must win **{found['needed'] * 100:.0f} of 100** to come out even."
    if found["row"]:
        text += f" If you took it 100 times, **{found['row']} losses in a row** would be normal."
    st.markdown(text)
    if found["gap"] > 0:
        st.markdown(f"In {in_100(found['gap'])} of 100 the stock opened **beyond your stop**, so the loss was larger than planned.")
    st.caption(f"{found['times']:,} replays on this stock's own last sessions (up to {LAST}), in mixed order. Its rise or fall over that time is taken out, so nearly every plan loses about its costs here (₹{-found['each']:,.0f} a trade). "
               "Stop and target only change how a trade ends. To earn, you must be right about the direction more often than chance, and no rule in this app has shown that."
               + (f" In {in_100(found['both'])} of 100 both prices were reached on the same day: counted as the stop." if found["both"] > 0 else "")
               + " It describes past days and is not a tested forecast. News that is still to come is not in it.")

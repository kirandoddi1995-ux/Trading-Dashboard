"""The owner's own practice trades with pretend money, at real prices: what one gets for an order now, what a trade has earned after costs, and what is left at the end of a contract. No order is ever sent.

Failure model (written before the code):
- A practice price that nobody would give: a purchase takes what the sellers in the order book ask, a sale what the buyers bid, level by level; without a live book nothing is done. The last price is never used.
- More units than the five visible levels hold: the last visible price for the rest, and it is said, since the real one would be worse.
- Outside the session there is no price to trade at: refused in words.
- A result without costs looks better than it is: every figure is after taxes, charges and broker (`trade_cost`), as if left now.
- A contract that ends while the trade is open: a future ends at the last close of what is behind it, an option at what it is then worth. Until that close is known the trade says "ended, waiting for the closing price".
- Few trades say nothing: under ENOUGH ended trades the page says that luck decides.
- A stop or a target on the wrong side of the price would end the trade at once: it is refused, and nothing is begun.
- Pretend money beyond the owner's real capital: it is said, because then the practice is no practice for his account.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import trade_cost as costs

ENOUGH = 30
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OPTION = next(kind for kind in costs.KINDS if kind.startswith("Option"))
DELIVERY, SAME_DAY = tuple(costs.KINDS)[:2]
CLOSED = "The market is closed: a practice trade is made at the prices of the order book, on trading days from 9:15 to 15:30."


def fill(quote: Mapping[str, Any], units: int, buying: bool) -> tuple[float, bool]:
    """(the average price for `units` now, whether the visible orders were enough). ValueError in plain words without a side."""
    try:
        levels = [(float(x["price"]), float(x["quantity"])) for x in quote["depth"]["sell" if buying else "buy"]]
    except (KeyError, TypeError, ValueError):
        raise ValueError("The order book could not be read") from None
    levels = sorted((x for x in levels if x[0] > 0 and x[1] > 0), reverse=not buying)
    if not levels or units <= 0:
        raise ValueError(f"Nobody {'sells' if buying else 'buys'} this now")
    price, found = costs._fill(levels, units)
    rest = units - found
    return (price * found + levels[-1][0] * rest) / units, rest <= 0


def kind_of_cost(trade: Mapping[str, Any], day: dt.date) -> str:
    """The charges of a trade that is left on `day`: shares left the same day are taxed as a day trade."""
    if trade["kind"] == "share":
        return SAME_DAY if trade["entered_at"].astimezone(IST).date() == day else DELIVERY
    return "Futures" if trade["kind"] == "future" else OPTION


def result(trade: Mapping[str, Any], leave: float, day: dt.date) -> dict[str, float]:
    """{"before", "costs", "after"} in rupees when it is left at `leave`. An option that ends worthless is counted as sold for the smallest price step."""
    entry, units = float(trade["entry"]), int(trade["units"])
    before = (leave - entry) * units * (1 if trade["bought_first"] else -1)
    kind = kind_of_cost(trade, day)
    bought, sold = (entry, leave) if trade["bought_first"] else (leave, entry)
    parts = costs.round_trip(kind, bought, max(sold, costs.step(sold, option=True)), units, 0.0)
    paid = parts["all"] - parts["slippage"]          # the order book's prices hold it already
    return {"before": before, "costs": paid, "after": before - paid}


def worth_at_the_end(trade: Mapping[str, Any], close: float) -> float:
    """What a contract is settled at when what is behind it closes at `close` on the last day."""
    if trade["kind"] == "future":
        return close
    away = close - float(trade["strike"])
    return max(0.0, away if trade["is_call"] else -away)


def ended(trade: Mapping[str, Any], now: dt.datetime) -> bool:
    """Has the contract had its last session?"""
    if trade["expiry"] is None:
        return False
    local = now.astimezone(IST)
    return local.date() > trade["expiry"] or (local.date() == trade["expiry"] and local.time() >= dt.time(15, 30))


def tied_up(trades: Sequence[Mapping[str, Any]]) -> float:
    """The pretend money in open shares and options; the margin of futures is not in it."""
    return sum(float(t["entry"]) * int(t["units"]) for t in trades if t["left_at"] is None and t["kind"] != "future")


def summary(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Of the ended trades: how many, how many won after costs, the sum, the average win and loss, the costs."""
    results = [result(t, float(t["leave"]), t["left_at"].astimezone(IST).date()) for t in trades if t["left_at"] is not None]
    won, lost = [r["after"] for r in results if r["after"] > 0], [r["after"] for r in results if r["after"] <= 0]
    return {"trades": len(results), "won": len(won), "after": sum(r["after"] for r in results), "costs": sum(r["costs"] for r in results),
            "win": sum(won) / len(won) if won else None, "loss": sum(lost) / len(lost) if lost else None}


def plan(price: float, buying: bool, stop: float, target: float) -> dict[str, float | None]:
    """{"stop", "target"} as stored, None for an empty field (0). ValueError in plain words when one is on the wrong side of the price."""
    for level, name, below in ((stop, "stop", buying), (target, "target", not buying)):
        if level and (level >= price if below else level <= price):
            raise ValueError(f"Your {name} of ₹{level:,.2f} must be {'below' if below else 'above'} the price you get now, ₹{price:,.2f}")
    return {"stop": round(stop, 4) or None, "target": round(target, 4) or None}


def rupees(amount: float) -> str:
    """+₹1,250 or -₹48."""
    return f"{'-' if round(amount) < 0 else '+'}₹{abs(round(amount)):,}"


def in_words(found: Mapping[str, Any]) -> str:
    """The summary as a sentence, with a word on luck."""
    if not found["trades"]:
        return "No practice trade has ended yet."
    text = f"**{found['trades']}** ended, **{found['won']}** of them with a gain. All together **{rupees(found['after'])}** after ₹{found['costs']:,.0f} of costs."
    if found["win"] is not None and found["loss"] is not None:
        text += f" The average gain is ₹{found['win']:,.0f}, the average loss ₹{-found['loss']:,.0f}."
    return text + (f" Fewer than {ENOUGH} trades: that is still mostly luck." if found["trades"] < ENOUGH else "")


def told(st: Any, *keys: str) -> None:
    """Say what the last press did. The pages say it first of all: the box itself may not be drawn when the prices fail just then."""
    for key in keys:
        for kind, words in st.session_state.pop(f"{key}_said", ()):
            getattr(st, kind)(words)


def offer(st: Any, *, choices: Mapping[str, Mapping[str, Any]], fetch: Any, book: Any, owner: Any, now: dt.datetime, open_now: bool, capital: float, key: str, expanded: bool = False, risk_pct: float = 0.0) -> None:
    """A box to begin one. `choices`: {name on the page: the trade's fields, with "lot"}; `fetch`: {name: key} -> `intraday_view.fetch` answer; `owner`: gives the owner's id."""
    told(st, key)
    with st.expander("Practise with pretend money", expanded=expanded):
        st.caption("At the prices of the order book now, with all costs. No order is sent. Your practice trades stand on the page My practice trades.")
        if not choices:
            st.info("Nothing can be chosen here now.")
            return

        def forget() -> None:
            """A stop belongs to one trade: not to the next, and not to another share."""
            for field in ("stop", "target"):
                st.session_state.pop(f"{key}_{field}", None)

        name = st.selectbox("What", list(choices), key=f"{key}_what", on_change=forget)
        one = choices[name]
        side = st.radio("I think it will", ["rise (buy)", "fall (sell first)"], horizontal=True, key=f"{key}_side") if one["kind"] == "future" else "rise (buy)"
        lots = int(st.number_input("Lots" if one["lot"] > 1 else "Shares", min_value=1, max_value=100_000, value=1, step=1, key=f"{key}_lots"))
        units, buying = lots * one["lot"], side.startswith("rise")
        if one["lot"] > 1:
            st.caption(f"{lots} x {one['lot']} = {units} units.")
        a, b = st.columns(2)
        stop = float(a.number_input("My stop: I leave with a loss at (₹)", min_value=0.0, value=0.0, step=1.0, key=f"{key}_stop", help="The price of what you trade (for an option its own price), not of the stock behind it. 0: none."))
        target = float(b.number_input("My target: I leave with a gain at (₹)", min_value=0.0, value=0.0, step=1.0, key=f"{key}_target", help="0: none."))
        st.caption("Write the stop before you begin: it cannot be changed later, and the page My practice trades tells you whether you kept to it. Nothing is sold by itself.")
        if not open_now:
            st.info(CLOSED)
            return
        if not st.button("Begin this practice trade", key=f"{key}_go"):
            return
        answer = fetch({name: one["instrument_key"]})
        try:
            if "error" in answer:
                raise ValueError(f"The price could not be read ({answer['error']})")
            price, enough = fill(answer["quotes"].get(name, {}), units, buying)
            price = round(price, 4)
            meant = plan(price, buying, stop, target)
        except ValueError as exc:
            st.warning(f"{exc}.")
            return
        fields = {k: one.get(k) for k in ("kind", "label", "instrument_key", "behind_key", "expiry", "strike", "is_call")}
        try:
            book.begin_practice(owner(), **fields, bought_first=buying, units=units, entry=price, **meant)
        except Exception as exc:
            st.error(f"It could not be kept ({type(exc).__name__}).")
            return
        said = [("success", f"{'Bought' if buying else 'Sold'} {units} {one['label']} at ₹{price:,.2f} with pretend money." + ("" if enough else " The visible orders were fewer than that: a real order would get a worse price."))]
        if one["kind"] != "future" and price * units > capital > 0:
            said.append(("warning", f"That is ₹{price * units:,.0f}, more than your real ₹{capital:,.0f}: with your own account you could not do it."))
        if meant["stop"]:
            loss = -result({**fields, "bought_first": buying, "units": units, "entry": price, "entered_at": now}, meant["stop"], now.astimezone(IST).date())["after"]
            limit = capital * risk_pct / 100.0
            said.append(("warning" if 0 < limit < loss else "info", f"If your stop is reached you lose about ₹{loss:,.0f} with the costs" + (f", more than your limit of ₹{limit:,.0f} a trade." if 0 < limit < loss else ".")))
        forget()
        st.session_state[f"{key}_said"] = said          # shown after the page is drawn anew: the list of open trades was read before this one was begun
        st.rerun()

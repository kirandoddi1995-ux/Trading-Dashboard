"""What one lot of an option costs, beside the owner's money: the strikes around the price, what is paid, how far the price must go by the expiry before anything is earned. Facts of this moment: no strike is recommended.

Failure model (written before the code):
- A strike without a seller now (no ask, or an old last price only): "no seller now", never the last price dressed up as what one pays.
- The lot size is not known: only prices a share are shown, and no sum of money.
- A buyer reads "fits" as "good to buy": the text says that the whole amount is lost when the price does not get there.
- Selling an option looks like the same table with the sign turned: it is not (no limit to the loss), so only buying is shown.
- The chain came without a price of the stock behind it: nothing is shown, since every distance would be wrong.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import trade_cost

AROUND = 6          # strikes each side of the price
SIDES = {"Calls: gain when it rises": "call_options", "Puts: gain when it falls": "put_options"}
OPTION = next(kind for kind in trade_cost.KINDS if "option" in kind.lower())
COLUMNS = ["strike", "price a share", "one lot costs, ₹", "comes out even at", "must move, %", "with my money"]


def _number(value: Any) -> float | None:
    """A positive figure, or None."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) and out > 0 else None


def _ask(row: Mapping[str, Any], side: str) -> float | None:
    """What a buyer pays now; None without a seller."""
    data = (row.get(side) or {}).get("market_data") or {}
    return _number(data.get("ask_price")) if _number(data.get("ask_qty")) else None


def words(cost: float, capital: float, limit: float) -> str:
    """The most a buyer can lose, against the owner's money and limit."""
    if cost > capital:
        return "more than my money"
    if limit <= 0:
        return "no loss limit is set"
    return "within my limit" if cost <= limit else f"can lose {cost / limit:.0f} times my limit" if cost / limit >= 1.5 else "a little over my limit"


def near(chain: Sequence[Mapping[str, Any]], price: float) -> list[Mapping[str, Any]]:
    """The strikes around the price, the lowest first."""
    rows = sorted((r for r in chain if _number(r.get("strike_price"))), key=lambda r: float(r["strike_price"]))
    if not rows:
        return []
    middle = min(range(len(rows)), key=lambda n: abs(float(rows[n]["strike_price"]) - price))
    return rows[max(0, middle - AROUND):middle + AROUND + 1]


def table(chain: Sequence[Mapping[str, Any]], side: str, price: float, lot: int | None, capital: float, limit: float) -> pd.DataFrame:
    """One row a strike for a buyer of one lot who holds it to the expiry; the charges of buying and of the expiry are in the sum and in the point where it comes out even."""
    out = []
    for row in near(chain, price):
        strike, ask = float(row["strike_price"]), _ask(row, side)
        if ask is None:
            out.append([strike, None, None, None, None, "no seller now"])
            continue
        fees = trade_cost.per_unit(OPTION, "long", ask, ask, lot, 0.0) if lot else 0.0          # a round trip at this price: the charges hardly change with the price of leaving
        even = strike + (ask + fees) * (1.0 if side == "call_options" else -1.0)
        cost = lot * (ask + fees) if lot else None
        out.append([strike, ask, cost, even, (even / price - 1.0) * 100.0, words(cost, capital, limit) if cost else "shares in a lot not known"])
    return pd.DataFrame(out, columns=COLUMNS)


def expected(chain: Sequence[Mapping[str, Any]], price: float) -> float | None:
    """The call and the put at the nearest strike together, in % of the price: about the move, either way, that buyers pay for until the expiry."""
    rows = near(chain, price)
    if not rows:
        return None
    row = min(rows, key=lambda r: abs(float(r["strike_price"]) - price))
    call, put = _ask(row, "call_options"), _ask(row, "put_options")
    return None if call is None or put is None else (call + put) / price * 100.0


def show(st: Any, chain: Sequence[Mapping[str, Any]], name: str, price: float, lot: int | None, expiry: str, today: dt.date, capital: float, risk_pct: float, shares: bool, behind: str = "", practise: Any = None) -> None:
    """This part of the page. `behind`: the key of the stock or index; `practise`: draws the box for a pretend trade from {name: its fields}."""
    st.markdown("### What one lot costs")
    side = SIDES[st.radio("Look at", list(SIDES), horizontal=True, key="opt_lot_side", label_visibility="collapsed") or next(iter(SIDES))]
    limit = capital * risk_pct / 100.0
    rows = table(chain, side, price, lot, capital, limit)
    if rows["price a share"].notna().sum() == 0:
        st.info("No option near the price has a seller now.")
        return
    days = (dt.date.fromisoformat(str(expiry)[:10]) - today).days
    left = "today" if days <= 0 else "tomorrow" if days == 1 else f"in {days} days"
    move = expected(chain, price)
    fit = int((rows["with my money"] == "within my limit").sum())
    st.markdown(f"{name} is at **₹{price:,.2f}**" + (f", one lot is **{lot}** shares" if lot else "") + f"; these options end **{left}**."
                + (f" Buyers pay for a move of about **{move:.1f}%** either way until then." if move else "")
                + (f" Of the {len(rows)} strikes below, **{fit}** can lose no more than your limit of ₹{limit:,.0f} a trade." if lot and limit > 0 else ""))
    st.dataframe(rows.astype(dict.fromkeys(COLUMNS[:5], float)).round({"one lot costs, ₹": 0, "comes out even at": 2}), hide_index=True, width="stretch", column_config={c: st.column_config.NumberColumn(format="%+.2f" if c == "must move, %" else "localized") for c in COLUMNS[:5]})
    st.caption("For someone who buys one lot now and holds it to the end, " + ("with the charges in" if lot else "without the charges, since the shares in a lot are not known") + ". If the price does not get past the strike by then, the whole amount is lost; it can lose most of it much earlier, since an option is worth a little less every day. "
               "'Must move' is counted from the price now. No strike is recommended, and no rule here that picks options has passed a test. Selling options is not shown: that loss has no such limit."
               + (" Stock options that end in the money are settled in real shares: whoever does not want them sells before the last day." if shares else ""))
    if practise is not None and lot:
        call, end = side == "call_options", dt.date.fromisoformat(str(expiry)[:10])
        practise({f"{name} {float(r['strike_price']):g} {'call' if call else 'put'}": {"kind": "option", "label": f"{name} {float(r['strike_price']):g} {'call' if call else 'put'} {end:%d %b %Y}", "instrument_key": r[side]["instrument_key"], "lot": int(lot),
                                                                                      "behind_key": behind, "expiry": end, "strike": float(r["strike_price"]), "is_call": call}
                  for r in near(chain, price) if (r.get(side) or {}).get("instrument_key")})

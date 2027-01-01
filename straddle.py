"""The price of a straddle through the day: the call and the put at the strike nearest to the price, added minute by minute. It shows whether buyers pay more or less for movement than in the morning. Facts only: no advice to buy or sell one.

Failure model (written before the code):
- An option does not trade every minute: its last price is carried on for at most STALE minutes, after that the sum is blank, never half a straddle.
- The strike nearest to the price now was not the nearest in the morning: the strike stays the same for the whole line, and the page says which it is.
- A falling line is read as "sell it, easy money": the words say that a seller's loss has no limit.
- The minutes of NIFTY, and of its options, since 2025 are sealed for a later study: the page asks this part for stock options only.
- Reading two contracts on every change of the page: they are read only after the button, and kept a minute.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

STALE = 5


def nearest(chain: Sequence[Mapping[str, Any]], price: float) -> tuple[float, str, str] | None:
    """(strike, key of its call, key of its put) nearest to the price, or None."""
    whole = [(float(r["strike_price"]), str(r["call_options"]["instrument_key"]), str(r["put_options"]["instrument_key"])) for r in chain
             if r.get("strike_price") and all((r.get(side) or {}).get("instrument_key") for side in ("call_options", "put_options"))]
    return min(whole, key=lambda r: (abs(r[0] - price), r[0]), default=None)


def together(call: pd.DataFrame, put: pd.DataFrame) -> pd.DataFrame:
    """call, put and straddle at each minute at which both have a price not older than STALE minutes."""
    if call.empty or put.empty:
        return pd.DataFrame(columns=["call", "put", "straddle"])
    minutes = pd.date_range(min(call.index[0], put.index[0]), max(call.index[-1], put.index[-1]), freq="min")
    out = pd.DataFrame({name: bars["Close"].reindex(minutes).ffill(limit=STALE) for name, bars in (("call", call), ("put", put))})
    out["straddle"] = out["call"] + out["put"]
    return out.dropna()


def words(found: pd.DataFrame, strike: float, price: float) -> str:
    """Where it began, where it is, and what move that pays for."""
    first, last = float(found["straddle"].iloc[0]), float(found["straddle"].iloc[-1])
    return (f"The {strike:g} call and put together cost **₹{last:,.2f}** at {found.index[-1]:%H:%M}, and ₹{first:,.2f} at {found.index[0]:%H:%M}: **{(last / first - 1) * 100:+.1f}%**. "
            f"Whoever buys both now and holds them needs a close beyond {strike - last:,.2f} or {strike + last:,.2f} on the last day ({last / price * 100:.1f}% of the price), before charges.")


def show(st: Any, chain: Sequence[Mapping[str, Any]], name: str, price: float, expiry: str, day: dt.date, minutes: Callable[[str], pd.DataFrame]) -> None:
    """This part of the page. `minutes`: the minute bars of one contract on `day`; it may raise."""
    import altair as alt

    import scan_guard as guard
    with st.expander("The straddle through the day (call and put together)"):
        found = nearest(chain, price)
        if found is None:
            st.info("No strike has both a call and a put.")
            return
        state = st.session_state
        if st.button(f"Show it for strike {found[0]:g}", key="straddle_go"):
            state["straddle_of"] = (name, str(expiry), found)
        if (state.get("straddle_of") or ())[:2] != (name, str(expiry)):          # another stock or month is open
            return
        found = state["straddle_of"][2]          # the strike that was asked for, also when the price has moved on
        try:
            line = together(minutes(found[1]), minutes(found[2]))
        except guard.ScanWindowOpen:
            st.info(guard.SAID)
            return
        except Exception as exc:
            st.warning(f"The minutes of these two options could not be read ({guard.reason(exc)}).")
            return
        if line.empty:
            st.info(f"The two options did not both trade on {day:%d %B}.")
            return
        st.markdown(words(line, found[0], price))
        long = line.rename_axis("time").reset_index().melt("time", var_name="line", value_name="price")
        st.altair_chart(alt.Chart(long).mark_line().encode(x=alt.X("time:T", title=None, axis=alt.Axis(format="%H:%M")), y=alt.Y("price:Q", title="₹ a share", scale=alt.Scale(zero=False)),
                                                           color=alt.Color("line:N", title=None, sort=["straddle", "call", "put"], legend=alt.Legend(orient="bottom")), tooltip=[alt.Tooltip("time:T", format="%H:%M"), "line:N", alt.Tooltip("price:Q", format=",.2f")]), width="stretch")
        st.caption(f"Last traded prices of {day:%d %B}, always the same strike. It falls when the day is calm and a little every day by itself; it rises when the price runs or buyers fear a move. Selling it looks easy on calm days, but that loss has no limit.")

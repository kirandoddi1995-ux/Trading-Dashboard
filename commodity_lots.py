"""What one lot of each commodity future is worth and what a move of 1% in it costs or earns, the smallest first, beside the owner's loss limit. Facts only: no commodity is recommended.

Failure model (written before the code):
- The price on the screen is not the price of the lot: gold is quoted for 10 grams and traded by the kilo, crude oil by the barrel and traded by 100. `A_RUPEE` holds what one rupee on the screen is worth for one lot; a commodity that is not in it is named as not known, never multiplied by a guess.
- The exchange changes a lot: the table would be wrong. The page says from which day the figures are and to look at the contract before an order.
- A contract nobody trades shows an old price: only quotes with a trade of the last days count.
- The margin is set by the exchange every day and is in no file here: the page says so and does not estimate it.
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping
from typing import Any

import pandas as pd

import commodity_view

CHECKED = dt.date(2026, 12, 28)          # each one worked out from a broker's margin, rate and price of that day (margin / rate / price), except those of FROM_LISTS
A_RUPEE = {"GOLD": 100, "GOLDM": 10, "GOLDTEN": 1, "GOLDPETAL": 1, "SILVERM": 5, "SILVER100": 10, "CRUDEOIL": 100, "NATURALGAS": 1250, "NATGASMINI": 250, "ZINCMINI": 1000, "LEADMINI": 1000, "ALUMINI": 1000,
           "STEELREBAR": 5, "MCXBULLDEX": 15, "COTTONOIL": 500, "SUNOIL": 500, "ELECDMBL": 50}
FROM_LISTS = {"GOLDGUINEA": 1, "SILVER": 30, "SILVERMIC": 1, "CRUDEOILM": 10}          # two brokers' lists of lot sizes agree
OLD = dt.timedelta(days=5)
COLUMNS = ["commodity", "contract", "price", "one lot is worth, ₹", "a move of 1%, ₹", "with my limit"]


def name_of(symbol: str) -> str:
    """The commodity of a contract; SILVER100 keeps its number."""
    return "SILVER100" if str(symbol).upper().startswith("SILVER100") else commodity_view.name_of(symbol)


def a_rupee(symbol: str) -> int | None:
    """What one rupee on the screen is worth for one lot; None when it is not known."""
    return (A_RUPEE | FROM_LISTS).get(name_of(symbol))


def price(quote: Mapping[str, Any], now: dt.datetime) -> float | None:
    """The last price when it is a few days old at most."""
    try:
        last = float(quote["last_price"])
        traded = dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, now.tzinfo)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    return last if math.isfinite(last) and last > 0 and now - traded <= OLD else None


def nearest(contracts: pd.DataFrame) -> pd.DataFrame:
    """The first contract of each commodity, from the page's ordered list."""
    return contracts.assign(_name=contracts["tradingsymbol"].map(name_of)).drop_duplicates("_name")


def table(contracts: pd.DataFrame, quotes: Mapping[str, Mapping[str, Any]], now: dt.datetime, limit: float) -> tuple[pd.DataFrame, list[str]]:
    """(one row a commodity, the smallest lot first; those that trade but whose lot is not known). `quotes`: {contract: quote}."""
    rows, unknown = [], []
    for name, contract in zip(contracts["_name"], contracts["tradingsymbol"], strict=True):
        last = price(quotes.get(contract, {}), now)
        if last is None:
            continue
        if (times := a_rupee(contract)) is None:
            unknown.append(name)
            continue
        worth = last * times
        step = worth / 100.0
        rows.append([name, contract, last, worth, step, "" if limit <= 0 else "1% is within my limit" if step <= limit else f"1% is {step / limit:.0f} times my limit" if step >= 1.5 * limit else "1% is a little over my limit"])
    return pd.DataFrame(rows, columns=COLUMNS).sort_values(["one lot is worth, ₹", "commodity"], kind="stable").reset_index(drop=True), sorted(unknown)


def show(st: Any, contracts: pd.DataFrame, fetch: Any, now: dt.datetime, limit: float) -> None:
    """The table on the page; `fetch`: {contract: key} -> `intraday_view.fetch` answer."""
    first = nearest(contracts)
    answer = fetch(dict(zip(first["tradingsymbol"], first["instrument_key"], strict=True)))
    if "error" in answer:
        st.warning(f"The prices of all commodities could not be read ({answer['error']}).")
        return
    rows, unknown = table(first, answer["quotes"], now, limit)
    if rows.empty:
        st.info("No commodity has a price of the last days.")
        return
    st.markdown("**What one lot is worth, the smallest first**" + (f" (your limit: ₹{limit:,.0f} a trade)" if limit > 0 else ""))
    st.dataframe(rows.round({"one lot is worth, ₹": 0, "a move of 1%, ₹": 0}), hide_index=True, width="stretch", column_config={c: st.column_config.NumberColumn(format="localized") for c in COLUMNS[2:5]})
    st.caption(f"The price on the screen is for a small unit; a lot holds many of them (checked on {CHECKED:%d %b %Y}: look at the contract before an order). A commodity often moves 1% or more in a day, both ways. "
               "The margin is only a part of what a lot is worth, changes every day and is not in this app: ask your broker's margin page. You can lose more than the margin."
               + (f" Not shown, because the lot is not known here: {', '.join(unknown)}." if unknown else ""))

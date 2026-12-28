"""The stock futures as the page Futures shows them: what one lot is, what it needs and what an ordinary bad day costs, beside the owner's money. Facts only: no idea which one rises, no order, no size.

Failure model (written before the code):
- An index, an expired contract or a line without a lot in the instrument list: left out.
- A contract about to expire is settled in shares: from SETTLED days before its expiry the next month is shown first, and the page says why.
- A price of an earlier day (before the open, a holiday, a contract nobody trades) looks like one of now: the page counts them.
- No ban file of today is not "nobody is banned": the column stays blank and the page says so.
- No price, margin or range for a stock: blank, never a guess; how many is said. A stock without a margin never "fits".
- The live scan needs the provider: beyond the share of `scan_guard` no prices are read then.
- "Fits" read as "good to buy": it compares two sums of money, and the text says so.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Mapping
from typing import Any

import pandas as pd
import streamlit as st

import intraday_view as live
import scan_guard as guard
import span_margin
import stock_ranges
from nifty_session_calendar import cash_session

LOGGER = logging.getLogger("stock_futures")
SETTLED = 4          # calendar days before the expiry: the last days bring higher margins and delivery in shares
RANGES_SQL = """SELECT m ->> 's' AS symbol, (m -> 'e' ->> 0)::float8 AS size FROM (SELECT members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date >= %s ORDER BY list_date DESC LIMIT 1) newest,
LATERAL jsonb_array_elements(members) m"""
BAN_SQL = """SELECT f.trade_date, b.symbol FROM (SELECT max(trade_date) AS trade_date FROM quant_app.exchange_daily_facts WHERE kind = 'fo_ban_file' AND trade_date >= %s) f
LEFT JOIN quant_app.exchange_daily_facts b ON b.kind = 'fo_ban' AND b.trade_date = f.trade_date"""          # always a row: without a file its day is empty
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
KNOWN_INDICES = {"NIFTY": ("NIFTY 50", "NSE_INDEX|Nifty 50"), "BANKNIFTY": ("BANKNIFTY", "NSE_INDEX|Nifty Bank"), "FINNIFTY": ("FINNIFTY", "NSE_INDEX|Nifty Fin Service")}
COLUMNS = ["stock", "shares in a lot", "price", "one lot is worth, ₹", "margin needed, ₹", "a bad day costs, ₹", "with my money", "F&O ban"]


def contracts(master: pd.DataFrame, today: dt.date) -> pd.DataFrame:
    """The stock futures of the instrument list: symbol, expiry (a day), lot, key; expired ones and indices left out."""
    if master.empty or not {"underlying_symbol", "underlying_key", "expiry", "lot_size", "instrument_key"} <= set(master.columns):
        return pd.DataFrame(columns=["symbol", "expiry", "lot", "key", "behind"])
    rows = pd.DataFrame({"symbol": master["underlying_symbol"].astype(str), "expiry": pd.to_datetime(master["expiry"], errors="coerce").dt.date, "lot": pd.to_numeric(master["lot_size"], errors="coerce"), "key": master["instrument_key"].astype(str), "behind": master["underlying_key"].astype(str)})
    rows = rows[master["underlying_key"].astype(str).str.startswith("NSE_EQ|") & rows["expiry"].notna() & (rows["lot"] > 0)]
    return rows[rows["expiry"] >= today].astype({"lot": int}).drop_duplicates(["symbol", "expiry"]).sort_values(["expiry", "symbol"]).reset_index(drop=True)


def indices(master: pd.DataFrame, today: dt.date) -> dict[str, tuple[str, str]]:
    """{name on the page: (key of the index, symbol of its contracts)} of every index with a living NSE future; the three oldest when the list cannot be read."""
    found = {name: (key, symbol) for symbol, (name, key) in KNOWN_INDICES.items()}
    if not master.empty and {"underlying_symbol", "underlying_key", "expiry"} <= set(master.columns):
        master = master[pd.to_datetime(master["expiry"], errors="coerce").dt.date >= today]
        for symbol, key in zip(master["underlying_symbol"].astype(str), master["underlying_key"].astype(str), strict=True):
            if key.startswith("NSE_INDEX|") and symbol not in KNOWN_INDICES:
                found.setdefault(symbol, (key, symbol))
    return found


def first_month(expiries: list[dt.date], today: dt.date) -> int:
    """The place of the contract month shown first: the nearest that is not about to be settled."""
    return next((n for n, day in enumerate(expiries) if (day - today).days >= SETTLED), 0)


def margin(symbol: str, lot: int, price: float, rates: Mapping[str, Any]) -> float | None:
    """The exchange's margin for one lot, bought or sold: its scan range on the price and its extreme-loss rate on the last close. None when a rate is missing."""
    scan, elm = rates.get("scan", {}).get(symbol), rates.get("elm", {}).get(symbol)
    if not scan or not elm:
        return None
    return lot * (price * scan[0] + scan[2] * elm[0]) / 100.0


def bad_day(lot: int, price: float, size: float | None) -> float | None:
    """What a buyer of one lot loses at the low end of the tested one-day range: 1 day in 10 ends below it."""
    return None if size is None or not size > 0 else lot * price * (1.0 - math.exp(stock_ranges.LEARNT[1][1] * size))


def fits(needed: float | None, loss: float | None, capital: float, limit: float) -> str:
    """One lot against the owner's two limits, in words."""
    if needed is None:
        return "margin not known"
    if needed > capital:
        return "margin is more than my money"
    if loss is None:
        return "margin fits, a bad day is not known"
    return "fits both limits" if loss <= limit else f"margin fits, a bad day is {loss / limit:.0f} times my limit" if limit > 0 else "margin fits, no loss limit is set"


def table(rows: pd.DataFrame, prices: Mapping[str, float], rates: Mapping[str, Any], sizes: Mapping[str, float], banned: set[str] | None, capital: float, limit: float) -> pd.DataFrame:
    """One line a stock of one contract month, the smallest margin first; what is not known is blank."""
    out = []
    for symbol, lot in zip(rows["symbol"], rows["lot"], strict=True):
        price = prices.get(symbol)
        needed, loss = (margin(symbol, lot, price, rates), bad_day(lot, price, sizes.get(symbol))) if price else (None, None)
        out.append([symbol, lot, price, lot * price if price else None, needed, loss, fits(needed, loss, capital, limit) if price else "no price", "" if banned is None else "banned" if symbol in banned else "no"])
    return pd.DataFrame(out, columns=COLUMNS).sort_values(["margin needed, ₹", "stock"], na_position="last", kind="stable").reset_index(drop=True)


def _session(day: dt.date) -> bool:
    """Whether the exchange trades that day; a year without a reviewed calendar knows its weekends only."""
    try:
        return cash_session(day)["kind"] != "CLOSED"
    except ValueError:
        return day.weekday() < 5


def _traded_on(quote: Mapping[str, Any]) -> dt.date | None:
    """The day of a quote's last trade; None when it does not say."""
    try:
        return dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, IST).date()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


@st.cache_data(ttl=60, show_spinner=False)
def _prices(keys: tuple[tuple[str, str], ...], _token: str) -> tuple[dict[str, float], str]:
    """({stock: last price of its contract}, the time read or what went wrong). Kept a minute."""
    guard.note(dt.datetime.now(IST))
    found = live.fetch(_token, dict(keys))
    if "error" in found:
        return {}, f"The prices could not be read ({found['error']})."
    prices = {s: float(last) for s, q in found["quotes"].items() if isinstance(last := q.get("last_price"), (int, float)) and not isinstance(last, bool) and math.isfinite(last) and last > 0}
    today = dt.datetime.fromtimestamp(found["read_at"], IST).date()
    old = sum(_traded_on(found["quotes"][s]) != today for s in prices)
    return prices, (f"{'All' if old == len(prices) else old} prices are of an earlier day: those contracts have not traded today. " if old else "") + f"Prices read at {dt.datetime.fromtimestamp(found['read_at'], IST):%H:%M}."


@st.cache_data(ttl=900, show_spinner=False)
def _read(name: str, day_iso: str, _repo: Any) -> Any:
    """One of "rates" (margins), "sizes" (expected one-day moves), "banned". A failure raises, so it is never kept."""
    import fo_positioning as fop
    day = dt.date.fromisoformat(day_iso)
    since = day - dt.timedelta(days=7)
    if name == "rates":
        return span_margin.read(_repo, day)
    sql, params = (RANGES_SQL, (stock_ranges.LANE, stock_ranges.VERSION, since)) if name == "sizes" else (BAN_SQL, (since,))
    rows = fop._read(_repo, {"r": (sql, params)})["r"]
    if name == "sizes":
        return {r["symbol"]: r["size"] for r in rows}
    if not rows or rows[0]["trade_date"] is None or (rows[0]["trade_date"] < day and _session(day)):
        raise LookupError("no ban file for this session")
    return {r["symbol"] for r in rows if r["symbol"]}


def _stored(day_iso: str, repo: Any) -> dict[str, Any]:
    """{"rates", "sizes", "banned"}, each on its own: what cannot be read is empty (banned: None)."""
    out: dict[str, Any] = {"rates": {}, "sizes": {}, "banned": None}
    for name in out:
        try:
            out[name] = _read(name, day_iso, repo)
        except Exception as exc:
            LOGGER.warning("%s of the stock futures not read (%s)", name, type(exc).__name__)
    return out


def show(master: pd.DataFrame, token: str, repo: Any, now: dt.datetime, capital: float, risk_pct: float, practise: Any = None) -> None:
    """The whole part of the page. `practise`: draws the box for a pretend trade from {name: its fields}."""
    st.subheader("Stock futures")
    st.caption("What one lot is and what it needs. Facts only: nothing here says which one will rise or fall, and nothing is bought or sold.")
    rows = contracts(master, now.date())
    if rows.empty:
        st.warning("The list of stock futures could not be read just now.")
        return
    months = sorted(rows["expiry"].unique())
    first = first_month(months, now.date())
    month = st.radio("Contract that expires on", months, index=first, format_func=lambda d: f"{d:%d %b %Y}", horizontal=True, key="stock_fut_month")
    if (month - now.date()).days < SETTLED:
        st.warning("This contract is about to expire. Whoever holds it at the end must take or deliver the real shares, and the margin rises before it.")
    rows, limit = rows[rows["expiry"] == month], capital * risk_pct / 100.0
    if guard.blocked(now):
        prices, said = {}, guard.SAID
    elif not token:
        prices, said = {}, "No Upstox token on this server: there are no prices."
    else:
        prices, said = _prices(tuple(zip(rows["symbol"], rows["key"], strict=True)), token)
    known = _stored(now.date().isoformat(), repo)
    shown = table(rows, prices, known["rates"], known["sizes"], known["banned"], capital, limit)
    enough = shown["margin needed, ₹"] <= capital
    if shown["margin needed, ₹"].notna().any():
        cheapest = shown.iloc[0]
        st.markdown(f"With your **₹{capital:,.0f}** the margin of **{int(enough.sum())} of {len(shown)}** stocks can be paid, and **{int((shown['with my money'] == 'fits both limits').sum())}** also keep a bad day within your limit of ₹{limit:,.0f} a trade."
                    + ("" if enough.any() else f" The smallest margin is {cheapest['stock']} with ₹{cheapest['margin needed, ₹']:,.0f}. Shares of the same companies can be bought one by one."))
    lacking = [f"{n} without {what}" for what, n in (("a price", int(shown["price"].isna().sum())), ("a margin", int((shown["price"].notna() & shown["margin needed, ₹"].isna()).sum())), ("a usual daily move", int((shown["price"].notna() & shown["a bad day costs, ₹"].isna()).sum()))) if n]
    if not prices:
        st.info(said)
    if st.toggle("Only those whose margin my money can pay", key="stock_fut_fit"):
        shown = shown[enough]
    whole = {c: 0 for c in COLUMNS[3:6]}
    st.dataframe(shown.astype(dict.fromkeys(COLUMNS[2:6], float)).round(whole), hide_index=True, width="stretch", column_config={c: st.column_config.NumberColumn(format="localized") for c in COLUMNS[1:6]})
    gaps = [words for words, empty in (("the margins", not known["rates"]), ("the usual daily moves", not known["sizes"]), ("the ban list", known["banned"] is None)) if empty]
    st.caption(said + (f" Could not be read just now: {', '.join(gaps)}." if gaps else "") + (f" Of these {len(rows)} stocks: {', '.join(lacking)}." if lacking and prices else "")
               + f" Margin: the exchange's own rates{' of ' + format(known['rates']['scan_day'], '%d %b') if known['rates'].get('scan_day') else ''}; your broker may ask for more, and it changes every day."
               + " A bad day: 1 day in 10 ends with a larger loss for someone who bought one lot (our tested range); for someone who sold it, 1 in 10 costs a little more than that. You can lose more than the margin. Your money and limit come from Settings.")
    if practise is not None:
        practise({f"{s} {month:%b %Y}": future(f"{s} future {month:%d %b %Y}", key, lot, behind, month) for s, key, lot, behind in zip(rows["symbol"], rows["key"], rows["lot"], rows["behind"], strict=True)})


def future(label: str, key: str, lot: int, behind: str, expiry: dt.date) -> dict[str, Any]:
    """The fields of a practice trade in a future."""
    return {"kind": "future", "label": label, "instrument_key": key, "lot": int(lot), "behind_key": behind, "expiry": expiry, "strike": None, "is_call": None}

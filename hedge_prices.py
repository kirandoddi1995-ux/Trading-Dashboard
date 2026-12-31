"""NIFTY's put options now, for the hedge calculator: the lot, the expiries and the prices of a few strikes. Reading only; no order.

Failure model (written before the code):
- A lot size written into the program is wrong after the next revision: it is read with the contracts.
- A price nobody would sell at: during the session the lowest seller's price is taken, otherwise the last one, and the page says which.
- The provider's quota: one request for the contracts (kept an hour) and one for the prices, both inside the pages' share around a scan.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

import intraday_view as live
import market_home as mh
import scan_guard as guard
from daily_candles import NIFTY_KEY

URL = "https://api.upstox.com/v2/option/contract"
AWAY = (0, 3, 5, 10)          # % under the price: the strikes offered


def contracts(token: str, today: dt.date, *, session: Any = None) -> dict[str, Any]:
    """{"lot", "puts": {expiry: {strike: instrument key}}} of the living NIFTY contracts; LookupError when they cannot be read."""
    _, payload, error = mh.quote_request(URL, token, [NIFTY_KEY], session=session)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if error or not isinstance(rows, list):
        raise LookupError(error or "NO_DATA")
    puts: dict[dt.date, dict[float, tuple[str, int]]] = {}
    for row in rows:
        try:
            if row["instrument_type"] == "PE" and (day := dt.date.fromisoformat(row["expiry"][:10])) >= today and int(row["lot_size"]) > 0:
                puts.setdefault(day, {})[float(row["strike_price"])] = (str(row["instrument_key"]), int(row["lot_size"]))
        except (KeyError, TypeError, ValueError):
            continue
    if not puts:
        raise LookupError("NO_CONTRACTS")
    return {"puts": dict(sorted(puts.items()))}


def near(strikes: Mapping[float, Any], spot: float) -> list[float]:
    """The listed strikes nearest to each distance of AWAY under the spot, highest first."""
    return sorted({min(strikes, key=lambda k: abs(k - spot * (1 - away / 100.0))) for away in AWAY}, reverse=True)


def prices(token: str, wanted: Mapping[float, str], now: dt.datetime) -> tuple[dict[float, float], bool]:
    """({strike: price of the put}, whether they are sellers' prices of this moment). A strike without a price is missing."""
    found = live.fetch(token, {str(k): key for k, key in wanted.items()})
    if "error" in found:
        raise LookupError(found["error"])
    out, fresh = {}, []
    for strike in wanted:
        quote = found["quotes"].get(str(strike), {})
        asks = [float(x["price"]) for x in (quote.get("depth") or {}).get("sell", ()) if x.get("price") and x.get("quantity")] if live.trading_now(quote, now) else []
        price = min(asks) if asks else quote.get("last_price")
        if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0:
            out[strike] = float(price)
            fresh.append(bool(asks))
    return out, bool(fresh) and all(fresh)


def read(token: str, today: dt.date, now: dt.datetime) -> dict[str, Any]:
    """`contracts` inside the pages' share of the quota."""
    return guard.guarded(lambda _: contracts(token, today), "contracts", attempts=1)

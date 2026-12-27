"""What a company's own promoters bought and sold in the market: NSE's disclosures under the insider rules -> `exchange_daily_facts`, kind 'owner_trade', one row a trade (used by `exchange_extras`).

A plain fact, never a signal: whether such trades foretell anything is asked by PREREG22 (owner_trades.py), not here.
Failure model (written before the code):
- The same trade is often told again days later: its key is made of the trade itself, so a reader can count it once, from the first time it was told.
- Gifts, transfers between promoters, pledges and staff options change no view of the company: only purchases and sales in the market are kept.
- The rupee figure is typed by hand and can be wrong by any factor: it is not kept; shares and dates are.
- Persons are named in the disclosure: their names are not kept.
- An answer without a list, or a week without a single disclosure of any kind, is a broken answer, not a quiet week: refused.
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import exchange_daily as ed

WHO = frozenset({"promoter", "promoters", "promoter group", "promoters & promoters group", "member of promoter group"})
WHAT = frozenset({"equity", "equity share", "equity shares"})
HOW = {("market purchase", "buy"): 1, ("market sale", "sell"): -1}
PERIOD, MAX_DAYS = 7, 400
SOURCE = "nse-api/corporates-pit"


def _text(value: Any) -> str:
    """Small letters, single spaces."""
    return " ".join(str(value or "").casefold().split())


def _number(value: Any) -> float | None:
    """A finite number or None."""
    try:
        found = float(str(value).replace(",", ""))
    except ValueError:
        return None
    return found if math.isfinite(found) else None


def _day(value: Any) -> str | None:
    """'08-Aug-2016' as '2016-08-08', None when it is no day."""
    try:
        return datetime.strptime(str(value), "%d-%b-%Y").date().isoformat()
    except ValueError:
        return None


def parse(raw: bytes, first: date, last: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """The promoters' market trades told from `first` to `last`: value = shares, sales negative; detail = the time it was told, the days of the trade, the holder's % of the company after it."""
    from exchange_extras import _records
    records = _records(raw, "insider disclosures answer", "data")
    if not records:
        raise ed.FactError(f"insider disclosures answer: nothing for {first} to {last}")
    rows = {}
    for r in records:
        sign, shares, symbol = HOW.get((_text(r.get("acqMode")), _text(r.get("tdpTransactionType")))), _number(r.get("secAcq")), str(r.get("symbol") or "").strip()
        if sign is None or _text(r.get("personCategory")) not in WHO or _text(r.get("secType")) not in WHAT or not shares or shares < 0 or not ed.SYMBOL.fullmatch(symbol):
            continue
        try:
            at = datetime.strptime(str(r.get("date")), "%d-%b-%Y %H:%M")
        except ValueError:
            continue
        days = [_day(r.get(k)) for k in ("acqfromDt", "acqtoDt")]
        key = hashlib.sha256("|".join((symbol, _text(r.get("acqName")), f"{sign * shares:.4f}", str(days))).encode()).hexdigest()[:12]
        rows[at.date(), symbol, key] = ed.row("owner_trade", at.date(), symbol, key=key, value=sign * shares, source=SOURCE, observed_at=observed_at,
                                              detail={"at": f"{at:%H:%M}", "from": days[0], "to": days[1], "after": _number(r.get("afterAcqSharesPer"))})
    return list(rows.values())


def plan(today: date, days: int, *, observed_at: datetime) -> list[tuple[str, str, Callable[[bytes], list[dict[str, Any]]]]]:
    """(name, address, parser) for at least the last `days` days, in whole weeks: a lone Sunday would look like a broken answer."""
    from exchange_extras import API
    out = []
    for back in range(0, days, PERIOD):
        last = today - timedelta(days=back)
        first = last - timedelta(days=PERIOD - 1)
        out.append(("owner_trades", f"{API}corporates-pit?index=equities&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}", lambda raw, a=first, b=last: parse(raw, a, b, observed_at=observed_at)))
    return out

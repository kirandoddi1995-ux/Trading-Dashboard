"""Today's share code (ISIN) of every stock, from what the live scanner used last.

WHY: a share split gives a stock a new ISIN that day, and the price provider refuses the old one at once (seen 23 Dec 2026: Bosch). The committed NIFTY 500 file keeps the old code until NSE updates its own list and somebody
commits it, so every page lost the stock. The scanner reads the provider's instrument list each morning and stores the key it used: that is the newest code the project already has.

Failure model (written before the code):
- Before the first scan of the split day the stored key is still the old one: the stock stays unreadable until that scan, as before.
- A symbol can be given to another company: a code replaces a committed one only when its issuer part (the first seven characters) is the same.
- An unreadable store, or a stock the scanner has not seen for DAYS days, keeps the committed code.
Pure except `read` (one READ ONLY transaction). No network, no orders.
"""
from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping
from typing import Any

LOGGER = logging.getLogger("share_codes")
DAYS = 10
ISSUER = 7          # country, "E" and the four-character issuer, plus its type letter: INE323A of INE323A01034
PREFIX = "NSE_EQ|"
CODES_SQL = """SELECT DISTINCT ON (trading_symbol) trading_symbol, instrument_key FROM quant_app.scanner_observations
WHERE as_of_date >= %s AND starts_with(instrument_key, 'NSE_EQ|') ORDER BY trading_symbol, as_of_date DESC, observed_at DESC"""


def read(repo: Any, today: dt.date) -> dict[str, str]:
    """{stock: ISIN} of the scanner's newest stored key; {} (and a log line) when it cannot be read, so nothing that only wants fresher codes ever stops for them."""
    try:
        with repo.connect() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            return {symbol: key.removeprefix(PREFIX) for symbol, key in conn.execute(CODES_SQL, (today - dt.timedelta(days=DAYS),)).fetchall()}
    except Exception as exc:
        LOGGER.warning("today's share codes could not be read (%s): the committed ones are used", type(exc).__name__)
        return {}


def current(members: Mapping[str, Mapping[str, str]], codes: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """The members with today's code where the same company has a new one; everything else, and the order, unchanged."""
    return {s: {**row, "isin": codes[s]} if codes.get(s, "")[:ISSUER] == row["isin"][:ISSUER] else dict(row) for s, row in members.items()}


def key_now(key: str, symbol: str, codes: Mapping[str, str]) -> str:
    """The provider's key of a stock on an older frozen list: today's code when the same company got a new one, else `key` as it is. Its history is restated for the split, so amounts in rupees stay what they were."""
    code = codes.get(symbol, "")
    return PREFIX + code if code[:ISSUER] == key.removeprefix(PREFIX)[:ISSUER] and code else key

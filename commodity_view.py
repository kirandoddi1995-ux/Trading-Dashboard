"""MCX futures for the page: the well-known ones first, and the hour by which a day trade must be closed."""
from __future__ import annotations

import datetime as dt
import re

import pandas as pd

WELL_KNOWN = ("CRUDEOIL", "NATURALGAS", "GOLD", "SILVER", "COPPER", "CRUDEOILM", "NATGASMINI", "GOLDM", "SILVERM")
# metals and energy trade until 23:30 or 23:55; farm goods stop at 17:00 or 21:00 (MCX trading hours)
UNTIL_NIGHT = re.compile(r"CRUDEOIL|NATURALGAS|NATGAS|GOLD|SILVER|COPPER|ZINC|LEAD|ALUMIN|NICKEL|BRENT|STEEL|MCX.*(?:BULL|METL|ENRG)|ELEC")
NIGHT, DAY = dt.time(23, 0), dt.time(16, 45)


def name_of(symbol: str) -> str:
    """CRUDEOIL from "CRUDEOIL FUT 19 JAN 27" or "CRUDEOIL27JANFUT"."""
    found = re.match(r"[A-Z]+", str(symbol).upper())
    return found[0] if found else str(symbol)


def last_exit(symbol: str) -> dt.time:
    """Half an hour or more before that commodity stops for the day; the earlier hour for a name that is not known."""
    return NIGHT if UNTIL_NIGHT.match(name_of(symbol)) else DAY


def ordered(contracts: pd.DataFrame, today: dt.date) -> pd.DataFrame:
    """The contracts that still trade: well-known names first, then by name, each with its nearest expiry first."""
    if contracts.empty:
        return contracts
    out = contracts.assign(expiry=pd.to_datetime(contracts["expiry"], errors="coerce"))
    out = out[out["expiry"].dt.date >= today]
    names = out["tradingsymbol"].map(name_of)
    place = names.map({n: i for i, n in enumerate(WELL_KNOWN)}).fillna(len(WELL_KNOWN))
    return out.assign(_nearest=out.groupby(names)["expiry"].rank(method="dense"), _place=place, _name=names).sort_values(["_nearest", "_place", "_name", "tradingsymbol"]).drop(columns=["_nearest", "_place", "_name"])

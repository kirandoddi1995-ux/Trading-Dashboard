"""What the start page shows of PREREG23 (`weak_live.py` on main): the ten large stocks that may be weak in the next session. Unproven and counted; no hit rate is worked out here before the one look at the end of June 2027."""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import fo_positioning as fop
from swing_setups import closed_day

LANE, VERSION = "models", "prereg23-v1"
NEWEST_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 1"
CLOSES = dt.time(15, 30)
ABOUT = ("UNPROVEN, being counted until the end of June 2027. In old data such stocks fell 58 times in 100 between 9:20 and 15:15, ordinary large ones 53 times: about four of these ten will not fall. "
         "It says how often, not how much: whether it pays to wait with a purchase was not tested, and selling them short did not pay.")


def session_of(list_date: dt.date) -> dt.date:
    """The session a list was made for: the next one after its evening."""
    day = list_date + dt.timedelta(days=1)
    while closed_day(day):
        day += dt.timedelta(days=1)
    return day


def newest(repo: Any) -> tuple[dt.date, list[Mapping[str, Any]]] | None:
    """The newest stored list, in one READ ONLY transaction."""
    rows = fop._read(repo, {"list": (NEWEST_SQL, (LANE, VERSION))})["list"]
    return (rows[0]["list_date"], rows[0]["members"]) if rows else None


def shown(found: tuple[dt.date, Sequence[Mapping[str, Any]]] | None, now: dt.datetime) -> tuple[str, list[str]]:
    """(the line above, the names in alphabetical order). A list whose session is over is not shown: it says nothing about the next one."""
    if found is None:
        return "The first list comes on the evening of a trading day.", []
    day = session_of(found[0])
    if (now.date(), now.time()) >= (day, CLOSES):
        return f"The last list was for {day:%a %d %b}. The next one comes in the evening of a trading day.", []
    return f"For {'today, ' if day == now.date() else ''}{day:%a %d %b}, made from the prices of {found[0]:%a %d %b}:", sorted(str(m["symbol"]) for m in found[1])

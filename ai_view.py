"""What the AI page shows of PREREG18 (`ai_news.py` on main): the newest mornings, as tables. Pure functions, no network."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

LANE, VERSION, LOOK, STRONG = "models", "prereg18-v1", 100, 3
FRESH_DAYS = 5                                          # a long weekend; an older morning is not shown as today's
START = dt.date(2026, 12, 31)                           # the close before the first session of 2027: the first counted morning
END = dt.date(2027, 6, 30)                              # the last day of the one look; later mornings are shown, not counted
DAYS_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 20"
COUNT_SQL = """SELECT count(*) FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date >= %s AND list_date < %s
AND jsonb_path_exists(members, '$[*] ? (@.call != "none" && @.strength >= 3)')"""
SAID_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 5"
WORD = {"up": "should do better than the average large stock", "down": "should do worse than the average large stock", "none": "has no view"}
FILING = re.compile(r"https://(?:nsearchives|www|archives)\.nseindia\.com/")
COLUMNS = ["stock", "company", "how sure (1 to 5)", "why, in the AI's words", "filing"]


def side(members: Sequence[Mapping[str, Any]], call: str, names: Mapping[str, Mapping[str, str]]) -> pd.DataFrame:
    """The stocks with this call, the surest first, then by name; a link only to the exchange's own site."""
    rows = [{"stock": m["symbol"], "company": names.get(m["symbol"], {}).get("name", ""), "how sure (1 to 5)": int(m["strength"]), "why, in the AI's words": str(m.get("why") or ""),
             "filing": m["file"] if FILING.match(str(m.get("file") or "")) else None} for m in members if m.get("call") == call]
    return pd.DataFrame(sorted(rows, key=lambda r: (-r["how sure (1 to 5)"], r["stock"])), columns=COLUMNS)


def read_said(repo: Any) -> list[dict[str, Any]]:
    """The newest five mornings, READ ONLY."""
    import fo_positioning as fop
    return fop._read(repo, {"rows": (SAID_SQL, (LANE, VERSION))})["rows"]


def said(rows: Sequence[Mapping[str, Any]], stock: str) -> tuple[str, str] | None:
    """(the newest thing the AI said about this stock, its reason in its own words), or None. `rows`: `read_said`."""
    for row in rows:
        for m in row["members"]:
            if m.get("symbol") == stock and m.get("call") in WORD and not m.get("unanswered"):
                sure = f", strength {int(m['strength'])} of 5" if m["call"] != "none" else ""
                return f"Filings since the close of {row['list_date']:%d %b}: over five sessions it {WORD[m['call']]}{sure}.", str(m.get("why") or "")
    return None


def morning(rows: Sequence[Mapping[str, Any]], today: dt.date) -> tuple[str, list[str], list[str]]:
    """(what the start page says of the newest morning, the stocks that should do better, those that should do worse), the surest first; guesses under STRONG are not named. `rows`: `read_said`."""
    if not rows or (today - rows[0]["list_date"]).days > FRESH_DAYS:
        return "Nothing new is stored. It reads at about 7:30 before each session.", [], []
    members = rows[0]["members"]
    pick = lambda call: [m["symbol"] for m in sorted(members, key=lambda m: (-int(m["strength"]), m["symbol"])) if m.get("call") == call and int(m["strength"]) >= STRONG]
    up, down = pick("up"), pick("down")
    read = f"Filings since the close of {rows[0]['list_date']:%a %d %b}: {len(members)} companies"
    return (f"{read}." if up or down else f"{read}, and no clear view on any of them."), up, down


def unread(members: Sequence[Mapping[str, Any]]) -> int:
    """Stocks the AI gave no answer for."""
    return sum(bool(m.get("unanswered")) for m in members)

"""Who holds what in index and stock futures and options: FII, DII, Pro and Client positions from the exchange's daily participant file (`exchange_daily_facts`, kind participant_oi).

A description of open contracts, not a signal and not a ranking: every buyer has a seller, so one group's long is another's short. Contracts are counts, not rupees.
A participant or instrument missing from a day is left blank. `read_rows` is the only impure function (one READ ONLY transaction).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

INSTRUMENTS = {"FUTUREINDEX": "Index futures", "FUTURESTOCK": "Stock futures", "OPTIONINDEXCALL": "Index calls", "OPTIONINDEXPUT": "Index puts",
               "OPTIONSTOCKCALL": "Stock calls", "OPTIONSTOCKPUT": "Stock puts"}
NAMES = {"FII": "FII", "DII": "DII", "PRO": "Pro", "CLIENT": "Client"}
LOOKBACK_DAYS = 70
SQL = "SELECT symbol, trade_date, key, value FROM quant_app.exchange_daily_facts WHERE kind = 'participant_oi' AND trade_date >= %s ORDER BY trade_date"


def read_rows(repo: Any, today: dt.date) -> list[dict[str, Any]]:
    """The last ten weeks of participant rows, after the repository's role and schema checks."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(SQL, (today - dt.timedelta(days=LOOKBACK_DAYS),))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def net(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Rows day, who, instrument, long, short, net, long_share (% of that group's open contracts that are long). A pair missing either side is dropped, not read as zero."""
    held: dict[tuple, dict[str, float]] = {}
    for r in rows:
        key = str(r["key"])
        side = "long" if key.endswith("LONG") else "short" if key.endswith("SHORT") else None
        stem = key.removesuffix("LONG").removesuffix("SHORT")
        if side and stem in INSTRUMENTS and r["symbol"] in NAMES and r["value"] is not None:
            held.setdefault((r["trade_date"], r["symbol"], stem), {})[side] = float(r["value"])
    out = [{"day": day, "who": NAMES[who], "instrument": INSTRUMENTS[stem], "long": v["long"], "short": v["short"], "net": v["long"] - v["short"],
            "long_share": v["long"] / (v["long"] + v["short"]) * 100.0 if v["long"] + v["short"] > 0 else None}
           for (day, who, stem), v in held.items() if len(v) == 2]
    return pd.DataFrame(out, columns=["day", "who", "instrument", "long", "short", "net", "long_share"])


def latest(table: pd.DataFrame) -> tuple[pd.DataFrame, dt.date | None, dt.date | None]:
    """(net contracts on the newest day with the change since the stored day before it, that newest day, the earlier day)."""
    if table.empty:
        return pd.DataFrame(), None, None
    days = sorted(table["day"].unique())
    pivot = table.pivot(index=["instrument", "who"], columns="day", values="net")
    now = pivot[days[-1]]
    out = pd.DataFrame({"net_contracts": now, "change": now - pivot[days[-2]] if len(days) > 1 else float("nan")})
    order = [(i, w) for i in INSTRUMENTS.values() for w in NAMES.values() if (i, w) in out.index]
    return out.loc[order].reset_index(), days[-1], days[-2] if len(days) > 1 else None


def index_long_share(table: pd.DataFrame) -> pd.DataFrame:
    """Index futures: % of each group's open contracts that are long, one column per group, one row per stored day."""
    part = table[table["instrument"] == INSTRUMENTS["FUTUREINDEX"]]
    return part.pivot(index="day", columns="who", values="long_share")[[w for w in NAMES.values() if w in set(part["who"])]] if len(part) else pd.DataFrame()

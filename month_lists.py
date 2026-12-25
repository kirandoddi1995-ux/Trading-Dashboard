"""The two monthly lists of PREREG15 as the page Market today shows them: names only, never a result. They are made and stored on `main` (month_live.py); nothing is written here."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

TITLES = {
    "prereg15-sum13": ("Month: 50 stocks by 13 signals", "Past strength, calm price, trading and delivery, simply added. Bought at the first open of the month, held a month; a stock stays while it is among the best 100. Pretend money."),
    "prereg15-sum14": ("Month: the same plus cheap", "The same 13 signals and one more: yearly profit against the price. Pretend money."),
}
SQL = """SELECT version, list_date, members, ranked, months FROM (SELECT version, list_date, members, jsonb_array_length(universe) AS ranked, count(*) OVER (PARTITION BY version) AS months,
row_number() OVER (PARTITION BY version ORDER BY list_date DESC) AS newest FROM quant_app.ranked_lists WHERE lane = 'models' AND version = ANY(%s)) q WHERE newest <= 2 ORDER BY version, newest"""


def read_page(repo: Any) -> dict[str, dict[str, Any]]:
    """{version: its newest list, with `before` = the names of the month before (None for a first list)}, in one READ ONLY transaction after the repository's role and schema checks."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(SQL, (list(TITLES),))
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["version"] in out:
            out[row["version"]]["before"] = {m["company"]: m["symbol"] for m in row["members"]}
        else:
            out[row["version"]] = {**row, "before": None}
    return out


def table(newest: Mapping[str, Any], notes: Mapping[str, Mapping[str, str]]) -> tuple[pd.DataFrame, Sequence[str]]:
    """(the list as shown, the names that left it since the month before). A company is known by its own code: a new symbol is no new stock."""
    before = newest["before"]
    rows = [{"place": m["rank"], "name": m["symbol"], **notes.get(m["symbol"], {}), **({} if before is None else {"since last month": "stays" if m["company"] in before else "new"}),
             "size": "100 most traded" if m["large"] else "smaller"} for m in newest["members"]]
    return pd.DataFrame(rows), sorted(set((before or {}).values()) - {before[m["company"]] for m in newest["members"] if before and m["company"] in before})

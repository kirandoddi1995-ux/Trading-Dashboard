"""The tab "Did breakouts work?" of the page "Heatmap and lists": the counts of `breakouts.py` in words and a small table. A description, no signal.

Failure model (written before the code):
- A good share in a rising market read as "breakouts pay": the average stock of the same days stands beside it, and the sentence compares the two.
- Two shares from a few dozen cases always differ: a lead within chance is called that.
- A count that stopped weeks ago would look like today's: the last judged session is named, and an old one warns.
- It is read as advice: what our own tests of such purchases said stands under it.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import breakouts as bo

USUAL: dict[str, Any] = {"breakouts": 10486, "all worked": 40.4, "all average": 42.5, "worked": [26.7, 40.3, 51.2], "behind": 57.0}          # `breakouts.usual` on the members of each date, February 2014 to February 2025 (look_back.py)
OLD = 7          # days after which the newest count is called old


def chance(average: float, n: int) -> float:
    """How far the share would stray from the average stock's by luck alone, in points: twice the standard error. Breakouts of one week move together, so the truth is rather wider."""
    return 200.0 * ((average / 100) * (1 - average / 100) / n) ** 0.5


def words(now: Mapping[str, Any]) -> str:
    """The last POOL sessions as a sentence or two."""
    if now["worked"] is None:
        return f"Only {now['n']} breakouts have been judged so far; from {bo.ENOUGH} on a share is shown."
    lead = round(now["worked"]) - round(now["average"])
    if not lead:
        said = "Breakouts worked as often as just any stock."
    elif abs(now["worked"] - now["average"]) <= chance(now["average"], now["n"]):
        said = f"That is {abs(lead)} {'more' if lead > 0 else 'fewer'}, but with {now['n']} breakouts luck alone can make such a gap: it shows nothing."
    else:
        said = f"So breakouts worked {'more' if lead > 0 else 'less'} often than just any stock."
    return (f"**{now['worked']:.0f} of 100** breakouts were up after costs five sessions after the purchase ({now['n']} breakouts, {now['sessions']} sessions). The average stock bought on the same mornings: **{now['average']:.0f} of 100**. "
            f"{said}")


def show(st: Any, rows: Sequence[tuple[dt.date, Mapping[str, int]]], session: dt.date) -> None:
    """The tab. `rows`: `breakouts.read`, the newest first; `session`: the last session that has begun."""
    st.write(f"A breakout here: a stock closes above every price of its last {bo.BACK} sessions, for the first time in {bo.QUIET}. It is bought the next morning and looked at again at the close of the fifth session; it worked when it is more than {100 * bo.COST:g}% higher, which is what buying and selling costs.")
    if not rows:
        st.info("No count is stored yet: it is made each trading morning.")
        return
    counted = [r for _, r in rows]
    now, before = bo.pooled(counted[:bo.POOL]), bo.pooled(counted[bo.POOL:2 * bo.POOL])
    if (session - rows[0][0]).days > OLD:
        st.warning(f"The newest count is of {rows[0][0]:%d %B}: it is old.")
    st.markdown(words(now))
    table = [{"when": f"the last {now['sessions']} sessions, to {rows[0][0]:%d %b}", "breakouts": now["n"], "worked, of 100": now["worked"], "average stock, of 100": now["average"]}]
    if len(counted) == 2 * bo.POOL:
        table.append({"when": f"the {bo.POOL} before", "breakouts": before["n"], "worked, of 100": before["worked"], "average stock, of 100": before["average"]})
    table.append({"when": "usual, 2014 to February 2025", "breakouts": USUAL["breakouts"], "worked, of 100": USUAL["all worked"], "average stock, of 100": USUAL["all average"]})
    share = st.column_config.NumberColumn(format="%.0f")
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch", column_config={"breakouts": st.column_config.NumberColumn(format="localized"), "worked, of 100": share, "average stock, of 100": share})
    low, _, high = USUAL["worked"]
    st.caption(f"In those years {low:.0f} to {high:.0f} of 100 were usual for {bo.POOL} sessions (8 times in 10), and in {USUAL['behind']:.0f} of 100 such stretches breakouts worked less often than the average stock.")
    st.caption("The NIFTY 500, breakouts since 1 December 2026. A stock that moved more than 35% in a day is left out. 'Worked' says how often, not how much. It describes the weeks behind us: whether a good stretch goes on was not tested. "
               "Buying new highs was tested and did not beat the average stock: see 'What is proven'.")

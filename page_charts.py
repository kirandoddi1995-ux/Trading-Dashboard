"""Line charts whose scale begins near the figures. `st.line_chart` always begins at zero: the dollar at 83 to 90 rupees, or a list that moves a few percent, is then a flat line."""
from __future__ import annotations

from typing import Any

import pandas as pd


def line(st: Any, frame: pd.DataFrame, what: str, decimals: int = 2) -> None:
    """Draw every column of `frame` (dates as index) on one chart; `what` names the figures, shown with so many decimals under the mouse."""
    import altair as alt
    frame = frame.set_axis(pd.to_datetime(frame.index), axis=0)
    long = frame.rename_axis("day").rename_axis("line", axis=1).stack().rename("figure").reset_index()
    days = frame.index.unique().sort_values()
    axis = alt.Axis(values=[alt.DateTime(year=d.year, month=d.month, date=d.day) for d in days[::-(-len(days) // 8)]], format="%d %b" if (days[-1] - days[0]).days < 300 else "%b %Y")          # whole days, never "12 PM"
    chart = alt.Chart(long).mark_line().encode(x=alt.X("day:T", title=None, axis=axis), y=alt.Y("figure:Q", title=what, scale=alt.Scale(zero=False)), color=alt.Color("line:N", title=None, sort=None, legend=alt.Legend(orient="bottom", labelLimit=0) if frame.shape[1] > 1 else None),
                                               tooltip=[alt.Tooltip("day:T"), alt.Tooltip("line:N"), alt.Tooltip("figure:Q", format=f",.{decimals}f")])
    st.altair_chart(chart, width="stretch")

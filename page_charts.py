"""Line charts whose scale begins near the figures. `st.line_chart` always begins at zero: the dollar at 83 to 90 rupees, or a list that moves a few percent, is then a flat line."""
from __future__ import annotations

from typing import Any

import pandas as pd

ACCENT, MUTED, TEXT = "#F0A93B", "#8A8F98", "#E9E5DA"          # primaryColor and textColor of .streamlit/config.toml, and a grey for what stands beside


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


def bars(st: Any, figures: pd.Series) -> None:
    """One bar a name, the largest on top, every name written out (Streamlit's own chart cuts long names)."""
    import altair as alt
    data = figures.rename("figure").rename_axis("name").reset_index().dropna()
    chart = alt.Chart(data).mark_bar().encode(x=alt.X("figure:Q", title=None), y=alt.Y("name:N", title=None, sort="-x", axis=alt.Axis(labelLimit=320, labelOverlap=False)), tooltip=[alt.Tooltip("name:N"), alt.Tooltip("figure:Q", format=",.2f")])
    st.altair_chart(chart.properties(height=alt.Step(24)), width="stretch")


def against_line(st: Any, points: pd.DataFrame) -> None:
    """Points of two columns beside the line on which both are equal (a Q-Q plot)."""
    import altair as alt
    across, up = points.columns
    ends = pd.DataFrame({across: [points[across].min(), points[across].max()], up: [points[across].min(), points[across].max()]})
    x, y = alt.X(f"{across}:Q", title="a normal curve would give, %"), alt.Y(f"{up}:Q", title="what really happened, %")
    st.altair_chart(alt.Chart(ends).mark_line(color=MUTED, strokeDash=[5, 4]).encode(x=x, y=y) + alt.Chart(points).mark_circle(size=34, opacity=0.65).encode(x=x, y=y, tooltip=[alt.Tooltip(f"{across}:Q", format="+.2f"), alt.Tooltip(f"{up}:Q", format="+.2f")]), width="stretch")


def frontier(st: Any, line: list[tuple[float, float]], marks: dict[str, tuple[float, float]], own: str) -> None:
    """Yearly volatility across, yearly return up: the line of the calmest mixes, and named points; `own` stands out."""
    import altair as alt
    curve = pd.DataFrame(line, columns=["volatility", "return"]).assign(order=range(len(line)))
    dots = pd.DataFrame([{"name": n, "volatility": v, "return": r, "kind": own if n == own else "one stock"} for n, (v, r) in marks.items()])
    x, y = alt.X("volatility:Q", title="ups and downs in a year, %", scale=alt.Scale(zero=False)), alt.Y("return:Q", title="return in a year, %", scale=alt.Scale(zero=False))
    look = alt.Chart(dots).encode(x=x, y=y, tooltip=["name:N", alt.Tooltip("volatility:Q", format=".1f"), alt.Tooltip("return:Q", format="+.1f")])
    st.altair_chart(alt.Chart(curve).mark_line().encode(x=x, y=y, order="order:Q") + look.mark_point(filled=True, size=80, opacity=1).encode(shape=alt.Shape("kind:N", title=None, legend=alt.Legend(orient="bottom")), color=alt.Color("kind:N", title=None, scale=alt.Scale(domain=[own, "one stock"], range=[ACCENT, MUTED])))
                    + look.mark_text(dy=-11, fontSize=11, color=TEXT).encode(text="name:N"), width="stretch")

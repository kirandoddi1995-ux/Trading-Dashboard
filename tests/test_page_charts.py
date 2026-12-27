"""page_charts: the scale begins near the figures (invented numbers)."""
import json
from types import SimpleNamespace

import pandas as pd

import page_charts


def test_two_lines_on_a_scale_that_does_not_begin_at_zero():
    """Two columns of three days, one figure missing: five points, both names in the legend, no zero on the scale. One line needs no legend."""
    drawn = []

    class St:
        """Keep what is drawn."""
        @staticmethod
        def altair_chart(chart, width):
            """One chart."""
            drawn.append((json.loads(chart.to_json()), width))
    frame = pd.DataFrame({"a": [83.0, 84.0, 85.0], "b": [90.0, None, 91.0]}, index=[pd.Timestamp("2026-12-21").date(), pd.Timestamp("2026-12-22").date(), pd.Timestamp("2026-12-23").date()])
    page_charts.line(St, frame, "rupees")
    page_charts.line(St, frame[["a"]], "rupees")
    (both, width), (one, _) = drawn
    points = [r for rows in both["datasets"].values() for r in rows]
    assert width == "stretch" and len(points) == 5 and {r["line"] for r in points} == {"a", "b"} and {r["figure"] for r in points} == {83.0, 84.0, 85.0, 90.0, 91.0}
    assert both["encoding"]["y"]["scale"] == {"zero": False} and both["encoding"]["y"]["title"] == "rupees"
    assert both["encoding"]["color"]["legend"] == {"orient": "bottom", "labelLimit": 0} and one["encoding"]["color"]["legend"] is None


def test_a_currency_rate_keeps_its_four_decimals_under_the_mouse():
    """1.0401 and 1.0449 are both 1.04 with two."""
    shown = []
    page = SimpleNamespace(altair_chart=lambda chart, **_: shown.append(chart.to_dict()["encoding"]["tooltip"][2]["format"]))
    frame = pd.DataFrame({"EURUSD": [1.0401, 1.0449]}, index=["2026-12-23", "2026-12-24"])
    page_charts.line(page, frame, "dollars", decimals=4)
    page_charts.line(page, frame, "dollars")
    assert shown == [",.4f", ",.2f"]


def test_the_days_under_the_chart_are_days_of_the_table():
    """Ten sessions: at most eight labels, each a day that is in the table; two years: month and year."""
    shown = []
    page = SimpleNamespace(altair_chart=lambda chart, **_: shown.append(chart.to_dict()["encoding"]["x"]["axis"]))
    for days in (pd.bdate_range("2026-12-14", periods=10), pd.bdate_range("2025-01-01", periods=500)):
        page_charts.line(page, pd.DataFrame({"a": range(len(days))}, index=days.date), "x")
        assert len(shown[-1]["values"]) <= 8 and {(v["year"], v["month"], v["date"]) for v in shown[-1]["values"]} <= {(d.year, d.month, d.day) for d in days}
    assert [a["format"] for a in shown] == ["%d %b", "%b %Y"]


def test_every_name_of_a_bar_chart_is_written_out():
    """Largest first, long names not cut or left out, a blank figure no bar."""
    drawn = []
    page_charts.bars(SimpleNamespace(altair_chart=lambda chart, width: drawn.append(chart.to_dict())), pd.Series({"Automobile and Auto Components": -0.4, "Fast Moving Consumer Goods": 1.2, "Realty": None}))
    (chart,) = drawn
    assert chart["encoding"]["y"]["sort"] == "-x" and chart["encoding"]["y"]["axis"] == {"labelLimit": 320, "labelOverlap": False} and chart["height"] == {"step": 24}
    assert [r["name"] for r in next(iter(chart["datasets"].values()))] == ["Automobile and Auto Components", "Fast Moving Consumer Goods"]

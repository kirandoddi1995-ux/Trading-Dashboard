"""large_then on invented prices: the list of a month knows nothing of it, a company that left is in it, a split is no departure."""
import json

import numpy as np
import pandas as pd
import pytest

import large_then as lt
import month_model as mm

DAYS = pd.bdate_range("2020-06-01", "2025-03-07")
C0, C1, C2, C3, C4, C5 = NAMES = [f"INE00{n}A01011" for n in range(6)]          # a company is called by the first share code it was seen with


@pytest.fixture(scope="module")
def world():
    """Six companies, the first the most traded. C1 leaves in June 2023, C2 gets a new share code in 2024."""
    rng, names = np.random.default_rng(3), NAMES
    opened = pd.DataFrame(100.0, index=DAYS, columns=names)
    close = opened * (1 + rng.normal(0, 0.01, opened.shape))
    close[C1] = opened[C1] * 0.99
    value = pd.DataFrame(np.tile(np.arange(6, 0, -1) * 1e9, (len(DAYS), 1)), index=DAYS, columns=names)
    for x in (opened, close, value):
        x.loc["2023-06-10":, C1] = np.nan
    companies = mm.Companies()
    companies.day("2022-01-03", [(f"C{i}", code) for i, code in enumerate(names)])
    companies.day("2024-01-03", [("C2", "INE002A01029")])
    return companies, {"open": opened, "close": close, "value": value}


def test_a_company_that_left_is_in_the_months_before(world):
    """The three most traded of the time; after it left, the next one follows."""
    _, t = world
    found = lt.lists(t["close"], t["value"], stocks=3)
    assert len(found) == 37 and found[pd.Period("2022-01")] == [C0, C1, C2] and found[pd.Period("2025-01")] == [C0, C2, C3]


def test_a_month_does_not_decide_its_own_list(world):
    """Other values from 1 March 2023 on: the list of March is the same, a later one is not."""
    _, t = world
    other = t["value"].copy()
    other.loc["2023-03-01":, C5] = 1e12
    a, b = (lt.lists(t["close"], v, stocks=3) for v in (t["value"], other))
    assert a[pd.Period("2023-03")] == b[pd.Period("2023-03")] and b[pd.Period("2023-12")][0] == C5 != a[pd.Period("2023-12")][0]


def test_a_new_share_code_is_no_departure(world):
    """C2's new code is on today's list; C1 is on none, so its last code is asked for."""
    companies, t = world
    today = {"C0": "NSE_EQ|INE000A01011", "C2": "NSE_EQ|INE002A01037"}
    found = lt.lists(t["close"], t["value"], stocks=3)
    gone = lt.missing(companies, found, today)
    assert gone[pd.Period("2022-01")] == [C1] and gone[pd.Period("2025-01")] == [C3]
    assert lt.keys(companies, [C1, C2], today) == {C1: "NSE_EQ|INE001A01011", C2: "NSE_EQ|INE002A01037"}


def test_the_report_counts_and_names_nobody(world, monkeypatch):
    """The one that left fell 1% within every day: without it the average looks better. No name in the text."""
    companies, t = world
    monkeypatch.setattr(lt.lists, "__defaults__", (lt.FIRST, lt.LAST, 3))
    today = {f"C{n}": f"NSE_EQ|INE00{n}A01011" for n in (0, 2, 3)}
    said = lt.report(companies, t, today, today, lambda key, a, b: pd.DataFrame() if "INE001A" in key else None)
    assert said["months"] == 37 and said["different_companies"] == 4 and said["not_on_todays_list"] == said["of_these_no_longer_known_to_us"] == 1
    assert said["minutes"] == {"with_minutes": 0, "without": 1, "unread": 0} and said["open_to_close_pct"]["difference"] > 0.1 and said["missing_share_pct"]["first_month"] == 33.3 and said["missing_share_pct"]["last_month"] == 0
    assert "INE" not in json.dumps(said)


def test_without_keys_nothing_is_read(monkeypatch):
    """It stops at once."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert lt.main(["--check"]) == 2

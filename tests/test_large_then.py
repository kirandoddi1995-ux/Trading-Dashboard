"""large_then on an invented history: who had futures when, new symbols, a company that vanished, and what today's list hides."""
import datetime as dt
import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import large_then as lt

HISTORY = "date,stocks,added,removed\n2021-12-31,3,A OLD GONE,\n2022-02-15,3,NEW,GONE\n2023-05-02,2,,A\n"
RENAMES = json.dumps({"renames": [{"old": "OLD", "new": "MID"}, {"old": "MID", "new": "B"}]})
TEXTS = dict(zip(lt.FILES, (HISTORY, RENAMES), strict=True))


def test_the_list_of_a_month_is_the_one_known_on_its_first_day():
    """GONE leaves on 15 February: still there in February, not in March. A symbol is taken to its newest name."""
    months = lt.Then(TEXTS).months()
    assert len(months) == 37 and months[pd.Period("2022-02")] == {"A", "B", "GONE"} and months[pd.Period("2022-03")] == {"A", "B", "NEW"} and months[pd.Period("2025-01")] == {"B", "NEW"}


def test_a_history_that_does_not_add_up_is_refused():
    """One stock too many on a day; and names that point at each other end somewhere."""
    with pytest.raises(RuntimeError, match="2022-02-15"):
        lt.Then(TEXTS | {next(iter(lt.FILES)): HISTORY.replace("2022-02-15,3", "2022-02-15,4")})
    circle = lt.Then(dict(zip(lt.FILES, (HISTORY, json.dumps({"renames": [{"old": "X", "new": "Y"}, {"old": "Y", "new": "X"}]})), strict=True)))
    assert circle.name("X") in {"X", "Y"}


def test_only_the_state_that_was_looked_at_is_accepted(monkeypatch):
    """The checksum of each file, and the answer's status."""
    texts = {name: text.encode() for name, text in TEXTS.items()}
    monkeypatch.setattr(lt, "FILES", {name: hashlib.sha256(body).hexdigest() for name, body in texts.items()})
    get = lambda url, timeout, status=200, more=b"": SimpleNamespace(status_code=status, content=texts[url.removeprefix(lt.STATE)] + more)
    assert lt.fetch(get) == TEXTS
    for bad in ({"status": 404}, {"more": b"x"}):
        with pytest.raises(RuntimeError, match="not the one"):
            lt.fetch(lambda url, timeout, bad=bad: get(url, timeout, **bad))


def test_the_report_says_what_todays_list_hides(monkeypatch):
    """A fell 1% within every day and is not on today's list; LATE rose 1% and came only later; GONE is known to nobody. The average on today's list is better by what neither had any skill in."""
    days = pd.bdate_range("2021-12-20", "2025-01-31")
    flat = lambda gain: pd.DataFrame({"Open": 100.0, "Close": 100.0 + gain}, index=days)
    bars = {"A": flat(-1.0), "B": flat(0.0), "NEW": flat(0.0), "LATE": flat(1.0)}
    fresh = {s: f"NSE_EQ|{s}" for s in bars}
    said = lt.report(lt.Then(TEXTS), frozenset({"OLD", "NEW", "LATE"}), fresh, lambda asked: {s: bars[s] for s in asked})
    assert said["companies_of_the_time"] == 4 and said["missing_from_todays_list"] == 2 and said["missing_with_prices"] == said["missing_known_to_nobody"] == 1 and said["missing_not_answered"] == 0
    silent = lt.report(lt.Then(TEXTS), frozenset({"OLD", "NEW", "LATE"}), fresh, lambda asked: {s: bars[s] for s in asked if s != "A"})
    assert silent["missing_with_prices"] == 0 and silent["missing_known_to_nobody"] == silent["missing_not_answered"] == 1
    assert said["on_todays_list_but_not_in_the_first_month"] == 2 and said["missing_share_pct"] == {"first_month": 66.7, "mean": round(100 * (2 * 2 + 15) / 3 / 37, 1), "last_month": 0.0}
    day = said["average_day_pct"]["open_to_close"]
    assert day["todays_list"] == pytest.approx(1 / 3, abs=1e-3) and day["of_the_time"] < 0 and day["difference"] == pytest.approx(day["todays_list"] - day["of_the_time"], abs=2e-4)
    assert said["average_day_pct"]["close_to_close"]["difference"] == 0 and not any(s in json.dumps(said) for s in ("GONE", "LATE", "NEW"))


def test_a_day_that_steps_too_far_is_left_out():
    """A missed split is no fall of a half."""
    days = pd.bdate_range("2022-01-03", periods=3)
    bars = {"B": pd.DataFrame({"Open": [100.0, 100.0, 50.0], "Close": [100.0, 100.0, 50.0]}, index=days)}
    out = lt.moves(bars, {pd.Period("2022-01"): frozenset({"B"})}, frozenset({"B"}))
    assert out["close_to_close"]["of_the_time"] == 0 and np.isfinite(out["open_to_close"]["difference"])


def test_without_keys_nothing_is_read(monkeypatch):
    """It stops at once."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert lt.main(["--check"]) == 2 and lt.END < dt.date(2025, 3, 1)

"""PREREG24 on invented bars: the figure by hand, the three verdicts, days that do not count, the period, and nothing but counts from the check."""
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import buy_hour as bh

ROOT = Path(__file__).resolve().parents[1]
MINUTES = ("09:16", "09:20", "09:30", "10:00", "15:15")


def made(drift=0.0, days=760, stocks=80, seed=3):
    """Bars whose mean move from 09:20 to 15:15 is `drift` percent."""
    rng = np.random.default_rng(seed)
    index, names = pd.bdate_range(bh.FIRST, periods=days), [f"S{i}" for i in range(stocks)]
    market = rng.normal(0, 0.5, (days, 1))
    start = pd.DataFrame(100.0 + rng.normal(0, 1, (days, stocks)), index=index, columns=names)
    end = start * (1 + (market + rng.normal(0, 1, (days, stocks)) + drift) / 100)
    return {m: (end if m == "15:15" else start) for m in MINUTES}


def test_the_figure_by_hand():
    """Two stocks count for nothing; sixty make a session: the mean of their moves."""
    index, names = pd.bdate_range("2024-01-01", periods=2), [f"S{i}" for i in range(60)]
    start = pd.DataFrame(100.0, index=index, columns=names)
    end = pd.DataFrame(np.where(np.arange(60) < 30, 99.0, 100.5), index=names, columns=index[:1]).T.reindex(index)
    end.iloc[1, :2] = 50.0          # two stocks on the second day
    x = bh.moves({"09:20": start, "15:15": end}, "09:20")
    assert list(x.index) == [index[0]] and x.mean(axis=1).iloc[0] == pytest.approx(-0.25)


@pytest.mark.parametrize("drift,status", [(-0.12, "LATER IS CHEAPER"), (0.12, "EARLIER IS CHEAPER"), (0.0, "NOT SHOWN")])
def test_the_three_verdicts(drift, status):
    """A steady tenth of a percent is found in either direction; none is not."""
    out = bh.look(made(drift))
    assert out["status"] == status and out["low"] < out["mean_pct"] < out["high"] and out["sessions"] == 760 and out["purchases"] == 760 * 80
    assert set(out["described"]["years"]) == {"2022", "2023", "2024"} and set(out["described"]["from"]) == {"09:16", "09:30", "10:00"} and json.dumps(out)


def test_too_few_sessions_give_no_verdict():
    """Not a figure either."""
    assert bh.look(made(-0.5, days=600)) == {"version": bh.VERSION, "sessions": 600, "purchases": 48000, "status": "NO VERDICT"}


def test_the_check_tells_counts_only():
    """How many days and stocks."""
    assert bh.seen(made(days=10)) == {"version": bh.VERSION, "weekdays_with_bars": 10, "of_them_enough_stocks": 10, "stocks_a_day": 80.0}


@pytest.mark.parametrize("mode,first", [("--check", "2024-11-01"), ("--study", "2022-01-03")])
def test_only_the_registered_period_and_stocks_are_asked_for(monkeypatch, capsys, mode, first):
    """The 100 most traded of the F&O stocks, from the first to the last registered day; a stock's name is never printed."""
    import alert_rule_study
    import fundamental_load
    asked = {}
    names = [f"NAME{i}" for i in range(120)]

    def prices(read, tries, days):
        """Keeps what was asked."""
        asked.update(tries=tries, days=days)
        return {m: x.set_axis([f"NAME{i}" for i in range(80)], axis=1) for m, x in made(-0.12).items()}
    monkeypatch.setattr(bh.wt, "prices", prices)
    today = pd.Timestamp.now(tz="Asia/Kolkata").date()
    rows = [(n, float(i), 20, today) for i, n in enumerate(names)] + [("NEW", 1e9, 3, today), ("OLD", 1e9, 20, today - pd.Timedelta(days=9))]          # too short, too old

    class Db:
        """The usual traded values; it has no more than `connect`, as the real one."""

        def __init__(self, url):
            """Any address."""

        @contextmanager
        def connect(self):
            """One connection."""
            yield SimpleNamespace(execute=lambda sql, args: SimpleNamespace(fetchall=lambda: rows))
    monkeypatch.setattr(fundamental_load, "Db", Db)
    monkeypatch.setattr(alert_rule_study, "stock_keys", lambda repo, day: {n: f"NSE_EQ|{n}" for n in [*names[:110], "NEW", "OLD"]})
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    assert bh.main([mode]) == 0
    out = capsys.readouterr().out
    assert len(asked["tries"]) == 100 and "NAME109" in asked["tries"] and "NAME9" not in asked["tries"] and "NAME119" not in asked["tries"] and str(asked["days"][0].date()) == first and str(asked["days"][-1].date()) == "2025-01-31"
    assert "NAME" not in out and ("mean" in out) == (mode == "--study")


def test_failures_are_told_by_kind(monkeypatch, caplog):
    """No address in the log; nothing starts without the settings."""
    import fundamental_load

    class Db:
        """Breaks."""

        def __init__(self, url):
            """Any address."""

        @contextmanager
        def connect(self):
            """Fails with its address."""
            raise OSError("postgresql://secret")
            yield
    monkeypatch.setattr(fundamental_load, "Db", Db)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "T")
    assert bh.main(["--check"]) == 1 and "secret" not in caplog.text
    monkeypatch.delenv("DATABASE_URL")
    assert bh.main(["--check"]) == 2


def test_the_rules_and_the_program_agree():
    """Numbers of the rules file, and a job by hand on main only."""
    rules = (ROOT / "PREREG24_HOUR_TO_BUY_2026-12-28.md").read_text(encoding="utf-8")
    assert all(x in rules for x in ("3 January 2022", "31 January 2025", "at least 60 of the stocks", "needs 700 such sessions", "blocks of 5, 21 and 63 sessions, 10,000 draws, seed 20261228, points 0.15625% and 99.84375%")) and bh.rl.DRAWS == 10_000
    job = (ROOT / ".github/workflows/buy-hour.yml").read_text(encoding="utf-8")
    assert "schedule" not in job and "refs/heads/main" in job and 'python buy_hour.py "--$MODE"' in job

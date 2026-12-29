"""PREREG33, on invented trades only."""
import datetime as dt
import json

import numpy as np
import pandas as pd

import picture_lab as pl
import picture_wide as pw


def trades(mean: float, a_month: int = 14, stocks: int = 20, later: float | None = None) -> pd.DataFrame:
    """So many trades in every month, spread over the stocks."""
    rng, rows = np.random.default_rng(3), []
    for n, month in enumerate(pd.period_range(pl.FIRST, pl.LAST, freq="M")):
        for k in range(a_month):
            rows.append({"when": dt.date(month.year, month.month, 5 + k), "side": 1 if k % 2 else -1, "made": rng.normal(mean, 0.4), "later": rng.normal(mean if later is None else later, 0.4), "lot": rng.normal(0, 0.4), "stock": f"S{(n + k) % stocks}"})
    return pd.DataFrame(rows)


def test_a_good_picture_is_a_candidate_and_chance_is_not(monkeypatch):
    """Good in all; no better than chance; good only at the first candle; good through one stock only; too few."""
    monkeypatch.setattr(pw, "DRAWS", 20_000)
    monkeypatch.setattr(pw, "LEVEL", 0.001)
    good = pw.look(trades(1.0))
    assert good["status"] == "CANDIDATE" and good["described"]["trades"] == 37 * 14 and json.dumps(good)
    assert pw.look(trades(0.2))["status"] == "NOT SHOWN"
    fast = pw.look(trades(1.0, later=0.1))
    assert fast["status"] == "NOT SHOWN" and fast["critic"]["one candle later"] < 0
    one = trades(0.0, stocks=14)
    one.loc[one["stock"] == "S3", "made"] = 12.0
    alone = pw.look(one)
    assert alone["month_after_cost"] > 0.5 and alone["critic"]["without its best stock"] < 0 and alone["status"] == "NOT SHOWN"
    assert pw.look(trades(1.0).iloc[5:]) == {"status": "TOO FEW", "trades": 37 * 14 - 5, "fewest_a_month": 9}


def test_only_the_second_picture_is_kept_with_its_stock(monkeypatch):
    """The other picture's trades are thrown away; the counts of all stocks are added up."""
    def one(keys, read, first, last):
        """What the shared program gives for one stock."""
        assert len(keys) == 1
        line = {"when": first, "side": 1, "made": 0.5, "later": None, "lot": 0.1}
        return {pl.RULES[0]: [line, line], pl.RULES[1]: [line]}, None, {"stocks": 1, "sessions": 5, "left_out": 0, "months": 37, "unread": 1}
    monkeypatch.setattr(pl, "gather", one)
    found, count = pw.gather({f"S{n}": "k" for n in range(11)}, lambda *a: None, pl.FIRST, pl.LAST)
    assert len(found) == 11 and found["stock"].nunique() == 11 and count == {"stocks": 11, "sessions": 55, "left_out": 0, "months": 407, "unread": 11}


def test_without_keys_nothing_is_read(monkeypatch):
    """It stops at once."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert pw.main(["--study"]) == 2

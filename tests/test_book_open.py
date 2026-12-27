"""book_open on an invented market: the time of the day, one row a day, what a book is, and nothing stored from half an answer."""
import datetime as dt
import json
from pathlib import Path

import pytest

import book_open as bo

NOW = dt.datetime(2026, 12, 28, 9, 21, 10, tzinfo=bo.IST)


def quote(**changes):
    """A stock at 100 with two buyers and one seller, the other levels empty as the provider sends them."""
    empty = {"price": 0.0, "quantity": 0, "orders": 0}
    return {"last_price": 100.0, "last_trade_time": str(int(NOW.timestamp() * 1000)), "ohlc": {"open": 101.0}, "total_buy_quantity": 900.0, "total_sell_quantity": 400.0,
            "depth": {"buy": [{"price": 99.9, "quantity": 30}, {"price": 99.8, "quantity": 20}, empty], "sell": [{"price": 100.1, "quantity": 10}, empty]}} | changes


class Store:
    """Keeps what is inserted."""

    def __init__(self, there=False):
        """`there`: today's row exists."""
        self.there, self.rows, self.rowcount = there, [], 1

    def connect(self):
        """Itself."""
        return self

    def __enter__(self):
        """Itself."""
        return self

    def __exit__(self, *a):
        """Nothing to close."""
        return False

    def execute(self, sql, values):
        """The one question or the one insert."""
        if sql == bo.STORED_SQL:
            return self
        self.rows.append(values)
        return self

    def fetchall(self):
        """Is the row there?"""
        return [(1,)] if self.there else []

    def commit(self):
        """Nothing."""


KEYS = {f"S{n}": f"K{n}" for n in range(10)}


def go(store, quotes=None, at=NOW, **answer):
    """One run with these quotes."""
    return bo.run(store, lambda day: KEYS, lambda keys: {"read_at": at.timestamp(), "quotes": dict.fromkeys(KEYS, quote()) if quotes is None else quotes} | answer, NOW)


@pytest.mark.parametrize("clock, wanted", [("2026-12-28 09:19:29", False), ("2026-12-28 09:19:30", True), ("2026-12-28 09:35:00", True), ("2026-12-28 09:36:00", False), ("2026-12-27 09:21:00", False)])
def test_the_time_of_the_day(clock, wanted):
    """09:19:30 to 09:35 on a weekday."""
    assert bo.in_window(dt.datetime.fromisoformat(clock).replace(tzinfo=bo.IST).astimezone(dt.UTC)) is wanted


def test_a_book():
    """Best prices, five levels and all orders of each side; an empty side is 0; yesterday's trade or a broken figure is no book."""
    day = NOW.date()
    assert bo.one(quote(), day) == {"p": 100.0, "o": 101.0, "b": 99.9, "a": 100.1, "b5": 50, "a5": 10, "tb": 900, "ts": 400}
    locked = bo.one(quote(depth={"buy": quote()["depth"]["buy"], "sell": []}, total_sell_quantity=0), day)
    assert locked["a"] == 0 and locked["a5"] == 0 and locked["ts"] == 0
    old = str(int((NOW - dt.timedelta(days=1)).timestamp() * 1000))
    for bad in ({"last_trade_time": old}, {"depth": None}, {"last_price": None}, {"last_price": float("nan")}, {"total_buy_quantity": None}, {"ohlc": {}}, {"total_sell_quantity": float("inf")}, {"last_price": float("inf")}, {"ohlc": {"open": float("inf")}}, {"total_buy_quantity": -1},
                *({"depth": {"buy": [{"price": p, "quantity": q}], "sell": []}} for p, q in ((float("nan"), 5), (float("inf"), 5), (99.0, -5), (99.0, None)))):
        assert bo.one(quote(**bad), day) is None, bad


def test_one_row_a_day_and_nothing_from_half_an_answer():
    """Stored once with the time of the answer; there already, late, refused or thin: nothing."""
    store = Store()
    assert go(store) == "10 of 10 books of 09:21:10 stored"
    (lane, version, day, members, universe, at), = store.rows
    assert (lane, version, day, universe, at) == ("models", "book-open-v1", NOW.date(), "[]", NOW) and json.loads(members)[0] == {"s": "S0"} | bo.one(quote(), NOW.date())
    assert go(there := Store(there=True)) == "stored already" and not there.rows
    assert go(late := Store(), at=NOW + dt.timedelta(minutes=20)) == "the answer came too late" and not late.rows
    for wrong in ({"error": "HTTP_429"}, {"quotes": {k: quote() for k in list(KEYS)[:7]}}):
        with pytest.raises(RuntimeError, match="HTTP_429|only 7 of 10"):
            go(thin := Store(), **wrong)
        assert not thin.rows


def test_the_command(monkeypatch, caplog):
    """Outside the window it ends without a setting; inside it needs both; a holiday is nothing wrong; a failure shows no text of the driver."""
    import fundamental_load as fl
    import intraday_ltp as ltp

    class Clock(dt.datetime):
        """A clock that can be set."""

        at = NOW + dt.timedelta(hours=1)

        @classmethod
        def now(cls, tz=None):
            """The set time."""
            return cls.at.astimezone(tz)
    monkeypatch.setattr(bo.dt, "datetime", Clock)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    caplog.set_level("INFO")
    assert bo.main() == 0
    Clock.at = NOW
    assert bo.main() == 2
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "SYNTHETIC")
    monkeypatch.setattr(fl, "Db", lambda url: None)
    monkeypatch.setattr(ltp, "in_window", lambda now: (False, "NSE holiday"))
    assert bo.main() == 0 and "NSE holiday" in caplog.text
    monkeypatch.setattr(ltp, "in_window", lambda now: (True, "ok"))
    monkeypatch.setattr(bo, "run", lambda *a: "10 of 10 books stored")
    assert bo.main() == 0 and "10 of 10" in caplog.text

    def broken(*a):
        """A driver that tells too much."""
        raise ValueError("postgresql://secret")
    monkeypatch.setattr(bo, "run", broken)
    assert bo.main() == 1 and "secret" not in caplog.text and "ValueError" in caplog.text
    monkeypatch.setattr(bo, "run", lambda *a: (_ for _ in ()).throw(RuntimeError("only 7 of 10")))
    assert bo.main() == 1 and "only 7 of 10" in caplog.text


def test_the_job_runs_it_after_the_snapshot():
    """A step of its own, also when the snapshot failed, never in a dry run or when storage said no."""
    job = (Path(bo.__file__).parent / ".github/workflows/intraday-ltp.yml").read_text(encoding="utf-8")
    last = job[job.rindex("      - name:"):]
    assert last.count("run: ") == 1 and "run: python book_open.py\n" in last and "if: ${{ !cancelled() && env.REAL_RUN == 'true' && steps.admission.outcome == 'success' }}" in last and last.count("secrets.") == 2
    assert job.index("run: python intraday_ltp.py\n") < job.rindex("      - name:")

"""The live app's contract lists: a failed download is never kept for the day, and an expired future is never the nearest one."""
import ast
import datetime
import functools
import logging
import types
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st

TREE = ast.parse((Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8"))
WANTED = {"LIST_DAY_STARTS", "FAILED_LOAD_WAIT", "IST", "_failed_loads", "kept_for_the_day", "get_upstox_instrument_master", "get_futures_instruments", "get_nearest_future_row", "get_mcx_instrument_dictionary",
          "get_mcx_futures_instruments", "get_fo_stock_symbols"}
NOW = datetime.datetime(2026, 12, 30, 9, 30)          # IST, the morning after a monthly expiry


@pytest.fixture
def app():
    """The app's loaders with a clock and a download the test controls."""
    st.cache_data.clear()
    st.cache_resource.clear()
    state = types.SimpleNamespace(now=NOW, ticks=1000.0, fail=False, asked=[], meanwhile=lambda: None)

    class Clock(datetime.datetime):
        """`datetime.now` as the test sets it."""
        @classmethod
        def now(cls, tz=None):
            """The test's time."""
            return state.now

    class Session:
        """Stands in for the web session."""
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def request(session, method, url, timeout):
        """The contract file, or a failure."""
        state.asked.append(url)
        state.meanwhile()
        if state.fail:
            raise ConnectionError("down")
        return types.SimpleNamespace(content=state.body.encode(), raise_for_status=lambda: None)

    def ms(day):
        """Expiry as Upstox writes it: the last second of the day in India."""
        return int(datetime.datetime.fromisoformat(day + "T18:29:59+00:00").timestamp() * 1000)
    import json
    state.body = json.dumps([{"segment": seg, "exchange": seg[:3], "instrument_type": "FUT", "trading_symbol": f"{name} {day}", "instrument_key": f"{seg}|{name}{day}", "underlying_symbol": name, "underlying_type": kind, "expiry": ms(day), "lot_size": 65}
                             for seg, name, kind in (("NSE_FO", "NIFTY", "INDEX"), ("NSE_FO", "INFY", "EQUITY"), ("MCX_FO", "GOLD", "COM")) for day in ("2026-12-29", "2026-12-30", "2027-01-25")])
    clock = types.SimpleNamespace(datetime=Clock, timezone=datetime.timezone, timedelta=datetime.timedelta)
    nodes = [n for n in TREE.body if getattr(n, "name", None) in WANTED or (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in WANTED)]
    import gzip
    scope = {"st": st, "pd": pd, "json": json, "gzip": gzip, "functools": functools, "datetime": clock, "time": types.SimpleNamespace(monotonic=lambda: state.ticks), "LOGGER": logging.getLogger("t"), "instrument_dict": {"INFY": "k"},
             "get_robust_session": lambda total_retries: Session(), "observability": types.SimpleNamespace(observed_request=request)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(Path(__file__).resolve().parents[1] / "app.py"), "exec"), scope)
    state.f = types.SimpleNamespace(**{k: scope[k] for k in WANTED if callable(scope.get(k))})
    yield state
    st.cache_data.clear()
    st.cache_resource.clear()


def test_a_failed_download_is_tried_again_after_a_minute_and_not_before(app):
    """It used to be kept for 24 hours. The lists built from it follow: all empty, then all there."""
    app.fail = True
    assert app.f.get_futures_instruments().empty and app.f.get_fo_stock_symbols() == [] and len(app.asked) == 1
    app.fail = False
    app.ticks += 59
    assert app.f.get_futures_instruments().empty and len(app.asked) == 1
    app.ticks += 1
    assert len(app.f.get_futures_instruments()) == 6 and app.f.get_fo_stock_symbols() == ["INFY"] and len(app.asked) == 2


def test_a_good_answer_is_kept_until_seven_the_next_morning(app):
    """One download a day, each loader with its own answer though they share one cache."""
    assert len(app.f.get_futures_instruments()) == 6 and app.f.get_fo_stock_symbols() == ["INFY"]
    app.now = datetime.datetime(2026, 12, 31, 6, 59)
    assert len(app.f.get_futures_instruments()) == 6 and len(app.asked) == 1
    app.now = datetime.datetime(2026, 12, 31, 7, 0)
    app.f.get_futures_instruments()
    assert len(app.asked) == 2
    assert len(app.f.get_mcx_futures_instruments()) == 3 and app.f.get_mcx_instrument_dictionary()["GOLD 2026-12-30"] == "MCX_FO|GOLD2026-12-30" and len(app.asked) == 3


def test_an_empty_or_broken_file_is_a_failure(app):
    """No instruments, no JSON, or a needed column gone: nothing kept."""
    for body in ("[]", "<html>", app.body.replace("instrument_key", "key")):
        app.body = body
        app.ticks += 100
        assert app.f.get_upstox_instrument_master("NSE").empty
    assert len(app.asked) == 3


def test_a_failure_never_hides_a_list_another_run_got_meanwhile(app):
    """This download breaks after another page run got the list: no minute's wait. And a success ends the wait that an earlier failure began."""
    key = ("get_upstox_instrument_master", ("NSE",))
    app.fail, app.meanwhile = True, lambda: app.f._failed_loads().update({key: (float("-inf"), app.ticks + 1)})
    assert app.f.get_upstox_instrument_master("NSE").empty
    app.fail, app.meanwhile = False, lambda: None
    app.ticks += 2
    assert len(app.f.get_upstox_instrument_master("NSE")) == 9 and len(app.asked) == 2
    app.meanwhile = lambda: app.f._failed_loads().update({("get_upstox_instrument_master", ("MCX",)): (app.ticks, float("-inf"))})
    assert len(app.f.get_upstox_instrument_master("MCX")) == 9 == len(app.f.get_upstox_instrument_master("MCX"))


def test_the_nearest_future_is_never_an_expired_one(app):
    """29 December has passed; 30 December trades today. The day after that it is January; when all have passed, none."""
    table = app.f.get_futures_instruments()
    assert app.f.get_nearest_future_row(table, "NIFTY")["tradingsymbol"] == "NIFTY 2026-12-30"
    app.now = datetime.datetime(2026, 12, 31, 9, 30)
    assert app.f.get_nearest_future_row(table, "NIFTY")["tradingsymbol"] == "NIFTY 2027-01-25"
    app.now = datetime.datetime(2027, 1, 26, 9, 30)
    assert app.f.get_nearest_future_row(table, "NIFTY") is None and app.f.get_nearest_future_row(table, "NOPE") is None

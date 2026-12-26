"""Faults found by reading the main app file on 26 Dec 2026, each with the case that showed it."""
from __future__ import annotations

import datetime
import logging
from contextlib import nullcontext
from types import SimpleNamespace

import pandas as pd
import pytest

from tests.test_audit_fixes import SOURCE, app_functions


def test_a_database_that_is_away_costs_one_event_and_not_fifty():
    """Five events wait, the database refuses: one is tried and put back; the page goes on."""
    tried, queued = [], []

    def refuse(event):
        """The database is away."""
        tried.append(event["idempotency_key"])
        raise ConnectionError("away")
    ledger = SimpleNamespace(pending_deliveries=lambda **kw: [{"idempotency_key": str(i)} for i in range(5)], mark_delivered=None, queue_delivery=lambda event, why: queued.append((event["idempotency_key"], why)))
    flush = app_functions("_flush_evidence_outbox", DURABLE_REPOSITORY=SimpleNamespace(configured=True), EVIDENCE_LEDGER=ledger, _append_durable_with_retry=refuse)["_flush_evidence_outbox"]
    assert flush() == {"delivered": 0, "failed": 1} and tried == ["0"] and queued == [("0", "ConnectionError")]


def test_a_feed_that_is_down_for_a_day_is_still_tried_again():
    """2 to the power of 2000 is no float: the wait stays 60 seconds."""
    started = []

    class Thread:
        """Records that a connection was started."""

        def __init__(self, **kw):
            """Nothing to keep."""

        def start(self):
            """The one call that counts."""
            started.append(1)
    buffer = app_functions("MarketDataBuffer", threading=SimpleNamespace(RLock=lambda: nullcontext(), Lock=lambda: nullcontext(), Thread=Thread))["MarketDataBuffer"]("t")
    buffer.consecutive_failures = 2000
    buffer._ensure_connection()
    assert started == [1]


def universe(frame):
    """The symbol list of an invented instrument master, and the names that were archived."""
    archived = []
    store = SimpleNamespace(archive_universe=lambda rows, **kw: archived.extend(rows["tradingsymbol"]) or {"date": 1, "count": 1, "complete": True, "changed": False})
    names = app_functions("get_full_nse_instrument_dictionary", get_upstox_instrument_master=lambda exchange: frame, PIT_STORE=store,
                          DURABLE_REPOSITORY=SimpleNamespace(configured=False), IST=datetime.timezone.utc)["get_full_nse_instrument_dictionary"]()
    return names, archived


def test_a_share_whose_name_starts_with_a_digit_can_be_picked_and_a_bond_cannot():
    """360ONE has futures and options; 1003IIFL29 is a bond of a company. The archived universe stays as the collector's."""
    frame = pd.DataFrame([("AAA", "k1", "INE001A01036"), ("360ONE", "k2", "INE466L01038"), ("1003IIFL29", "k3", "INE530B07187")], columns=["tradingsymbol", "instrument_key", "isin"]).assign(exchange="NSE_EQ", instrument_type="EQ")
    names, archived = universe(frame)
    assert names == {"AAA": "k1", "360ONE": "k2"} and archived == ["AAA"]
    assert universe(frame.drop(columns="isin"))[0] == {"AAA": "k1"}


@pytest.mark.parametrize("answer", [429, 500, None])
def test_a_refused_contract_list_is_not_kept_as_no_contracts(answer):
    """The kept function raises, so nothing is kept; the caller gets an empty list for now."""
    import requests

    def ask(*args, **kwargs):
        """A refusal, or no answer at all."""
        if answer is None:
            raise requests.ConnectionError("no answer")
        response = requests.Response()
        response.status_code = answer
        return response
    got = app_functions("_option_contracts_cached", "fetch_option_contracts", get_robust_session=lambda: nullcontext(None), upstox_request=ask, LOGGER=logging.getLogger("t"))
    assert got["fetch_option_contracts"]("K", "t") == [] and got["fetch_option_contracts"]("", "t") == []
    with pytest.raises(requests.RequestException):
        got["_option_contracts_cached"]("K", "t")


def test_the_chart_page_reads_nifty_and_the_idea_shows_its_own_cost():
    """The chart page compares with NIFTY, so it needs its history; the cost shown beside an option idea is the one that was worked out; a backtest that asks for 20 trades reads enough days."""
    assert '_NEEDS_NIFTY_HISTORY = selected_tab in {"Equities Screener & Risk", "SMC & Technical Analysis"}' in SOURCE
    assert "cost_bps=70.0" not in SOURCE and '"round_trip_cost_bps": 70.0' not in SOURCE and SOURCE.count('best["cost_bps"]') == 2
    assert "hdf = get_cached_history(key, access_token, days=1200" in SOURCE


def test_a_failed_history_read_is_asked_again_and_a_good_one_is_kept():
    import pandas as pd
    from market_data_gateway import MarketDataGateway
    gateway, answers, calls = MarketDataGateway(), [pd.DataFrame(), pd.DataFrame({"Close": [1.0]})], []

    def load():
        calls.append(1)
        return answers[min(len(calls), 2) - 1]

    assert gateway.history("NSE_EQ|X", 10, load).empty                 # the read failed
    assert len(gateway.history("NSE_EQ|X", 10, load)) == 1             # so the next look asks again
    assert len(gateway.history("NSE_EQ|X", 10, load)) == 1 and len(calls) == 2     # and the good answer is kept

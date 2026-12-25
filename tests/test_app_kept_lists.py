"""The live app's watchlist and volatility rank come from the database, with and without it; the Copilot gets the end of the chat."""
import ast
import datetime
import logging
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import fo_positioning as fop

TREE = ast.parse((Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8"))


def lifted(names, scope):
    """These functions of app.py, run in `scope`."""
    nodes = [n for n in TREE.body if getattr(n, "name", None) in names]
    assert len(nodes) == len(names)
    for n in nodes:
        n.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "app.py", "exec"), scope)
    return SimpleNamespace(**{n: scope[n] for n in names})


class State(dict):
    """Streamlit's session state."""
    __getattr__, __setattr__ = dict.__getitem__, dict.__setitem__


@pytest.mark.parametrize("fails", [False, True])
def test_a_change_of_the_watchlist_is_stored_or_said_to_last_only_for_the_session(fails):
    """Add and take off reach the store; when it is away the list still changes and the note comes up."""
    asked = []

    class Store:
        """The journal's repository."""
        def __init__(self, repository):
            """Nothing to keep."""

        def watch(self, owner, ticker, *, wanted):
            """One change."""
            if fails:
                raise OSError("away")
            asked.append((owner, ticker, wanted))
    st = SimpleNamespace(session_state=State(watchlist=["TCS"], watchlist_kept=True))
    app = lifted(["keep_watchlist"], {"st": st, "PositionRepository": Store, "DURABLE_REPOSITORY": None, "persistent_position_owner": lambda: "me", "LOGGER": logging.getLogger("t")})
    app.keep_watchlist("INFY", True)
    app.keep_watchlist("TCS", False)
    assert st.session_state.watchlist == ["INFY"] and st.session_state.watchlist_kept is not fails
    assert asked == ([] if fails else [("me", "INFY", True), ("me", "TCS", False)])


def test_the_volatility_tile_shows_the_exchange_close_and_its_rank(monkeypatch):
    """21 stored days: 15% is above 15 of the 20 before. A name with one day has no rank; one that is not in the file, or a database that is away, gives N/A."""
    days = [datetime.date(2026, 12, 1) + datetime.timedelta(days=i) for i in range(21)]
    stored = {"chain": [{"symbol": s, "trade_date": days[-1], "detail": {"atm_iv": v}} for s, v in (("NIFTY", 15.0), ("NEW", 30.0), ("BLANK", None))],
              "iv": [{"symbol": "NIFTY", "trade_date": d, "iv": float(i)} for i, d in enumerate(days)]}
    monkeypatch.setattr(fop, "read_chain", lambda repo, day: stored)
    scope = {"fop": fop, "pd": pd, "datetime": datetime, "IST": datetime.timezone.utc, "DURABLE_REPOSITORY": None, "LOGGER": logging.getLogger("t")}
    app = lifted(["_stored_volatility", "volatility_rank"], scope)
    label = "Volatility at the close of 21 Dec"
    assert app.volatility_rank("NIFTY 50") == ("15.0%, above 75% of days", label) and app.volatility_rank("NEW") == ("30.0%", label) and app.volatility_rank("BLANK") == ("N/A", label)
    assert app.volatility_rank("SENSEX")[0] == "N/A"
    monkeypatch.setattr(fop, "read_chain", lambda repo, day: 1 / 0)
    assert app.volatility_rank("NIFTY 50") == ("N/A", "Volatility rank (exchange close)")


def test_the_copilot_gets_the_last_questions_and_answers():
    """Never the greeting first, at most seven, the assistant as "model"; the newest question last."""
    app = lifted(["copilot_turns"], {"COPILOT_TURNS": 7})
    chat = [{"role": "assistant", "content": "Hello"}, {"role": "user", "content": "TCS?"}]
    assert app.copilot_turns(chat) == [{"role": "user", "parts": [{"text": "TCS?"}]}] and app.copilot_turns(chat[:1]) == []
    for i in range(5):
        chat += [{"role": "assistant", "content": f"a{i}"}, {"role": "user", "content": f"q{i}"}]
    turns = app.copilot_turns(chat)
    assert [(t["role"], t["parts"][0]["text"]) for t in turns] == [("user", "q1"), ("model", "a2"), ("user", "q2"), ("model", "a3"), ("user", "q3"), ("model", "a4"), ("user", "q4")]

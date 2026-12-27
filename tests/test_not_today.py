"""The list of large stocks that may be weak: for which session it is, how long it is shown, and one read."""
import datetime as dt

import not_today as nt
from tests.test_exchange_view import Repo

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
TEN = [{"symbol": s, "rank": n} for n, s in enumerate(("TCS", "ABB", "INFY"), 1)]


def at(day, hour, minute=0):
    """A moment of December 2026."""
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=IST)


def test_a_list_speaks_of_the_next_session_only():
    """Made on Thursday 24 December: Christmas and the weekend are skipped, it is for Monday until 15:30."""
    thursday = dt.date(2026, 12, 24)
    assert nt.session_of(thursday) == dt.date(2026, 12, 28) and nt.session_of(dt.date(2026, 12, 28)) == dt.date(2026, 12, 29)
    line, names = nt.shown((thursday, TEN), at(26, 12))
    assert line == "For Mon 28 Dec, made from the prices of Thu 24 Dec:" and names == ["ABB", "INFY", "TCS"]
    assert nt.shown((thursday, TEN), at(28, 9))[0].startswith("For today, Mon 28 Dec") and nt.shown((thursday, TEN), at(28, 15, 29))[1]
    line, names = nt.shown((thursday, TEN), at(28, 15, 30))
    assert not names and "The last list was for Mon 28 Dec" in line and nt.shown(None, at(28, 9)) == ("The first list comes on the evening of a trading day.", [])


def test_one_read(monkeypatch):
    """The newest list of this version, or none."""
    repo, asked = Repo(), []
    monkeypatch.setattr(nt.fop, "_read", lambda where, what: asked.append(what) or {"list": [{"list_date": dt.date(2026, 12, 28), "members": TEN}]})
    assert nt.newest(repo) == (dt.date(2026, 12, 28), TEN) and asked == [{"list": (nt.NEWEST_SQL, ("models", "prereg23-v1"))}]
    monkeypatch.setattr(nt.fop, "_read", lambda where, what: {"list": []})
    assert nt.newest(repo) is None
    assert "58 times in 100" in nt.ABOUT and "UNPROVEN" in nt.ABOUT and "did not pay" in nt.ABOUT

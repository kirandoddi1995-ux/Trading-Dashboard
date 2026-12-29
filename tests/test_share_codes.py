"""A stock whose ISIN changed today: pure rules, the stored read, and each page asking the provider for the new code."""
import datetime as dt
from contextlib import contextmanager

import pytest

import nse_industry
import page_stocks
import share_codes as sc

DAY = dt.date(2026, 12, 23)


def repo(rows, seen):
    """A repository answering the codes with `rows` (or raising it)."""
    class Conn:
        """One connection."""
        def execute(self, sql, params=None):
            """Record and answer."""
            seen.append((sql, params))
            return type("Cur", (), {"fetchall": lambda self: rows})()

    class Repo:
        """The repository."""
        def __init__(self, *a, **kw):
            """Record how it was made."""
            seen.append(("made", kw))

        def ensure_schema(self):
            """Record the check."""
            seen.append(("schema", None))

        @contextmanager
        def connect(self):
            """Connect or fail."""
            if isinstance(rows, Exception):
                raise rows
            yield Conn()
    return Repo


def test_only_the_same_company_gets_its_new_code():
    """A split changes the end of the code; another issuer under the same symbol, or a missing or empty code, changes nothing. Names, industries and the order stay, and the input is not altered."""
    members = {"B": {"isin": "INE323A01026", "name": "Bosch"}, "A": {"isin": "INE002A01018", "name": "R"}, "C": {"isin": "INE040A01034", "name": "H"}, "D": {"isin": "INE111A01011", "name": "D"}}
    out = sc.current(members, {"B": "INE323A01034", "A": "INE099Z01018", "D": "", "X": "INE000X01011"})
    assert out == {**members, "B": {"isin": "INE323A01034", "name": "Bosch"}} and list(out) == ["B", "A", "C", "D"] and members["B"]["isin"] == "INE323A01026"


def test_the_read_takes_the_newest_key_of_the_last_ten_days_read_only():
    """The newest day, then the newest observation, wins per stock; only NSE shares."""
    seen = []
    assert sc.read(repo([("B", "NSE_EQ|INE323A01034")], seen)(), DAY) == {"B": "INE323A01034"}
    assert seen[1:] == [("SET TRANSACTION READ ONLY", None), (sc.CODES_SQL, (dt.date(2026, 12, 13),))]
    assert "ORDER BY trading_symbol, as_of_date DESC, observed_at DESC" in sc.CODES_SQL and "DISTINCT ON (trading_symbol)" in sc.CODES_SQL and "'NSE_EQ|'" in sc.CODES_SQL


def test_a_failed_read_gives_no_codes_instead_of_stopping_the_caller():
    """The evening list run and the pages go on with the committed codes."""
    assert sc.read(repo(TimeoutError("down"), [])(), DAY) == {}


@pytest.fixture()
def fresh(monkeypatch):
    """No kept codes; returns a setter of the stored rows and the calls made."""
    import production_repository
    seen = []
    page_stocks.st.cache_data.clear()
    yield lambda rows: monkeypatch.setattr(production_repository, "ProductionRepository", repo(rows, seen)), seen
    page_stocks.st.cache_data.clear()


def test_pages_get_the_new_code_through_the_restricted_role_once(fresh):
    """Read once for several calls, with the role check first; a stock outside the NIFTY 500 is in `codes` only."""
    store, seen = fresh
    first = sorted(nse_industry.members())[0]
    new = nse_industry.members()[first]["isin"][:7] + "09999"
    store([(first, "NSE_EQ|" + new), ("OUTSIDE", "NSE_EQ|INE551W01018")])
    url = "postgresql://app@h/q"
    assert page_stocks.members(url)[first]["isin"] == new and page_stocks.codes(url)["OUTSIDE"] == "INE551W01018" and "OUTSIDE" not in page_stocks.members(url)
    assert [s for s, _ in seen] == ["made", "schema", "SET TRANSACTION READ ONLY", sc.CODES_SQL] and seen[0][1] == {"schema_mode": "validate", "enforce_restricted_role": True}


def test_without_a_database_or_with_a_failed_read_the_committed_codes_stay(fresh):
    """No address: nothing is opened. A failure is kept, so the next click does not wait for it again."""
    store, seen = fresh
    store(TimeoutError("secret-host"))
    assert page_stocks.members("") == nse_industry.members() and seen == []
    for _ in range(2):
        assert page_stocks.members("postgresql://app@h/q") == nse_industry.members()
    assert [s for s, _ in seen] == ["made", "schema"]


def test_each_page_asks_for_the_new_code(monkeypatch):
    """Risk and Technical pages, on a click or a choice: the provider sees the new code, never the old one."""
    from tests import test_risk_lab, test_risk_view, test_technical_view
    first = sorted(nse_industry.members())[0]
    old = nse_industry.members()[first]["isin"]
    new = old[:7] + "09999"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {first: new})
    out = test_risk_view.run_page(monkeypatch, loader=lambda k: test_risk_lab.with_open(test_risk_view.stock_bars()))
    test_risk_lab.press(out, "Replay the trade")
    assert not out.exception and out.calls == ["NSE_EQ|" + new]
    out = test_technical_view.run_page(monkeypatch)
    out.selectbox[0].set_value(first).run()
    assert not out.exception and "NSE_EQ|" + new in out.calls and "NSE_EQ|" + old not in out.calls


def test_market_home_asks_prices_under_the_new_code(monkeypatch):
    """The live price of a listed name uses today's code."""
    import safety_filter
    from tests import test_market_home_page as home
    first = sorted(nse_industry.members())[0]
    new = nse_industry.members()[first]["isin"][:7] + "09999"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {first: new})
    monkeypatch.setattr(safety_filter, "moves_speak", lambda now: True)
    asked = []
    out = home.run_page(monkeypatch, token="T", strip=lambda token, *, keys=None: asked.append(keys) or {"read_at": 1.0, "error": "X"}, extra=home.ranked_rows((first, 100.0)))
    assert not out.exception and {first: "NSE_EQ|" + new} in asked


def test_fundamentals_and_the_swing_page_read_prices_under_the_new_code(monkeypatch):
    """The prices of the company page and a scan on Swing Radar."""
    import swing_setups
    from tests import test_fundamentals_view as fund
    from tests import test_swing_setups as swing
    _, names = fund.one_industry(5)
    new = nse_industry.members()[names[0]]["isin"][:7] + "09999"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {names[0]: new, "FORM": "INE000000999"})
    asked = {}
    monkeypatch.setattr("intraday_view.fetch", lambda token, keys: asked.update(keys) or {"read_at": 1.0, "quotes": {}})
    out = fund.run_page(monkeypatch, rows=[r for s in names for r in fund.rows_for(s)], token="TOK")
    assert not out.exception and asked[names[0]] == "NSE_EQ|" + new and set(asked) == set(names)
    scanned = []
    monkeypatch.setattr(swing_setups, "radar", lambda m, load, last: scanned.append(m) or {"triggered": [], "forming": [], "failed": [], "stale": []})
    swing._radar_page(monkeypatch, members=swing.MEMBERS, token="T", click=True)
    assert scanned[0]["FORM"]["isin"] == "INE000000999" and scanned[0]["FIRE"]["isin"] == "INE000000022"
    text = swing.PAGE.read_text(encoding="utf-8")
    assert "def _scan(today_iso: str, session_iso: str, stocks: dict, _token_value: str, _url: str)" in text          # no underscore: a new code is a new cache key


def test_a_corporate_action_is_found_under_the_old_and_the_new_code(monkeypatch):
    """A bonus stored under the old code and a dividend under the new one both show; another stock's does not."""
    from tests import test_technical_view as tech
    first = sorted(nse_industry.members())[0]
    new = nse_industry.members()[first]["isin"][:7] + "09999"
    monkeypatch.setattr(page_stocks, "codes", lambda url: {first: new})
    bars = tech.fresh_bars(400, step=0.0, start=100.0)
    day = bars.index[-50].date()
    rows = [{"action_type": "Dividend", "ratio": None, "amount": 5.0, "ex_date": day, "details": [], "isin": isin} for isin in (None, new, "INE000000000")]
    out = tech.stock_page(monkeypatch, rows, lambda k: bars)
    assert not out.exception and len(next(d.value for d in out.dataframe if "price_factor" in d.value.columns)) == 2


def test_a_stock_on_a_frozen_list_is_read_under_its_new_code():
    """Bosch, 23 Dec 2026: same company, new code. Another company's code, no code and an index keep the old key."""
    old = "NSE_EQ|INE323A01026"
    assert sc.key_now(old, "BOSCHLTD", {"BOSCHLTD": "INE323A01034"}) == "NSE_EQ|INE323A01034"
    assert sc.key_now(old, "BOSCHLTD", {"BOSCHLTD": "INE999A01034"}) == old and sc.key_now(old, "BOSCHLTD", {}) == old
    assert sc.key_now("NSE_INDEX|Nifty 200", "Nifty 200", {}) == "NSE_INDEX|Nifty 200"

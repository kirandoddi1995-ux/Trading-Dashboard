"""The heatmap page on invented quotes: colours, views, sectors, the expiry day, the lists, and what it says when something is missing."""
import ast
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

import breakouts
import day_lists
import fo_positioning as fop
import heatmap as hm
import intraday_view as iv
from test_market_home_page import FAKE_URL, FakeRepo

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Market_Map.py"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STOCKS = {"RELIANCE": (1.0, 0.5), "TCS": (-2.0, -1.0), "INFY": (0.0, 1.0), "HDFCBANK": (4.0, 0.0), "SBIN": (-0.4, 0.0)}          # change %, gap %


def rows():
    """As `intraday_view.table` gives them."""
    return pd.DataFrame([{"stock": s, "price": 100.0, "change %": c, "gap %": g} for s, (c, g) in sorted(STOCKS.items())])


def test_the_colour_is_full_from_three_percent_and_readable_everywhere():
    """0 is quiet, 3% and 20% are the same green, minus is red; white words have a contrast of 4.5 on every step."""
    assert hm.colour(3.0) == hm.colour(20.0) == "#1B7D53" and hm.colour(-3.0) == "#B23F38" and hm.colour(0.0) == "#22302C" and hm.colour(1.5) not in (hm.colour(3.0), hm.colour(0.0))

    def light(code):
        """Relative luminance of #RRGGBB."""
        parts = [int(code[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4) for w, p in zip((0.2126, 0.7152, 0.0722), parts, strict=True))
    assert min((light(hm.INK) + 0.05) / (light(hm.colour(m / 10)) + 0.05) for m in range(-40, 41)) >= 4.5


def test_the_views():
    """Biggest rise first; from the open leaves the jump out; each view keeps its own stocks; letters find a name."""
    found = hm.moves(rows(), {"TCS": "IT", "INFY": "IT"}, {"TCS": "short build-up", "INFY": None}, {"TCS": 5.0, "RELIANCE": 9.0})
    assert list(found["stock"]) == ["HDFCBANK", "RELIANCE", "INFY", "SBIN", "TCS"] and found.set_index("stock")["sector"].to_dict()["SBIN"] == hm.OTHER
    opened = hm.moves(rows(), {}, {}, {}, from_open=True).set_index("stock")["move"]
    assert opened["INFY"] == pytest.approx(100 / 1.01 - 100) and opened["HDFCBANK"] == pytest.approx(4.0)
    names = lambda view, name="": list(hm.pick(found, view, name)["stock"])          # noqa: E731
    assert names("All") == list(found["stock"]) and names("Rises") == ["HDFCBANK", "RELIANCE"] and names("Falls") == ["SBIN", "TCS"] and names("Short build-up") == ["TCS"] and names("Long build-up") == []
    assert names(hm.VIEWS[1]) == ["RELIANCE", "TCS"] and names("All", " nfy") == ["INFY"] and names("All", "[") == [] and set(hm.MEANS) == set(hm.GROUPS)


def test_the_picture_escapes_names_and_orders_sectors():
    """Words from a file are never page code; the sector with the best middle stock is first, the rest without a sector last; each tile has its signed figure."""
    found = hm.moves(rows(), {"TCS": "IT", "INFY": "IT", "RELIANCE": "<b>Oil"}, {}, {})
    page = hm.draw(found, True)
    assert "<b>Oil" not in page and "&lt;b&gt;Oil" in page and page.index("&lt;b&gt;Oil") < page.index(">IT<") < page.index(f">{hm.OTHER}<") and "+4.00%" in page and "-2.00%" in page and page.count("<i>100.0</i>") == 5 and "title=" not in page
    assert "class='hmt'>" not in hm.draw(found, False) and "M&amp;M" in hm.draw(found.assign(stock="M&M"), False)


def quote(change, gap, day):
    """An Upstox quote of 100 before."""
    last, opened = 100.0 + change, 100.0 + gap
    return {"last_price": last, "net_change": change, "average_price": (last + opened) / 2, "volume": 1000, "ohlc": {"open": opened, "high": max(last, opened, 100) + 1, "low": min(last, opened, 100) - 1, "close": 100.0},
            "last_trade_time": str(int(dt.datetime.combine(day, dt.time(15, 29), tzinfo=IST).timestamp() * 1000))}


class Clock(dt.datetime):
    """Wednesday 30 December 2026, 11:00 IST, unless a test says otherwise."""
    at = dt.datetime(2026, 12, 30, 11, 0, tzinfo=IST)

    @classmethod
    def now(cls, tz=None):
        """The invented moment."""
        return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)


def run(monkeypatch, *, at=None, quotes=None, expiry_before="2027-01-25", lists=(), counts=(), error=None, token="t", state=None, auth=True):
    """The page with invented rows; no request leaves."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    import page_stocks
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    now = at or dt.datetime(2026, 12, 30, 11, 0, tzinfo=IST)
    monkeypatch.setattr(Clock, "at", now)
    monkeypatch.setattr(dt, "datetime", Clock)
    day = now.date() if now.time() >= dt.time(9, 15) else dt.date(2026, 12, 29)
    members = {s: {"isin": f"INE{i:09d}", "industry": "IT" if s in ("TCS", "INFY") else "Banks", "name": s} for i, s in enumerate(STOCKS)}
    monkeypatch.setattr(page_stocks, "members", lambda url: members)
    monkeypatch.setattr(page_stocks, "codes", lambda url: {})
    asked = []

    def fetch(token, keys, **kw):
        """The quotes asked for."""
        asked.append(sorted(keys))
        return {"read_at": 1.0, "error": error} if error else {"read_at": now.timestamp(), "quotes": {s: (quotes or {}).get(s, quote(*STOCKS[s], day)) for s in keys if (quotes or {}).get(s, 1) is not None}}
    monkeypatch.setattr(iv, "fetch", fetch)
    detail = lambda s: {"future_expiry": "2027-01-25", "buildup": "short build-up" if s == "TCS" else "long build-up"}          # noqa: E731
    chain = [(s, dt.date(2026, 12, 29), detail(s), expiry_before) for s in (*STOCKS, "NIFTY", "NIFTYFPI")]
    FakeRepo.rows, FakeRepo.fail, FakeRepo.filings, FakeRepo.latest = [], None, [], []
    FakeRepo.extra = {fop.CHAIN_SQL: (("symbol", "trade_date", "detail", "expiry_before"), chain), iv.STOCKS_SQL: (("symbol",), [(r[0],) for r in chain]), day_lists.READ_SQL: (("list_date", "members", "universe"), list(lists)), breakouts.READ_SQL: (("list_date", "members"), list(counts))}
    monkeypatch.setattr(production_repository, "ProductionRepository", FakeRepo)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    for key, value in (state or {}).items():
        app.session_state[key] = value
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    out = app.run()
    out.asked = asked
    return out


def words(out):
    """Everything the page says."""
    return " ".join(str(x.value) for kind in ("markdown", "caption", "info", "warning", "error") for x in getattr(out, kind))


def picture(out):
    """The page code of the map."""
    return " ".join(str(getattr(x.proto, "body", "")) for x in out.get("html"))


def test_the_page_signs_in_first_and_has_no_order_or_write_code(monkeypatch):
    """The gate before anything; without a sign-in nothing is asked for."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[1]).startswith("st.set_page_config(") and ast.unparse(body[3]) == "require_streamlit_auth(st)"
    assert all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE", "historical-candle"))
    assert run(monkeypatch, auth=False).asked == []


def test_the_map_in_a_session(monkeypatch):
    """Five stocks and no index, by sector, with the time; the group view shows the one stock of that group and says of which day it is."""
    out = run(monkeypatch)
    assert not out.exception and "**2** up, **2** down of 5 stocks. Read at 11:00 IST." in words(out) and out.asked[0] == sorted(STOCKS)
    assert all(s in picture(out) for s in STOCKS) and "NIFTY" not in picture(out) and "middle stock" in picture(out)
    out = run(monkeypatch, state={"map_view": "Short build-up"})
    assert not out.exception and "TCS" in picture(out) and "INFY" not in picture(out) and "Groups at the close of 29 December" in words(out)


def test_the_day_of_the_expiry_has_no_groups(monkeypatch):
    """The near contract went out that day: words instead of 221 false build-ups."""
    out = run(monkeypatch, expiry_before="2026-12-29", state={"map_view": "Short build-up"})
    assert not out.exception and fop.EXPIRY_NOTE in words(out) and "TCS" not in picture(out)


def test_before_the_open_it_shows_the_last_close(monkeypatch):
    """At 8:00 the prices belong to the day before, and the page says so."""
    out = run(monkeypatch, at=dt.datetime(2026, 12, 30, 8, 0, tzinfo=IST))
    assert not out.exception and "Prices at the close of Tuesday, 29 December." in words(out) and "RELIANCE" in picture(out)


def test_what_is_missing_is_said(monkeypatch):
    """No token, a failed request, one stock without a quote, one halted."""
    assert "no Upstox token" in words(run(monkeypatch, token=""))
    assert "HTTP 500" in words(run(monkeypatch, error="HTTP 500"))
    out = run(monkeypatch, quotes={"SBIN": None, "TCS": quote(1.0, 0.0, dt.date(2026, 12, 21))})
    assert not out.exception and "No price came for: SBIN" in words(out) and "not traded: TCS" in words(out)


DAY1, DAY2 = dt.date(2026, 12, 28), dt.date(2026, 12, 29)
NAMED = [{"s": "RELIANCE", "c": 99.0, "m": 2.0, "l": {"high": 100.5}}, {"s": "TCS", "c": 99.0, "m": 1.0, "l": {"high": 98.5, "busy": 4.0}}]


def test_the_lists_say_whether_it_held(monkeypatch):
    """Reliance is at 101, above 100.5: yes. TCS at 98, below 98.5: no. The count stands beside each list."""
    out = run(monkeypatch, lists=[(DAY2, NAMED, [498]), (DAY1, [{}], [498])])
    table = out.dataframe[0].value
    assert not out.exception and list(table["did it hold?"]) == ["yes", "no"] and "**2** of 498 large" in words(out) and "still above the level" in words(out)
    assert "0.3% a month behind" in words(out) and list(table.columns)[-1] == "sector"
    assert "was not tested by us" in words(run(monkeypatch, lists=[(DAY2, NAMED, [498])], state={"map_list": "busy"}))
    out = run(monkeypatch, lists=[(DAY2, NAMED, [498]), (DAY1, [{}], [498])], state={"map_day": 1})
    assert not out.exception and "None on that day." in words(out)


def test_the_newest_list_before_the_open_has_nothing_to_compare(monkeypatch):
    """At 8:00 on the 30th the list of the 29th has no 'since then'; without any list the page says when they come."""
    out = run(monkeypatch, at=dt.datetime(2026, 12, 30, 8, 0, tzinfo=IST), lists=[(DAY2, NAMED, [498])])
    assert not out.exception and "did it hold?" not in out.dataframe[0].value and "Nothing has been traded since" in words(out)
    assert "No list is stored yet" in words(run(monkeypatch))


def test_did_breakouts_work(monkeypatch):
    """Forty sessions: 60 of 100 against 50 for the average stock lately, 20 of 100 before; the sentence compares, the table has both stretches; few or none or an unread count is said."""
    day = lambda k: dt.date(2026, 12, 29) - dt.timedelta(days=k)          # noqa: E731
    counts = [(day(k), [{"n": 20, "won": 12 if k < 20 else 4, "all": 400, "all_won": 200}]) for k in range(40)]
    out = run(monkeypatch, counts=counts)
    table = next(d.value for d in out.dataframe if "worked, of 100" in d.value)
    assert not out.exception and "**60 of 100** breakouts" in words(out) and "more often than just any stock" in words(out) and table["worked, of 100"].tolist()[:2] == [60.0, 20.0] and table["average stock, of 100"].tolist()[:2] == [50.0, 50.0]
    few = run(monkeypatch, counts=counts[:1])
    assert "Only 20 breakouts have been judged" in words(few) and not few.exception
    assert "No count is stored yet" in words(run(monkeypatch)) and "it is old" in words(run(monkeypatch, counts=[(day(20), counts[0][1])]))


def test_a_small_lead_is_called_chance():
    """52 against 50 of 100 in 200 cases is nothing, and it says so with the number; 35 is less often; the same is the same."""
    import breakouts_view as view
    found = {"n": 200, "sessions": 20, "worked": 52.0, "average": 50.0}
    assert "That is 2 more, but with 200 breakouts luck" in view.words(found) and "That is 3 fewer" in view.words(found | {"worked": 47.0}) and "as often as just any stock" in view.words(found | {"worked": 50.2}) and "less often than" in view.words(found | {"worked": 35.0}) and 7.0 < view.chance(50.0, 200) < 7.2

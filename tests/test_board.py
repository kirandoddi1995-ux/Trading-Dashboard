"""The live board on invented quotes: rows, labels, pictures, the page, the front page's boxes, and what is said when something is missing."""
import ast
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

import board
import board_view
import day_minutes
import exchange_view as xv
import fo_positioning as fop
import intraday_view as iv
import money_river
import stock_facts as sf
from test_market_home_page import FAKE_URL, FakeRepo

PAGE = Path(__file__).resolve().parents[1] / "pages" / "Live_Board.py"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAY, BEFORE = dt.date(2026, 12, 30), dt.date(2026, 12, 29)
SECTOR = {"AAA": "Banks", "BBB": "Banks", "CCC": "Banks", "M&M": "Cars"}


def quote(last, opened, high, low, volume=1000, day=DAY, before=100.0):
    """An Upstox quote; 100 was the last close unless said."""
    return {"last_price": last, "net_change": last - before, "average_price": (high + low) / 2, "volume": volume, "ohlc": {"open": opened, "high": high, "low": low}, "last_trade_time": str(int(dt.datetime.combine(day, dt.time(11, 0), tzinfo=IST).timestamp() * 1000))}


QUOTES = {"AAA": quote(104, 101, 104, 101), "BBB": quote(97, 99, 100.5, 97), "CCC": quote(100, 100, 101, 99), "M&M": quote(50, 50, 51, 49, before=50.5)}


def fact(**kw):
    """The figures of a session that ended at 100."""
    return {"o": 99.0, "h": 102.0, "l": 98.0, "c": 100.0, "x": [98.0, 99.0, 100.0], "a50": 95.0, "a200": 110.0, "y": [80.0, 103.0], "g": [1.0, 1.0]} | kw


FACTS = {s: fact() for s in ("AAA", "BBB", "CCC", "M&M")}


def table(facts=FACTS, quotes=QUOTES):
    """The rows by stock."""
    return board.rows(quotes, list(QUOTES), {}, SECTOR, facts, DAY)[0].set_index("stock", drop=False).rename_axis(None)


def test_the_figures_of_a_row():
    """Pivots from the session before, the gap and whether it is filled, distances, the year."""
    t = table()
    a = t.loc["AAA"]
    assert (a["S2"], a["S1"], a["P"], a["R1"], a["R2"]) == (96.0, 98.0, 100.0, 102.0, 104.0) and a["zone"] == "above R2" and t.loc["BBB", "zone"] == "S2 to S1" and t.loc["CCC", "zone"] == "pivot to R1"
    assert a["filled"] is False and t.loc["BBB", "filled"] is True and t.loc["CCC", "filled"] is None and a["change"] == pytest.approx(4.0) and a["place"] == 100.0
    assert a["from50"] == pytest.approx((104 / 95 - 1) * 100) and a["from200"] == pytest.approx((104 / 110 - 1) * 100) and a["year"] == "new high" and t.loc["BBB", "year"] == "" and a["line"] == [98.0, 99.0, 100.0, 104.0]
    assert a["rsi"] == pytest.approx(100 * (13 + 4) / (13 + 4 + 13))


def test_figures_of_another_basis_are_not_used():
    """M&M's close before is not the stored one (a split): prices stay, everything from the daily figures is blank; so without any figures."""
    row = table().loc["M&M"]
    assert row["price"] == 50 and all(board._blank(row[c]) for c in ("S2", "P", "zone", "rsi", "from50", "from200", "year", "high_before")) and row["line"] is None
    bare = table({})
    assert bare["P"].isna().all() and not any(on.any() for name, on in board.labels(bare).items() if "day before" in name or "one-year" in name)
    young = table({"AAA": fact(a200=None, y=None, g=None)}).loc["AAA"]
    assert board._blank(young["from200"]) and board._blank(young["year"]) and board._blank(young["rsi"]) and young["P"] == 100.0
    for picture in (board.prices, board.levels):
        assert "nan" not in picture(bare) and "None" not in picture(bare) and "RSI" not in picture(bare) and "Pivot" not in picture(bare)


def test_the_quarter_hours():
    """RSI, the move since 10:15 and the first quarter's range; the money by the minute only when enough stocks have it, never a mix."""
    short = {s: {"rsi15": 61.0, "rsi60": None, "from1015": 1.25, "from1445": None, "first": (103.0, 101.0), "money": 7.0} for s in QUOTES}
    t = board.rows(QUOTES, list(QUOTES), {}, SECTOR, FACTS, DAY, short)[0]
    on = {name: list(t["stock"][marked]) for name, marked in board.labels(t).items()}
    assert on["Above the first 15 minutes"] == ["AAA"] and on["Below the first 15 minutes"] == ["BBB", "CCC", "M&M"]
    page = board.prices(t)
    assert "RSI 15 min" in page and "RSI 1 hour" not in page and "Since 10:15" in page and "+1.25%" in page and "Since 14:45" not in page
    assert board.by_minute(t) and board.money(t).set_index("sector")["net"].to_dict() == {"Banks": 21.0, "Cars": 7.0}
    few = board.rows(QUOTES, list(QUOTES), {}, SECTOR, FACTS, DAY, {s: v | {"first": None} for s, v in short.items() if s in ("AAA", "BBB")})[0]
    assert not board.by_minute(few) and board.money(few).equals(board.money(table())) and board.labels(few)["Above the first 15 minutes"].sum() == 0


def test_labels_and_orders():
    """Each label its stocks; blanks carry none and stand last."""
    on = {name: list(marked[marked].index) for name, marked in board.labels(table()).items()}
    assert on["Opened at the low"] == ["AAA"] and on["Opened at the high"] == [] and on["At the day's high"] == ["AAA"] and on["At the day's low"] == ["BBB"] and on["Above the day before"] == ["AAA"] and on["Below the day before"] == ["BBB"]
    assert on["New one-year high"] == ["AAA"] and on["New one-year low"] == [] and on["Gap still open"] == ["AAA"] and on["Much traded"] == []
    names = lambda by: list(board.order(table(), by)["stock"])          # noqa: E731
    assert names("Biggest rise")[0] == "AAA" and names("Biggest fall")[0] == "BBB" and names("Name") == ["AAA", "BBB", "CCC", "M&M"] and names("Lowest RSI")[-1] == "M&M" == names("Highest RSI")[-1]
    assert list(board.labels(table().assign(busy=[1.46, 1.44, None, 3.0]))["Much traded"]) == [True, False, False, True]


def test_the_pictures_escape_names_and_say_signs():
    """Words from a file are never page code; every figure has its sign or arrow."""
    t = table()
    bad = t.assign(sector="<script>x")
    for picture in (board.prices(bad), board.levels(bad), board.money_picture(board.money(bad)), board.cards([board.breadth(bad), board.movers(bad, True), board.sectors(bad.assign(sector="<script>x"))])):
        assert "<script>" not in picture and "&lt;script&gt;" in picture
    page = board.prices(t)
    assert "M&amp;M" in page and "▲ 4.00%" in page and "▼ 3.00%" in page and "+1.00%" in page and page.count("<img alt=") == 3 and "<svg" not in page and "new high" in page
    assert "above R2" in board.levels(t) and "Gap still open" in board.levels(t)


def test_the_boxes():
    """Counts, movers, sectors of at least three stocks, flows, prices from outside, four measures of the mood."""
    t = table()
    box = board.breadth(t)
    assert "▲ 1 rise" in box and "1 flat" in box and "▼ 2 fall" in box and "0%" in box and "made a new one-year high" in box and "200-day" not in board.breadth(table({}))
    assert "AAA" in board.movers(t, True) and "BBB" not in board.movers(t, True) and board.movers(t, False).index("BBB") < board.movers(t, False).index("M&amp;M") and "None." in board.movers(t[t["change"] > 0], False)
    assert "Banks" in board.sectors(t) and "Cars" not in board.sectors(t) and board.sectors(t.head(2)) == ""
    cash = pd.DataFrame({"FII": [-100.0, 250.0], "DII": [10.0, -20.0]}, index=[BEFORE, DAY])
    assert "bought ₹250 crore" in board.flows(cash) and "sold ₹20 crore" in board.flows(cash) and "+150 crore" in board.flows(cash) and "<svg" not in board.flows(cash) and "in crore: 29 Dec -100, 30 Dec +250" in board.flows(cash) and board.flows(pd.DataFrame()) == ""
    out = board.world({"S&P 500": [(BEFORE, 100.0), (DAY, 101.0)], "A yield (%)": [(BEFORE, 4.0), (DAY, 4.1)], "One": [(DAY, 1.0)]})
    assert "S&amp;P 500" in out and "+1.00%" in out and "+0.10 pt" in out and "One" not in out and board.world({}) == ""
    mood = board.mood(t, [20.0] * 60 + [10.0])
    assert "100 in 100 of the last 60 days were more nervous" in mood and "1 new one-year highs, 0 new lows" in mood and "does not say what comes next" in mood and "VIX" not in board.mood(t, [10.0] * 5)


def test_where_the_money_goes():
    """At the high all of the trading counts as buying, at the low as selling, in the middle nothing."""
    found = board.money(table()).set_index("sector")
    t = table()
    assert found.loc["Banks", "net"] == pytest.approx(t.loc["AAA", "crore"] - t.loc["BBB", "crore"]) and found.loc["Cars", "net"] == pytest.approx(0) and found.loc["Banks", "into"] == ["AAA"] and found.loc["Banks", "out"] == ["BBB"]
    assert "More buying" in board.money_picture(board.money(table())) and "More selling" in board.money_picture(board.money(table()[table()["stock"] == "BBB"]))


def river(**net):
    """Stocks S0, S1 ... of the named sectors: {sector: [crore of each stock]}."""
    return pd.DataFrame([{"stock": f"{name[:3].upper()}{i}", "sector": name, "net": v, "change": 1.0 if v > 0 else -1.0} for name, values in net.items() for i, v in enumerate(values)], columns=["stock", "sector", "net", "change"])


def test_the_sides_of_the_moving_picture():
    """A sector stands on the side of its balance with the stocks that pull it there; the strongest first, at most six; nothing at zero."""
    both = money_river.sides(river(Banks=[50.0, 20.0, 10.0, -5.0], Cars=[-30.0, 4.0], Flat=[1.0, -1.0], **{f"More{i}": [float(i + 1)] for i in range(7)}))
    assert [s["sector"] for s in both["in"]] == ["Banks", "More6", "More5", "More4", "More3", "More2"] and [x["stock"] for x in both["in"][0]["stocks"]] == ["BAN0", "BAN1"] and both["in"][0]["net"] == 75.0
    assert [(s["sector"], [x["stock"] for x in s["stocks"]]) for s in both["out"]] == [("Cars", ["CAR0"])]


def test_the_moving_picture():
    """Well-formed, escaped, both headings and the whole balance; dots run to the market on the left and away from it on the right; it can stand still; an empty side and an empty table are said."""
    from xml.dom import minidom
    found = river(**{"<b>Oil & Gas and everything that burns": [12.0, 3.0], "Cars": [-30.0]})
    drawing = money_river.draw(found)
    minidom.parseString(drawing)
    assert "<b>" not in drawing and "&lt;b&gt;Oil &amp;" in drawing and "…" in drawing and "More bought than sold: +15 cr" in drawing and "More sold than bought: -30 cr" in drawing and ">-15 cr<" in drawing and "3 F&amp;O stocks" in drawing and "+3.0 cr" in drawing
    starts = [[float(v) for v in (d.split(" ")[0][1:], d.split(" ")[-2])] for d in (p.getAttribute("d") for p in minidom.parseString(drawing).getElementsByTagName("path"))]
    assert len(starts) == 2 * 5 and all(a < b for a, b in starts)
    assert "animation:r" in drawing and "animation:r" not in money_river.draw(found, moving=False) and "prefers-reduced-motion" in drawing
    widths = [float(p.getAttribute("stroke-width")) for p in minidom.parseString(money_river.draw(river(Banks=[90.0, -80.0], Cars=[-5.0]))).getElementsByTagName("path") if p.getAttribute("stroke-opacity")]
    assert max(widths) == money_river.THICK          # a stock can weigh more than what is left of its sector
    only = money_river.draw(river(Banks=[5.0]))
    assert "No sector on this side now." in only and "No sector on this side now." in money_river.draw(river()) and minidom.parseString(money_river.draw(river()))
    page = money_river.picture(found)
    assert "<svg" not in page and "more sold: Cars -30 cr, middle stock -1.00% (CAR0 -30 cr, -1.00%)" in page and "<b>Oil" not in page


class Clock(dt.datetime):
    """An invented moment."""
    at = dt.datetime(2026, 12, 30, 11, 0, tzinfo=IST)

    @classmethod
    def now(cls, tz=None):
        """It."""
        return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)


def world_of(monkeypatch, *, of=BEFORE, error=None, quotes=None, broken=(), token="t", at=None):
    """Database and prices with invented rows; what was asked for is returned."""
    import streamlit as st
    import page_stocks
    import production_repository
    st.cache_data.clear()
    st.cache_resource.clear()
    monkeypatch.setattr(Clock, "at", at or dt.datetime(2026, 12, 30, 11, 0, tzinfo=IST))
    monkeypatch.setattr(dt, "datetime", Clock)
    monkeypatch.setattr(page_stocks, "members", lambda url: {s: {"isin": f"INE{i}", "industry": SECTOR[s], "name": s} for i, s in enumerate(QUOTES)})
    monkeypatch.setattr(page_stocks, "codes", lambda url: {})
    asked = []

    def fetch(token, keys, **kw):
        """The quotes asked for."""
        asked.append(sorted(keys))
        return {"read_at": 1.0, "error": error} if error else {"read_at": Clock.at.timestamp(), "quotes": {s: (QUOTES if quotes is None else quotes)[s] for s in keys if s in (QUOTES if quotes is None else quotes)}}
    monkeypatch.setattr(iv, "fetch", fetch)
    FakeRepo.rows, FakeRepo.fail, FakeRepo.filings, FakeRepo.latest = [], None, [], []
    FakeRepo.extra = {iv.STOCKS_SQL: (("symbol",), [("AAA",), ("BBB",), ("M&M",), ("NIFTY",), ("GONE",)]), sf.READ_SQL: (("list_date", "members"), [(of, [{"s": s, **f} for s, f in FACTS.items()])] if of else []),
                      day_minutes.READ_SQL: (("trade_date", "trades"), [(DAY, [{"s": s, "q": [100.0] * 5, "r": [102.0, 99.0], "f": 3.0} for s in QUOTES])]),
                      fop.CASH_SQL: (("symbol", "trade_date", "value"), [("FII", BEFORE, 500.0), ("DII", BEFORE, -50.0)]), xv.MACRO_SQL: (("series_id", "obs_date", "value"), [("SP500", BEFORE, 100.0), ("SP500", DAY, 101.0), ("OTHER", DAY, 1.0)]),
                      board_view.VIX_SQL: (("trade_date", "vix"), [(DAY - dt.timedelta(days=100 - i), "14.5") for i in range(70)])} | {sql: RuntimeError("secret detail") for sql in broken}
    for module in (production_repository, board_view):
        monkeypatch.setattr(module, "ProductionRepository", FakeRepo)
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    if token:
        monkeypatch.setenv("UPSTOX_TOKEN", token)
    return asked


def run(state=None, auth=True, monkeypatch=None):
    """The page."""
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file(str(PAGE), default_timeout=60)
    for key, value in (state or {}).items():
        app.session_state[key] = value
    if auth:
        monkeypatch.setenv("QUANT_ALLOW_INSECURE_LOCAL", "1")
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "development", "disabled"
    else:
        monkeypatch.delenv("QUANT_ALLOW_INSECURE_LOCAL", raising=False)
        app.secrets["APP_ENV"], app.secrets["APP_AUTH_MODE"] = "production", "oidc"
    return app.run()


def drawn(out):
    """The page's own pieces."""
    return "".join(h.proto.body for h in out.get("html"))


def said(out):
    """All plain words."""
    return " ".join(x.value for x in (*out.markdown, *out.caption, *out.info, *out.warning, *out.error))


def test_the_session_and_the_one_before():
    """Before the open and on a Sunday the last session; over a weekend and a holiday the one before is found."""
    at = lambda *a: dt.datetime(*a, tzinfo=IST)          # noqa: E731
    assert board_view.session_day(at(2026, 12, 30, 9, 14)) == BEFORE and board_view.session_day(at(2026, 12, 30, 9, 15)) == DAY and board_view.session_day(at(2026, 12, 27, 12, 0)) == dt.date(2026, 12, 24)
    assert board_view.before(dt.date(2026, 12, 28)) == dt.date(2026, 12, 24)


def test_the_page_signs_in_first_and_writes_nothing(monkeypatch):
    """The gate comes before anything is read; no order and no database write in the page."""
    text = PAGE.read_text(encoding="utf-8")
    body = [n for n in ast.parse(text).body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    assert ast.unparse(body[0]) == "import streamlit as st" and ast.unparse(body[3]) == "require_streamlit_auth(st)" and all(bad not in text for bad in ("import app\n", "place_order", "order/place", "import requests", "INSERT", "UPDATE ", "DELETE"))
    asked = world_of(monkeypatch)
    out = run(auth=False, monkeypatch=monkeypatch)
    assert not out.exception and not out.title and asked == []


def test_the_page_shows_every_fo_stock(monkeypatch):
    """Three F&O stocks, not the index and not the stock outside; one request; what is left out is named only when asked for."""
    asked = world_of(monkeypatch)
    out = run(monkeypatch=monkeypatch)
    assert not out.exception and "**3** stocks" in said(out) and "Read at 11:00 IST." in said(out) and asked == [["AAA", "BBB", "CCC", "M&M"]] and "no quote: GONE" in said(out)
    page = drawn(out)
    assert ">AAA<" in page and "M&amp;M" in page and ">CCC<" not in page and page.index(">AAA<") < page.index(">BBB<")
    out = out.selectbox(key="board_order").select("Biggest fall").run()
    assert drawn(out).index(">BBB<") < drawn(out).index(">AAA<") and len(asked) == 1


def test_the_choices_of_the_page(monkeypatch):
    """A sector, letters, labels together, nothing left; the other two views."""
    world_of(monkeypatch)
    page = drawn(run({"board_sector": "Cars"}, monkeypatch=monkeypatch))
    assert "M&amp;M" in page and ">AAA<" not in page
    assert ">BBB<" in drawn(run({"board_name": " bb"}, monkeypatch=monkeypatch)) and "No stock fits" in said(run({"board_name": "["}, monkeypatch=monkeypatch))
    out = run({"board_labels": ["Gap still open", "At the day's high"]}, monkeypatch=monkeypatch)
    assert ">AAA<" in drawn(out) and ">BBB<" not in drawn(out) and "has not come back" in said(out)
    assert "above R2" in drawn(run({"board_view": "Levels and labels"}, monkeypatch=monkeypatch))
    out = run({"board_view": "Where the money goes"}, monkeypatch=monkeypatch)
    assert "every minute up to 10:30" in said(out) and "The whole board" in drawn(out) and "more bought: " in drawn(out) and out.toggle(key="board_moving").value and "rough estimate" in said(out) and not out.selectbox(key="board_stock").value


def test_what_is_missing_is_said(monkeypatch):
    """Old daily figures are not used; without prices, names or a token it says so; no detail of a fault is shown."""
    world_of(monkeypatch, of=dt.date(2026, 12, 24))
    out = run({"board_view": "Levels and labels"}, monkeypatch=monkeypatch)
    assert "not stored yet" in said(out) and "above R2" not in drawn(out) and ">AAA<" in drawn(out)
    world_of(monkeypatch, of=None)
    assert "not stored yet" in said(run(monkeypatch=monkeypatch))
    world_of(monkeypatch, broken=(sf.READ_SQL,))
    out = run(monkeypatch=monkeypatch)
    assert "could not be read (RuntimeError)" in said(out) and "secret detail" not in said(out) and ">AAA<" in drawn(out)
    world_of(monkeypatch, broken=(day_minutes.READ_SQL,))
    out = run({"board_view": "Where the money goes"}, monkeypatch=monkeypatch)
    assert "by the quarter hour could not be read (RuntimeError)" in said(out) and "where the price stands" in said(out) and "The whole board" in drawn(out)
    world_of(monkeypatch, error="HTTP_500")
    assert "Prices could not be read (HTTP_500)" in said(run(monkeypatch=monkeypatch))
    world_of(monkeypatch, quotes={})
    assert "fills from 9:15" in said(run(monkeypatch=monkeypatch))
    world_of(monkeypatch, token="")
    assert "no Upstox token" in said(run(monkeypatch=monkeypatch))
    world_of(monkeypatch, broken=(iv.STOCKS_SQL,))
    out = run(monkeypatch=monkeypatch)
    assert not out.exception and "could not be read" in said(out) and "secret detail" not in said(out)


def test_the_front_page_boxes(monkeypatch):
    """All boxes from one reading; a table that fails takes only its own box; no prices: words, no picture."""
    asked = world_of(monkeypatch)
    now = Clock.at
    picture, line = board_view.front(FAKE_URL, "t", now)
    assert all(x in picture for x in ("4 large and middle stocks", "Biggest rises", "Mood of the market", "Calm (India VIX)", "bought ₹500 crore", "S&amp;P 500")) and line == "Read at 11:00 IST." and len(asked) == 1
    world_of(monkeypatch, broken=(fop.CASH_SQL, board_view.VIX_SQL))
    picture, line = board_view.front(FAKE_URL, "t", now)
    assert "Biggest rises" in picture and "What the big funds did" not in picture and "Not there just now: the funds' flows, India VIX." in line
    world_of(monkeypatch)
    FakeRepo.extra[xv.MACRO_SQL] = (("series_id", "obs_date", "value"), [])          # read, but empty: said as well
    assert "Not there just now: prices from outside India." in board_view.front(FAKE_URL, "t", now)[1]
    world_of(monkeypatch, error="HTTP_500")
    assert board_view.front(FAKE_URL, "t", now) == ("", "Prices could not be read (HTTP_500).")
    world_of(monkeypatch, quotes={})
    picture, line = board_view.front(FAKE_URL, "t", now)
    assert "What the big funds did" in picture and "Biggest rises" not in picture and "come from 9:15" in line
    evening = dt.datetime(2026, 12, 30, 20, 0, tzinfo=IST)
    world_of(monkeypatch, at=evening)
    assert board_view.front(FAKE_URL, "t", evening)[1] == "Prices at the close of Wednesday, 30 December."

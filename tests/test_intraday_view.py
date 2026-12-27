"""The intraday table on invented quotes: every figure worked out by hand (no network, no database)."""
import ast
import datetime as dt
from contextlib import contextmanager
from pathlib import Path

import pandas as pd
import pytest

import intraday_view as iv
from tests.test_opening_range import DAY, DOWN, UP, above
from tests.test_opening_range import day as minutes


def stamp(hour=10, minute=0, day=DAY):
    """Milliseconds of an IST time, as text, the way the provider sends it."""
    return str(int(dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=iv.IST).timestamp() * 1000))


def quote(token="K", **changes):
    """Previous close 100, opened 102, range 101 to 105, last 104, average 103, 1 million shares."""
    out = {"instrument_token": token, "last_price": 104.0, "net_change": 4.0, "average_price": 103.0, "volume": 1_000_000, "last_trade_time": stamp(), "ohlc": {"open": 102.0, "high": 105.0, "low": 101.0, "close": 104.0}}
    ohlc = changes.pop("ohlc", {})
    return {**out, **changes, "ohlc": {**out["ohlc"], **ohlc}}


def test_an_order_book_counts_only_in_the_session():
    """Traded today and between 9:15 and 15:30; before, after, yesterday's trade and a bad quote do not count."""
    at = lambda hour, minute: dt.datetime.combine(DAY, dt.time(hour, minute), iv.IST)
    assert iv.trading_now(quote(), at(11, 0)) and not iv.trading_now(quote(), at(9, 14)) and not iv.trading_now(quote(), at(15, 30))
    assert not iv.trading_now(quote(), at(11, 0) + dt.timedelta(days=1)) and not iv.trading_now({}, at(11, 0))


def test_one_stock_worked_out_by_hand():
    """+4% on the day, a 2% gap, 0.97% above the average price, three quarters up the range, 10.3 crore traded."""
    rows, left = iv.table({"A": quote()}, ["A"], {}, DAY)
    r = rows.iloc[0]
    assert left == {} and r["stock"] == "A" and r["price"] == 104.0
    assert [r["change %"], r["gap %"], r["from VWAP %"], r["price in range"], r["traded crore"]] == pytest.approx([4.0, 2.0, 100 / 103, 75.0, 10.3])
    assert pd.isna(r["busy"])


def test_stocks_are_listed_by_name_and_busy_compares_with_the_middle_stock():
    """20 stocks each traded 10.3 crore; the normal day is 103 crore for all but one, 51.5 for it: it is twice as busy as the middle one. A stock without a normal day is blank, and 19 compared stocks are too few."""
    names = [f"S{i:02d}" for i in range(20)]
    normal = {n: 103e7 for n in names} | {"S03": 51.5e7}
    quotes = {n: quote() for n in [*reversed(names), "ZZ"]}
    rows, _ = iv.table(quotes, ["ZZ", *reversed(names)], normal, DAY)
    busy = rows.set_index("stock")["busy"]
    assert list(rows["stock"]) == [*names, "ZZ"] and busy["S03"] == pytest.approx(2.0) and busy["S04"] == pytest.approx(1.0) and pd.isna(busy["ZZ"])
    rows, _ = iv.table(quotes, [*names[:19], "ZZ"], normal, DAY)
    assert rows["busy"].isna().all()


@pytest.mark.parametrize("bad,why", [
    ({"last_trade_time": stamp(day=DAY - dt.timedelta(days=1))}, "not traded"), ({"last_trade_time": stamp(9, 8)}, "not traded"), ({"last_trade_time": None}, "bad quote"), ({"last_trade_time": "soon"}, "bad quote"),
    ({"last_price": None}, "bad quote"), ({"average_price": float("nan")}, "bad quote"), ({"volume": 0}, "bad quote"), ({"net_change": None}, "bad quote"), ({"net_change": 104.0}, "bad quote"),
    ({"last_price": 106.0}, "bad quote"), ({"average_price": 100.0}, "bad quote"), ({"ohlc": {"open": 0.0}}, "bad quote"), ({"ohlc": {"high": "105"}}, "bad quote"),
    ({"last_price": 102.0, "average_price": 102.0, "ohlc": {"open": 102.0, "low": 102.1, "high": 101.9}}, "bad quote")])          # a low above the high is not mended
def test_an_old_or_impossible_quote_is_left_out_and_named(bad, why):
    """Yesterday's or the auction's trade is not today's session; a missing, non-finite, zero, text or out-of-range number is bad. The good stock stays."""
    rows, left = iv.table({"A": quote(**bad), "B": quote()}, ["A", "B", "C"], {}, DAY)
    assert list(rows["stock"]) == ["B"] and left == {why: ["A"], "no quote": ["C"]}


@pytest.mark.parametrize("last, place", [(105.5, 100.0), (100.5, 0.0), (105.55, None), (100.46, None)])
def test_a_price_just_past_the_days_range_is_a_new_high_or_low(last, place):
    """High 105, low 101: the provider files a new end of the range a moment late. Within half a percent the stock stays, at the end of its range; further away it is a bad quote."""
    rows, left = iv.table({"A": quote(last_price=last)}, ["A"], {}, DAY)
    assert (left == {} and rows.iloc[0]["price"] == last and rows.iloc[0]["price in range"] == place) if place is not None else left == {"bad quote": ["A"]}


def test_the_first_trade_of_the_session_counts_and_a_flat_stock_has_no_place_in_its_range():
    """9:15 exactly is in. High equal to low: blank, no division by zero. An empty table keeps its columns."""
    flat = quote(last_trade_time=stamp(9, 15), last_price=102.0, average_price=102.0, net_change=2.0, ohlc={"open": 102.0, "high": 102.0, "low": 102.0})
    rows, left = iv.table({"A": flat}, ["A"], {}, DAY)
    assert left == {} and pd.isna(rows.iloc[0]["price in range"])
    empty, left = iv.table({}, ["A"], {}, DAY)
    assert empty.empty and "busy" in empty and left == {"no quote": ["A"]}


def test_filters_keep_the_order_and_a_blank_fails_one_that_is_on():
    """Gap 2% either way (2 exactly passes), side of VWAP, and busy; no filter keeps everything, blanks included."""
    rows = pd.DataFrame({"stock": list("ABCD"), "gap %": [2.0, -3.0, 1.9, 0.0], "from VWAP %": [1.0, -1.0, 0.0, 2.0], "busy": [1.5, None, 3.0, 1.4]})
    def names(**kw):
        """The stocks kept."""
        return "".join(iv.keep(rows, **kw)["stock"])
    assert names() == "ABCD" and names(gap=2.0) == "AB" and names(side="Above") == "AD" and names(side="Below") == "B" and names(busy=1.5) == "AC" and names(gap=1.0, side="Above", busy=1.0) == "A"


class Client:
    """A requests-like object with one canned answer."""

    def __init__(self, body, status=200):
        """Keep the answer."""
        self.body, self.status_code, self.calls = body, status, []

    def get(self, url, **kw):
        """Record the call."""
        self.calls.append((url, kw))
        return self

    def json(self):
        """The body."""
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


def test_fetch_asks_once_for_every_stock_and_matches_by_instrument():
    """Answers come back under other names: only `instrument_token` ties them. The token is in the header alone."""
    client = Client({"data": {"NSE_EQ:X": quote("K2"), "junk": None, "odd": {"instrument_token": 5}}})
    out = iv.fetch("SECRET", {"A": "K1", "B": "K2"}, session=client, now=5.0)
    assert out == {"read_at": 5.0, "quotes": {"B": quote("K2")}} and len(client.calls) == 1
    url, kw = client.calls[0]
    assert url == iv.QUOTES_URL and kw["params"] == {"instrument_key": "K1,K2"} and "SECRET" in kw["headers"]["Authorization"] and "SECRET" not in repr(out)


@pytest.mark.parametrize("client,code", [(Client({}, 401), "AUTH_REQUIRED"), (Client({}, 500), "HTTP_500"), (Client(ValueError("x")), "BAD_JSON")])
def test_a_failed_fetch_is_a_code(client, code):
    """No quotes key: a failure can never look like an empty market. A blank token asks nothing."""
    assert iv.fetch("T", {"A": "K"}, session=client, now=1.0) == {"read_at": 1.0, "error": code}
    assert iv.fetch(" ", {"A": "K"}, session=client, now=1.0)["error"] == "NO_TOKEN" and len(client.calls) == 1


def test_a_body_without_data_has_no_quotes():
    """An odd body gives no quotes, so every stock is named as missing."""
    for body in ([], {"data": None}, {}):
        assert iv.fetch("T", {"A": "K"}, session=Client(body), now=1.0)["quotes"] == {}


def test_the_normal_day_needs_enough_recent_days():
    """15 days ending within 5 days count, in rupees (1 lakh = 100,000). 14 days, or a last day 6 days ago, do not. The read is READ ONLY and stops before today."""
    seen = []

    class Conn:
        """Answers the two reads."""
        def execute(self, sql, params=None):
            """Record and answer."""
            seen.append((sql, params))
            rows = {iv.STOCKS_SQL: [("A",), ("B",)], iv.NORMAL_SQL: [("A", 2.0, 15, DAY - dt.timedelta(days=5)), ("B", 2.0, 14, DAY), ("C", 2.0, 20, DAY - dt.timedelta(days=6))]}.get(sql, [])
            return type("Cur", (), {"fetchall": lambda self: rows})()

    class Repo:
        """A repository."""
        def ensure_schema(self):
            """Record it."""
            seen.append(("schema", None))

        @contextmanager
        def connect(self):
            """One connection."""
            yield Conn()

    assert iv.read_stored(Repo(), DAY) == {"stocks": ["A", "B"], "normal": {"A": 200_000.0}}
    assert [s for s, _ in seen] == ["schema", "SET TRANSACTION READ ONLY", iv.STOCKS_SQL, iv.NORMAL_SQL] and seen[-1][1] == (DAY - dt.timedelta(days=45), DAY, 20)
    assert "trade_date < %s" in iv.NORMAL_SQL and "n <= %s" in iv.NORMAL_SQL


def with_volume(bars, first=200.0, later=1.0):
    """Shares per minute: `first` before 9:30, `later` after."""
    return bars.assign(Volume=[first if t.time() < dt.time(9, 30) else later for t in bars.index])


def test_the_opening_range_in_words():
    """15 minutes x 200 shares x 100.5 = 301,500 rupees, 30.15% of a normal day of 1,000,000. Broke up at 10:00 with the stop at the low; the 15:10 exit ends it."""
    out = iv.opening("A", with_volume(minutes({**above("10:02", "11:00"), **UP}, last="11:00")), 1_000_000.0)
    assert (out["low"], out["high"], out["state"], out["since"], out["stop"]) == (100.0, 101.0, "broke up", "10:00", 100.0) and out["first 15 min, % of a normal day"] == pytest.approx(30.15)
    out = iv.opening("A", with_volume(minutes({**above("10:02", "15:29"), **UP})), None)
    assert out["state"] == "broke up, over at 15:10 (15:10 exit)" and out["first 15 min, % of a normal day"] is None
    assert iv.opening("A", with_volume(minutes(DOWN, last="10:01")), None)["state"] == "broke down"
    assert iv.opening("A", with_volume(minutes({"10:00": UP["10:00"]}, last="10:00")), None)["state"] == "broke up just now"
    assert iv.opening("A", with_volume(minutes(last="11:00")), None)["state"] == "inside the range" and iv.opening("A", with_volume(minutes()), None)["state"] == "no breakout by 14:30"
    past = {**UP, "10:01": (99.5, 100.0, 99.0, 99.5)}
    assert iv.opening("A", with_volume(minutes(past)), None)["state"] == "broke out, then opened back past the stop"
    late = iv.opening("A", with_volume(minutes().iloc[10:]), 1.0)
    assert late["state"].startswith("not known: only") and late["low"] is None and set(late) == set(out)


def test_opening_activity_needs_every_minute_and_volume_and_gaps_are_said():
    """One of the 15 minutes or one volume missing: the range stays, the activity is blank. Two minutes missing while the trade is on are named."""
    whole = with_volume(minutes({**above("10:02", "11:00"), **UP}, last="11:00"))
    holed = whole.drop(whole.index[3])
    silent = whole.copy()
    silent.iloc[3, silent.columns.get_loc("Volume")] = float("nan")
    for bars in (holed, silent):
        out = iv.opening("A", bars, 1e6)
        assert out["first 15 min, % of a normal day"] is None and out["high"] == 101.0 and out["state"] == "broke up"
    gap = whole.drop([pd.Timestamp(f"{DAY} 10:20"), pd.Timestamp(f"{DAY} 10:21")])
    assert iv.opening("A", gap, None)["state"] == "broke up; 2 minutes missing"
    assert iv.opening("A", whole, None, over=True)["state"] == "not known: the day is over, but its prices stop at 11:00"


def test_the_module_never_writes_or_orders():
    """No write statement, no order address, and only the listed imports."""
    text = Path(iv.__file__).read_text(encoding="utf-8")
    assert all(bad not in text for bad in ("INSERT", "UPDATE ", "DELETE", "place_order", "order/place"))
    assert {a.name for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Import) for a in n.names} == {"datetime", "statistics", "pandas", "market_home", "opening_range"}

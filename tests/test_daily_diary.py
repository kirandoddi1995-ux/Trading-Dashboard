"""daily_diary.py on an invented day: no network, no real price."""
import datetime as dt
import io
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import openpyxl
import pandas as pd
import pytest

import daily_diary as dd
import live_paper as lp
import paper_models as pm
from drive_archive import ArchiveError
from test_live_paper_view import day as stored_day
from test_live_paper_view import finished
from test_private_drive import Drive

DAY = dt.date(2026, 12, 29)
STOCKS = {f"S{i:03d}": {"isin": f"INE{i:09d}", "name": f"Company {i} & Sons", "industry": f"Industry {i % 7}"} for i in range(70)}
FNO = {s: f"NSE_EQ|NEW{i}" for i, s in enumerate(list(STOCKS)[:20])}
FACTS = [("index_close", "*", 3, {"Nifty 50": [25000.0, -0.5, 20.0, 3.0, 1.2], "NIFTY Midcap 100": [60000.0, 0.1, None, None, None], "Nifty Bank": [55000.0, 0.25, None, None, None], "India VIX": [13.0, 2.0, None, None, None]}),
         ("cash_flow", "FII", -500.0, {"bought": 7000.0, "sold": 7500.0}), ("cash_flow", "DII", 900.0, {"bought": 9000.0, "sold": 8100.0}),
         *(("delivery", s, 40.0, {}) for s in STOCKS), ("fo_ban", "S001", 1.0, None), ("fo_ban_file", "*", 1.0, {}), ("notice", "S069", 1, {"what": "a <large> order won"}), ("notice", "S069", 1, {"what": "a <large> order won"})]
SEEN = {"at": [[m, -0.1 * i, 60, 200] for i, m in enumerate(lp.MARKS, 1)], "range": 1.8}


def bars(close=100.0):
    """A whole session of minutes, falling to noon."""
    when = pd.date_range(f"{DAY} 09:15", periods=375, freq="min")
    price = [close - 0.01 * min(i, 200) for i in range(375)]
    return pd.DataFrame({"Open": price, "High": [p + 0.1 for p in price], "Low": [p - 0.1 for p in price], "Close": price, "Volume": 10.0}, index=when)


def trades():
    """Hammer gains, big candle loses, three in a row has too few, the coin loses a little."""
    def made(name, pct, n, **how):
        """The invented trades with what the diary needs besides."""
        return [t | {"s": f"S{i:03d}", "stop": 99.0, "target": 102.0} for i, t in enumerate(finished(name, pct, n, **how))]
    return {"hammer": made("hammer", 1.0, 6), "big_candle": made("big_candle", -1.0, 7, why="stop"), "three_in_a_row": made("three_in_a_row", 2.0, 2), "coin": made("coin", -0.3, 6, why="15:10"), lp.DAY: [{"candles": 58}]}


class Repo:
    """Answers the diary's three questions."""

    def __init__(self, facts=FACTS, live=None, days=None):
        """An invented day unless told otherwise."""
        self.answers = {dd.FACTS_SQL: facts, lp.LIVE_SQL: list((trades() if live is None else live).items()), lp.DAYS_SQL: days if days is not None else [(*stored_day(DAY, True)[:2], [{"counts": False, "stocks": 217, "usable": 168.6, "candles": 58, "trades": 15, "left_open": 0, "market": SEEN}])]}

    @contextmanager
    def connect(self):
        """One connection."""
        yield SimpleNamespace(execute=lambda sql, args=(): SimpleNamespace(fetchall=lambda: self.answers[sql]))


@pytest.fixture
def market(monkeypatch):
    """The provider and the lists of stocks."""
    import nse_industry
    asked = SimpleNamespace(quotes=[], minutes=[], lost=0, bars=375)

    def quotes(token, keys, **_):
        """The stocks rise by their number; S000 did not trade."""
        asked.quotes.append(dict(keys))
        at = int(dt.datetime(2026, 12, 29, 15, 29, tzinfo=lp.iv.IST).timestamp() * 1000)
        out = {s: {"last_trade_time": at if s != "S000" else 0, "last_price": 100.0 + int(s[1:]) / 10, "average_price": 100.0, "volume": 1e6, "net_change": int(s[1:]) / 10 - 3.0, "ohlc": {"open": 100.0, "high": 110.0, "low": 90.0}} for s in keys}
        return {"quotes": dict(list(out.items())[asked.lost:])}

    def minutes(_client, _token, key, _day, *, now):
        """Each stock's minutes."""
        asked.minutes.append(key)
        return bars(25000.0 if "Nifty 50" in key else 100.0).head(asked.bars)
    monkeypatch.setattr(nse_industry, "members", lambda: STOCKS)
    monkeypatch.setattr(dd.past, "stock_keys", lambda repo, day: FNO)
    monkeypatch.setattr(dd.iv, "fetch", quotes)
    monkeypatch.setattr(dd.orb, "fetch_minutes", minutes)
    monkeypatch.setattr(dd.time, "sleep", lambda s: None)
    monkeypatch.setattr(dd.many, "__defaults__", (lambda s: None,))
    return asked


def files(drive):
    """{name: file} of what lies on the invented Drive."""
    return {f["name"]: f for f in drive.files.values()}


def test_the_whole_day_is_written_read_and_not_twice(market, monkeypatch):
    """Three files in the month's folder; the words say what happened, the candles are judged for the day only."""
    drive, shared = Drive(), []
    monkeypatch.setattr(dd.day_minutes, "store", lambda repo, day, bars, minutes: shared.append((day, bars, minutes)))
    out = dd.make(Repo(), "t", drive, DAY, DAY, kept=1)
    (day, kept, minutes), = shared          # the F&O stocks' whole day for the pages, without the indices
    assert day == DAY and set(kept) == set(FNO) and minutes == 375 and set(kept["S001"]) == set(range(375)) and len(kept["S001"][0]) == 5
    assert out == {"status": "WRITTEN", "day": "2026-12-29", "trades": 21, "day_prices": 69, "minute_stocks": 23, "missing": 0}
    there = files(drive)
    assert set(there) == {"Market diary (private)", "2026-12", "2026-12-29 Trades and prices.xlsx", "2026-12-29 One-minute prices.zip", "2026-12-29 Market diary"}
    assert market.quotes[0]["S001"] == "NSE_EQ|NEW1" and market.quotes[0]["S050"] == "NSE_EQ|INE000000050"          # today's code after a split
    text = there["2026-12-29 Market diary"]["data"].decode()
    for words in ("Nifty 50 25,000.00 (-0.50%)", "Nifty Midcap 100 60,000.00 (+0.10%)", "NIFTY fell 0.50%; 39 of 69 stocks rose", "Candles that gained:</b> hammer (", "Candles that lost:</b> big candle (-", "15 pretend trades", "Foreign funds:</b> bought shares for ₹7,000 crore and sold for ₹7,500 crore: more sold by ₹500 crore", "a &lt;large&gt; order won", "allowed that day in:</b> S001", "NIFTY through the day",
                  "This day does not count for the test: on average only 169 of the 217 stocks", "Ten largest rises", "middle one of 200 stocks", "At the end of each five-minute candle from 09:45 to 14:30"):
        assert words in text, words
    assert "Missing in this diary" not in text and "<large>" not in text and "a &lt;large&gt; order won; a" not in text
    candles = text[text.index("3. The candles"):text.index("4. The other models")]
    assert "<b>GAINED</b></td>" in candles and "<b>LOST</b></td>" in candles and "<td>better</td>" in candles and "<td>worse</td>" in candles and "under 5 finished trades" in candles and "Morning trend" not in candles and "works" not in candles
    book = openpyxl.load_workbook(io.BytesIO(there["2026-12-29 Trades and prices.xlsx"]["data"]))
    assert book.sheetnames == ["What happened", "Candles and models", "All trades", "Day prices", "Industries", "Indices"]
    assert book["All trades"].max_row == 22 and book["Day prices"].max_row == 70 and [c.value for c in book["All trades"][1]][:8] == ["in", "stock", "model", "way", "shares", "price in", "stop", "target"]
    prices = {r[0].value: r for r in book["Day prices"].iter_rows(min_row=2)}
    assert prices["S010"][9].value == pytest.approx((101.0 / 103.0 - 1) * 100, abs=0.01) and prices["S069"][14].value == "a <large> order won" and "S000" not in prices
    with zipfile.ZipFile(io.BytesIO(there["2026-12-29 One-minute prices.zip"]["data"])) as box:
        table = pd.read_csv(box.open(box.namelist()[0]))
    assert len(table) == 23 * 375 and set(table["stock"]) >= {"NIFTY 50", "S000"} and table["time"].iloc[0] == "09:15"
    sent = len(drive.sent)
    assert dd.make(Repo(), "t", drive, DAY, DAY, kept=1) == {"status": "DONE BEFORE", "day": "2026-12-29"} and len(drive.sent) == sent
    assert dd.make(Repo(), "t", drive, DAY, DAY, again=True, kept=1)["status"] == "WRITTEN" and len(files(drive)) == 5          # replaced, not doubled


def test_it_waits_in_the_evening_and_writes_what_there_is_the_next_morning(market, monkeypatch):
    """Without the funds' figures: later. The next day: with a sentence; prices from the daily history."""
    some = [r for r in FACTS if r[0] != "cash_flow"]
    drive = Drive()
    assert dd.make(Repo(some), "t", drive, DAY, DAY, kept=1) == {"status": "WAITS", "day": "2026-12-29", "missing": 1} and not drive.sent
    assert dd.make(Repo(days=[]), "t", drive, DAY, DAY, kept=1)["status"] == "WAITS" and not drive.sent          # the program's day is not stored yet
    history = pd.DataFrame([[1.0, 2.0, 0.5, 100.0, 5.0], [99.0, 104.0, 98.0, 103.0, 7.0]], columns=["Open", "High", "Low", "Close", "Volume"], index=pd.to_datetime(["2026-12-28", "2026-12-29"]))
    reach = []
    monkeypatch.setattr(dd, "fetch_daily_candles", lambda _c, _t, _k, days, **k: reach.append(days) or history)
    shared = []
    monkeypatch.setattr(dd.day_minutes, "store", lambda *a: shared.append(a))
    out = dd.make(Repo(some, live={}, days=[]), "t", drive, DAY, DAY + dt.timedelta(days=1))
    text = files(drive)["2026-12-29 Market diary"]["data"].decode()
    assert not shared          # the table takes the running day only
    assert out["status"] == "WRITTEN" and out["missing"] == 3 and out["trades"] == 0 and set(reach) == {16} and not market.quotes
    assert "Missing in this diary:</b> what foreign and Indian funds bought and sold, the end of the program&#x27;s trading day, the copy of the kept price files" in text and "The program made no trade that day" in text and "Candles that gained:</b> none" in text and "of 70 stocks 70 rose" in text
    assert dd.from_history(history.iloc[1:], DAY) is None and dd.from_history(history, dt.date(2026, 12, 30)) is None


def test_too_few_prices_stop_the_evening(market):
    """More than a tenth unread: nothing is written, the next run tries again."""
    market.lost = 20
    drive = Drive()
    with pytest.raises(RuntimeError, match="day prices of 50 of 70"):
        dd.make(Repo(), "t", drive, DAY, DAY, kept=1)
    market.lost, market.bars = 0, 100
    with pytest.raises(RuntimeError, match="whole one-minute prices of 0 of 23"):
        dd.make(Repo(), "t", drive, DAY, DAY, kept=1)
    assert not drive.sent


def test_a_trade_without_an_end_is_counted_and_a_tie_with_luck_is_no_loss():
    """Six trades nobody took: made, not finished. The same mean as the coin toss is not worse."""
    open_ones = [{k: v for k, v in t.items() if k not in ("out", "exit", "why", "last")} for t in trades()["hammer"]]
    table = dd.model_table(dd.view.standing({"hammer": open_ones, "engulfing": trades()["coin"], "coin": trades()["coin"]}, {}), []).set_index("_model")
    assert table.loc["hammer", ["trades", "gained", "lost", "result"]].tolist() == [6, 0, 0, "under 5 finished trades"] and table.loc["engulfing", ["result", "against the coin toss"]].tolist() == ["LOST", "the same"]
    assert table.loc["inside_break", "result"] == "no trade"


def test_reading_leaves_out_what_fails_and_ends_with_a_rejected_token():
    """Twice at most."""
    seen = []

    def read(key):
        """b never answers."""
        seen.append(key)
        if key == "b":
            raise OSError("https://secret")
        return key
    assert dd.many(read, {"A": "a", "B": "b"}, lambda s: None) == {"A": "a"} and seen == ["a", "b", "b"]
    with pytest.raises(PermissionError):
        dd.many(lambda key: (_ for _ in ()).throw(PermissionError("t")), {"A": "a"}, lambda s: None)


def test_the_tally_counts_days_not_results():
    """Days with a gain and with a loss of the first way of each model; too few trades: no day."""
    some = [stored_day(DAY, True, 0.5), stored_day(DAY, True, -0.5), stored_day(DAY, True, None)]
    assert dd.days_of(some)["hammer"] == (1, 1) and dd.days_of([]) == {m: (0, 0) for m in pm.MODELS}


def test_the_price_files_are_copied_once(tmp_path):
    """The same bytes are not sent again; a missing folder is no error."""
    (tmp_path / "2026Q3.parquet").write_bytes(b"prices")
    drive = Drive()
    assert dd.keep_price_files(drive, tmp_path) == 1 == dd.keep_price_files(drive, tmp_path) and drive.sent == ["2026Q3.parquet"]
    assert dd.keep_price_files(drive, tmp_path / "none") == 0


def test_the_command(monkeypatch, caplog):
    """Not set up, a day that is not over, a failure: a code each, and no secret in the log."""
    import weak_live
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN", "DRIVE_OAUTH_TOKEN_JSON"):
        monkeypatch.delenv(name, raising=False)
    assert dd.main([]) == 2
    for name in ("DATABASE_URL", "UPSTOX_ANALYTICS_TOKEN"):
        monkeypatch.setenv(name, "postgres://secret")
    monkeypatch.setenv("DRIVE_OAUTH_TOKEN_JSON", "{}")
    monkeypatch.setattr(weak_live, "last_session", lambda now: DAY)
    assert dd.main(["--day", "2026-12-30"]) == 2 == dd.main(["--day", "2026-12-27"])
    assert dd.main([]) == 1          # no Drive token
    monkeypatch.setattr(dd, "credentials", lambda info: None)
    monkeypatch.setattr(dd, "DriveArchive", lambda creds, folder: Drive())
    caplog.set_level("INFO")
    for fails in (RuntimeError("day prices of 5 of 500 only"), ValueError("https://secret"), ArchiveError("DRIVE_HTTP_500"), type("Odd", (RuntimeError,), {})("https://secret")):
        monkeypatch.setattr(dd, "make", lambda *a, e=fails, **k: (_ for _ in ()).throw(e))
        assert dd.main([]) == 1
    monkeypatch.setattr(dd, "make", lambda *a, **k: {"status": "WRITTEN"})
    assert dd.main(["--files", "none"]) == 0 and '"price_files": 0' in caplog.text and "5 of 500" in caplog.text and "secret" not in caplog.text

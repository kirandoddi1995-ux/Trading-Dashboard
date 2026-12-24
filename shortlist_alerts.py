"""Phone messages (Telegram) while the market is open: a stock on one of our lists crosses its average price of the day (VWAP) or leaves its first 15 minutes, in the list's own direction, on heavy volume.

A message states what happened. The lists are UNPROVEN and under forward tests (PREREG5, PREREG6): not a signal, an order or advice, and nothing here works out how a list or an alert did.
PREREG7 tested the crosses on 2024 and 2025 (24 Dec 2026): they do not carry on, with or without heavy volume. RUSH stays only to keep the messages few.
The rule, once per stock, line and day (one reading a minute, 9:31 to 15:00 IST):
- The names are today's ten o'clock list, and the newest swing and futures lists of an earlier session. Buy side: a cross upwards. Sell side: downwards.
- The price was seen on the other side of the line before, is past it now, and still was at the next reading.
- The shares traded in the last five minutes, per minute, are at least RUSH times the day's rate before them. It counts within HOLD of the cross; later the price has to cross again.
Failure model (written before the code):
- A run that takes over in the day first goes through the stocks' one-minute bars so far, so it knows on which side of a line each one stood; crosses of the last CATCH that nobody told are told late, with their own time. Older ones are not.
- After GAP without a reading a stock already past its line has to come back first.
- The bars leave out the opening auction's shares, the quotes hold them: the totals are joined at the first reading as if nothing had traded in between, so the join can never look like a rush.
- Two runs, or a restart: the row in `exchange_daily_facts` (kind 'alert', insert-only) comes first and only a new row is sent, so nothing is sent twice. A failed insert is sent all the same: a repeat is cheaper than a silence.
- Telegram fails: one more try (which can repeat a message), then the row stays on the page and the run ends red.
- Upstox fails: the round is skipped; MAX_FAILED in a row, or a rejected token, ends the run red. Supabase starts the workflow again every 15 minutes and it runs once at a time, so the waiting one takes over at once.
- No list at all, or an unreviewed calendar year: red. A holiday or a start after 15:00: quiet.
- The first 15 minutes of a stock cannot be read: three tries, then that stock is watched for its average price only.
The log holds counts only: it is public.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

import exchange_daily as ed
import intraday_list as ten
import intraday_view as iv
import opening_range as orb
import ranked_lists as rl
from nifty_session_calendar import cash_session

log = logging.getLogger("shortlist_alerts")

KIND, SOURCE = "alert", "shortlist_alerts/v1"
FROM, UNTIL = iv.OPENING_READY, dt.time(15, 0)
LAST_OF_RANGE = dt.time(9, 29)
TEN_BY = dt.time(10, 20)                 # the ten o'clock list is stored by then or not at all
EVERY, PAUSE = 60.0, 0.25
RUSH = 2.0                               # keeps the messages few; it does not make a cross better (PREREG7)
RECENT, RECENT_MOST = dt.timedelta(minutes=5), dt.timedelta(minutes=8)          # "the last five minutes" when readings were missed in between
HOLD, GAP = dt.timedelta(minutes=5), dt.timedelta(minutes=3)
CATCH = dt.timedelta(minutes=15)
MAX_FAILED, TRIES, LIST_DAYS, A_MESSAGE = 10, 3, 5, 15
LANES = {ten.LANE: "ten o'clock list", "swing": "swing list", "futures": "futures list"}
RULE = (f"A message goes to Telegram, once per stock and line a day, when a stock on the ten o'clock, swing or futures list crosses its average price of the day (VWAP) or leaves its first 15 minutes in the list's direction, "
        f"stays there for a minute, and trades at least {RUSH:g} times the day's volume per minute.")
TEN_LATER = "The ten o'clock list joins when it is stored. "
NOTE = "Unproven lists, not advice. Tested on 2024 and 2025, such crosses did not carry on. Look at the chart before any trade."
TESTED = ("Tested once, with rules fixed beforehand (PREREG7), on every such cross between 9:31 and 14:30 of 217 stocks in 2024 and 2025, 306,915 in all: until 15:00 the price moved 0.04% AGAINST the cross on average, a loss of about 0.24% after costs. "
          "Heavy volume (1.5, 2 or 3 times) made no difference: the condition stays only to keep the messages few. The test took every stock both ways, not only the listed ones in the list's direction.")

LISTS_SQL = """SELECT DISTINCT ON (lane) lane, list_date, members FROM quant_app.ranked_lists
WHERE (lane = %s AND version = %s AND list_date = %s) OR (lane IN ('swing', 'futures') AND version = %s AND list_date >= %s AND list_date < %s) ORDER BY lane, list_date DESC"""
PAGE_SQL = "SELECT symbol, key, value::float8 AS value, detail, observed_at FROM quant_app.exchange_daily_facts WHERE kind = 'alert' AND trade_date = %s ORDER BY observed_at DESC, symbol, key"


class NoWatch(RuntimeError):
    """Why the watch cannot go on."""


@dataclass
class Line:
    """What was seen of one stock against one line today."""
    ready: bool = False                  # seen on the other side since the last cross
    since: dt.datetime | None = None     # first reading past the line
    done: bool = False


@dataclass
class Stock:
    """One stock in one direction (+1 up, -1 down) and the lists it is on."""
    symbol: str
    side: int
    lists: tuple[str, ...]
    edge: float | None = None            # the high (up) or the low (down) of the first 15 minutes
    tries: int = 0
    seen: deque[tuple[dt.datetime, float]] = field(default_factory=deque)          # (moment, shares traded so far), the last RECENT_MOST
    owed: bool = False                   # listed when this run took over from an earlier one: crosses it missed are still to be told
    replayed: bool = False               # `seen` holds totals from bars, not yet joined to the quotes' totals
    lines: dict[str, Line] = field(default_factory=lambda: {"vwap": Line(), "range": Line()})


def pace(seen: Sequence[tuple[dt.datetime, float]]) -> float | None:
    """Shares a minute since the reading about five minutes ago over the day's rate until then; None without such a reading or with a total that fell."""
    at, total = seen[-1]
    past = [(t, v) for t, v in seen if RECENT <= at - t <= RECENT_MOST]
    if not past:
        return None
    then, before = past[-1]
    minutes = (then - then.replace(hour=orb.OPEN.hour, minute=orb.OPEN.minute, second=0, microsecond=0)).total_seconds() / 60.0
    if minutes <= 0 or before <= 0 or total < before:
        return None
    return (total - before) / ((at - then).total_seconds() / 60.0) / (before / minutes)


def step(stock: Stock, figures: Mapping[str, float], at: dt.datetime) -> list[dict[str, Any]]:
    """Take one reading (`intraday_view._figures`) at `at` (IST) and return what has to be told."""
    if stock.seen and at - stock.seen[-1][0] > GAP:
        for line in stock.lines.values():
            line.ready, line.since = False, None
    if stock.replayed and stock.seen:
        shift = figures["volume"] - stock.seen[-1][1]
        stock.seen = deque((t, v + shift) for t, v in stock.seen)
    stock.replayed = False
    stock.seen.append((at, figures["volume"]))
    while at - stock.seen[0][0] > RECENT_MOST:
        stock.seen.popleft()
    times, out = pace(stock.seen), []
    for name, level in (("vwap", figures["vwap"]), ("range", stock.edge)):
        line = stock.lines[name]
        if level is None or line.done:
            continue
        if (figures["last"] - level) * stock.side <= 0:
            line.ready, line.since = True, None
        elif line.ready and line.since is None:
            line.since = at
        elif line.ready and at - line.since > HOLD:
            line.ready = False
        elif line.ready and times is not None and times >= RUSH:
            line.done = True
            out.append({"symbol": stock.symbol, "side": stock.side, "line": name, "price": figures["last"], "level": level, "times": times, "lists": list(stock.lists), "at": at})
    return out


def replay(stock: Stock, bars: pd.DataFrame) -> list[dict[str, Any]]:
    """Take the day's finished one-minute bars (naive IST times) as if they had been read one by one; the crosses from FROM on. The lines stay open for a new cross: whether one was told is the database's to say."""
    totals = bars["Volume"].cumsum()
    average = ((bars["High"] + bars["Low"] + bars["Close"]) / 3.0 * bars["Volume"]).cumsum() / totals
    out = []
    for begun, last, vwap, total in zip(bars.index, bars["Close"], average, totals):
        at = (begun + dt.timedelta(minutes=1)).to_pydatetime().replace(tzinfo=iv.IST)
        out += [e for e in step(stock, {"last": float(last), "vwap": float(vwap), "volume": float(total)}, at) if at.time() >= FROM]
        for line in stock.lines.values():
            line.ready, line.done = line.ready and not (line.done and at.time() >= FROM), False          # the same cross is found once; a new one needs the price back first. One of before FROM can still be told at FROM
    stock.replayed = True
    return out


def text(event: Mapping[str, Any]) -> str:
    """One alert in words."""
    way = "above" if event["side"] > 0 else "below"
    what = (f"crossed {way} its average price of the day" if event["line"] == "vwap" else f"went {way} its first 15 minutes")
    return (f"{event['symbol']} {what} ({event['level']:,.2f}) at {event['at']:%H:%M}. Price {event['price']:,.2f}, volume {event['times']:.1f} times the day's pace. "
            f"{'Buy' if event['side'] > 0 else 'Sell'} side of: {', '.join(event['lists'])}.")


def row(event: Mapping[str, Any], day: dt.date) -> dict[str, Any]:
    """The stored fact; its key makes a stock, line and direction unique in a day."""
    detail = {"level": round(event["level"], 4), "times": round(event["times"], 2), "lists": event["lists"]}
    return ed.row(KIND, day, event["symbol"], key=f"{event['line']} {'up' if event['side'] > 0 else 'down'}", value=round(event["price"], 4), detail=detail, source=SOURCE, observed_at=event["at"])


def read_lists(repo: Any, day: dt.date) -> dict[str, tuple[dt.date, list[dict[str, Any]]]]:
    """{lane: (its day, its members)}: today's ten o'clock list and the newest swing and futures lists of the days before."""
    with repo.connect() as conn:
        found = conn.execute(LISTS_SQL, (ten.LANE, ten.VERSION, day, rl.VERSION, day - dt.timedelta(days=LIST_DAYS), day)).fetchall()
    return {lane: (when, members) for lane, when, members in found}


def names(lists: Mapping[str, tuple[dt.date, Sequence[Mapping[str, Any]]]], day: dt.date) -> dict[tuple[str, int], tuple[str, ...]]:
    """{(symbol, direction): the lists that name it, in words}."""
    out: dict[tuple[str, int], tuple[str, ...]] = {}
    for lane, words in LANES.items():
        if lane in lists:
            when, members = lists[lane]
            for m in members:
                key = (m["symbol"], 1 if m["side"] == "long" else -1)
                out[key] = out.get(key, ()) + (words if when == day else f"{words} of {when:%d %b}",)
    return out


class Watch:
    """The day's state and the four ways out: `fetch` ({symbol: key} -> `intraday_view.fetch` answer), `minutes` (symbol -> today's one-minute bars), `send` (text -> delivered?), `repo`."""

    def __init__(self, repo: Any, *, fetch: Callable[[Mapping[str, str]], dict[str, Any]], minutes: Callable[[str], pd.DataFrame], send: Callable[[str], bool], keys: Mapping[str, str],
                 clock: Callable[[], dt.datetime], sleep: Callable[[float], None]) -> None:
        """Nothing is read yet."""
        self.repo, self.fetch, self.minutes, self.send, self.keys, self.clock, self.sleep = repo, fetch, minutes, send, keys, clock, sleep
        self.stocks: dict[tuple[str, int], Stock] = {}
        self.count: Counter[str] = Counter()
        self.lanes: set[str] = set()
        self.settled = False             # no more list can come
        self.late: list[dict[str, Any]] = []
        self.day = clock().date()

    def look_for_lists(self) -> None:
        """Add the names of lists that are stored by now; what was seen of a stock already watched is kept."""
        try:
            lists = read_lists(self.repo, self.day)
        except Exception as exc:
            if not self.stocks:
                raise
            log.warning("the lists were not read again (%s)", type(exc).__name__)          # asked again in a minute
            return
        self.lanes = set(lists)
        self.settled = ten.LANE in lists or self.clock().time() > TEN_BY
        for key, where in names(lists, self.day).items():
            if key[0] not in self.keys:
                continue
            if key in self.stocks:
                self.stocks[key].lists = where
            else:
                self.stocks[key] = Stock(key[0], key[1], where)

    def read_edges(self) -> None:
        """The first 15 minutes of the stocks that have none yet, one request a stock name."""
        for symbol in sorted({s.symbol for s in self.stocks.values() if s.edge is None and s.tries < TRIES}):
            mine = [s for s in self.stocks.values() if s.symbol == symbol]
            try:
                bars = self.minutes(symbol)
                if bars.empty or bars.index[-1].time() < LAST_OF_RANGE:
                    raise ValueError("the first 15 minutes are not all published")
                found = orb.replay(bars, iv.OPENING_MINUTES)
            except PermissionError as exc:
                raise NoWatch("Upstox rejected the token") from exc
            except Exception as exc:          # one stock's prices: the others go on, and so does this one's average price
                log.warning("first minutes of one stock not read (%s)", type(exc).__name__)
                for s in mine:
                    s.tries += 1
                continue
            finally:
                self.sleep(PAUSE)
            for s in mine:
                s.edge = found["high"] if s.side > 0 else found["low"]
                missed = replay(s, bars)
                since = ten.START if s.lists == (LANES[ten.LANE],) else FROM          # not on any list before
                self.late += [e for e in missed if s.owed and self.clock() - e["at"] <= CATCH and e["at"].time() >= since]

    def store(self, rows: Sequence[Mapping[str, Any]]) -> list[bool]:
        """For each row whether it is new; a row that could not be stored counts as new."""
        out = []
        for one in rows:
            try:
                out.append(ed.insert(self.repo, [one]) > 0)
            except Exception as exc:
                log.warning("an alert was not stored (%s)", type(exc).__name__)
                self.count["not_stored"] += 1
                out.append(True)
        return out

    def tell(self, message: str) -> None:
        """Send, once more after a failure."""
        if self.send(message):
            return
        self.sleep(5.0)
        if not self.send(message):
            self.count["not_sent"] += 1

    def round(self) -> bool:
        """One reading of every stock; False when Upstox did not answer."""
        answer = self.fetch({s: self.keys[s] for s in sorted({s.symbol for s in self.stocks.values()})})
        if answer.get("error") == "AUTH_REQUIRED":
            raise NoWatch("Upstox rejected the token")
        if "error" in answer:
            return False
        at, events, self.late = dt.datetime.fromtimestamp(answer["read_at"], iv.IST), self.late, []
        for stock in self.stocks.values():
            figures = iv._figures(answer["quotes"].get(stock.symbol, {}), self.day)
            if not isinstance(figures, str):
                events += step(stock, figures, at)
        fresh = [e for e, new in zip(events, self.store([row(e, self.day) for e in events])) if new]
        self.count["alerts"] += len(fresh)
        for start in range(0, len(fresh), A_MESSAGE):
            self.tell("\n\n".join([*map(text, fresh[start:start + A_MESSAGE]), NOTE]))
        return True

    def run(self) -> dict[str, int]:
        """Watch until UNTIL and return the counts. NoWatch when it cannot go on."""
        while self.clock().time() < FROM:
            self.sleep(5.0)
        failed, begun = 0, False
        while (now := self.clock()).time() < UNTIL:
            if not self.settled:
                self.look_for_lists()
            if self.stocks:
                first = not begun and self.store([ed.row(KIND, self.day, "*", key="start", qty=len(self.stocks), source=SOURCE, observed_at=now)])[0]
                if not begun and (not first or self.count["not_stored"] > 0):          # not known: a late message is cheaper than none
                    for stock in self.stocks.values():
                        stock.owed = True
                self.read_edges()
                if first:
                    self.tell(f"Watching {len({s.symbol for s in self.stocks.values()})} listed stocks from {now:%H:%M} until {UNTIL:%H:%M}. {'' if ten.LANE in self.lanes else TEN_LATER}{NOTE}")
                begun = True
                failed = 0 if self.round() else failed + 1
                self.count["rounds"] += 1
                if failed >= MAX_FAILED:
                    raise NoWatch(f"{failed} readings failed one after the other")
            elif self.settled:
                raise NoWatch("no list is stored")
            self.sleep(max(1.0, EVERY - (self.clock() - now).total_seconds()))
        return {"stocks": len(self.stocks), **self.count}


def open_today(now: dt.datetime) -> bool:
    """Whether there is anything left to watch today. NoWatch in a year whose holidays were not reviewed."""
    try:
        kind = cash_session(now.date())["kind"]
    except ValueError as exc:
        raise NoWatch(f"the holiday calendar does not cover {now.year}") from exc
    return kind == "REGULAR" and now.time() < UNTIL


def read_page(repo: Any, day: dt.date) -> tuple[pd.DataFrame, dt.datetime | None]:
    """(the day's alerts, newest first; when the watch first started, None when nothing watched that day) in one READ ONLY transaction after the repository's role and schema checks."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        found = conn.execute(PAGE_SQL, (day,)).fetchall()
    start = next((at.astimezone(iv.IST) for symbol, _, _, _, at in found if symbol == "*"), None)
    rows = [{"time": f"{at.astimezone(iv.IST):%H:%M}", "stock": symbol, "what": f"{'above' if key.endswith('up') else 'below'} {'VWAP' if key.startswith('vwap') else 'its first 15 minutes'}", "price then": price,
             "line": detail["level"], "volume x pace": detail["times"], "on": ", ".join(detail["lists"])} for symbol, key, price, detail, at in found if symbol != "*"]
    return pd.DataFrame(rows, columns=["time", "stock", "what", "price then", "line", "volume x pace", "on"]), start


def main(argv: Sequence[str] | None = None) -> int:
    """CLI, no options. Needs DATABASE_URL, UPSTOX_ANALYTICS_TOKEN and the two Telegram secrets. Exit 0 after a whole watch or with nothing to watch, 1 when it broke off or something was not delivered or stored, 2 without its settings."""
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import run_failure_alert as phone
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    where = phone._destination(os.environ)
    if not (url and token) or isinstance(where, str):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required" if not isinstance(where, str) else where)
        return 2
    import fundamental_load as fl
    import nse_industry
    import share_codes

    def clock() -> dt.datetime:
        """Now, in IST."""
        return dt.datetime.now(iv.IST)
    try:
        if not open_today(clock()):
            log.info("nothing to watch: no regular session, or it is past %s", UNTIL)
            return 0
        repo = fl.Db(url)
        today = clock().date()
        keys = {s: "NSE_EQ|" + m["isin"] for s, m in share_codes.current(nse_industry.members(), share_codes.read(repo, today)).items()}
        out = Watch(repo, fetch=lambda wanted: iv.fetch(token, wanted), minutes=lambda s: orb.fetch_minutes(None, token, keys[s], today, now=clock()),
                    send=lambda words: phone.send_text(os.environ, words) == "RUN_ALERT_SENT", keys=keys, clock=clock, sleep=time.sleep).run()
    except NoWatch as exc:
        log.error("the watch broke off: %s", exc)
        return 1
    except Exception as exc:          # a database or driver failure: its text could carry the address
        log.error("the watch broke off: %s", type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 1 if out.get("not_sent") or out.get("not_stored") else 0


if __name__ == "__main__":
    sys.exit(main())

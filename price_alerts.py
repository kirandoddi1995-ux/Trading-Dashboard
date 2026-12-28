"""Tell the owner on his phone (Telegram) when a stock reaches a price he typed into the app himself. One reading a minute in the session; each alert speaks once.

It states a fact about a price: no signal, no order, no advice.
Failure model (written before the code):
- The price jumps past the level between two readings, or overnight: it is told at the first reading on the far side, with the price of that moment.
- Telegram fails: the alert stays open and is tried again at the next reading; it is marked as told only after it was sent. When the mark fails after sending, this run remembers it, so at worst another run repeats one message: a repeat is cheaper than silence.
- Two runs at once: the workflow lets one run at a time; the next one waits.
- A quote of an earlier day (a halted stock, before the open): not used, or a level passed last week would be told as new.
- A stock without a share code: counted and left waiting; the page only offers stocks that have one.
- Upstox fails: that reading is skipped; MAX_FAILED in a row, or a rejected token, ends the run red, and the next start (every 15 minutes) takes over.
- The session is longer than a GitHub job may be: a run leaves after LONGEST and the next one, already waiting, goes on.
- Nothing to watch: the run ends at once, green. An alert typed in later is found by the next start.
- The log is public: it holds counts only, never a stock or a price.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import intraday_view as iv
from nifty_session_calendar import cash_session

log = logging.getLogger("price_alerts")

FROM, UNTIL = dt.time(9, 15, 30), dt.time(15, 30)
EVERY, MAX_FAILED = 60.0, 10
LONGEST = dt.timedelta(minutes=330)          # GitHub ends a job after 6 hours, as a failure: this run leaves before that and the waiting one goes on
INDICES = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank"}          # their quotes carry no last trade
OPEN_SQL = "SELECT alert_id, ticker, above, level FROM equity_operations.price_alerts_open()"
TOLD_SQL = "SELECT equity_operations.price_alert_told(%s, %s)"


class NoWatch(RuntimeError):
    """The watch cannot go on; the message is safe to print."""


def price(ticker: str, quote: Mapping[str, Any], day: dt.date) -> float | None:
    """The last price of today's session, or None."""
    try:
        last = float(quote["last_price"])
        if not math.isfinite(last) or last <= 0:
            return None
        if ticker not in INDICES and dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, iv.IST).date() != day:
            return None
        return last
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def reached(above: bool, level: float, last: float) -> bool:
    """Is the price at the level or past it?"""
    return last >= level if above else last <= level


def text(ticker: str, above: bool, level: float, last: float, at: dt.datetime) -> str:
    """The message."""
    return f"{ticker} is at ₹{last:,.2f} ({at:%H:%M}). You asked to be told at ₹{level:,.2f} or {'higher' if above else 'lower'}.\nThis is your own price alert, not advice. It is done now: set a new one in the app if you want."


def read_open(repo: Any) -> list[tuple[str, str, bool, float]]:
    """The alerts that wait: (id, stock, above, level)."""
    with repo.connect() as conn:
        return [(str(i), t, bool(a), float(level)) for i, t, a, level in conn.execute(OPEN_SQL).fetchall()]


def mark(repo: Any, alert: str, last: float) -> None:
    """Keep that it was told."""
    with repo.connect() as conn:
        conn.execute(TOLD_SQL, (alert, last))
        conn.commit()


def watch(*, waiting: Callable[[], Sequence[tuple[str, str, bool, float]]], told: Callable[[str, float], None], fetch: Callable[[Mapping[str, str]], Mapping[str, Any]], send: Callable[[str], bool], keys: Mapping[str, str],
          clock: Callable[[], dt.datetime], sleep: Callable[[float], None]) -> dict[str, int]:
    """Read once a minute until the close or until no alert waits; the counts. NoWatch when it cannot go on."""
    count: Counter[str] = Counter()
    done: set[str] = set()
    begun = clock()
    failed, day = 0, begun.date()
    while clock().time() < FROM:
        sleep(5.0)
    while (now := clock()).time() < UNTIL and now - begun < LONGEST:
        try:
            mine = [a for a in waiting() if a[0] not in done]
            known = {ticker: keys[ticker] for _, ticker, _, _ in mine if ticker in keys}
            count["no_code"] = sum(a[1] not in keys for a in mine)
            if not known:
                break
            answer = fetch(known)
            if answer.get("error") == "AUTH_REQUIRED":
                raise NoWatch("Upstox rejected the token")
            if "error" in answer:
                raise OSError("no answer")
            failed = 0
        except NoWatch:
            raise
        except Exception as exc:
            failed += 1
            log.warning("a reading failed (%s)", type(exc).__name__)
            if failed >= MAX_FAILED:
                raise NoWatch(f"{failed} readings failed one after the other") from exc
            sleep(EVERY)
            continue
        count["readings"] += 1
        at = dt.datetime.fromtimestamp(answer["read_at"], iv.IST)
        for alert, ticker, above, level in mine:
            last = price(ticker, answer["quotes"].get(ticker, {}), day)
            if last is None or not reached(above, level, last):
                continue
            if not send(text(ticker, above, level, last, at)):
                count["send_failed"] += 1          # still open: the next reading tries again
                continue
            done.add(alert)
            count["told"] += 1
            try:
                told(alert, last)
            except Exception as exc:
                log.warning("one told alert was not marked (%s)", type(exc).__name__)
                count["not_marked"] += 1
        sleep(max(1.0, EVERY - (clock() - now).total_seconds()))
    return dict(count)


def open_today(now: dt.datetime) -> bool:
    """Whether there is anything left to watch today. NoWatch in a year whose holidays were not reviewed."""
    try:
        kind = cash_session(now.date())["kind"]
    except ValueError as exc:
        raise NoWatch(f"the holiday calendar does not cover {now.year}") from exc
    return kind == "REGULAR" and now.time() < UNTIL


def main(argv: Sequence[str] | None = None) -> int:
    """CLI, no options. Needs DATABASE_URL, UPSTOX_ANALYTICS_TOKEN and the two Telegram secrets. 0: watched, or nothing to watch; 1: broke off, or a told alert could not be marked; 2: not set up."""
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
        if not read_open(repo):
            log.info("no price alert waits")
            return 0
        codes = share_codes.read(repo, clock().date())
        keys = {s: "NSE_EQ|" + isin for s, isin in codes.items()} | {s: "NSE_EQ|" + m["isin"] for s, m in share_codes.current(nse_industry.members(), codes).items()} | INDICES
        out = watch(waiting=lambda: read_open(repo), told=lambda alert, last: mark(repo, alert, last), fetch=lambda wanted: iv.fetch(token, wanted), send=lambda words: phone.send_text(os.environ, words) == "RUN_ALERT_SENT",
                    keys=keys, clock=clock, sleep=time.sleep)
    except NoWatch as exc:
        log.error("the watch broke off: %s", exc)
        return 1
    except Exception as exc:          # a database or driver failure: its text could carry the address
        log.error("the watch broke off: %s", type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 1 if out.get("not_marked") else 0


if __name__ == "__main__":
    sys.exit(main())

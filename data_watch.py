"""Watchdog for the stored data: each weekday at 11:30 IST, is what the last session and this morning should have stored really there?

`run_watchdog.py` watches three of the scheduled jobs. The others (exchange files, evening lists, ranges, the AI that reads the news, ten o'clock list, order book, paper models, live paper trades, reason guesses, phone alerts, price snapshots, the weekly load) alert only from inside a run that started, and
a run that ends green without storing alerts nobody. A forward test cannot get a lost day back. So this counts the rows themselves, read-only, whatever job writes them.
Failure model (written before the code):
- A holiday must not alert: the last session comes from the reviewed NSE calendar, and this morning is checked only on a regular session. A year without a reviewed calendar is itself the alert.
- 11:30 is after the 07:17 catch-up run, so a file NSE posted late has had its last chance. A run before READY (by hand, or GitHub's own start after midnight) judges as of the day before: this morning's rows cannot be there yet.
- Not watched because their absence is normal: the futures and options lists (no list near an expiry), the monthly quality list, deals, filings and index changes.
- A session with special hours is passed over (its files differ), and the normal session before it is judged.
- Zero rows because the role lost its rights looks like missing data: also worth an alert.
- An unreadable database (one retry after RETRY_WAIT seconds) is one alert with a fixed code; no address or driver text leaves the run.
One Telegram message names what is missing. Exits 0, or 1 when a needed alert was not delivered (the run turns red and the workflow's failure step tries once more).
"""
from __future__ import annotations

import argparse
import os
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from typing import Any

import run_failure_alert as alert
from nifty_session_calendar import cash_session

RETRY_WAIT = 20                                                     # seconds
READY = dt_time(11, 0)                                              # IST
WEEKLY_AGE = timedelta(days=8)
# kind in exchange_daily_facts: the fewest rows a session has. Seen on 37 sessions to 24 Dec 2026: delivery 495, fo_chain 222, participant_oi 48, surveillance 6, the others 1 or 2. "notice" (company news): about 60 a day in December 2026.
FACTS = {"delivery": 400, "fo_chain": 150, "participant_oi": 48, "surveillance": 6, "price_band": 1, "mwpl": 1, "lending": 1, "fo_ban_file": 1, "index_close": 1, "cash_flow": 2, "margin": 2, "pre_open": 1, "notice": 1, "currency": 1, "closing_auction": 1}
EVENING = {("swing", "prereg5-v1"): "evening swing list", ("sectors", "prereg5-v1"): "evening sector list", ("models", "prereg8-v2"): "paper models", ("models", "prereg9-v1"): "reason guesses", ("models", "prereg17-live-v1"): "ranges", ("models", "prereg45-v1"): "the day's three stocks", ("models", "prereg46-v1"): "stocks before their results",
           ("models", "prereg23-v1"): "ten that may be weak", ("models", "live-paper-v1"): "live paper trades"}
BEFORE_OPEN = {("models", "prereg18-v1"): "the AI's morning (or no company filed anything that counts)"}          # stored before the open, under the day of the last close
MORNING = {("intraday", "prereg6-v1"): "ten o'clock list", ("models", "book-open-v1"): "order book after the open"}
UNTIL = {("models", "prereg45-v1"): date(2027, 6, 30), ("models", "prereg46-v1"): date(2027, 6, 30)}               # a count that ends by its own rules: the last session it has
SNAPSHOTS = 12                                                      # price snapshots by 11:30: one every five minutes from 9:15, half of them must be there

SQL = {
    "facts": "SELECT kind, count(*) FROM quant_app.exchange_daily_facts WHERE trade_date = %(last)s AND kind = ANY(%(kinds)s) GROUP BY kind",
    "short_sale": "SELECT count(*) FROM quant_app.exchange_daily_facts WHERE kind = 'short_sale' AND trade_date = %(before)s",          # that file reports the session before
    "lists": "SELECT lane, version, list_date FROM quant_app.ranked_lists WHERE list_date = ANY(%(days)s)",
    "alerts": "SELECT count(*) FROM quant_app.exchange_daily_facts WHERE kind = 'alert' AND key = 'start' AND trade_date = %(today)s",
    "snapshots": "SELECT count(DISTINCT observed_at) FROM quant_app.intraday_ltp WHERE (observed_at AT TIME ZONE 'Asia/Kolkata')::date = %(today)s",
    "weekly": "SELECT max(started_at) FROM quant_app.collection_runs WHERE mode = 'weekly' AND status IN ('SUCCESS', 'PARTIAL')",
}


def regular(day: date) -> bool:
    """Whether NSE held its normal session that day; ValueError in a year without a reviewed calendar."""
    return bool(cash_session(day)["kind"] == "REGULAR")


def last_sessions(today: date) -> tuple[date, date]:
    """(the last normal session before `today`, the one before that); days with special hours are passed over."""
    found: list[date] = []
    day = today
    while len(found) < 2:
        day -= timedelta(days=1)
        if regular(day):
            found.append(day)
    return found[0], found[1]


def measure(database_url: str, params: Mapping[str, Any]) -> dict[str, list[tuple]]:
    """Each question's rows, over TLS, read-only and with short limits."""
    import psycopg
    with psycopg.connect(database_url, connect_timeout=10, sslmode="require") as connection:
        connection.read_only = True
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '20s'")
            return {name: cursor.execute(sql, params).fetchall() for name, sql in SQL.items()}


def missing(found: Mapping[str, Sequence[tuple]], last: date, today: date, open_today: bool, now: datetime) -> list[str]:
    """What should be stored and is not, in plain words."""
    counts = dict(found["facts"])
    out = [f"{kind} {counts.get(kind, 0)} of {least}" for kind, least in FACTS.items() if counts.get(kind, 0) < least]
    if found["short_sale"][0][0] < 1:
        out.append("short_sale 0 of 1")
    stored = set(found["lists"])
    out += [name for key, name in EVENING.items() if (*key, last) not in stored and last <= UNTIL.get(key, last)]
    if open_today:
        out += [f"today: {name}" for key, name in BEFORE_OPEN.items() if (*key, last) not in stored]
        out += [f"today's {name}" for key, name in MORNING.items() if (*key, today) not in stored]
        if found["alerts"][0][0] < 1:
            out.append("today's phone alert watch")
        if found["snapshots"][0][0] < SNAPSHOTS:
            out.append(f"today's price snapshots {found['snapshots'][0][0]} of {SNAPSHOTS}")
    weekly = found["weekly"][0][0]
    if weekly is None or now - weekly > WEEKLY_AGE:
        out.append("weekly load (Saturday 18:00)")
    return out


def check(env: Mapping[str, str], *, measure_fn: Callable[[str, Mapping[str, Any]], Mapping[str, Sequence[tuple]]] = measure, post: Callable[[str, bytes], tuple[int, bytes]] | None = None,
          sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> list[str]:
    """Status lines to print; one alert when something is missing or the check could not be made."""
    now = clock()
    here = now.astimezone(alert.IST)
    today = here.date() - timedelta(days=int(here.time() < READY))

    def tell(status: str, text: str) -> list[str]:
        """The status line and what became of its alert."""
        return [f"stored data: {status}", "alert: " + alert.send_text(env, text, post=post)]
    try:
        sessions, open_today = last_sessions(today), regular(today)
    except ValueError:
        return tell("CHECK_FAILED CALENDAR_NOT_REVIEWED", f"CHECK FAILED: stored data ({today:%d %b}) - NSE's holiday list for this year is not loaded, so nothing was checked.")
    last, before = sessions
    url = env.get("DATABASE_URL", "").strip()
    params = {"last": last, "before": before, "today": today, "days": [last, today], "kinds": list(FACTS)}
    found = None
    for attempt in range(2 if url else 0):
        if attempt:
            sleep(RETRY_WAIT)
        try:
            found = missing(measure_fn(url, params), last, today, open_today, now)
            break
        except Exception:          # nosec B112 - a driver's text could carry the address: only the fixed code below is said
            continue
    if found is None:
        code = "DATABASE_UNREADABLE" if url else "DATABASE_CONNECTION_REQUIRED"
        return tell(f"CHECK_FAILED {code}", f"CHECK FAILED: stored data ({today:%d %b}) - the database could not be read ({code}); nothing was checked.")
    if not found:
        return [f"stored data: OK for {last}" + (" and this morning" if open_today else "")]
    return tell(f"MISSING {len(found)}: " + "; ".join(found), f"MISSING DATA: session of {last:%d %b}, checked {now.astimezone(alert.IST):%d %b %H:%M} IST - " + "; ".join(found) + f". Check: https://github.com/{env.get('GITHUB_REPOSITORY', '')}/actions")


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    """CLI for run-watchdog.yml; 1 only when an alert was needed and not delivered."""
    argparse.ArgumentParser(description="Stored data watchdog").parse_args(argv)
    lines = check(os.environ if env is None else env)
    for line in lines:
        print(line)
    return 1 if any(line.startswith("alert: ") and line != "alert: RUN_ALERT_SENT" for line in lines) else 0


if __name__ == "__main__":
    raise SystemExit(main())

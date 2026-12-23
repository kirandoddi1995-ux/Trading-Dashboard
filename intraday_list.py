"""One 0-100 score for every F&O stock at 10:00 and a list of the 10 strongest and 10 weakest busy ones, stored once a session (PREREG6_INTRADAY_LIST_2026-12-23.md, version prereg6-v1).

UNPROVEN by construction: a hypothesis under a forward test. Not a signal, an order or advice; no average result is worked out before a registered look (`verdict` refuses).
A change to any constant or rule below is a new VERSION that starts at zero days.
Failure model (written before the code):
- A late start would know more of the day than the rule allows: quotes read outside 10:00-10:15 IST, on a holiday or in a year without a reviewed calendar make no list. A holiday is quiet; every other missing list is a failed run.
- A stock with a stale or unusable quote, no normal day, or a new price basis today (split, bonus, rights, demerger) is left out and counted; too many of them, or no recent ex-date calendar, stores nothing.
- One failed request would cost the day: it is asked again while the window is open. A rejected token is not asked again.
- The first stored list of a day is final (insert-only): a second run changes nothing.
Reading is one Upstox request; `day_result` and `verdict` are pure.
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
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import ex_date_adjuster
import intraday_view as iv
import ranked_lists as rl
from nifty_session_calendar import cash_session

log = logging.getLogger("intraday_list")

VERSION, LANE = "prereg6-v1", "intraday"
START, END = dt.time(10, 0), dt.time(10, 15)
STALE = dt.timedelta(minutes=5)
ANSWER = dt.timedelta(minutes=1)         # `at` is when the request left: a trade while it was answered is normal, one a minute later is a wrong clock
MAX_GAP_PCT, MIN_RANKED, MAX_LEFT_OUT, CALENDAR_DAYS = 20.0, 150, 0.10, 5
PARTS = ("change %", "from VWAP %", "price in range")
TOP, POOL = 10, 3                        # names a side, from the busiest third
WAIT, GRACE, OUT = dt.timedelta(minutes=2), dt.timedelta(minutes=5), dt.time(15, 0)
COST_PCT, USABLE = 0.40, 0.8
DESCRIBE, LOOK, BLOCKS, SEED = 125, 250, (5, 21, 63), 20261223
TRIES, PAUSE = 4, 20.0
RULE = ("Score: the average rank, 0 to 100, of a stock's change today, its distance from VWAP and its place in the day's range, taken once between 10:00 and 10:15. The list is the 10 highest (buy side) and 10 lowest (sell side) "
        "among the busiest third. Tested from a few minutes later until 15:00, after 0.40% costs.")

CALENDAR_SQL = "SELECT detail FROM quant_app.exchange_daily_facts WHERE kind = 'ex_date' AND symbol = '*' AND trade_date BETWEEN %s AND %s ORDER BY trade_date DESC, observed_at DESC LIMIT 1"
PAGE_SQL = """SELECT list_date, members, universe, observed_at, count(*) OVER () AS days FROM quant_app.ranked_lists WHERE lane = 'intraday' AND version = %s ORDER BY list_date DESC LIMIT 1"""


class Holiday(rl.NoList):
    """No regular session today: nothing to store and nothing wrong."""


def in_window(at: dt.datetime) -> None:
    """Holiday on a day without a regular session; NoList outside the ten o'clock window or in a year whose holidays were not reviewed."""
    local = at.astimezone(iv.IST)
    try:
        kind = cash_session(local.date())["kind"]
    except ValueError as exc:
        raise rl.NoList(f"the holiday calendar does not cover {local.year}") from exc
    if kind != "REGULAR":
        raise Holiday(f"{local.date()} is not a regular session")
    if not START <= local.time() <= END:
        raise rl.NoList(f"{local:%H:%M:%S} is outside {START:%H:%M} to {END:%H:%M}")


def new_basis(calendar: Mapping[str, Sequence[Sequence[str]]], day: dt.date) -> set[str]:
    """Stocks with an ex-date today that is not a plain dividend: yesterday's close cannot be compared."""
    return {symbol for symbol, entries in calendar.items() for when, words in entries
            if when == day.isoformat() and (ex_date_adjuster.parse_purpose(words) or {}).get("kind") != "DIVIDEND"}


def ranked(stocks: Sequence[str], quotes: Mapping[str, Mapping[str, Any]], normal: Mapping[str, float], calendar: Mapping[str, Sequence[Sequence[str]]], at: dt.datetime) -> pd.DataFrame:
    """The usable stocks (index: symbol) with price, busy and score. NoList when more than MAX_LEFT_OUT of `stocks` fail a check or fewer than MIN_RANKED remain."""
    day = at.astimezone(iv.IST).date()
    rows, _ = iv.table(quotes, stocks, normal, day)
    rows = rows.set_index("stock")
    traded = pd.Series({s: dt.datetime.fromtimestamp(int(quotes[s]["last_trade_time"]) / 1000.0, iv.IST) for s in rows.index}, dtype=object)
    fresh = pd.Series([-ANSWER <= at - traded[s] <= STALE for s in rows.index], index=rows.index, dtype=bool)
    good = rows[fresh & rows["busy"].notna() & rows["price in range"].notna() & (rows["gap %"].abs() <= MAX_GAP_PCT + 1e-9)          # so exactly 20% is not lost to binary rounding
                & ~rows.index.isin(new_basis(calendar, day))].copy()
    bad = sorted(set(stocks) - set(good.index))
    if bad:
        log.info("left out: %s", bad)
    if len(good) < MIN_RANKED or len(bad) > MAX_LEFT_OUT * len(stocks):
        raise rl.NoList(f"{len(bad)} of {len(stocks)} stocks failed the checks")
    parts = good[list(PARTS)].astype(float).rank(method="average")
    good["score"] = ((parts - 1.0) / (len(good) - 1) * 100.0).mean(axis=1)
    return good


def pool(busy: Mapping[str, float]) -> list[str]:
    """The busiest third (rounded up), ties in symbol order."""
    return sorted(busy, key=lambda s: (-busy[s], s))[:math.ceil(len(busy) / POOL)]


def members(rows: pd.DataFrame) -> list[dict[str, Any]]:
    """The 10 highest and the 10 lowest scores of the busiest third."""
    chosen = {s: float(rows.at[s, "score"]) for s in pool(rows["busy"].to_dict())}
    prices = rows["price"].to_dict()
    return rl._pick(chosen, "long", TOP, prices=prices) + rl._pick(chosen, "short", TOP, low=True, prices=prices)


# ---------------------------------------------------------------- result of a day, and the registered look

def trade(bars: pd.DataFrame | None, seen: dt.datetime) -> float | None:
    """One stock's return in % from a few minutes after `seen` to 15:00; `bars` = that day's one-minute bars on naive IST times. None when it could not be entered; once entered there is always a result."""
    if bars is None or bars.empty:
        return None
    first = pd.Timestamp(seen.astimezone(iv.IST).replace(tzinfo=None) + WAIT).ceil("min")
    entry = bars[(bars.index >= first) & (bars.index <= first + GRACE)]
    if entry.empty:
        return None
    late = bars[bars.index >= first.normalize() + pd.Timedelta(hours=OUT.hour, minutes=OUT.minute)]
    out = late["Open"].iloc[0] if not late.empty else bars["Close"].iloc[-1]
    return (float(out) / float(entry["Open"].iloc[0]) - 1.0) * 100.0


def day_result(row: Mapping[str, Any], bars: Mapping[str, pd.DataFrame]) -> dict[str, float] | None:
    """{"list": buy side minus sell side in % BEFORE cost, "score": rank correlation of score and return over all ranked stocks, "busiest": the same in the busiest third} of one stored day.
    None when under 80% of a side, or of the ranked stocks, could be entered."""
    returns = {s: r for s, _, _ in row["universe"] if (r := trade(bars.get(s), row["observed_at"])) is not None}
    sides = {side: [m["symbol"] for m in row["members"] if m["side"] == side] for side in ("long", "short")}
    if any(sum(s in returns for s in names) < USABLE * len(names) for names in (*sides.values(), [s for s, _, _ in row["universe"]])):
        return None
    means = {side: float(np.mean([returns[s] for s in names if s in returns])) for side, names in sides.items()}
    table = pd.DataFrame([(s, score, returns[s]) for s, score, _ in row["universe"] if s in returns], columns=["stock", "score", "return"]).set_index("stock")
    busiest = table[table.index.isin(pool({s: busy for s, _, busy in row["universe"]}))]
    order = [float(t["score"].rank().corr(t["return"].rank())) for t in (table, busiest)]
    return {"list": means["long"] - means["short"], "score": order[0], "busiest": order[1]}


def verdict(days: Sequence[Mapping[str, float]]) -> dict[str, Any]:
    """The registered look on days with a result, oldest first. Under 125: a count, nothing else. At 125: the means, described. At 250: one verdict for the list and one for the score."""
    if len(days) < DESCRIBE:
        return {"status": "COUNTING", "days": len(days), "needed": DESCRIBE}
    look = LOOK if len(days) >= LOOK else DESCRIBE
    x = {k: np.asarray([d[k] for d in days[:look]], dtype=float) for k in ("list", "score", "busiest")}
    means = {"list": float(x["list"].mean()) - COST_PCT, "score": float(x["score"].mean()), "busiest": float(x["busiest"].mean())}
    if look == DESCRIBE:
        return {"status": "DESCRIBED", "days": look, "mean": means}
    low, high = rl.interval(x["list"] - COST_PCT, BLOCKS, SEED)
    worst, best = rl.interval(x["score"], BLOCKS, SEED)
    return {"status": {"list": "EDGE" if low > 0 and means["list"] - COST_PCT > 0 else "REVERSED" if high + COST_PCT < 0 else "NOT SHOWN",
                       "score": "SHOWN" if worst > 0 else "REVERSED" if best < 0 else "NOT SHOWN"},
            "days": look, "mean": means, "interval": {"list": (low, high), "score": (worst, best)}}


# ---------------------------------------------------------------- the morning run and the page

def quotes_in_window(fetch: Callable[[], dict[str, Any]], *, pause: float = PAUSE) -> tuple[dict[str, Any], dt.datetime]:
    """(quotes, the moment they were asked for). A failed request is repeated up to TRIES times; the window is checked on every try."""
    error = ""
    for turn in range(TRIES):
        in_window(dt.datetime.now(dt.timezone.utc))
        answer = fetch()
        if "error" not in answer:
            at = dt.datetime.fromtimestamp(answer["read_at"], dt.timezone.utc)
            in_window(at)
            return answer["quotes"], at
        error = answer["error"]
        if error == "AUTH_REQUIRED":
            break
        if turn < TRIES - 1:
            time.sleep(pause)
    raise rl.NoList(f"no quotes: {error}")


def build(repo: Any, *, fetch: Callable[[Mapping[str, str]], dict[str, Any]], members_now: Mapping[str, Mapping[str, str]], pause: float = PAUSE) -> dict[str, Any]:
    """Read, rank and store today's list; counts only, no name and no price."""
    now = dt.datetime.now(dt.timezone.utc)
    in_window(now)
    today = now.astimezone(iv.IST).date()
    stored = iv.read_stored(repo, today)
    with repo.connect() as conn:
        found = conn.execute(CALENDAR_SQL, (today - dt.timedelta(days=CALENDAR_DAYS), today)).fetchall()
    if not found:
        raise rl.NoList("no recent ex-date calendar is stored")
    keys = {s: "NSE_EQ|" + members_now[s]["isin"] for s in stored["stocks"] if s in members_now}
    quotes, at = quotes_in_window(lambda: fetch(keys), pause=pause)
    rows = ranked(list(keys), quotes, stored["normal"], found[0][0] or {}, at)
    # `busy` is stored as it was: a rounded one could tie and give another busiest third than the list was made from
    universe = [[s, round(float(r["score"]), 4), float(r["busy"])] for s, r in rows.iterrows()]
    with repo.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (LANE, VERSION, today, json.dumps(members(rows)), json.dumps(universe), at))
            new = cur.rowcount > 0
        conn.commit()
    return {"day": today.isoformat(), "read_at": f"{at.astimezone(iv.IST):%H:%M:%S}", "ranked": len(rows), "left_out": len(keys) - len(rows), "stored": new}


def read_page(repo: Any) -> dict[str, Any] | None:
    """The newest stored list with the number of days stored, or None; one READ ONLY transaction after the repository's role and schema checks."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(PAGE_SQL, (VERSION,))
        names = [d[0] for d in cur.description]
        return next((dict(zip(names, row)) for row in cur.fetchall()), None)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI, no options. Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN. Exit 0 when a list is stored or the market is closed, 1 when today has no list, 2 without its settings."""
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import nse_industry
    import share_codes

    class Store(fl.Db):
        """The job's connection; the page's role and schema checks do not apply to it."""

        def ensure_schema(self) -> None:
            """Nothing to check."""
    repo = Store(url)
    try:
        now_members = share_codes.current(nse_industry.members(), share_codes.read(repo, dt.datetime.now(iv.IST).date()))
        out = build(repo, fetch=lambda keys: iv.fetch(token, keys), members_now=now_members)
    except Holiday as exc:
        log.info("no list: %s", exc)
        return 0
    except rl.NoList as exc:
        log.error("no list today: %s", exc)
        return 1
    except Exception as exc:          # a database or driver failure: its text could carry the address
        log.error("no list today: %s", type(exc).__name__)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

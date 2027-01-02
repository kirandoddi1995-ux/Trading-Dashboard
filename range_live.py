"""PREREG17 live: every morning before the open the ranges of the NIFTY 500 for 1, 5 and 20 sessions from the last close (`stock_ranges.py`) -> one row in quant_app.ranked_lists, insert-only, with how many of the ranges that ended that day were right.

No order, no list, no score. The public log gets counts, never a price or a stock.
Failure model (written before the code):
- A late run would know the session: refused from 09:00 of the next day the exchange opens (a holiday between does not cost a day); a stored day is never changed.
- A split between the forecast and its end would look like a miss: both closes are taken from today's adjusted bars, never from the stored price.
- A half-read market gives another market figure: under MIN_SHARE of the stocks nothing is stored and the run fails.
- The same bars give the day's lists (`day_lists.py`, a description) after the ranges are stored: whatever goes wrong there cannot cost a range, but the run says so and fails. The counts of how breakouts did (`breakouts.py`) come last of all, for the same reason.
- The day's up to three stocks (`top_three.py`, PREREG45) come from the same bars right after the ranges: what goes wrong there is said and fails the run, and everything after it is still made. `--three` only counts what they would rest on and stores nothing. The stocks that have results two sessions later (`results_rebound.py`, PREREG46) follow in the same way.
- `stock_facts.py`, one line of daily figures a stock for the pages, comes after the lists and also covers the F&O stocks outside the NIFTY 500. `--facts` stores the lists, these and the breakout counts, never a range: they describe finished days, so the clock does not matter, but it is refused around the scans of 10:07 and 14:37, whose share of the provider's requests it would take.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import breakouts
import day_lists
import month_live as ml
import ranked_lists as rl
import reason_guesses as rg
import results_rebound
import stock_facts
import stock_ranges as sr
import swing_setups as setups
import top_three

log = logging.getLogger("range_live")
MIN_SHARE, HISTORY_DAYS, TAKES = 0.95, 420, 15          # TAKES: minutes one reading of all stocks takes at most
FO_SQL = "SELECT DISTINCT symbol FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain')"
DAY_SQL = "SELECT members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s AND list_date = %s"


def in_time(day: dt.date, now: dt.datetime) -> bool:
    """Whether the session after `day` has not begun: before 09:00 IST of the next day the exchange opens."""
    return now.astimezone(rl.ed.IST) < dt.datetime.combine(ml.next_session(day), dt.time(9, 0), tzinfo=rl.ed.IST)


def counts(conn: Any, close: pd.DataFrame) -> list[tuple[int, int]]:
    """For each horizon: (right, judged) of the ranges that ended with the last session; (0, 0) where none was stored."""
    out = []
    for sessions in sr.LEARNT:
        then = close.index[-1 - sessions]
        row = conn.execute(DAY_SQL, (sr.LANE, sr.VERSION, then.date())).fetchone()
        said = pd.Series({m["s"]: m["e"][list(sr.LEARNT).index(sessions)] for m in row[0]} if row else {}, dtype=float)
        out.append(sr.inside(np.log(close.iloc[-1] / close.loc[then]).reindex(said.index), said, sessions))
    return out


def expected(close: pd.DataFrame) -> pd.DataFrame:
    """Each stock's expected move over the horizons, from the closes of those that have the last session."""
    held = close[close.columns[close.iloc[-1].notna()]].ffill()          # a session without a trade is no move and the next one the whole move, as in the look
    ratio = held / held.shift()
    return sr.sizes(np.log(ratio.where((ratio >= rl.JUMP[0]) & (ratio <= rl.JUMP[1]))))


def run(repo: Any, bars: Mapping[str, pd.DataFrame], wanted: int, clock: Callable[[], dt.datetime]) -> str:
    """Store the last closed session's ranges. STORED, ALREADY STORED or TOO LATE; RuntimeError when too few stocks were read."""
    f = rg.frames(bars)
    close, when = f["C"], f["C"].index[-1]
    fresh = close.columns[close.iloc[-1].notna()]
    if len(fresh) < MIN_SHARE * wanted:
        raise RuntimeError(f"only {len(fresh)} of {wanted} stocks have the last session")
    sizes = expected(close)
    members = [{"s": s, "p": round(float(close[s].iloc[-1]), 2), "e": [round(float(x), 5) for x in row]} for s, row in zip(sizes.index, sizes.to_numpy())]
    if len(members) < MIN_SHARE * len(fresh) * 0.9:          # new listings have no year of prices; a tenth missing means something else is wrong
        raise RuntimeError(f"only {len(members)} of {len(fresh)} stocks have a year of prices")
    with repo.connect() as conn:
        done = counts(conn, close)
        now = clock()
        if not in_time(when.date(), now):
            return "TOO LATE"
        with conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (sr.LANE, sr.VERSION, when.date(), json.dumps(members), json.dumps([len(members), *done]), now))
            new = cur.rowcount
        conn.commit()
    log.info("%s ranges; right of those that ended: %s", len(members), dict(zip(sr.LEARNT, done)))
    return "STORED" if new else "ALREADY STORED"


def held_days(bars: Mapping[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], list[dt.date]]:
    """(the frames by date, every session the exchange held up to the last one)."""
    f = {k: v.set_axis(pd.DatetimeIndex([d.date() for d in v.index])) for k, v in rg.frames(bars).items()}
    held = [d.date() for d in f["C"].index]
    due = {d for n in range((held[-1] - held[0]).days) if not setups.closed_day(d := held[0] + dt.timedelta(days=n))}          # a session the provider left out still counts
    return f, sorted(due | set(held))


def store_three(repo: Any, bars: Mapping[str, pd.DataFrame], wanted: int, clock: Callable[[], dt.datetime], dry: bool = False) -> str:
    """The day's up to three stocks (PREREG45, `top_three.py`)."""
    f, sessions = held_days(bars)
    close = f["C"]
    day, size = sessions[-1], expected(close)
    week = {s: sr.ends(float(close[s].iloc[-1]), size.loc[s].to_dict())[top_three.HOLD] for s in size.index}
    return top_three.store(repo, f, week, lambda: in_time(day, clock()), clock(), int(MIN_SHARE * 0.9 * wanted), sessions, dry)


def store_rebound(repo: Any, bars: Mapping[str, pd.DataFrame], wanted: int, clock: Callable[[], dt.datetime], dry: bool = False) -> str:
    """The stocks with results two sessions after the last one (PREREG46, `results_rebound.py`)."""
    f, sessions = held_days(bars)
    day = sessions[-1]
    first = ml.next_session(day)
    return results_rebound.store(repo, f, lambda: in_time(day, clock()), clock(), int(MIN_SHARE * 0.9 * wanted), sessions, (first, ml.next_session(first)), dry)


def store_lists(repo: Any, bars: Mapping[str, pd.DataFrame], wanted: int, now: dt.datetime) -> int:
    """Store the lists of the last sessions that are not there yet; how many days were new. They describe finished days, so a missed morning is filled in later."""
    if len(bars) < MIN_SHARE * wanted:
        raise RuntimeError(f"only {len(bars)} of {wanted} stocks for the lists")
    found, new = day_lists.make(bars, [d.date() for d in rg.frames(bars)["C"].index[-day_lists.KEPT:]]), 0
    with repo.connect() as conn:
        with conn.cursor() as cur:
            for day, members in found.items():
                cur.execute(rl.INSERT_SQL, (day_lists.LANE, day_lists.VERSION, day, json.dumps(members or [{}]), json.dumps([len(bars)]), now))
                new += cur.rowcount
        conn.commit()
    log.info("lists of %s days stored, %s names on the newest", new, len(found[max(found)]))
    return new


def store_breakouts(repo: Any, bars: Mapping[str, pd.DataFrame], now: dt.datetime) -> int:
    """Store how the breakouts judged on each finished session did (`breakouts.py`, a description), for sessions that are not there yet; how many were new."""
    sessions = [d.date() for d in rg.frames(bars)["C"].index]
    due = {d for n in range((sessions[-1] - sessions[0]).days) if not setups.closed_day(d := sessions[0] + dt.timedelta(days=n))}          # a session the provider left out stays in the count, blank, and takes its windows with it
    found, new = breakouts.days(bars, sorted(due | set(sessions))), 0
    with repo.connect() as conn:
        with conn.cursor() as cur:
            for day, counted in found.items():
                cur.execute(rl.INSERT_SQL, (breakouts.LANE, breakouts.VERSION, day, json.dumps([counted]), json.dumps([len(bars)]), now))
                new += cur.rowcount
        conn.commit()
    log.info("breakouts: %s sessions stored, %s known", new, len(found))
    return new


def store_facts(repo: Any, bars: Mapping[str, pd.DataFrame], wanted: int, now: dt.datetime) -> int:
    """Store the daily figures of the last finished session unless they are there; how many stocks."""
    day = rg.frames(bars)["C"].index[-1].date()
    members = stock_facts.make(bars, day)
    if len(members) < MIN_SHARE * wanted:
        raise RuntimeError(f"only {len(members)} of {wanted} stocks for the daily figures")
    with repo.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(rl.INSERT_SQL, (stock_facts.LANE, stock_facts.VERSION, day, json.dumps(members), json.dumps([len(members)]), now))
            new = cur.rowcount
        conn.commit()
    log.info("daily figures of %s stocks %s", len(members), "stored" if new else "were there already")
    return len(members)


def more_keys(repo: Any, keys: Mapping[str, str], codes: Mapping[str, str]) -> dict[str, str]:
    """The F&O stocks that are not among `keys` and whose code is known; an index has none."""
    with repo.connect() as conn:
        names = [r[0] for r in conn.execute(FO_SQL).fetchall()]
    return {s: "NSE_EQ|" + codes[s] for s in sorted(names) if s in codes and s not in keys}


def main(argv: Sequence[str] = ()) -> int:
    """Needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN. `--facts`: only what describes finished days. `--three`: only counts what the day's three stocks would rest on."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token):
        log.error("DATABASE_URL and UPSTOX_ANALYTICS_TOKEN are required")
        return 2
    import fundamental_load as fl
    import nse_industry
    import share_codes
    from momentum_paper import upstox_loader
    try:
        repo, clock = fl.Db(url), lambda: dt.datetime.now(rl.ed.IST)
        now = clock()
        only, dry, failed = "--facts" in argv, "--three" in argv, False
        if (only or dry) and any(setups.in_scan_window(now + dt.timedelta(minutes=m)) for m in (0, TAKES // 2, TAKES)):
            log.error("a live scan runs or begins soon: start this again after it")
            return 1
        if not (only or dry) and not in_time(now.date() - dt.timedelta(days=1), now):
            log.info("TOO LATE")          # the provider's daily bars end before today
            return 0
        codes = share_codes.read(repo, now.date())
        keys = {s: "NSE_EQ|" + m["isin"] for s, m in share_codes.current(nse_industry.members(), codes).items()}
        load = upstox_loader(token, today=now.date(), days=HISTORY_DAYS)
        bars = rg.read_all(keys, load)
        if dry:
            log.info("the day's three: %s", store_three(repo, bars, len(keys), clock, dry=True))
            log.info("results soon: %s", store_rebound(repo, bars, len(keys), clock, dry=True))
            return 0
        if not only:
            log.info("%s", run(repo, bars, len(keys), clock))
            for name, step in (("the day's three", store_three), ("results soon", store_rebound)):
                try:
                    log.info("%s: %s", name, step(repo, bars, len(keys), clock))
                except Exception as exc:          # noqa: BLE001 - what comes after it must still be made
                    failed = True
                    log.error("%s broke off: %s", name, exc if type(exc) is RuntimeError else type(exc).__name__)
        store_lists(repo, bars, len(keys), clock())
        also = more_keys(repo, keys, codes)
        store_facts(repo, {**bars, **rg.read_all(also, load)}, len(keys) + len(also), clock())
        store_breakouts(repo, bars, clock())          # last: the pages can do without it
    except Exception as exc:          # noqa: BLE001 - a driver's text could carry the address
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

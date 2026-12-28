"""Keeps the pages from using up the live collector's Upstox quota.

Until 28 December 2026 every page went without prices from 15 minutes before a scan window to its end: two hours of a session of six and a quarter,
the first good hour of the morning among them. The scan does not need that: it asks some 500 times in 14 minutes (24 December: 6 quote requests, 150 histories,
150 order books, the rest upkeep), Upstox allows 500 a minute and 2,000 in half an hour, and a person looking at stocks asks a few times a minute.
So around a scan the pages may read MOST times in SPAN together; only a read beyond that is refused. The check runs before EVERY attempt, retries included,
so a long row of reads that started earlier (the radar's hundreds) stops as before.
"""
from __future__ import annotations

import datetime as dt
import time
from collections import deque
from typing import Any, Callable

import swing_setups as setups
from daily_candles import HistoryUnavailable

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LEAD_MINUTES = 15
SAID = "The live scan (10:07 / 14:37 IST) runs about now and the pages have asked Upstox for their share of prices. Try again in ten minutes."
MOST, SPAN = 60, dt.timedelta(minutes=10)          # 60 more on the scan's 500 in that time is far from any limit
_reads: deque[dt.datetime] = deque(maxlen=MOST)          # of every visitor of this server


class ScanWindowOpen(Exception):
    """A scan runs (or begins within the lead) and the pages have had their share: nothing was requested."""


def blocked(now: dt.datetime) -> bool:
    """True when the pages have read MOST times in the last SPAN and a live-scan window is open or opens within LEAD_MINUTES (days NSE is open, IST)."""
    if sum(dt.timedelta(0) <= now - at < SPAN for at in list(_reads)) < MOST:
        return False
    return setups.in_scan_window(now) or setups.in_scan_window(now + dt.timedelta(minutes=LEAD_MINUTES))


def note(now: dt.datetime) -> None:
    """A read of quotes beside `guarded`: it takes from the same share."""
    _reads.append(now)


def reason(exc: Exception) -> str:
    """Why a price read failed, safe to show: our own fixed text with the provider's HTTP status, else only the error's name (its message could carry an address)."""
    if not isinstance(exc, HistoryUnavailable):
        return type(exc).__name__
    text = str(exc)
    return text + ": too many requests, try again in half an hour" if text.endswith("HTTP 429") else text


def guarded(load: Callable[[str], Any], key: str, *, attempts: int = 2, pause: float = 1.0,
            clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(IST)) -> Any:
    """load(key) with the scan guard before each attempt. A rejected token (PermissionError) is never retried; the last
    failure is raised. Build the loader with attempts=1 so its own retry cannot run unguarded."""
    for attempt in range(1, attempts + 1):
        if blocked(at := clock()):
            raise ScanWindowOpen()
        _reads.append(at)
        try:
            return load(key)
        except PermissionError:
            raise
        except Exception:
            if attempt >= attempts:
                raise
            time.sleep(pause)
    raise AssertionError("unreachable")

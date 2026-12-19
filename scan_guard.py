"""Keeps research pages off the live collector's Upstox quota (the radar shares it).

A read is refused from LEAD_MINUTES before a scan window opens until it ends, and the check runs before EVERY attempt,
retries included, so a read that started earlier cannot run into the scan.
"""
from __future__ import annotations

import datetime as dt
import time
from typing import Any, Callable

import swing_setups as setups

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
LEAD_MINUTES = 15


class ScanWindowOpen(Exception):
    """A scan window is open (or opens within the lead): nothing was requested."""


def blocked(now: dt.datetime) -> bool:
    """True from LEAD_MINUTES before a live-scan window until it ends (weekdays, IST)."""
    return setups.in_scan_window(now) or setups.in_scan_window(now + dt.timedelta(minutes=LEAD_MINUTES))


def guarded(load: Callable[[str], Any], key: str, *, attempts: int = 2, pause: float = 1.0,
            clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(IST)) -> Any:
    """load(key) with the scan guard before each attempt. A rejected token (PermissionError) is never retried; the last
    failure is raised. Build the loader with attempts=1 so its own retry cannot run unguarded."""
    for attempt in range(1, attempts + 1):
        if blocked(clock()):
            raise ScanWindowOpen()
        try:
            return load(key)
        except PermissionError:
            raise
        except Exception:
            if attempt >= attempts:
                raise
            time.sleep(pause)
    raise AssertionError("unreachable")

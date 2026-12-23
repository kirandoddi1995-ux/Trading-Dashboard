"""Opening-range breakout on one stock and one day, from one-minute bars read when asked (nothing is stored).

Descriptive replay of ONE day, not a test of the rule and not a signal: no list of days, no average.
Rules: the range is the high and low of the first `minutes`. The first later minute that CLOSES outside it triggers; the trade is entered at the next minute's open, stopped at the other side of the range,
and otherwise closed at the 15:10 open, before brokers square off intraday positions.
Failure model (written before the code):
- Missing minutes: over MAX_MISSING of the range, or any missing first minute, refuses the day; every minute missing between the breakout and the exit is counted and shown, a late entry or exit included.
- A minute that opens past the stop exits at that open, never at the better stop price.
- No breakout by the last entry time, or an entry that opens back beyond the stop: said, no trade.
- A day that has not reached the last entry time without a breakout is WAITING, not a day without a trade.
- A day that is over but whose prices stop early is refused, never shown as still running; so is an entry that could only happen after 15:10.
- Today: only finished minutes are used; an open trade is shown as open.
- NIFTY is refused by the page: its minute bars from 2025 on are sealed for a later study.
"""
from __future__ import annotations

import datetime as dt
import urllib.parse
from collections.abc import Mapping
from typing import Any

import pandas as pd
import requests

from daily_candles import UPSTOX_API, HistoryUnavailable, _history_to_dataframe

OPEN, LAST_ENTRY, OUT, CLOSE = dt.time(9, 15), dt.time(14, 30), dt.time(15, 10), dt.time(15, 30)
FIRST_DAY = dt.date(2022, 1, 3)          # the provider's minute history starts in January 2022
RANGES = (5, 15, 30, 60)
MAX_MISSING = 0.2
RECENT_DAYS = 5                          # a long weekend: older sessions are always in the history


def fetch_minutes(client: Any | None, token: str, key: str, day: dt.date, *, now: dt.datetime) -> pd.DataFrame:
    """The finished one-minute bars of `day`'s session on naive IST times; `now` is IST time, `client` a requests-like object (None: requests itself). PermissionError for a rejected token, HistoryUnavailable for any other failure.
    The provider's history gets a session only some hours after it: when it has none, the last session's own address is asked (bars of another day are never kept)."""
    name = urllib.parse.quote(key, safe="")
    if day != now.date():
        bars = _session(client, token, f"{name}/minutes/1/{day.isoformat()}/{day.isoformat()}", day, now)
        if not bars.empty or (now.date() - day).days > RECENT_DAYS:
            return bars
    return _session(client, token, f"intraday/{name}/minutes/1", day, now)


def _session(client: Any | None, token: str, path: str, day: dt.date, now: dt.datetime) -> pd.DataFrame:
    """One request: the finished minutes of `day` in the answer."""
    response = (client or requests).get(f"{UPSTOX_API}/v3/historical-candle/{path}", headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=(5, 25))
    if response.status_code in (401, 403):
        raise PermissionError("Upstox rejected the Analytics Token")
    if response.status_code != 200:
        raise HistoryUnavailable(f"minute candles returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise HistoryUnavailable("minute candles returned a non-JSON body") from exc
    data = payload.get("data") if isinstance(payload, Mapping) else None
    candles = data.get("candles") if isinstance(data, Mapping) else None
    if not isinstance(candles, list):
        raise HistoryUnavailable("minute candles response has no candle list")
    bars = _history_to_dataframe(candles)
    if bars.empty:
        return bars
    stamps = pd.DatetimeIndex(bars.index)
    minute = dt.timedelta(minutes=1)
    return bars[(stamps.date == day) & (stamps.time >= OPEN) & (stamps.time < CLOSE) & (stamps + minute <= pd.Timestamp(now.replace(tzinfo=None)))]


def replay(bars: pd.DataFrame, minutes: int = 15, *, over: bool = False) -> dict[str, Any]:
    """`_replay`, refusing a day that is `over` when its prices stop before the trade, or the time for one, does."""
    out = _replay(bars, minutes)
    if over and out["status"] in ("OPEN", "WAITING"):
        raise ValueError(f"the day is over, but its prices stop at {bars.index[-1]:%H:%M}")
    return out


def _replay(bars: pd.DataFrame, minutes: int) -> dict[str, Any]:
    """One day under the rules above. {"status", "high", "low", "missing"} and, once a trade was entered, side, trigger_at, entry_at, entry, stop, exit_at, exit, reason, result_pct, result_R.
    status: TRADE, OPEN (not finished yet), WAITING (no breakout so far, still time for one), NO_BREAKOUT, NO_ENTRY. ValueError when the opening range cannot be trusted."""
    if minutes not in RANGES:
        raise ValueError(f"the opening range must be one of {RANGES} minutes")
    if bars.empty:
        raise ValueError("no minute bars for that day (a holiday, before the session, or not published by the provider yet)")
    start = bars.index[0].normalize() + pd.Timedelta(hours=OPEN.hour, minutes=OPEN.minute)
    ends = start + pd.Timedelta(minutes=minutes)
    first = bars[bars.index < ends]
    if bars.index[0] != start or len(first) < (1 - MAX_MISSING) * minutes:
        raise ValueError(f"only {len(first)} of the first {minutes} minutes are there")
    high, low = float(first["High"].max()), float(first["Low"].min())
    later = bars[bars.index >= ends]
    out: dict[str, Any] = {"status": "NO_BREAKOUT", "high": high, "low": low, "missing": 0}
    outside = later[((later["Close"] > high) | (later["Close"] < low)) & (later.index.time <= LAST_ENTRY)]
    if outside.empty:
        return out | {"status": "WAITING"} if bars.index[-1].time() < LAST_ENTRY else out
    trigger = outside.index[0]
    side = 1.0 if outside["Close"].iloc[0] > high else -1.0
    held = later[later.index > trigger]
    if held.empty:
        return out | {"status": "OPEN", "side": "long" if side > 0 else "short", "trigger_at": trigger}
    if held.index[0].time() >= OUT:
        raise ValueError(f"no price between the breakout at {trigger:%H:%M} and 15:10")
    entry, stop = float(held["Open"].iloc[0]), low if side > 0 else high
    out |= {"side": "long" if side > 0 else "short", "trigger_at": trigger, "entry_at": held.index[0], "entry": entry, "stop": stop}
    if (entry - stop) * side <= 0:
        return out | {"status": "NO_ENTRY"}
    exit_at, price, reason = held.index[-1], float(held["Close"].iloc[-1]), "still open"
    for at, bar in held.iterrows():
        opened = float(bar["Open"])
        if (opened - stop) * side <= 0:
            exit_at, price, reason = at, opened, "opened past the stop"
        elif at.time() >= OUT:
            exit_at, price, reason = at, opened, "15:10 exit" if (at.hour, at.minute) == (OUT.hour, OUT.minute) else "first price after 15:10"
        elif (float(bar["Low"] if side > 0 else bar["High"]) - stop) * side <= 0:
            exit_at, price, reason = at, stop, "stop"
        else:
            continue
        break
    gain = (price - entry) * side
    since_breakout = int((exit_at - trigger).total_seconds() // 60)
    return out | {"status": "OPEN" if reason == "still open" else "TRADE", "exit_at": exit_at, "exit": price, "reason": reason, "result_pct": gain / entry * 100.0, "result_R": gain / abs(entry - stop),
                  "missing": since_breakout - int((held.index <= exit_at).sum())}

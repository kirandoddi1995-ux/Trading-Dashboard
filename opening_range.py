"""Opening-range breakout on one stock and one day, from one-minute bars read when asked (nothing is stored).

Descriptive replay of ONE day, not a test of the rule and not a signal: no list of days, no average.
Rules: the range is the high and low of the first `minutes`. The first later minute that CLOSES outside it triggers; the trade is entered at the next minute's open, stopped at the other side of the range,
and otherwise closed at the 15:10 open, before brokers square off intraday positions.
`exits` replays the same trade under other same-day exits; `own_trade` follows a paper trade typed by hand; `gap_wait` asks what waiting for the first 15 minutes would have done on a day that opened past an overnight stop.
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
import math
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


def history_path(name: str, day: dt.date, now: dt.datetime) -> str:
    """The provider's history address of the minutes of `day`. Of a recent day a few days more are asked for, another number each hour: an address asked before the day was there goes on answering "nothing" for hours
    (seen 31 December 2026: Reliance's 30 December alone was empty, the same day within three days was whole)."""
    more = 1 + now.hour % 5 if (now.date() - day).days <= RECENT_DAYS else 0
    return f"{name}/minutes/1/{day.isoformat()}/{max(day - dt.timedelta(days=more), min(day, FIRST_DAY)).isoformat()}"


def fetch_minutes(client: Any | None, token: str, key: str, day: dt.date, *, now: dt.datetime) -> pd.DataFrame:
    """The finished one-minute bars of `day`'s session on naive IST times; `now` is IST time, `client` a requests-like object (None: requests itself). PermissionError for a rejected token, HistoryUnavailable for any other failure.
    The provider's history gets a session only some hours after it: when it has none, the last session's own address is asked (bars of another day are never kept)."""
    name = urllib.parse.quote(key, safe="")
    if day != now.date():
        bars = _session(client, token, history_path(name, day, now), day, now)
        if not bars.empty or (now.date() - day).days > RECENT_DAYS:
            return bars
    return _session(client, token, f"intraday/{name}/minutes/1", day, now)


def candles(client: Any | None, token: str, path: str) -> pd.DataFrame:
    """One request to the provider's candles: every bar of the answer on naive IST times. PermissionError for a rejected token, HistoryUnavailable for any other fault."""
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
    found = data.get("candles") if isinstance(data, Mapping) else None
    if not isinstance(found, list):
        raise HistoryUnavailable("minute candles response has no candle list")
    return _history_to_dataframe(found)


def _session(client: Any | None, token: str, path: str, day: dt.date, now: dt.datetime) -> pd.DataFrame:
    """One request: the finished minutes of `day` in the answer."""
    bars = candles(client, token, path)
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


# same-day exits compared: (name, stop to the entry at +1R, line the price must close beyond, target in R)
EXITS = (("Stop or 15:10 only", False, None, None), ("Stop to the entry at 1R", True, None, None), ("1R reached, then out on a 5-minute close past VWAP", True, "vwap", None),
         ("1R reached, then out on a 5-minute close past the 9-bar average", True, "ema", None), ("All out at 1R", False, None, 1.0), ("All out at 2R", False, None, 2.0))
BLOCK, AVERAGE_BLOCKS = 5, 9
GAP_MINUTES, SAME_BASIS = 15, 0.01


def _lines(bars: pd.DataFrame) -> dict[str, pd.Series]:
    """The two lines at every minute, from what was known when it closed: VWAP (only when every volume is there) and the 9-bar average of 5-minute closes."""
    closes = bars["Close"].astype(float)
    last_of_block = closes[[t.minute % BLOCK == BLOCK - 1 for t in bars.index]]
    out = {"ema": last_of_block.ewm(span=AVERAGE_BLOCKS, adjust=False).mean()}
    if "Volume" in bars and bars["Volume"].notna().all() and bars["Volume"].iloc[0] > 0:
        typical = (bars["High"] + bars["Low"] + bars["Close"]) / 3.0
        out["vwap"] = (typical * bars["Volume"]).cumsum() / bars["Volume"].cumsum()
    return out


def exits(bars: pd.DataFrame, trade: Mapping[str, Any]) -> pd.DataFrame:
    """The trade that `replay` found, from its entry on, under each of EXITS: how it ended, when, and the result before costs. The first row is `replay`'s own exit.
    A line only counts at the close of a 5-minute block, and the trade then leaves at the next minute's open. A minute that touches both stop and target counts as the stop. A stop moved in a minute works from the next one."""
    side, entry, first_stop = 1.0 if trade["side"] == "long" else -1.0, trade["entry"], trade["stop"]
    risk = abs(entry - first_stop)
    held, lines = bars[bars.index >= trade["entry_at"]], _lines(bars)

    def run(secure: bool, line: str | None, target: float | None) -> tuple[pd.Timestamp, float, str]:
        """(when, price, why) under one rule."""
        stop, armed, leave = first_stop, False, False
        for at, bar in held.iterrows():
            opened, best, worst = float(bar["Open"]), *((float(bar["High"]), float(bar["Low"])) if side > 0 else (float(bar["Low"]), float(bar["High"])))
            if (opened - stop) * side <= 0:
                return at, opened, "opened past the stop"
            if leave:
                return at, opened, "closed past the line"
            if at.time() >= OUT:
                return at, opened, "15:10 exit"
            if (worst - stop) * side <= 0:
                return at, stop, "stop at the entry" if armed and secure else "stop"
            if target is not None and (best - entry) * side >= target * risk:
                return at, max(opened * side, (entry + side * target * risk) * side) * side, "target"
            if (best - entry) * side >= risk:
                armed = True
                stop = entry if secure else stop
            if armed and line and at in lines[line].index and at.minute % BLOCK == BLOCK - 1:
                leave = (float(bar["Close"]) - float(lines[line][at])) * side < 0
        return held.index[-1], float(held["Close"].iloc[-1]), "still open"
    rows = []
    for name, secure, line, target in EXITS:
        if line is None or line in lines:
            at, price, why = run(secure, line, target)
            gain = (price - entry) * side
            rows.append({"exit": name, "out at": f"{at:%H:%M}", "price": price, "why": why, "result %": gain / entry * 100.0, "result R": gain / risk})
    return pd.DataFrame(rows)


def own_trade(bars: pd.DataFrame, side: str, entry: float, at: dt.time, stop: float) -> tuple[pd.DataFrame, int]:
    """A paper trade typed by hand, "long" or "short", under each of EXITS, and how many minutes are missing up to 15:10 or the last price. It is followed from the minute after `at`: part of that minute came before the entry.
    ValueError when the stop is on the wrong side, the time is outside 09:15 to 15:08, or the stock did not trade at `entry` in that minute (a paper price nobody could have had)."""
    if side not in ("long", "short"):
        raise ValueError("the side must be long or short")
    if not (math.isfinite(entry) and math.isfinite(stop) and entry > 0 and stop > 0) or (entry - stop) * (1.0 if side == "long" else -1.0) <= 0:
        raise ValueError("a buy needs its stop below the entry, a short sale above it")
    minute = bars[[(t.hour, t.minute) == (at.hour, at.minute) for t in bars.index]]
    if minute.empty:
        raise ValueError(f"there is no price for {at:%H:%M} on that day")
    low, high = float(minute["Low"].iloc[0]), float(minute["High"].iloc[0])
    if not low <= entry <= high:
        raise ValueError(f"at {at:%H:%M} the stock traded between {low:,.2f} and {high:,.2f}, not at {entry:,.2f}")
    held = bars[bars.index > minute.index[0]]
    if held.empty or held.index[0].time() >= OUT:
        raise ValueError(f"no price after {at:%H:%M} and before 15:10 to follow it with yet")
    followed = held[held.index.time <= OUT]
    missing = int((followed.index[-1] - minute.index[0]).total_seconds() // 60) - len(followed)
    return exits(bars, {"side": side, "entry": entry, "stop": stop, "entry_at": held.index[0]}), missing


def gap_wait(bars: pd.DataFrame, stop: float, opened: float, *, short: bool = False) -> dict[str, Any]:
    """A day that opened past an overnight stop: selling at that open against waiting. The wait: no order for 15 minutes; if the price is back on the right side of the stop at 9:30 the trade goes on ("kept", worth that day's last close here);
    otherwise it leaves once the price trades past the extreme of those 15 minutes, or at the last close when it never does. {"what", "at", "price", "better_pct"}: better_pct is the gain over the open, in % of it.
    ValueError when the minutes are not there or stand on another price basis than `opened`, the daily bar's open."""
    side = -1.0 if short else 1.0
    if bars.empty:
        raise ValueError("no minute prices for that day")
    start = bars.index[0].normalize() + pd.Timedelta(hours=OPEN.hour, minutes=OPEN.minute)
    ends = start + pd.Timedelta(minutes=GAP_MINUTES)
    first, later = bars[bars.index < ends], bars[bars.index >= ends]
    if bars.index[0] != start or len(first) < (1 - MAX_MISSING) * GAP_MINUTES or later.empty:
        raise ValueError("the first 15 minutes of that day are not complete")
    if abs(float(first["Open"].iloc[0]) / opened - 1.0) > SAME_BASIS:
        raise ValueError("its minute prices stand on another basis than the daily ones (a later split or bonus)")
    extreme = float(first["Low"].min() if side > 0 else first["High"].max())
    what, at, price = "never traded past the first 15 minutes: out at the close", later.index[-1], float(later["Close"].iloc[-1])
    if (float(first["Close"].iloc[-1]) - stop) * side > 0:
        what = "back past the stop by 9:30: the trade goes on (that day's close shown)"
    else:
        past = later[(later["Low"] < extreme) if side > 0 else (later["High"] > extreme)]
        if not past.empty:
            at, begun = past.index[0], float(past["Open"].iloc[0])
            what, price = "out past the first 15 minutes", min(extreme * side, begun * side) * side
    return {"what": what, "at": f"{at:%H:%M}", "price": price, "better_pct": (price - opened) * side / opened * 100.0}

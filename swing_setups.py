"""Daily swing setup, written once for the replay (swing_setup_replay.py) and the radar page.

The VCP tightening break, as market-lab's swing study states it (heysanjeevv/market-lab, lab/swing.py
`s_vcp` with the `rr3_40` exit, lab/swing_live.py `CAND`), copied unchanged and frozen 6 Dec 2026 before
any run of ours (SWING_SETUP_PREREG_2026-12-06.md). Their backtest result is their claim, not evidence
here; only our own replay decides.

At a session's close (all values from that close and earlier, nothing after it):
  trend    close > SMA200, SMA50 > SMA200, EMA20 > SMA50
  near     close >= 0.92 x the highest high of the 252 sessions before
  tight    highest high - lowest low of the 10 sessions before < 3.6 x ATR14
  trigger  close > that 10-session high, and volume > 1.3 x the average volume of the 50 sessions before
  market   NIFTY close > NIFTY's SMA200 (gated variant only)
Trade: entry at the next session's open; stop = that 10-session low - 0.3 x ATR14; target = entry + 3 x
risk; no trade when risk > 25% of entry; time exit after 40 sessions.

Only numpy, pandas, technical_indicators, nifty_session_calendar and the standard library (the radar page runs on the release
branch, without the Stage-2 modules).
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping

import pandas as pd

import technical_indicators as ta
from nifty_session_calendar import cash_session

WINDOW = 10            # the base: sessions before the signal day
NEAR_HIGH = 0.92       # within 8% of the 52-week high
TIGHT_ATR = 3.6        # market-lab: r10 < 1.8 * atr * 2
VOLUME_MULT = 1.3
STOP_ATR = 0.3
R_MULTIPLE = 3.0
HORIZON = 40           # sessions
MAX_RISK = 0.25        # of entry
SCAN_WINDOWS = ((dt.time(9, 55), dt.time(10, 40)), (dt.time(14, 25), dt.time(15, 10)))   # stage2_rule_replay.SCAN_BLACKOUTS, IST


def features(bars: pd.DataFrame) -> pd.DataFrame:
    """Per session: uptrend, near_high, tight, volume_ok, base_high / base_low (the WINDOW sessions
    before), atr, signal (the setup fired at this close) and stop. Columns Open/High/Low/Close/Volume."""
    high, low, close, volume = (bars[c].astype(float) for c in ("High", "Low", "Close", "Volume"))
    atr = ta.atr(high, low, close, 14)
    sma50, sma200 = close.rolling(50).mean(), close.rolling(200).mean()
    ema20 = ta.ema(close, 20)
    base_high = high.rolling(WINDOW).max().shift(1)
    base_low = low.rolling(WINDOW).min().shift(1)
    f = pd.DataFrame(index=bars.index)
    f["atr"] = atr
    f["uptrend"] = (close > sma200) & (sma50 > sma200) & (ema20 > sma50)
    f["near_high"] = close >= NEAR_HIGH * high.rolling(252).max().shift(1)
    f["tight"] = (base_high - base_low) < TIGHT_ATR * atr
    f["volume_ok"] = volume > VOLUME_MULT * volume.rolling(50).mean().shift(1)
    f["base_high"], f["base_low"] = base_high, base_low
    f["signal"] = f["uptrend"] & f["near_high"] & f["tight"] & (close > base_high) & f["volume_ok"]
    f["stop"] = base_low - STOP_ATR * atr
    return f


def market_up(nifty: pd.DataFrame) -> pd.Series:
    """NIFTY close above its 200-session average, per NIFTY session (False until 200 sessions exist)."""
    close = nifty["Close"].astype(float)
    return close > close.rolling(200).mean()


def levels(entry: float, stop: float) -> tuple[float, float] | None:
    """(stop, target) for an entry at `entry`, or None when the trade is invalid (stop at or above
    entry, a non-finite level, or risk over MAX_RISK of entry)."""
    if not (math.isfinite(entry) and math.isfinite(stop) and 0 < stop < entry):
        return None
    risk = entry - stop
    if risk / entry > MAX_RISK:
        return None
    return stop, entry + R_MULTIPLE * risk


def setup_state(bars: pd.DataFrame) -> dict | None:
    """Where the latest close stands, for the radar: TRIGGERED (fired at this close: entry at the next
    open), FORMING (trend, near the high and tight on the base that ENDS at this close, so the next
    session triggers on a close above `trigger` with enough volume) or None. Levels for FORMING are
    estimates at today's ATR; the next close's ATR moves them slightly."""
    if len(bars) < 253:
        return None
    f = features(bars)
    last = f.iloc[-1]
    close = float(bars["Close"].iloc[-1])
    if bool(last["signal"]):
        trade = levels(close, float(last["stop"]))
        if trade is None:
            return None
        return {"state": "TRIGGERED", "close": close, "trigger": float(last["base_high"]),
                "stop": trade[0], "target_from_close": trade[1], "risk_pct": (close - trade[0]) / close * 100}
    high, low, volume = bars["High"].astype(float), bars["Low"].astype(float), bars["Volume"].astype(float)
    trigger, floor = float(high.tail(WINDOW).max()), float(low.tail(WINDOW).min())
    atr = float(last["atr"])
    year_high = float(high.tail(252).max())
    if not (bool(last["uptrend"]) and math.isfinite(atr) and trigger - floor < TIGHT_ATR * atr
            and close >= NEAR_HIGH * year_high):
        return None
    trade = levels(trigger, floor - STOP_ATR * atr)
    if trade is None:
        return None
    return {"state": "FORMING", "close": close, "trigger": trigger, "stop": trade[0], "target_from_trigger": trade[1],
            "risk_pct": (trigger - trade[0]) / trigger * 100, "distance_pct": (trigger / close - 1) * 100,
            "volume_needed": VOLUME_MULT * float(volume.tail(50).mean())}


def radar(members: Mapping[str, Mapping[str, str]], load: Callable[[str], pd.DataFrame],
          last_session: pd.Timestamp | None = None) -> dict:
    """The radar over `members` (nse_industry.members(): symbol -> industry, isin), loading each stock's daily
    bars with `load(instrument_key)`: TRIGGERED and FORMING rows (FORMING nearest its trigger first), the
    symbols whose bars could not be read, and (with `last_session`, NIFTY's last session) the stale ones whose
    last bar is another day (suspended, or a stale feed): listed with that day, never shown as a setup.
    A rejected token stops it."""
    triggered, forming, failed, stale = [], [], [], []
    for symbol, row in sorted(members.items()):
        try:
            bars = load(f"NSE_EQ|{row['isin']}")
            if last_session is not None and (bars.empty or bars.index[-1] != last_session):
                stale.append((symbol, str(bars.index[-1].date()) if len(bars) else "no bars"))
                continue
            state = setup_state(bars)
        except PermissionError:
            raise
        except Exception as exc:  # one stock's failure is listed, the scan goes on
            failed.append((symbol, type(exc).__name__))
            continue
        if state:
            (triggered if state["state"] == "TRIGGERED" else forming).append({"symbol": symbol, "industry": row["industry"], **state})
    forming.sort(key=lambda r: r["distance_pct"])
    return {"triggered": triggered, "forming": forming, "failed": failed, "stale": stale}


def closed_day(day: dt.date) -> bool:
    """Whether no normal session is expected: every weekend (a rare special session there has no scan) and the reviewed holidays; in a year without a reviewed calendar only weekends."""
    if day.weekday() >= 5:
        return True
    try:
        return bool(cash_session(day)["kind"] == "CLOSED")
    except ValueError:
        return False


def in_scan_window(now_ist: dt.datetime) -> bool:
    """The live collector's scan windows (days NSE is open, IST): the radar shares its Upstox history quota."""
    return not closed_day(now_ist.date()) and any(start <= now_ist.time() < end for start, end in SCAN_WINDOWS)

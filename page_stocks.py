"""The NIFTY 500 members with today's share codes, for the research pages (`share_codes` says why). Shared by every page of the server process; read-only."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging

import pandas as pd
import streamlit as st

import nse_industry
import share_codes

LOGGER = logging.getLogger("page_stocks")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
OPEN, DONE, LATE = dt.time(9, 16), dt.time(15, 31), dt.time(15, 15)          # the first finished minute, the end of a session, and the minute a whole session reaches
FUNDS = {          # exchange traded funds that can stand in a portfolio beside shares (ISINs checked against two brokers' lists, 29 December 2026)
    "GOLDBEES": {"name": "Gold (Nippon India ETF)", "isin": "INF204KB17I5", "industry": "Fund: gold"}, "SILVERBEES": {"name": "Silver (Nippon India ETF)", "isin": "INF204KC1402", "industry": "Fund: silver"},
    "LTGILTBEES": {"name": "Government bonds, long (Nippon India ETF)", "isin": "INF204KB1882", "industry": "Fund: bonds"}, "NIFTYBEES": {"name": "NIFTY 50 (Nippon India ETF)", "isin": "INF204KB14I2", "industry": "Fund: NIFTY 50"},
    "MON100": {"name": "US Nasdaq 100 (Motilal Oswal ETF)", "isin": "INF247L01AP3", "industry": "Fund: US shares"},
}
HISTORY_DAYS = 1500                      # about four years of daily bars: enough for 20 monthly bars, the 200-day average and a three-year return


@st.cache_data(ttl=900, show_spinner=False)
def _codes(identity: str, today_iso: str, _url: str) -> dict:
    """The stored codes, kept 15 minutes. A failed read is kept too ({}: the committed codes stay), so a database that is down does not slow every click."""
    from production_repository import ProductionRepository
    try:
        repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
        repo.ensure_schema()
        return share_codes.read(repo, dt.date.fromisoformat(today_iso))
    except Exception as exc:
        LOGGER.warning("today's share codes could not be read (%s): the committed ones are used", type(exc).__name__)
        return {}


def codes(url: str) -> dict[str, str]:
    """{stock: today's ISIN} for every stock the scanner reads, NIFTY 500 or not; {} without a database."""
    if not url.startswith(("postgresql://", "postgres://")):
        return {}
    return _codes(hashlib.sha256(url.encode("utf-8")).hexdigest()[:16], dt.datetime.now(IST).date().isoformat(), url)


def members(url: str) -> dict[str, dict[str, str]]:
    """`nse_industry.members()` with today's codes."""
    return share_codes.current(nse_industry.members(), codes(url))


@st.cache_data(ttl=900, show_spinner=False)
def bars(key: str, today_iso: str, _token_value: str, _url: str) -> pd.DataFrame:
    """One instrument's cleaned daily bars, kept for 15 minutes (the token is left out of the cache key). Raises what `scan_guard.guarded` raises; a failure is never cached."""
    import candle_relay
    import momentum_paper as paper
    import scan_guard as guard
    import technical_view as tv
    history = tv.clean_bars(guard.guarded(paper.upstox_loader(_token_value, today=dt.date.fromisoformat(today_iso), days=HISTORY_DAYS, attempts=1, client=candle_relay.client(_url)), key))
    return newest(history, lambda day: minutes(key, day, _token_value, _url), dt.datetime.now(IST))


def minutes(key: str, day: dt.date, token: str, url: str) -> pd.DataFrame:
    """One instrument's minute bars of one session, read within the share of `scan_guard`."""
    import candle_relay
    import opening_range as orb
    import scan_guard as guard
    return guard.guarded(lambda k: orb.fetch_minutes(candle_relay.client(url), token, k, day, now=dt.datetime.now(IST)), key)


def day_candle(found: pd.DataFrame, like: pd.DataFrame) -> pd.DataFrame:
    """The minutes of one session as one daily bar with the columns and the kind of dates of `like`."""
    row = {"Open": found["Open"].iloc[0], "High": found["High"].max(), "Low": found["Low"].min(), "Close": found["Close"].iloc[-1], "Volume": found["Volume"].sum()}
    when = pd.Timestamp(found.index[0].date(), tz=like.index.tz)
    return pd.DataFrame([row], index=pd.DatetimeIndex([when], name=like.index.name), dtype=float).reindex(columns=like.columns)


def with_today(history: pd.DataFrame, read, now: dt.datetime) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """During a session: the finished days and today's unfinished bar, and the minute it reaches. Otherwise the history and None."""
    if now.weekday() > 4 or not OPEN <= now.time() < DONE or history.empty or pd.Timestamp(history.index[-1]).date() >= now.date():
        return history, None
    found = read()
    return (history, None) if found.empty else (pd.concat([history, day_candle(found, history)]), found.index[-1])


def last_session(now: dt.datetime) -> dt.date:
    """The last weekday whose session is over (it may have been a holiday)."""
    day = now.date() if now.time() >= DONE else now.date() - dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return day


def newest(history: pd.DataFrame, read, now: dt.datetime) -> pd.DataFrame:
    """The provider puts a session into its daily history only the next morning. Until then the bar is made from that session's minutes. Without them (a holiday, a failed read, a session that broke off) the history stays as it is; the bar date on the page says so."""
    day = last_session(now)
    if history.empty or pd.Timestamp(history.index[-1]).date() >= day:
        return history
    try:
        found = read(day)
    except Exception as exc:          # an extra: the older days are still right
        LOGGER.warning("the newest session could not be read (%s)", type(exc).__name__)
        return history
    if found.empty or found.index[-1].time() < LATE:
        return history
    return pd.concat([history, day_candle(found, history)])

"""The NIFTY 500 members with today's share codes, for the research pages (`share_codes` says why). Shared by every page of the server process; read-only."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
from collections.abc import Callable, Sequence

import pandas as pd
import streamlit as st

import nse_industry
import share_codes

LOGGER = logging.getLogger("page_stocks")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SPLIT, SAME_CLOSE = (0.7, 1.4), 0.02          # an opening price so far from the last close is a split; how far the quote's close before may be from the stored one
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
    return daily([key], _token_value, _url, HISTORY_DAYS, dt.date.fromisoformat(today_iso), clean=True)(key)


def daily(keys: Sequence[str], token: str, url: str, days: int, today: dt.date, *, clean: bool = False, guarded: bool = True) -> Callable[[str], pd.DataFrame]:
    """THE way for every page to read daily bars, the newest finished session included; a page may not build a reader of its own (tests/test_newest_day.py).
    `keys`: all the caller will ask for, so that one request brings the newest session for all. `guarded`: inside the pages' share around a scan (`scan_guard`), with the relay after a 429; False for a reading of many stocks that is not offered during a scan."""
    import momentum_paper as paper
    if not guarded:
        return with_newest(paper.upstox_loader(token, today=today, days=days), keys, token, url)
    import candle_relay
    import scan_guard as guard
    import technical_view as tv
    load = paper.upstox_loader(token, today=today, days=days, attempts=1, client=candle_relay.client(url))
    return with_newest(lambda k: tv.clean_bars(guard.guarded(load, k)) if clean else guard.guarded(load, k), keys, token, url)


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
    if not SPLIT[0] < float(found["Open"].iloc[0]) / float(history["Close"].iloc[-1]) < SPLIT[1]:          # a split or bonus: the older days are put right only the next morning
        return history
    return pd.concat([history, day_candle(found, history)])


@st.cache_data(ttl=300, show_spinner=False)
def _quote_part(keys: tuple[str, ...], _token: str) -> dict[str, dict]:
    """The quotes of up to 500 instruments in one request, kept five minutes and counted like every read of a page; a failure is raised, so it is never kept."""
    import intraday_view as iv
    import scan_guard as guard
    found = guard.guarded(lambda _: iv.fetch(_token, {k: k for k in keys}), "quotes", attempts=1)
    if "error" in found:
        raise RuntimeError(found["error"])
    return found["quotes"]


def _quotes(keys: Sequence[str], token: str) -> dict[str, dict]:
    """{instrument key: its quote}; what cannot be read is missing."""
    out: dict[str, dict] = {}
    for begun in range(0, len(keys), 500):
        try:
            out |= _quote_part(tuple(keys[begun:begun + 500]), token)
        except Exception as exc:          # an extra: the older days are still right
            LOGGER.warning("the newest session's quotes could not be read (%s)", type(exc).__name__)
    return out


def quotes(listed: dict[str, dict[str, str]], token: str) -> dict[str, dict]:
    """{stock: its quote of now} for `members`; what cannot be read, or falls into a scan, is missing. Kept five minutes, two requests for 500 stocks."""
    keys = {f"NSE_EQ|{row['isin']}": name for name, row in sorted(listed.items())}
    return {keys[key]: quote for key, quote in _quotes(list(keys), token).items()} if token else {}


def with_newest(load: Callable[[str], pd.DataFrame], keys: Sequence[str], token: str, url: str, now: dt.datetime | None = None) -> Callable[[str], pd.DataFrame]:
    """`load` with the newest finished session put on.
    The provider adds a session to its history only the next morning. Until then one quote request gives it for up to 500 of `keys`; an index, or a lone stock without a usable quote, is made from its minutes.
    A stock whose quote names another close before than the history has (split, bonus, a day missing between) keeps its history: a wrong step would look like a crash."""
    import intraday_view as iv
    at = now or dt.datetime.now(IST)
    day, shares = last_session(at), sorted({k for k in keys if not k.startswith("NSE_INDEX|")})
    asked: dict[str, dict[str, dict]] = {}

    def read(key: str) -> pd.DataFrame:
        """One key's bars."""
        history = load(key)
        if history.empty or pd.Timestamp(history.index[-1]).date() >= day:
            return history
        if key in shares:
            if "quotes" not in asked:
                asked["quotes"] = _quotes(shares, token)
            found = iv._figures(asked["quotes"].get(key, {}), day)
            if isinstance(found, dict):
                if abs(found["before"] / float(history["Close"].iloc[-1]) - 1.0) > SAME_CLOSE:
                    LOGGER.warning("the newest session does not follow the stored close: left out")
                    return history
                row = {"Open": found["open"], "High": found["high"], "Low": found["low"], "Close": found["last"], "Volume": found["volume"]}
                when = pd.DatetimeIndex([pd.Timestamp(day, tz=history.index.tz)], name=history.index.name)
                return pd.concat([history, pd.DataFrame([row], index=when, dtype=float).reindex(columns=history.columns)])
            if len(shares) > 1:          # hundreds of stocks: no request for each
                return history
        return newest(history, lambda d: minutes(key, d, token, url), at)
    return read

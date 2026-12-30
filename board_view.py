"""What the live board and the front page read, once for every viewer: quotes of the NIFTY 500 and all F&O stocks, their daily figures, the funds' flows, prices from outside India, India VIX.

Failure model (written before the code):
- Two pages must not ask twice: every read is kept here, the quotes a minute in a session and ten minutes outside it, and counts in the pages' share around a scan (`scan_guard`).
- The daily figures must be of the session just before the one shown. Anything else would call an older high "the day before's": then they are left out and `note` says so.
- The quarter hours (`day_minutes`) are up to 20 minutes behind and missing until the first is written: their columns are then blank, and `until` says how far they reach.
- One table that cannot be read must not take the others down: each read fails alone, and what is missing is named.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
from typing import Any

import pandas as pd
import streamlit as st

import day_minutes
import exchange_view as xv
import fo_positioning as fop
import intraday_view as iv
import movers
import opening_range as orb
import page_stocks
import scan_guard as guard
import stock_facts
import swing_setups as setups
from production_repository import ProductionRepository

LOGGER = logging.getLogger("board_view")
IST = page_stocks.IST
VIX_SQL = "SELECT trade_date, detail -> 'India VIX' ->> 0 AS vix FROM quant_app.exchange_daily_facts WHERE kind = 'index_close' AND trade_date > %s ORDER BY trade_date"


def before(day: dt.date) -> dt.date:
    """The last session before `day`."""
    day -= dt.timedelta(days=1)
    while setups.closed_day(day):
        day -= dt.timedelta(days=1)
    return day


def session_day(now: dt.datetime) -> dt.date:
    """The session the prices belong to: today's once it has begun, else the last one before."""
    return now.date() if now.time() >= orb.OPEN and not setups.closed_day(now.date()) else before(now.date())


def _connect(url: str, sql: str, params: tuple) -> list[tuple]:
    """The rows of one READ ONLY statement."""
    repo = ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return conn.execute(sql, params).fetchall()


@st.cache_data(ttl=900, show_spinner=False)
def _stored(identity: str, today_iso: str, _url: str) -> dict:
    """The F&O names and each stock's normal day."""
    return iv.read_stored(ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True), dt.date.fromisoformat(today_iso))


@st.cache_data(ttl=600, show_spinner=False)
def _facts(identity: str, day_iso: str, _url: str) -> tuple:
    """The daily figures of the session before that day, and which session they are of."""
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return stock_facts.read(conn, dt.date.fromisoformat(day_iso))


@st.cache_data(ttl=120, show_spinner=False)
def _quarters(identity: str, day_iso: str, _url: str) -> dict:
    """The quarter hours of the last sessions up to that day."""
    repo = ProductionRepository(_url, schema_mode="validate", enforce_restricted_role=True)
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        return day_minutes.read(conn, dt.date.fromisoformat(day_iso))


@st.cache_data(ttl=900, show_spinner=False)
def _around(identity: str, today_iso: str, _url: str) -> dict:
    """{"cash": FII and DII by day, "world": {name: [(day, value)]}, "vix": a year of closes}; a part that cannot be read is None."""
    today, out = dt.date.fromisoformat(today_iso), {}
    reads = {"cash": lambda: fop.cash_table({"cash": [dict(zip(("symbol", "trade_date", "value"), r, strict=True)) for r in _connect(_url, fop.CASH_SQL, (today - dt.timedelta(days=fop.LOOKBACK_DAYS),))]}),
             "world": lambda: _world(_connect(_url, xv.MACRO_SQL, (today - dt.timedelta(days=45),))),
             "vix": lambda: [float(v) for _, v in _connect(_url, VIX_SQL, (today - dt.timedelta(days=370),)) if v]}
    for name, read in reads.items():
        try:
            out[name] = read()
        except Exception as exc:
            LOGGER.warning("%s not read (%s)", name, type(exc).__name__)
            out[name] = None
    return out


def _world(found: list[tuple]) -> dict[str, list]:
    """The macro series under their plain names, days in order."""
    out: dict[str, list] = {}
    for series, day, value in found:
        if series in xv.MACRO and value is not None:
            out.setdefault(xv.MACRO[series], []).append((day, float(value)))
    return out


@st.cache_data(ttl=600, show_spinner=False, max_entries=6)
def _quotes(keys: tuple, slot: str, _token: str) -> dict:
    """One request for up to 500 of these stocks in this `slot` of the clock (failures too)."""
    guard.note(dt.datetime.now(IST))
    return iv.fetch(_token, dict(keys))


def _identity(url: str) -> str:
    """A name for the database that holds no secret."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def around(url: str, now: dt.datetime) -> dict[str, Any]:
    """Funds' flows, prices from outside India, India VIX."""
    return _around(_identity(url), now.date().isoformat(), url)


def load(url: str, token: str, now: dt.datetime) -> dict[str, Any]:
    """{"error": words} or {"day", "when": what moment the prices show, "note": what is missing or "", "all": rows of the NIFTY 500, "fo": rows of the F&O stocks, "left_out": of the F&O stocks, "until": the minute of the session the quarter hours reach}."""
    if not token:
        return {"error": "There is no Upstox token on this server."}
    members, day, note = page_stocks.members(url), session_day(now), []
    try:
        stored = _stored(_identity(url), now.date().isoformat(), url)
    except Exception as exc:
        LOGGER.exception("F&O names not read")
        stored, note = {"stocks": [], "normal": {}}, [f"The F&O names and usual trading could not be read ({type(exc).__name__})."]
    futures = [s for s in stored["stocks"] if not s.startswith(("NIFTY", *fop.INDICES))]
    known = {**page_stocks.codes(url), **{s: row["isin"] for s, row in members.items() if "isin" in row}}
    keys = {s: f"NSE_EQ|{known[s]}" for s in {*members, *futures} if s in known}
    if not keys:
        return {"error": "No share codes are on file."}
    clock = now.strftime("%H:%M")
    live = movers.quotes(lambda part: _quotes(tuple(sorted(part.items())), clock if day == now.date() and now.time() < orb.CLOSE else f"{clock[:-1]}x", token), keys)
    if "error" in live:
        return {"error": f"Prices could not be read ({live['error']})."}
    facts: dict = {}
    try:
        of, facts = _facts(_identity(url), day.isoformat(), url)
        if of != before(day):
            facts = {}
            note.append("The daily figures of the session before are not stored yet: averages, RSI, pivots, one-year highs and the small lines are missing.")
    except Exception as exc:
        LOGGER.warning("daily figures not read (%s)", type(exc).__name__)
        note.append(f"The daily figures could not be read ({type(exc).__name__}).")
    short, until = {}, 0
    try:
        quarters = _quarters(_identity(url), day.isoformat(), url)
        prices = {s: float(q["last_price"]) for s, q in live["quotes"].items() if s in futures and isinstance(q.get("last_price"), (int, float)) and q["last_price"] > 0}
        short, until = day_minutes.figures(quarters, day, before, prices), day_minutes.reaches(quarters, day)
    except Exception as exc:
        LOGGER.warning("quarter hours not read (%s)", type(exc).__name__)
        note.append(f"The figures by the quarter hour could not be read ({type(exc).__name__}).")
    import board
    industry = {s: row.get("industry", board.OTHER) for s, row in members.items()}
    whole, _ = board.rows(live["quotes"], list(members), stored["normal"], industry, facts, day)
    own, left_out = board.rows(live["quotes"], futures, stored["normal"], industry, facts, day, short)
    read = f"{dt.datetime.fromtimestamp(live['read_at'], IST):%H:%M} IST"
    return {"day": day, "when": f"Read at {read}." if day == now.date() and now.time() < orb.CLOSE else f"Prices at the close of {day:%A, %d %B}.", "note": " ".join(note), "all": whole, "fo": own, "left_out": left_out, "until": until}


def front(url: str, token: str, now: dt.datetime) -> tuple[str, str]:
    """(the front page's boxes as a piece of page or "", the line under or instead of them)."""
    import board
    found = load(url, token, now)
    if "error" in found:
        return "", found["error"]
    more, table = around(url, now), found["all"]
    missing = [words for key, words in (("cash", "the funds' flows"), ("world", "prices from outside India"), ("vix", "India VIX")) if more[key] is None or not len(more[key])]
    slow = [board.flows(more["cash"] if more["cash"] is not None else pd.DataFrame()), board.world(more["world"] or {})]
    if table.empty:          # from nine until the first trade
        picture, when = board.cards(slow) if any(slow) else "", "No stock has a price for this session yet: rises, falls, mood and sectors come from 9:15 IST."
        when = f"{when} {found['note']}".strip()
    else:
        picture, when = board.cards([board.breadth(table)], [board.movers(table, True), board.movers(table, False), board.mood(table, more["vix"] or [])], [board.sectors(table)], slow), " ".join(x for x in (found["when"], found["note"]) if x)
    return picture, " ".join(x for x in (when, f"Not there just now: {', '.join(missing)}." if missing else "") if x)

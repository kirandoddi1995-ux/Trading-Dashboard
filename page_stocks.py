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
    return tv.clean_bars(guard.guarded(paper.upstox_loader(_token_value, today=dt.date.fromisoformat(today_iso), days=HISTORY_DAYS, attempts=1, client=candle_relay.client(_url)), key))

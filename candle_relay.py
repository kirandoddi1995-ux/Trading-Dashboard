"""Candles when Upstox answers 429 to the app's own server.

Upstox counts candle requests by address, and a shared host's address is used by other people's apps too (24 Dec 2026: 429 here, 200 elsewhere with the same token in the same minute).
Only then the same candle is read once through our database server (`quant_app.read_candles`, sql/candle_relay.sql), which can reach nothing else and gets no token.
Failure model (written before the code):
- No database, no function, a slow or failed read, anything but a 200 there: the first answer stays, so the page says 429 as before.
- Any answer other than 429, a rejected token included, is never repeated elsewhere.
- Only single-stock page reads use this. Scans of hundreds of stocks and the collectors do not.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any

import requests

LOGGER = logging.getLogger("candle_relay")
MARK = "/v3/historical-candle/"


class _Answer:
    """The part of a response the candle readers use."""

    status_code = 200

    def __init__(self, text: str) -> None:
        self.text = text

    def json(self) -> Any:
        """The parsed body; ValueError when it is not JSON, like requests."""
        return json.loads(self.text)


class Candles:
    """A requests-like `get` with the database server as the second way after a 429."""

    def __init__(self, repo: Any) -> None:
        self.repo = repo

    def get(self, url: str, **kwargs: Any) -> Any:
        """The provider's answer, or the relay's when that was a 429 and the relay has a 200."""
        first = requests.get(url, **kwargs)
        if first.status_code != 429 or MARK not in url:
            return first
        try:
            self.repo.ensure_schema()          # the restricted role is checked once
            with self.repo.connect() as conn:
                conn.execute("SET LOCAL statement_timeout = '20s'")          # the function itself gives the provider 15
                status, content = conn.execute("SELECT status, content FROM quant_app.read_candles(%s)", (url.split(MARK, 1)[1],)).fetchone()
        except Exception as exc:
            LOGGER.warning("candles were refused here (429) and the database could not read them (%s)", type(exc).__name__)
            return first
        if status != 200:
            LOGGER.warning("candles were refused here (429) and by the database's request (%s)", status)
            return first
        return _Answer(content)


@lru_cache(maxsize=2)
def client(url: str) -> Any:
    """The client for a page; plain `requests` without a database."""
    if not url.startswith(("postgresql://", "postgres://")):
        return requests
    from production_repository import ProductionRepository
    return Candles(ProductionRepository(url, schema_mode="validate", enforce_restricted_role=True))

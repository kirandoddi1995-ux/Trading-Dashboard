"""Market Home logic (no Streamlit): the live index strip and the stored-candidate table.

Research display only: no orders, no Buy label, no new score. Candidates come from the daily scanner's own stored
shadow run (`equity-stage2-scheduled-shadow-v1`); its score is the engine's, shown as is and NOT validated.

Failure model (written before the code):
- LTP request: network error, non-200, bad JSON, missing key, non-finite or non-positive price -> that index shows
  `unavailable`; one bad index never hides the others; the token is never logged or returned.
- Quote age: the strip carries the time of the read; a quote older than STALE_AFTER_SECONDS is marked stale.
- Candidate rows: entry/stop/target missing, non-finite, or not stop < entry < target -> the row is dropped and counted.
- Wide stop: risk above MAX_RISK_PCT of entry is kept but flagged (never silently hidden, never silently trusted).
- No rows for the latest scan date -> an empty table with the date, never an older day's rows presented as today's.
"""
from __future__ import annotations

import math
import time
from typing import Any, Mapping, Sequence

import requests

LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"
INDEX_KEYS = {"NIFTY 50": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "SENSEX": "BSE_INDEX|SENSEX", "India VIX": "NSE_INDEX|India VIX"}
STALE_AFTER_SECONDS = 30.0
MAX_RISK_PCT = 10.0          # a stop further than this from entry is flagged "wide stop"
STAGE2_VERSION = "equity-stage2-scheduled-shadow-v1"
CANDIDATE_SQL = """SELECT trading_symbol, score, entry, stop, target, as_of_date FROM quant_app.scanner_observations
WHERE strategy_version = %s AND stage2_pass AND as_of_date = (SELECT max(as_of_date) FROM quant_app.scanner_observations WHERE strategy_version = %s)
ORDER BY score DESC NULLS LAST, trading_symbol"""


def _finite(value: Any) -> float | None:
    """`value` as a float when it is a real finite number (bool, NaN, inf, strings are not), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def parse_ltp(payload: Any, keys: Mapping[str, str] = INDEX_KEYS) -> dict[str, dict[str, Any]]:
    """{label: {last, prev_close, change_pct} or {unavailable: reason}} from an Upstox v3 LTP payload. Never raises."""
    data = payload.get("data") if isinstance(payload, dict) else None
    data = data if isinstance(data, dict) else {}
    by_token = {}
    for key, value in data.items():
        if isinstance(value, dict):
            by_token[str(key).replace(":", "|")] = value
            token = value.get("instrument_token")
            if isinstance(token, str):
                by_token[token.replace(":", "|")] = value
    out: dict[str, dict[str, Any]] = {}
    for label, instrument_key in keys.items():
        quote = by_token.get(instrument_key)
        last = _finite(quote.get("last_price")) if quote else None
        if last is None or last <= 0:
            out[label] = {"unavailable": "no usable price"}
            continue
        prev = _finite(quote.get("cp"))
        prev = prev if prev and prev > 0 else None
        out[label] = {"last": last, "prev_close": prev, "change_pct": None if prev is None else round((last / prev - 1) * 100, 2)}
    return out


def fetch_index_strip(token: str, *, session: Any = None, now: float | None = None) -> dict[str, Any]:
    """{"read_at": epoch, "quotes": parse_ltp(...)} or {"read_at", "error": code}. The token goes only in the header; no provider text is returned."""
    read_at = time.time() if now is None else now
    if not isinstance(token, str) or not token.strip():
        return {"read_at": read_at, "error": "NO_TOKEN"}
    client = session or requests
    try:
        response = client.get(LTP_URL, headers={"Accept": "application/json", "Authorization": "Bearer " + token},
                              params={"instrument_key": ",".join(INDEX_KEYS.values())}, timeout=(3, 8), allow_redirects=False)
    except Exception as exc:  # network, TLS or timeout: classify by type only
        return {"read_at": read_at, "error": type(exc).__name__}
    if response.status_code in (401, 403):
        return {"read_at": read_at, "error": "AUTH_REQUIRED"}
    if response.status_code != 200:
        return {"read_at": read_at, "error": f"HTTP_{response.status_code}"}
    try:
        payload = response.json()
    except ValueError:
        return {"read_at": read_at, "error": "BAD_JSON"}
    return {"read_at": read_at, "quotes": parse_ltp(payload)}


def is_stale(read_at: float, now: float | None = None) -> bool:
    """True when the strip was read more than STALE_AFTER_SECONDS ago (or the time is unusable)."""
    now = time.time() if now is None else now
    return _finite(read_at) is None or now - read_at > STALE_AFTER_SECONDS


def clean_candidates(rows: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """(display rows, dropped count). A row needs finite stop < entry < target; risk and reward come from those levels."""
    kept: list[dict[str, Any]] = []
    dropped = 0
    for row in rows:
        entry, stop, target = _finite(row.get("entry")), _finite(row.get("stop")), _finite(row.get("target"))
        symbol = row.get("trading_symbol")
        if not isinstance(symbol, str) or not symbol or entry is None or stop is None or target is None or not 0 < stop < entry < target:
            dropped += 1
            continue
        risk_pct = (entry - stop) / entry * 100
        score = _finite(row.get("score"))
        kept.append({"symbol": symbol, "score": None if score is None else round(score, 1), "entry": entry, "stop": stop, "target": target,
                     "risk_pct": round(risk_pct, 1), "reward_risk": round((target - entry) / (entry - stop), 2),
                     "note": "wide stop" if risk_pct > MAX_RISK_PCT else ""})
    return kept, dropped


def read_candidates(repo: Any) -> tuple[list[dict[str, Any]], int, str | None]:
    """(rows, dropped, scan date) of the latest stored Stage-2 shadow run, in a READ ONLY transaction. Errors are raised, never hidden."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute(CANDIDATE_SQL, (STAGE2_VERSION, STAGE2_VERSION))
        names = [d[0] for d in cur.description]
        raw = [dict(zip(names, r)) for r in cur.fetchall()]
    kept, dropped = clean_candidates(raw)
    return kept, dropped, str(raw[0]["as_of_date"]) if raw else None


def top_n(rows: Sequence[Mapping[str, Any]], n: int = 5, *, by: str = "score") -> list[dict[str, Any]]:
    """The first `n` rows ordered by `by`: "score" (setup strength, high first) or "reward_risk" (high first); rows lacking the key go last."""
    if by not in ("score", "reward_risk"):
        raise ValueError("by must be 'score' or 'reward_risk'")
    def key(r: Mapping[str, Any]) -> tuple:
        """Missing and non-finite values (NaN, inf) go last, so a NaN can never sit ahead of a real score."""
        v = _finite(r.get(by))
        return (v is None, -(v or 0.0), r.get("symbol", ""))
    return sorted((dict(r) for r in rows), key=key)[:max(int(n), 0)]


QUALITY_RULES = (("roce", ">=", 15.0), ("debt_to_equity", "<=", 0.5), ("revenue_growth", ">", 0.0), ("profit_growth", ">", 0.0), ("cash_conversion_cfo_to_profit", ">=", 1.0))


def quality_filter(table: Any) -> Any:
    """Rows of the ratio table (pandas) that pass EVERY rule in QUALITY_RULES. A missing or non-finite value fails its rule, so a stock with gaps is left out, never passed by default.
    Percent columns are in percent (ROCE 15 = 15%). A table lacking a rule's column passes nothing."""
    import operator
    import pandas as pd
    ops = {">=": operator.ge, "<=": operator.le, ">": operator.gt}
    if table is None or len(table) == 0:
        return pd.DataFrame()
    keep = pd.Series(True, index=table.index)
    for column, op, bound in QUALITY_RULES:
        if column not in table.columns:
            return table.iloc[0:0]
        values = pd.to_numeric(table[column], errors="coerce")
        keep &= values.map(lambda v: math.isfinite(v) if v == v else False) & ops[op](values, bound)
    return table[keep]

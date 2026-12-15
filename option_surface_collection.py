"""Store NIFTY option-chain research features (expected move, straddle move, OI buildup state) with each in-hours scan.

One nearest-expiry Upstox chain per run -> `normalize_iv_surface` -> `atm_expected_move_features` and `oi_buildup_features`
-> `publish_research_features` on the Nifty 50 key. The underlying return for the OI label is spot (from the chain) against
the previous completed daily close. Everything is point in time (available_at is the collector's receipt time) and
research-only: `consumed_by_scoring` is always False and nothing scores, ranks or trades on it.

Loud failure (LESSON 12): fetch errors, no expiry, no spot, no previous close, an unusable surface and rejected storage return
a status other than SUCCESS and write a quality event; they are never silently skipped.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from iv_surface import normalize_iv_surface
from research_features import atm_expected_move_features, oi_buildup_features, publish_research_features

IST = ZoneInfo("Asia/Kolkata")
NIFTY_KEY = "NSE_INDEX|Nifty 50"
HISTORY_DAYS = 10  # enough to span a long weekend plus holidays when looking for the previous close


def _fail(repo, code: str, status: str, detail) -> dict:
    """Record a loud quality event and return the failing stage result."""
    repo.record_quality_event("prospective_option_surface", "ERROR", code, f"Option features not stored: {detail}", {})
    return {"status": status, "stored": 0, "reason": code}


def nearest_expiry(contracts, today: dt.date):
    """Earliest contract expiry on or after `today` (ISO date string), or None when the list has none."""
    found = []
    for row in contracts or []:
        try:
            expiry = dt.date.fromisoformat(str(row.get("expiry"))[:10])
        except (AttributeError, ValueError):
            continue
        if expiry >= today:
            found.append(expiry)
    return min(found).isoformat() if found else None


def chain_spot(chain):
    """First positive finite underlying spot price in the chain rows, or None."""
    for row in chain or []:
        try:
            value = float((row or {}).get("underlying_spot_price"))
        except (TypeError, ValueError):
            continue
        if 0 < value < float("inf"):
            return value
    return None


def previous_close(frame, today: dt.date):
    """Close of the latest daily candle dated before `today`, or None for an empty frame or no earlier candle."""
    if frame is None or len(frame) == 0:
        return None
    earlier = frame[[stamp.date() < today for stamp in frame.index]]
    if earlier.empty:
        return None
    value = float(earlier["Close"].iloc[-1])
    return value if 0 < value < float("inf") else None


def collect_option_features(repo, writer, fetch_json, client, token, fetch_daily, *, now=None) -> dict:
    """Fetch, build and store one set of option features. Returns {"status": SUCCESS | NOT_COMPUTED | FAILED, ...}; never raises on data problems.

    `fetch_json(path, params)` returns the provider `data` payload for a GET (injected so this module never builds auth).
    """
    injected = now is not None  # tests pass a fixed clock; live runs stamp receipt after the fetches finish
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(IST).date()
    try:
        contracts = fetch_json("/v2/option/contract", {"instrument_key": NIFTY_KEY})
        expiry = nearest_expiry(contracts, today)
        if expiry is None:
            return _fail(repo, "OPTION_NO_EXPIRY", "NOT_COMPUTED", "no unexpired contract")
        chain = fetch_json("/v2/option/chain", {"instrument_key": NIFTY_KEY, "expiry_date": expiry})
    except Exception as exc:  # contained: one stage must not stop the scan
        return _fail(repo, "OPTION_FETCH_FAILED", "FAILED", type(exc).__name__)
    spot = chain_spot(chain)
    if spot is None:
        return _fail(repo, "OPTION_NO_SPOT", "NOT_COMPUTED", "chain carries no underlying spot price")
    try:
        close = previous_close(fetch_daily(client, token, NIFTY_KEY, today - dt.timedelta(days=HISTORY_DAYS), today), today)
    except Exception as exc:
        return _fail(repo, "OPTION_PREVIOUS_CLOSE_FETCH_FAILED", "FAILED", type(exc).__name__)
    if close is None:
        return _fail(repo, "OPTION_NO_PREVIOUS_CLOSE", "NOT_COMPUTED", "no completed daily candle")
    received = now if injected else dt.datetime.now(dt.timezone.utc)
    try:
        surface = normalize_iv_surface(chain, spot, expiry, now=received, available_at=received, provider_observed_at=received)
        values, failures = {}, []
        for result in (atm_expected_move_features(surface, as_of=received),
                       oi_buildup_features(surface, as_of=received, underlying_return=spot / close - 1.0)):
            values.update(result["values"])
            failures.extend(result["failures"])
    except Exception as exc:  # a malformed chain is a named failure, not a crash
        return _fail(repo, "OPTION_FEATURES_FAILED", "FAILED", type(exc).__name__)
    if not values:
        return _fail(repo, "OPTION_FEATURES_UNAVAILABLE", "NOT_COMPUTED", "; ".join(failures) or "no value")
    published = publish_research_features(writer, instrument_key=NIFTY_KEY, values=values,
                                          effective_at=received, available_at=received)
    if published["rejected"]:
        repo.record_quality_event("prospective_option_surface", "ERROR", "OPTION_STORE_REJECTED",
                                  f"{published['rejected']} option features rejected by quality or storage", {})
    return {"status": "SUCCESS" if not published["rejected"] else "FAILED", "stored": published["stored"],
            "rejected": published["rejected"], "expiry": expiry, "features": sorted(values)}

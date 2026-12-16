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
EXPECTED_FEATURES = ("atm_iv_expected_move_pct", "atm_straddle_expected_move_pct", "oi_buildup_state")
ATM_BAND = 0.05  # |log-moneyness| window for the ATM call/put/straddle, same as the feature default
HISTORY_DAYS = 10  # enough to span a long weekend plus holidays when looking for the previous close


def _event(repo, level: str, code: str, message: str, details=None) -> None:
    """Record a quality event; a failing event sink never replaces the stage result or its stored counts."""
    try:
        repo.record_quality_event("prospective_option_surface", level, code, message, details or {})
    except Exception:  # the sink may be the very thing that failed; completed writes must still be reported
        pass


def _fail(repo, code: str, status: str, detail, details=None) -> dict:
    """Record a loud quality event (with optional diagnostic details) and return the failing stage result."""
    _event(repo, "ERROR", code, f"Option features not stored: {detail}", details)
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


PARITY_FAILURE = "Put-call parity violation"


def atm_local_validity(surface):
    """Row mask for the ATM features: executable mid inside price bounds with a recoverable IV, and no parity break at that strike.

    Whole-chain checks (strike convexity, provider Greeks, outlier z-score) can invalidate every row because of one far strike, so they are not used here.
    The feature code itself limits the choice to the ATM_BAND window.
    """
    parity_ok = ~surface["validation_failures"].map(lambda items: PARITY_FAILURE in list(items))
    return surface["pricing_valid"].astype(bool) & parity_ok


def surface_diagnostics(surface):
    """Counts of rows passing each validation layer plus the most common failure reasons, for the quality event."""
    reasons = {}
    for items in surface["validation_failures"]:
        for reason in set(items):
            reasons[reason] = reasons.get(reason, 0) + 1
    layers = {name: int(surface[name].astype(bool).sum()) for name in
              ("pricing_valid", "greeks_valid", "no_arbitrage_valid", "production_valid") if name in surface}
    return {"rows": int(len(surface)), **layers, "reasons": dict(sorted(reasons.items(), key=lambda item: -item[1])[:8])}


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
        # Local validity (see atm_local_validity): the whole-chain production_valid flag is not used because one bad far strike voids every row.
        # OI needs no quote checks; oi_buildup_features itself requires finite non-negative current and previous OI on every row.
        for result in (atm_expected_move_features(surface.assign(production_valid=atm_local_validity(surface)), as_of=received,
                                                  maximum_atm_log_moneyness=ATM_BAND),
                       oi_buildup_features(surface.assign(production_valid=True), as_of=received, underlying_return=spot / close - 1.0)):
            values.update(result["values"])
            failures.extend(result["failures"])
    except Exception as exc:  # a malformed chain is a named failure, not a crash
        return _fail(repo, "OPTION_FEATURES_FAILED", "FAILED", type(exc).__name__)
    if not values:
        return _fail(repo, "OPTION_FEATURES_UNAVAILABLE", "NOT_COMPUTED", "; ".join(failures) or "no value", surface_diagnostics(surface))
    stored = rejected = 0
    for name, value in values.items():  # one write at a time: a later failure must not erase the count of earlier commits
        try:
            published = publish_research_features(writer, instrument_key=NIFTY_KEY, values={name: value},
                                                  effective_at=received, available_at=received)
            stored += published["stored"]
            rejected += published["rejected"]
        except Exception as exc:
            rejected += 1
            _event(repo, "ERROR", "OPTION_STORE_FAILED", f"Writing {name} failed: {type(exc).__name__}")
    if rejected:
        _event(repo, "ERROR", "OPTION_STORE_REJECTED", f"{rejected} option features rejected by quality or storage")
    missing = [name for name in EXPECTED_FEATURES if name not in values]
    if missing:
        _event(repo, "WARNING", "OPTION_FEATURES_PARTIAL",
               f"Not computed: {', '.join(missing)}" + (f" ({'; '.join(failures)})" if failures else ""), surface_diagnostics(surface))
    status = "SUCCESS" if not (rejected or missing) else ("PARTIAL" if stored else "FAILED")
    return {"status": status, "stored": stored, "rejected": rejected, "expiry": expiry, "features": sorted(values),
            "missing": missing}

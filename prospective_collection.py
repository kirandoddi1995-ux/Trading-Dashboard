"""Prospective-only shadow feature collection.

Nothing in this module is imported by live scoring or governance.  It records
new observations only after their real receipt time, preserves provider event
times separately, and refuses collection until the operator confirms that the
configured data plan and terms permit durable research storage.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import re
import time
from contextlib import nullcontext
import urllib.parse
from collections.abc import Iterable, Mapping
from zoneinfo import ZoneInfo

import requests

from decision_evidence import FeatureDefinition, FeatureQualityMonitor, FeatureRegistry
from observability import get_registry
from production_repository import TRANSIENT_DB_ERRORS
from research_features import order_book_features, publish_research_features


UTC = dt.timezone.utc
UPSTOX_API = "https://api.upstox.com"
GLOBAL_INSTRUMENTS = (
    "https://assets.upstox.com/market-quote/instruments/exchange/global.json.gz"
)
NSE_INSTRUMENTS = (
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
)
MCX_INSTRUMENTS = (
    "https://assets.upstox.com/market-quote/instruments/exchange/MCX.json.gz"
)
# Upstox's Global Instruments announcement links these keys to the established
# Full Market Quote API. Keep this separate from the high-volume NSE V3 path.
GLOBAL_QUOTE_API = f"{UPSTOX_API}/v2/market-quote/quotes"
FULL_QUOTE_BATCH_SIZE = 400  # Official endpoint maximum is 500.
GLOBAL_INDEX_NAMES = {
    "GIFT NIFTY", "DOW JONES", "S&P", "S&P 500", "US 30",
}
DOMESTIC_CUE_PROXIES = (
    {
        "master_url": NSE_INSTRUMENTS,
        "segment": "NCD_FO",
        "underlying_symbol": "USDINR",
        "cue_label": "NSE USDINR futures (INR spot proxy)",
        "proxy_for": "USD/INR spot",
        "proxy_disclosure": (
            "Nearest-expiry NSE currency future; not the RBI USD/INR reference rate"
        ),
    },
    {
        "master_url": MCX_INSTRUMENTS,
        "segment": "MCX_FO",
        "underlying_symbol": "CRUDEOIL",
        "cue_label": "MCX CRUDEOIL (WTI-linked, domestic crude proxy)",
        "proxy_for": "global crude oil",
        "proxy_disclosure": (
            "Nearest-expiry MCX CRUDEOIL future; WTI-linked domestic proxy, not ICE Brent"
        ),
    },
)


class CueInstrumentSelection(list):
    """Resolved cues plus non-fatal proxy gaps and master-fetch failures."""

    def __init__(self, rows=(), *, known_excluded_gaps=(), resolution_failures=()):
        super().__init__(rows)
        self.known_excluded_gaps = list(known_excluded_gaps)
        self.resolution_failures = list(resolution_failures)


class LicenseAcknowledgementRequired(RuntimeError):
    """Raised before any provider request when archival rights are unconfirmed."""


def licence_acknowledged(env: Mapping[str, str] | None = None) -> bool:
    values = env if env is not None else os.environ
    return str(values.get("PROSPECTIVE_DATA_LICENSE_ACK") or "").strip().casefold() in {
        "1", "true", "yes",
    }


def require_licence_acknowledgement(env: Mapping[str, str] | None = None) -> None:
    if not licence_acknowledged(env):
        raise LicenseAcknowledgementRequired(
            "Prospective provider archival is disabled until "
            "PROSPECTIVE_DATA_LICENSE_ACK=true is set after reviewing provider terms"
        )


def _aware(value, *, milliseconds=False) -> dt.datetime:
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        number = float(value)
        if milliseconds or number > 10_000_000_000:
            number /= 1000.0
        parsed = dt.datetime.fromtimestamp(number, UTC)
    else:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("provider timestamps must be timezone-aware")
    return parsed.astimezone(UTC)


def _latency_seconds(text) -> int:
    match = re.search(r"(\d+)", str(text or ""))
    return int(match.group(1)) if match else 900


def _request_json(client, url, *, token=None, params=None, timeout=(5, 25)):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = client.get(url, params=params, headers=headers, timeout=timeout)
    if response.status_code in {401, 403}:
        raise PermissionError("Upstox rejected the Analytics Token")
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, Mapping) or payload.get("status") not in {None, "success"}:
        raise ValueError("Provider returned an unsuccessful or changed JSON schema")
    return payload


def fetch_full_quotes(client, token: str, instrument_keys: Iterable[str]) -> dict[str, dict]:
    """Fetch D5/full quote snapshots without interpreting them as model inputs."""
    keys = list(dict.fromkeys(str(key) for key in instrument_keys if key))
    result: dict[str, dict] = {}
    for start in range(0, len(keys), FULL_QUOTE_BATCH_SIZE):
        chunk = keys[start:start + FULL_QUOTE_BATCH_SIZE]
        payload = _request_json(
            client,
            f"{UPSTOX_API}/v3/market-quote/quotes",
            token=token,
            params={"instrument_key": ",".join(chunk)},
        )
        requested = set(chunk)
        for response_key, raw in (payload.get("data") or {}).items():
            if not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            key = str(item.get("instrument_token") or item.get("instrument_key") or response_key)
            if key not in requested:
                continue
            item["instrument_key"] = key
            if item.get("prev_close_price") is not None and not item.get("prev_ohlc"):
                item["prev_ohlc"] = {"close": item.get("prev_close_price")}
            item["_received_at"] = dt.datetime.now(UTC).isoformat()
            result[key] = item
        if start + FULL_QUOTE_BATCH_SIZE < len(keys):
            time.sleep(0.20)
    return result


def _fetch_instrument_master(client, url: str) -> list[dict]:
    response = client.get(url, timeout=(5, 30))
    response.raise_for_status()
    raw = response.content
    if len(raw) > 20_000_000:
        raise ValueError("Instrument-master payload exceeded the safety limit")
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    rows = json.loads(raw.decode("utf-8"))
    if not isinstance(rows, list):
        raise ValueError("Instrument-master schema changed")
    return [dict(row) for row in rows if isinstance(row, Mapping)]


def _expiry_date(value) -> dt.date | None:
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(float(value) / 1000.0, UTC).date()
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError, OSError):
        return None


def _nearest_future(rows: Iterable[Mapping], proxy: Mapping,
                    *, as_of: dt.date) -> dict | None:
    candidates = []
    for row in rows:
        expiry = _expiry_date(row.get("expiry"))
        if (
            str(row.get("segment") or "") == proxy["segment"]
            and str(row.get("instrument_type") or "").upper() == "FUT"
            and str(row.get("underlying_symbol") or "").upper()
            == proxy["underlying_symbol"]
            and row.get("instrument_key")
            and expiry is not None
            and expiry >= as_of
        ):
            candidates.append((expiry, str(row.get("trading_symbol") or ""), dict(row)))
    if not candidates:
        return None
    expiry, _, selected = min(candidates, key=lambda item: (item[0], item[1]))
    selected.update({
        "cue_kind": "domestic_futures_proxy",
        "cue_label": proxy["cue_label"],
        "proxy_for": proxy["proxy_for"],
        "proxy_disclosure": proxy["proxy_disclosure"],
        "selected_expiry": expiry.isoformat(),
        "selected_as_of": as_of.isoformat(),
        "master_source": proxy["master_url"],
    })
    return selected


def fetch_global_instruments(client, *, as_of: dt.date | None = None) -> list[dict]:
    """Resolve global-index cues and current domestic futures proxies.

    Contract keys are intentionally selected from Upstox's daily BOD masters
    instead of being persisted across rollovers. GLOBAL_INDICATOR pseudo-keys
    are excluded because the quote endpoint rejects that segment.
    """
    selection_date = as_of or dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    global_rows = _fetch_instrument_master(client, GLOBAL_INSTRUMENTS)
    wanted = [
        row for row in global_rows
        if str(row.get("segment") or "") == "GLOBAL_INDEX"
        and str(row.get("name") or "").strip().upper() in GLOBAL_INDEX_NAMES
        and row.get("instrument_key")
    ]
    masters: dict[str, list[dict]] = {}
    known_excluded_gaps = []
    resolution_failures = []
    for proxy in DOMESTIC_CUE_PROXIES:
        master_url = str(proxy["master_url"])
        try:
            if master_url not in masters:
                masters[master_url] = _fetch_instrument_master(client, master_url)
            rows = masters[master_url]
        except (requests.RequestException, ValueError, OSError) as exc:
            resolution_failures.append({
                "cue_label": proxy["cue_label"],
                "underlying_symbol": proxy["underlying_symbol"],
                "segment": proxy["segment"],
                "reason": "instrument_master_unavailable",
                "error_kind": type(exc).__name__,
            })
            continue
        selected = _nearest_future(rows, proxy, as_of=selection_date)
        if selected is None:
            known_excluded_gaps.append({
                "cue_label": proxy["cue_label"],
                "underlying_symbol": proxy["underlying_symbol"],
                "segment": proxy["segment"],
                "reason": "no_non_expired_future_in_current_master",
                "as_of": selection_date.isoformat(),
            })
            continue
        wanted.append(selected)
    return CueInstrumentSelection(
        wanted,
        known_excluded_gaps=known_excluded_gaps,
        resolution_failures=resolution_failures,
    )


def fetch_global_quotes(client, token: str, instrument_keys: Iterable[str]) -> dict:
    """Fetch global quotes independently with explicit per-key failures.

    Keys are supplied by Upstox's Global Instruments master. One request per
    key prevents one rejected global instrument from invalidating every cue.
    In particular, HTTP 400 responses are recorded once and are not retried.
    """
    keys = list(dict.fromkeys(str(key) for key in instrument_keys if key))
    quotes: dict[str, dict] = {}
    failures: list[dict] = []
    for key in keys:
        try:
            payload = _request_json(
                client,
                GLOBAL_QUOTE_API,
                token=token,
                params={"instrument_key": key},
            )
        except (PermissionError, ValueError, requests.RequestException) as exc:
            response = getattr(exc, "response", None)
            status_code = getattr(response, "status_code", None)
            provider_code = None
            if response is not None:
                try:
                    body = response.json()
                    errors = body.get("errors") if isinstance(body, Mapping) else None
                    if isinstance(errors, list) and errors and isinstance(errors[0], Mapping):
                        provider_code = errors[0].get("errorCode") or errors[0].get("error_code")
                except (TypeError, ValueError, requests.RequestException):
                    pass
            failures.append({
                "instrument_key": key,
                "error_kind": type(exc).__name__,
                "http_status": status_code,
                "provider_code": provider_code,
            })
            continue

        data = payload.get("data") or {}
        matched = False
        for response_key, raw in data.items():
            if not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            returned_key = str(
                item.get("instrument_token") or item.get("instrument_key") or ""
            )
            if returned_key and returned_key != key:
                continue
            # With one requested key, a provider colon-form response key is
            # unambiguous even if instrument_token is omitted from the body.
            if not returned_key and len(data) != 1:
                continue
            item["instrument_key"] = key
            item["provider_response_key"] = str(response_key)
            if item.get("prev_close_price") is not None and not item.get("prev_ohlc"):
                item["prev_ohlc"] = {"close": item.get("prev_close_price")}
            item["_received_at"] = dt.datetime.now(UTC).isoformat()
            quotes[key] = item
            matched = True
            break
        if not matched:
            failures.append({
                "instrument_key": key,
                "error_kind": "QuoteUnavailable",
                "http_status": None,
                "provider_code": None,
            })
    return {"quotes": quotes, "failures": failures, "requested": len(keys)}


def fetch_institutional_flows(client, token: str) -> list[dict]:
    received_at = dt.datetime.now(UTC)
    current_date = received_at.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    rows: list[dict] = []
    for participant, path in (("FII", "fii"), ("DII", "dii")):
        payload = _request_json(
            client,
            f"{UPSTOX_API}/v2/market/{path}",
            token=token,
            params={
                "data_type": "NSE_EQ|CASH", "interval": "1D",
                "from": current_date.isoformat(),
            },
        )
        series = (payload.get("data") or {}).get("NSE_EQ|CASH") or []
        if not isinstance(series, list):
            raise ValueError(f"{participant} activity schema changed")
        for item in series:
            if not isinstance(item, Mapping) or item.get("time_stamp") is None:
                continue
            rows.append({
                "participant": participant,
                "segment": "NSE_EQ|CASH",
                "provider_effective_at": _aware(item["time_stamp"], milliseconds=True),
                # The API does not publish a separate release timestamp.  In a
                # prospective collector, receipt is the only defensible first-known time.
                "available_at": received_at,
                "value": dict(item),
            })
    return rows


class _CachedRegistry(FeatureRegistry):
    """FeatureRegistry that asks the database about each definition once per writer.

    Without this every stored row re-read and re-appended its definition, ~5 new database connections per row: a scan storing
    ~420 order-book rows took 35 minutes and hit the 45-minute job limit. Definitions are immutable, so caching is safe.
    """

    def __init__(self, *args, **kwargs):
        """Create the registry with empty per-definition caches."""
        super().__init__(*args, **kwargs)
        self._registered: dict = {}
        self._definitions: dict = {}

    def register(self, definition: FeatureDefinition, *, registered_at=None) -> dict:
        """Register once per (name, version); later calls return the first result without touching the database."""
        key = repr(definition)   # the whole definition: a changed definition under the same version still reaches the conflict check
        if key not in self._registered:
            self._registered[key] = super().register(definition, registered_at=registered_at)
        return self._registered[key]

    def definition(self, name: str, version: str):
        """Stored definition for (name, version), read once and then remembered when found."""
        key = (str(name), str(version))
        if key not in self._definitions:
            found = super().definition(name, version)
            if found is None:
                return None
            self._definitions[key] = found
        return self._definitions[key]


class ProspectiveFeatureWriter:
    """Register, quality-check, then append one shadow feature observation."""

    def __init__(self, repository):
        self.repository = repository
        self.registry = _CachedRegistry(repository.append_evidence_event, repository)
        self.quality = FeatureQualityMonitor(
            self.registry, repository.append_evidence_event, metrics=get_registry(),
        )

    def record(self, *, instrument_key: str, definition: FeatureDefinition, value,
               effective_at, available_at, observed_at=None) -> dict:
        observed = _aware(observed_at or available_at)
        effective = _aware(effective_at)
        available = _aware(available_at)
        self.registry.register(definition, registered_at=observed)
        lineage = {
            definition.name: {
                "value": value,
                "effective_at": effective.isoformat(),
                "available_at": available.isoformat(),
                "definition_version": definition.version,
                "maximum_age_seconds": definition.maximum_age_seconds,
                "source": definition.source,
            }
        }
        quality = self.quality.observe(
            source_id=f"prospective:{definition.name}:{instrument_key}",
            feature_lineage=lineage,
            decision_at=observed,
            required_features=(definition.name,),
        )
        if quality["status"] != "PASS":
            self.repository.record_quality_event(
                "prospective_features", "ERROR", "FEATURE_QUALITY_FAILED",
                f"Rejected {definition.name} observation before persistence",
                {"instrument_key": instrument_key, "failures": quality["failures"]},
            )
            return {"stored": False, "quality": quality}
        feature_id = self.repository.record_feature_observation(
            instrument_key=instrument_key,
            feature_name=f"{definition.name}@{definition.version}",
            value=value,
            effective_at=effective,
            available_at=available,
            source=definition.source,
        )
        return {"stored": True, "feature_id": feature_id, "quality": quality}


ORDER_BOOK_D5 = FeatureDefinition(
    name="order_book_depth_d5",
    version="upstox-full-quote-v3-d5-v1",
    dtype="object",
    source="Upstox Full Market Quote V3",
    computation_logic="Unmodified five-level bid/ask depth and quote metadata at REST receipt",
    availability_rule="effective_at and available_at equal collector receipt time; provider last-trade time is retained inside value",
    maximum_age_seconds=30,
)
INSTITUTIONAL_FLOW = FeatureDefinition(
    name="institutional_cash_flow",
    version="upstox-market-information-v1",
    dtype="object",
    source="Upstox FII/DII Activity API",
    computation_logic="Unmodified NSE_EQ|CASH daily participant record",
    availability_rule="effective_at is provider time_stamp; available_at is first successful prospective API receipt",
    maximum_age_seconds=40 * 24 * 3600,
)
GLOBAL_CUE = FeatureDefinition(
    name="global_market_cue",
    version="upstox-global-and-domestic-proxies-v2",
    dtype="object",
    source="Upstox Global/BOD Instruments + Full Market Quote V2",
    computation_logic=(
        "Unmodified quote plus instrument metadata; USDINR and crude are explicitly "
        "labelled nearest-expiry domestic futures proxies"
    ),
    availability_rule="effective_at and available_at equal collector receipt time; declared latency is retained and never hidden",
    maximum_age_seconds=1200,
)
COMPANY_PROFILE = FeatureDefinition(
    name="company_profile",
    version="upstox-fundamentals-profile-v1",
    dtype="object",
    source="Upstox Company Profile API",
    computation_logic="Unmodified company profile payload keyed by PIT-universe ISIN",
    availability_rule="effective_at and available_at equal first successful prospective API receipt",
    maximum_age_seconds=45 * 24 * 3600,
)
CORPORATE_ACTIONS = FeatureDefinition(
    name="corporate_actions",
    version="upstox-fundamentals-actions-v1",
    dtype="object",
    source="Upstox Corporate Actions API",
    computation_logic="Unmodified action list keyed by PIT-universe ISIN",
    availability_rule="event dates remain payload facts; feature availability is first successful prospective API receipt",
    maximum_age_seconds=45 * 24 * 3600,
)


def _live_levels(levels) -> list:
    """Depth levels without Upstox's empty padding (price 0 and quantity 0); anything else, even malformed, is kept for validation."""
    if levels and not isinstance(levels, (list, tuple)):
        return levels   # not a list of levels: left for validation to reject
    out = []
    for level in levels or []:
        try:
            if isinstance(level, Mapping) and float(level.get("price", 1)) == 0 and float(level.get("quantity", 1)) == 0:
                continue
        except (TypeError, ValueError):
            pass
        out.append(level)
    return out


ORDER_BOOK_BUDGET_SECONDS = 900   # a scan must finish well inside the 45-minute job limit; usual runs take 390 to 570 s, two of nine reached the old 600; unfinished symbols are counted, not hung on


def store_order_books(writer: ProspectiveFeatureWriter, quotes: Mapping[str, Mapping],
                      keys: Iterable[str], *, budget_seconds: float = ORDER_BOOK_BUDGET_SECONDS,
                      clock=time.monotonic) -> dict:
    """Store order books over one shared database connection when the repository offers it (about 15 connections per symbol otherwise).

    Same arguments and result as `_store_order_books`."""
    share = getattr(writer.repository, "shared_connection", None)
    with (share() if share else nullcontext()):
        return _store_order_books(writer, quotes, keys, budget_seconds=budget_seconds, clock=clock)


def _best_effort_event(writer, severity: str, code: str, message: str, details: dict) -> None:
    """Record an order-book quality event; a lost connection here must not discard the stage's counts (they are returned and stored by the caller)."""
    try:
        writer.repository.record_quality_event("prospective_order_book", severity, code, message, details)
    except TRANSIENT_DB_ERRORS:
        pass


def _store_one_order_book(writer, key: str, quote) -> tuple[int, int, int, int, int]:
    """Validate and store one instrument's D5 book. Returns (stored, rejected, missing, derived_stored, derived_rejected).

    A transient database error propagates to the caller, which skips this instrument rather than replaying it.
    """
    stored = rejected = missing = derived_stored = derived_rejected = 0
    quote = dict(quote or {})
    depth = quote.get("market_depth") or quote.get("depth")
    if not isinstance(depth, Mapping):
        missing += 1
        return stored, rejected, missing, derived_stored, derived_rejected
    buys = _live_levels(depth.get("buy") or depth.get("bids"))
    sells = _live_levels(depth.get("sell") or depth.get("asks"))
    if (depth.get("buy") or depth.get("bids") or depth.get("sell") or depth.get("asks")) and not (buys and sells):
        rejected += 1   # Upstox pads absent levels with price 0, quantity 0: a side with none left has no market on it
        writer.repository.record_quality_event(
            "prospective_order_book", "WARNING", "DEPTH_ONE_SIDED",
            "Skipped a D5 snapshot with no live orders on at least one side (for example at a circuit limit)",
            {"instrument_key": key},
        )
        return stored, rejected, missing, derived_stored, derived_rejected
    try:
        bid = float((buys or [])[0]["price"])
        ask = float((sells or [])[0]["price"])
        quantities = [float(level.get("quantity", 0)) for level in list(buys) + list(sells)]
        valid_book = bid > 0 and ask > 0 and bid <= ask and all(qty >= 0 for qty in quantities)
        if valid_book and float(buys[0].get("quantity", 0)) + float(sells[0].get("quantity", 0)) <= 0:
            rejected += 1   # best levels hold no quantity: nothing to derive from
            writer.repository.record_quality_event(
                "prospective_order_book", "WARNING", "DEPTH_ONE_SIDED",
                "Skipped a D5 snapshot whose best bid and ask hold no quantity",
                {"instrument_key": key},
            )
            return stored, rejected, missing, derived_stored, derived_rejected
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        valid_book = False
    if not valid_book:
        rejected += 1
        writer.repository.record_quality_event(
            "prospective_order_book", "ERROR", "DEPTH_SCHEMA_OR_RANGE_INVALID",
            "Rejected a malformed, crossed, or negative-quantity D5 snapshot",
            {"instrument_key": key},
        )
        return stored, rejected, missing, derived_stored, derived_rejected
    received = _aware(quote.get("_received_at") or dt.datetime.now(UTC))
    try:
        effective = _aware(quote["timestamp"])
    except (KeyError, TypeError, ValueError):
        rejected += 1
        writer.repository.record_quality_event(
            "prospective_order_book", "ERROR", "SNAPSHOT_TIMESTAMP_INVALID",
            "Rejected D5 snapshot without a timezone-aware provider generation time",
            {"instrument_key": key},
        )
        return stored, rejected, missing, derived_stored, derived_rejected
    value = {
        "depth": dict(depth),
        "last_price": quote.get("last_price"),
        "last_trade_time": quote.get("last_trade_time"),
        "snapshot_semantics": "collector_receipt_time",
    }
    result = writer.record(
        instrument_key=key, definition=ORDER_BOOK_D5, value=value,
        effective_at=effective, available_at=received, observed_at=received,
    )
    stored += int(result["stored"])
    rejected += int(not result["stored"])
    if result["stored"]:
        try:
            derived = order_book_features(list(buys), list(sells))
            published = publish_research_features(
                writer, instrument_key=key,
                values={name: derived[name] for name in (
                    "order_book_imbalance_d5", "microprice_d5",
                )},
                effective_at=effective, available_at=received,
            )
            derived_stored += int(published["stored"])
            derived_rejected += int(published["rejected"])
        except Exception as exc:
            derived_rejected += 2
            _best_effort_event(writer, "ERROR", "DEPTH_DERIVATION_FAILED",
                               "Raw D5 snapshot stored but research-only derivation failed",
                               {"instrument_key": key, "error_kind": type(exc).__name__})
    return stored, rejected, missing, derived_stored, derived_rejected


def _store_order_books(writer: ProspectiveFeatureWriter, quotes: Mapping[str, Mapping],
                       keys: Iterable[str], *, budget_seconds: float = ORDER_BOOK_BUDGET_SECONDS,
                       clock=time.monotonic) -> dict:
    """Store raw D5 depth and derived imbalance / microprice for each INSTRUMENT KEY (not trading symbol) found in `quotes`.
    Empty padding levels are ignored for validation and features; the raw snapshot is stored as received. Missing, malformed,
    crossed, one-sided or unstamped books are counted and written as quality events, never stored half-valid."""
    stored = rejected = missing = derived_stored = derived_rejected = not_attempted = store_failed = 0
    started, keys = clock(), list(keys)
    for position, key in enumerate(keys):
        if clock() - started > budget_seconds:
            not_attempted = len(keys) - position
            _best_effort_event(writer, "WARNING", "ORDER_BOOK_BUDGET_EXHAUSTED",
                               f"Order-book storage stopped after {budget_seconds:.0f}s; {not_attempted} shortlisted symbols not stored",
                               {"not_attempted": not_attempted})
            break
        quote = quotes.get(key)
        try:
            counts = _store_one_order_book(writer, key, quote)
        except TRANSIENT_DB_ERRORS:   # a lost connection costs this instrument only (no replay: no duplicate rows, no write after a lost lease); the next call reopens
            counts = (0, 1, 0, 0, 0)
            store_failed += 1
            _best_effort_event(writer, "ERROR", "DEPTH_STORE_FAILED", "Database connection failed while storing one D5 snapshot; the instrument was not counted as stored", {"instrument_key": key})
        stored += counts[0]
        rejected += counts[1]
        missing += counts[2]
        derived_stored += counts[3]
        derived_rejected += counts[4]
    if missing:
        _best_effort_event(writer, "WARNING", "DEPTH_MISSING", f"{missing} shortlisted quote snapshots had no D5 depth", {"missing": missing})
    return {
        "stored": stored, "rejected": rejected, "missing_depth": missing,
        "derived_stored": derived_stored, "derived_rejected": derived_rejected,
        "not_attempted": not_attempted, "store_failed": store_failed, "seconds": round(clock() - started, 1), "consumed_by_scoring": False,
    }


def store_institutional_flows(writer: ProspectiveFeatureWriter, rows: Iterable[Mapping]) -> dict:
    stored = rejected = 0
    for row in rows:
        result = writer.record(
            instrument_key=f"NSE_EQ|CASH:{row['participant']}",
            definition=INSTITUTIONAL_FLOW,
            value={
                "participant": row["participant"],
                "segment": row["segment"],
                "record": dict(row["value"]),
                "publication_time_semantics": "first_observed_by_collector",
            },
            effective_at=row["provider_effective_at"],
            available_at=row["available_at"],
            observed_at=row["available_at"],
        )
        stored += int(result["stored"])
        rejected += int(not result["stored"])
    return {"stored": stored, "rejected": rejected}


def store_global_cues(writer: ProspectiveFeatureWriter, instruments: Iterable[Mapping],
                      quotes: Mapping[str, Mapping], *, capture_context="INDIA_CLOSE") -> dict:
    stored = rejected = missing = 0
    for instrument in instruments:
        key = str(instrument.get("instrument_key") or "")
        quote = dict(quotes.get(key) or {})
        if not quote:
            missing += 1
            continue
        received = _aware(quote.get("_received_at") or dt.datetime.now(UTC))
        try:
            effective = _aware(quote["timestamp"])
        except (KeyError, TypeError, ValueError):
            rejected += 1
            writer.repository.record_quality_event(
                "prospective_global_cues", "ERROR", "SNAPSHOT_TIMESTAMP_INVALID",
                "Rejected global cue without a timezone-aware provider generation time",
                {"instrument_key": key},
            )
            continue
        result = writer.record(
            instrument_key=key,
            definition=GLOBAL_CUE,
            value={
                "instrument": dict(instrument),
                "quote": {k: v for k, v in quote.items() if k != "_received_at"},
                "declared_latency_seconds": (
                    _latency_seconds(instrument.get("latency"))
                    if instrument.get("latency") else None
                ),
                "snapshot_semantics": "collector_receipt_time",
                "capture_context": str(capture_context),
                "cue_label": str(
                    instrument.get("cue_label") or instrument.get("name") or key
                ),
                "cue_kind": str(instrument.get("cue_kind") or "global_index"),
                "proxy_for": instrument.get("proxy_for"),
                "proxy_disclosure": instrument.get("proxy_disclosure"),
            },
            effective_at=effective,
            available_at=received,
            observed_at=received,
        )
        stored += int(result["stored"])
        rejected += int(not result["stored"])
    if missing:
        writer.repository.record_quality_event(
            "prospective_global_cues", "WARNING", "GLOBAL_QUOTE_MISSING",
            f"{missing} configured global cues had no quote snapshot",
            {"missing": missing},
        )
    return {"stored": stored, "rejected": rejected, "missing_quotes": missing}


def collect_company_profiles(repository, client, token: str, *, limit=25) -> dict:
    writer = ProspectiveFeatureWriter(repository)
    candidates = repository.enrichment_candidates(
        "company_profile", limit=limit, refresh_days=30,
    )
    stored = failed = 0
    for candidate in candidates:
        isin = candidate["isin"]
        try:
            payload = _request_json(
                client,
                f"{UPSTOX_API}/v2/fundamentals/{urllib.parse.quote(isin, safe='')}/profile",
                token=token,
            )
            received = dt.datetime.now(UTC)
            result = writer.record(
                instrument_key=candidate["instrument_key"],
                definition=COMPANY_PROFILE,
                value={"isin": isin, "profile": dict(payload.get("data") or {})},
                effective_at=received, available_at=received, observed_at=received,
            )
            if not result["stored"]:
                raise ValueError("company profile failed feature quality")
            repository.mark_enrichment_checked(isin, "company_profile", "ok")
            stored += 1
        except PermissionError:
            raise
        except Exception as exc:
            repository.mark_enrichment_checked(isin, "company_profile", type(exc).__name__)
            failed += 1
        time.sleep(0.15)
    if failed:
        repository.record_quality_event(
            "prospective_company_profile", "WARNING", "PROFILE_COLLECTION_PARTIAL",
            f"{failed} company profile observations failed",
            {"checked": len(candidates), "stored": stored, "failed": failed},
        )
    return {"checked": len(candidates), "stored": stored, "failed": failed}

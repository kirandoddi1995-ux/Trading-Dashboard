"""Headless scheduled evidence collector for GitHub Actions.

It deliberately collects read-only market and mutual-fund evidence.  It never
places orders and never prints credentials.  Every run is recorded in the
durable repository, including partial coverage and failures.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import socket
import threading
import time
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import mf_research as mfr
from observability import configure_runtime_observability, get_registry
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from amfi_ingestion import (
    canonical_scheme_name,
    current_ranking_records,
    download_amfi_open_nav,
    download_amfi_ter,
    load_amfi_open_nav,
)
from prediction_validation import TARGET_VERSION
from option_surface_collection import collect_option_features
from regime_collection import collect_regime
from production_repository import ProductionRepository
from decision_evidence import DecisionEvidenceSpine
from equity_stage2_collector import run_shadow_stage2
from equity_stage2_maturation import (
    NOT_LABELLED, PRODUCTION_FINAL, DuplicateDecision, LeaseLost, ProviderRejected, _guard, label_production_decision,
    mature_shadow_passes,
    production_decision, production_payload, save_dispositions,
)
from nifty_session_calendar import cash_session
from scanner_funnel import stage1_prefilter
from prospective_collection import (
    CORPORATE_ACTIONS,
    LicenseAcknowledgementRequired,
    ProspectiveFeatureWriter,
    collect_company_profiles,
    fetch_full_quotes,
    fetch_global_instruments,
    fetch_global_quotes,
    fetch_institutional_flows,
    require_licence_acknowledgement,
    store_global_cues,
    store_institutional_flows,
    store_order_books,
)


IST = ZoneInfo("Asia/Kolkata")
UPSTOX_API = "https://api.upstox.com"
NSE_INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
NIFTY_KEY = "NSE_INDEX|Nifty 50"
MINIMUM_UNIVERSE = 1000
QUOTE_BATCH_SIZE = 200
SCHEDULED_STAGE1_VERSION = "equity-stage1-scheduled-v1"


def is_nse_scan_window(now=None) -> bool:
    """Conservative normal-session window (weekday clock only).

    Holidays are handled after this by `_market_status_or_holiday_skip`.
    """
    current = now or dt.datetime.now(IST)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("scan clock must be timezone-aware")
    current = current.astimezone(IST)
    return current.weekday() < 5 and dt.time(9, 30) <= current.time() <= dt.time(15, 15)


def session_elapsed_fraction(now=None) -> float | None:
    current = (now or dt.datetime.now(IST)).astimezone(IST)
    market_open = current.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = current.replace(hour=15, minute=30, second=0, microsecond=0)
    if not market_open <= current <= market_close:
        return None
    return max(0.01, min(1.0, (current - market_open).total_seconds() /
                              (market_close - market_open).total_seconds()))


def is_us_close_capture_window(now=None) -> bool:
    """Window after both daylight and standard-time US cash closes, in IST."""
    current = now or dt.datetime.now(IST)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("global-cue clock must be timezone-aware")
    current = current.astimezone(IST)
    return current.weekday() in {1, 2, 3, 4, 5} and dt.time(3, 0) <= current.time() <= dt.time(5, 0)


# Scheduled Stage-1 scanner rows point to the DECISION_BATCH_EVALUATED ledger event
# (aggregate "scan:<scan_run_id>") for their inputs_used and shadow action.
SCANNER_FEATURES_RETENTION = "ledger_v1"


def _runtime_hashes() -> tuple[str, str, str]:
    root = Path(__file__).resolve().parent
    code = hashlib.sha256()
    for name in ("scheduled_collector.py", "scanner_funnel.py", "decision_evidence.py"):
        code.update(name.encode())
        code.update((root / name).read_bytes())
    config = hashlib.sha256(json.dumps({
        "stage1_top_n": int(os.environ.get("SCHEDULED_STAGE1_TOP_N", "150")),
        "quote_coverage_minimum": 0.90,
        "scan_window_ist": "09:30-15:15",
        "shadow_only": True,
    }, sort_keys=True).encode()).hexdigest()
    policy_path = root / "resilience_policy.json"
    policy = hashlib.sha256(policy_path.read_bytes()).hexdigest() if policy_path.exists() else "unavailable"
    return code.hexdigest(), config, policy


def _best_bid_ask(quote: dict) -> tuple[float | None, float | None]:
    depth = quote.get("market_depth") or quote.get("depth") or {}
    buys = depth.get("buy") or depth.get("bids") or []
    sells = depth.get("sell") or depth.get("asks") or []
    def price(rows):
        if not rows:
            return None
        row = rows[0]
        value = row.get("price") if isinstance(row, dict) else None
        try:
            parsed = float(value)
            return parsed if parsed > 0 else None
        except (TypeError, ValueError):
            return None
    return price(buys), price(sells)


def _quote_snapshot_age(quote: dict, received_at: dt.datetime) -> float | None:
    value = quote.get("timestamp")
    try:
        if isinstance(value, (int, float)) or str(value).strip().isdigit():
            number = float(value)
            if number > 10_000_000_000:
                number /= 1000.0
            generated = dt.datetime.fromtimestamp(number, dt.timezone.utc)
        else:
            generated = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if generated.tzinfo is None or generated.utcoffset() is None:
                return None
            generated = generated.astimezone(dt.timezone.utc)
        return (received_at.astimezone(dt.timezone.utc) - generated).total_seconds()
    except (TypeError, ValueError, OSError):
        return None


def fetch_nse_exchange_status(client, token: str, *, now=None) -> dict:
    response = client.get(
        f"{UPSTOX_API}/v2/market/status/NSE",
        headers=auth_headers(token), timeout=(5, 15),
    )
    if response.status_code in {401, 403}:
        raise PermissionError("Upstox rejected the Analytics Token")
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not data.get("status") or data.get("last_updated") is None:
        raise ValueError("Upstox exchange-status schema changed")
    updated = dt.datetime.fromtimestamp(float(data["last_updated"]) / 1000.0, dt.timezone.utc)
    received = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    age = (received - updated).total_seconds()
    # Upstox's last_updated is the time the exchange *status changed* (for
    # example, NORMAL_OPEN at the opening transition), not a heartbeat that is
    # refreshed on every request.  It therefore becomes hours old during a
    # perfectly healthy session.  Require the transition to belong to today's
    # IST session instead of incorrectly imposing a five-minute heartbeat SLA.
    # Fresh quote timestamps and coverage are validated separately below.
    if age < -30:
        raise RuntimeError(f"NSE exchange status is future-dated ({age:.0f}s)")
    if updated.astimezone(IST).date() != received.astimezone(IST).date():
        raise RuntimeError(
            "NSE exchange status was not updated for the current IST trading date "
            f"({age:.0f}s old)"
        )
    if str(data["status"]).upper() != "NORMAL_OPEN":
        raise RuntimeError(f"NSE is not in NORMAL_OPEN state ({data['status']})")
    return {
        "exchange": "NSE", "status": "NORMAL_OPEN",
        "last_updated": updated.isoformat(), "age_seconds": age,
    }


def nse_calendar_day(day: dt.date) -> dict:
    """The reviewed NSE cash calendar's verdict for `day` (nifty_session_calendar).

    kind: REGULAR, CLOSED (weekend or listed holiday), SPECIAL (announced special
    session) or UNREVIEWED (year not in the calendar yet - never read as open or closed).
    """
    try:
        return {"date": day.isoformat(), **cash_session(day)}
    except ValueError as exc:
        return {"date": day.isoformat(), "kind": "UNREVIEWED", "windows": [], "source": None,
                "error": str(exc)}


def _market_status_or_holiday_skip(repo, client, token: str, current: dt.datetime):
    """Live NSE status for a scan, or a SKIPPED result on a confirmed holiday.

    pg_cron dispatches scans Monday-Friday, including NSE holidays, where the live
    status is stale or closed and `fetch_nse_exchange_status` fails closed. Skip
    only when two sources agree: the reviewed calendar says CLOSED and the live
    status does not show today's NORMAL_OPEN. If the exchange is open after all,
    scan and record the calendar mismatch. Any other day keeps the fail-closed
    check (an unscheduled closure or a stale feed stays a visible failure).
    Returns (market_status, None) to scan, or (None, skip_result).
    """
    calendar = nse_calendar_day(current.date())
    if calendar["kind"] != "CLOSED":
        try:
            return fetch_nse_exchange_status(client, token), None
        except RuntimeError as exc:
            if calendar["kind"] == "UNREVIEWED":
                raise RuntimeError(
                    f"{exc}; the NSE holiday calendar for {current.year} is not reviewed yet "
                    "(add it to nifty_session_calendar.ANNUAL so holidays skip)"
                ) from exc
            raise
    try:
        market_status = fetch_nse_exchange_status(client, token)
    except Exception as exc:
        return None, {
            "status": "SKIPPED", "reason": "NSE holiday (reviewed calendar)",
            "calendar": calendar,
            "exchange_check": f"{type(exc).__name__}: {str(exc)[:200]}",
        }
    repo.record_quality_event(
        "scheduled_scan", "WARNING", "CALENDAR_CLOSED_BUT_EXCHANGE_OPEN",
        f"Reviewed calendar lists {calendar['date']} as closed but NSE reports NORMAL_OPEN; "
        "scanning. Review nifty_session_calendar.",
        {"calendar": calendar, "market_status": market_status},
    )
    return market_status, None


def _scheduled_stage1(repo, client, token: str, run_id: str, *, now=None, lease=None) -> dict:
    """One scheduled scan: PIT universe, quotes, Stage-1 funnel and evidence, then the shadow steps.

    Order: Stage-1 batch and rows, order books, shadow Stage-2 (SCHEDULED_STAGE2_SHADOW), shadow
    maturation (SCHEDULED_STAGE2_MATURATION). Both shadow steps return summaries and raise only
    LeaseLost, so Stage-1 evidence stays the run's result. Never places orders.
    """
    current = now or dt.datetime.now(IST)
    if not is_nse_scan_window(current):
        return {"status": "SKIPPED", "reason": "Outside conservative NSE scan window"}
    market_status, holiday_skip = _market_status_or_holiday_skip(repo, client, token, current)
    if holiday_skip is not None:
        return holiday_skip
    universe = fetch_nse_universe(client)
    universe_result = repo.archive_universe(universe, current.date())
    if not universe_result["complete"]:
        raise RuntimeError("PIT universe snapshot is incomplete")
    keys = [row["instrument_key"] for row in universe]
    quote_map = fetch_full_quotes(client, token, keys)
    received_times = []
    for quote in quote_map.values():
        try:
            received = dt.datetime.fromisoformat(str(quote.get("_received_at")).replace("Z", "+00:00"))
            if received.tzinfo is not None and received.utcoffset() is not None:
                received_times.append(received.astimezone(dt.timezone.utc))
        except (TypeError, ValueError):
            continue
    observed_at = max(received_times or [dt.datetime.now(dt.timezone.utc)])
    quote_count = repo.archive_quotes(
        quote_map.values(), observed_at=observed_at, source="Upstox Full Market Quote V3",
    )
    quote_ages = {key: _quote_snapshot_age(quote, observed_at)
                  for key, quote in quote_map.items()}
    fresh_quotes = {
        key: quote for key, quote in quote_map.items()
        if quote_ages.get(key) is not None and -30 <= quote_ages[key] <= 120
    }
    coverage = len(fresh_quotes) / len(universe) if universe else 0.0
    if len(fresh_quotes) != len(quote_map):
        repo.record_quality_event(
            "scheduled_stage1", "WARNING", "QUOTE_SNAPSHOT_STALE_OR_UNTIMED",
            f"Rejected {len(quote_map) - len(fresh_quotes)} quote snapshots with invalid age",
            {"received": len(quote_map), "fresh": len(fresh_quotes), "maximum_age_seconds": 120},
        )
    if coverage < 0.90:
        repo.record_quality_event(
            "scheduled_stage1", "ERROR", "QUOTE_COVERAGE_LOW",
            f"Scheduled Stage-1 quote coverage was {coverage:.1%}; minimum is 90%",
            {"universe": len(universe), "quotes": len(quote_map)},
        )
        raise RuntimeError(f"Quote coverage {coverage:.1%} is below 90%")

    instrument_dict = {row["trading_symbol"]: row["instrument_key"] for row in universe}
    tickers = list(instrument_dict)
    average_volumes = repo.prior_average_volumes(keys, as_of_date=current.date(), lookback=20)
    top_n = max(1, int(os.environ.get("SCHEDULED_STAGE1_TOP_N", "150")))
    selected, stats = stage1_prefilter(
        tickers, instrument_dict, fresh_quotes, top_n,
        average_volumes=average_volumes,
        elapsed_fraction=session_elapsed_fraction(current),
        as_of=current,
    )
    evidence = list(stats.pop("_evidence", []))
    records = []
    batch = []
    for item in evidence:
        key = item.get("instrument_key")
        if not key:
            continue
        decision_id = hashlib.sha256(
            f"{run_id}|{key}|{SCHEDULED_STAGE1_VERSION}".encode()
        ).hexdigest()
        quote = dict(fresh_quotes.get(key) or {})
        bid, ask = _best_bid_ask(quote)
        action = "Watch" if item.get("stage1_pass") else "No Trade"
        records.append({
            "observation_id": decision_id,
            "as_of_date": current.date(),
            "observed_at": observed_at,
            "instrument_key": key,
            "trading_symbol": item["trading_symbol"],
            "strategy_version": SCHEDULED_STAGE1_VERSION,
            "universe_snapshot_date": current.date(),
            "stage1_pass": bool(item.get("stage1_pass")),
            "stage2_pass": False,
            "rejection_reason": item.get("rejection_reason") or "Stage-2 was not run by scheduled scanner",
            "score": item.get("score"),
            "features": {**dict(item.get("features") or {}), "scan_run_id": run_id,
                         "shadow_action": action},
        })
        batch.append({
            "decision_id": decision_id,
            "instrument_key": key,
            "instrument": item["trading_symbol"],
            "action": action,
            "stage1_pass": bool(item.get("stage1_pass")),
            "rejection_reason": item.get("rejection_reason"),
            "inputs_used": dict(item.get("features") or {}),
            "quote": {
                "status": "AVAILABLE" if quote else "UNAVAILABLE",
                "source": "Upstox Full Market Quote V3",
                "bid": bid, "ask": ask, "last": quote.get("last_price"),
                "provider_last_trade_time": quote.get("last_trade_time"),
                "provider_snapshot_time": quote.get("timestamp"),
                "quote_age_seconds": quote_ages.get(key),
                "received_at": quote.get("_received_at"),
            },
            "costs": {"status": "NOT_EVALUATED", "reason": "Stage-1 shadow observation only"},
        })
    if len(records) != len(universe):
        raise RuntimeError("Stage-1 evidence did not cover the complete PIT universe")
    code_hash, config_hash, policy_hash = _runtime_hashes()
    universe_evidence = {
        "status": "VERIFIED",
        "snapshot_id": universe_result["snapshot_id"],
        "payload_hash": universe_result["payload_hash"],
        "source": universe_result["source"],
        "observed_at": universe_result["observed_at"],
        "effective_at": dt.datetime.combine(
            current.date(), dt.time.min, tzinfo=IST,
        ).astimezone(dt.timezone.utc).isoformat(),
    }
    decision_batch = DecisionEvidenceSpine(
        repo.append_evidence_event, repo,
    ).capture_candidate_batch(
        scan_run_id=run_id,
        observed_at=observed_at,
        strategy_id=SCHEDULED_STAGE1_VERSION,
        target_version=TARGET_VERSION,
        horizon_sessions=15,
        candidates=batch,
        universe=universe_evidence,
        code_version="v22.1-PROSPECTIVE-COLLECTION",
        code_hash=code_hash,
        config_hash=config_hash,
        policy_hash=policy_hash,
    )
    # The immutable batch above now holds every candidate's inputs and action
    # (decision_id = observation_id), so scanner rows keep their typed columns plus
    # the run id that finds that batch. Rows the batch rejected for data quality
    # keep their full features. Writing the batch first means a failed write can
    # never leave a scanner row whose features exist nowhere.
    in_ledger = {
        row["decision_id"] for row in decision_batch["record"]["candidates"]
        if "data_quality" not in row
    }
    for record in records:
        if record["observation_id"] in in_ledger:
            record["features"] = {"scan_run_id": run_id, "retention": SCANNER_FEATURES_RETENTION}
    stored = repo.upsert_scanner_observations(records)
    quality_failures = list(decision_batch.get("quality_failures") or [])
    if quality_failures:
        try:
            repo.record_quality_event(
                "scheduled_stage1", "WARNING", "CANDIDATE_DATA_QUALITY_REJECTED",
                f"Rejected {len(quality_failures)} candidate(s) with invalid evidence values",
                {"scan_run_id": run_id, "failures": quality_failures},
            )
        except Exception as exc:
            # The immutable decision batch already contains the quality record;
            # failure of this secondary index must not discard the whole batch.
            print(json.dumps({
                "warning": "Candidate quality-event index write failed",
                "error_type": type(exc).__name__,
            }))
    shadow = {"status": "DISABLED", "reason": "Licence acknowledgement not configured"}
    try:
        require_licence_acknowledgement()
        # quotes are keyed by instrument key; `selected` holds trading symbols (looking them up directly found no depth for 3 months)
        shadow = store_order_books(ProspectiveFeatureWriter(repo), fresh_quotes,
                                   [instrument_dict[ticker] for ticker in selected if instrument_dict.get(ticker)])
        shadow["status"] = "PARTIAL" if shadow.get("not_attempted") or shadow.get("store_failed") else "SUCCESS"   # a budget stop or a lost connection is not a clean run
    except LicenseAcknowledgementRequired as exc:
        repo.record_quality_event(
            "prospective_features", "WARNING", "LICENSE_ACK_REQUIRED", str(exc),
        )
    except Exception as exc:  # secondary research rows: the committed Stage-1 batch must not turn into a FAILED scan
        shadow = {"status": "FAILED", "error_type": type(exc).__name__}
        repo.record_quality_event(
            "prospective_order_book", "ERROR", "ORDER_BOOK_STAGE_FAILED", f"Order-book storage failed: {type(exc).__name__}", {},
        )
    # Shadow Stage-2 (off unless SCHEDULED_STAGE2_SHADOW is on) runs only after all
    # Stage-1 evidence above is committed, writes its own batch and rows, and
    # returns a summary instead of raising (except when the lease is lost).
    stage2_shadow = run_shadow_stage2(
        repo, client, token, run_id,
        shortlist=[(ticker, instrument_dict[ticker]) for ticker in selected
                   if instrument_dict.get(ticker)],
        quotes=fresh_quotes,
        quote_evidence={row["instrument_key"]: row["quote"] for row in batch},
        universe=universe_evidence, now=current, observed_at=observed_at,
        market_open=str(market_status.get("status", "")).upper() == "NORMAL_OPEN",
        stage1_top_n=top_n, check_lease=(lease.assert_valid if lease is not None else None),
    )
    # Shadow maturation (off unless SCHEDULED_STAGE2_MATURATION is on) labels earlier shadow
    # passes whose 15-session horizon has completed; contained like the step above.
    stage2_maturation = mature_shadow_passes(
        repo, client, token, today=current.astimezone(IST).date(),
        fetch_daily=fetch_daily_history, fetch_minutes=fetch_historical_minutes,
        check_lease=(lease.assert_valid if lease is not None else None),
    )
    return {
        "status": "SUCCESS", "universe": universe_result, "quotes": quote_count,
        "quote_coverage": coverage, "scanner_observations": stored,
        "shortlisted": len(selected), "funnel": stats, "market_status": market_status,
        "order_book_shadow": shadow, "stage2_shadow": stage2_shadow,
        "stage2_maturation": stage2_maturation,
    }


def _scan_regime_label(repo, client, token) -> dict:
    """Store the market regime label from the last completed session with each scan (the close run, which used to do it, is off).

    Cheap (two history fetches, one small row) and point in time: available_at is receipt time. Two scans a day add two rows for
    the same session; readers take the earliest. A failure here is a named quality event and never fails the scan.
    """
    try:
        require_licence_acknowledgement()
        return collect_regime(repo, ProspectiveFeatureWriter(repo), client, token, fetch_daily_history)
    except LicenseAcknowledgementRequired:
        return {"status": "DISABLED", "stored": 0}
    except Exception as exc:  # contained: a research label must not fail the scan
        try:
            repo.record_quality_event(
                "prospective_regime", "ERROR", "REGIME_STAGE_FAILED",
                f"Regime label stage failed: {type(exc).__name__}", {},
            )
        except Exception:  # the event sink may be the very thing that failed; the committed scan still stands
            pass
        return {"status": "FAILED", "stored": 0}


def _scan_option_features(repo, client, token, *, now=None) -> dict:
    """Store NIFTY expected-move and OI-buildup research features during market hours (one chain, three small rows).

    Outside the scan window the chain has no live quotes, so it is skipped. A failure is a named quality event and never fails the scan.
    """
    if not is_nse_scan_window(now):
        return {"status": "OUTSIDE_WINDOW", "stored": 0}

    def fetch_json(path, params):
        """GET a provider path and return its data payload (raises on HTTP errors)."""
        response = client.get(f"{UPSTOX_API}{path}", params=params, headers=auth_headers(token), timeout=(5, 20))
        if response.status_code in {401, 403}:
            raise PermissionError("Upstox rejected the Analytics Token")
        response.raise_for_status()
        return response.json().get("data") or []

    try:
        require_licence_acknowledgement()
        return collect_option_features(repo, ProspectiveFeatureWriter(repo), fetch_json, client, token, fetch_daily_history)
    except LicenseAcknowledgementRequired:
        return {"status": "DISABLED", "stored": 0}
    except Exception as exc:  # contained: a research feature must not fail the scan
        try:
            repo.record_quality_event(
                "prospective_option_surface", "ERROR", "OPTION_STAGE_FAILED",
                f"Option feature stage failed: {type(exc).__name__}", {},
            )
        except Exception:  # the event sink may be the very thing that failed; the committed scan still stands
            pass
        return {"status": "FAILED", "stored": 0}


def _post_close_shadow(repo, client, token: str) -> dict:
    """Post-close shadow stages (flows, global cues, regime label, company profiles); one failing stage never stops the others."""
    try:
        require_licence_acknowledgement()
    except LicenseAcknowledgementRequired as exc:
        repo.record_quality_event(
            "prospective_features", "WARNING", "LICENSE_ACK_REQUIRED", str(exc),
        )
        return {"status": "DISABLED", "reason": str(exc)}
    writer = ProspectiveFeatureWriter(repo)
    try:
        flow_rows = fetch_institutional_flows(client, token)
        flows = store_institutional_flows(writer, flow_rows)
        repo.record_quality_event(
            "prospective_institutional_flows", "WARNING",
            "PROVIDER_PUBLICATION_TIME_UNAVAILABLE",
            "Upstox exposes record time but not a separate official release time; first collector receipt is preserved as availability",
            {"records": len(flow_rows), "availability_semantics": "first_observed_by_collector"},
        )
        if not flow_rows:
            repo.record_quality_event(
                "prospective_institutional_flows", "ERROR", "FLOW_DATA_MISSING",
                "No current-date FII/DII records were available after close",
            )
            flows["missing"] = 2
        flows["status"] = "PARTIAL" if (
            flows.get("rejected", 0) or flows.get("missing", 0)
        ) else "SUCCESS"
    except Exception as exc:
        repo.record_quality_event(
            "prospective_institutional_flows", "ERROR", "FLOW_COLLECTION_FAILED",
            f"Institutional-flow collection failed: {type(exc).__name__}",
        )
        flows = {
            "status": "FAILED", "stored": 0, "rejected": 0, "missing": 2,
            "error_kind": type(exc).__name__,
        }

    try:
        global_cues = _global_cue_shadow(
            repo, client, token, writer=writer, capture_context="INDIA_CLOSE",
        )
    except Exception as exc:
        repo.record_quality_event(
            "prospective_global_cues", "ERROR", "GLOBAL_CUE_STAGE_FAILED",
            f"Global-cue collection failed: {type(exc).__name__}",
        )
        global_cues = {
            "status": "FAILED", "stored": 0, "rejected": 0,
            "missing_quotes": 0, "error_kind": type(exc).__name__,
        }

    try:
        regime = collect_regime(repo, writer, client, token, fetch_daily_history)
    except Exception as exc:
        repo.record_quality_event(
            "prospective_regime", "ERROR", "REGIME_STAGE_FAILED",
            f"Market-regime stage failed: {type(exc).__name__}",
        )
        regime = {"status": "FAILED", "stored": 0, "error_kind": type(exc).__name__}

    try:
        profiles = collect_company_profiles(
            repo, client, token,
            limit=max(1, int(os.environ.get("PROFILE_COLLECTION_LIMIT", "25"))),
        )
        profiles["status"] = "PARTIAL" if profiles.get("failed", 0) else "SUCCESS"
    except Exception as exc:
        repo.record_quality_event(
            "prospective_company_profile", "ERROR", "PROFILE_STAGE_FAILED",
            f"Company-profile collection failed: {type(exc).__name__}",
        )
        profiles = {
            "status": "FAILED", "checked": 0, "stored": 0, "failed": 1,
            "error_kind": type(exc).__name__,
        }
    failures = (
        flows.get("rejected", 0) + flows.get("missing", 0)
        + global_cues.get("rejected", 0) + global_cues.get("missing_quotes", 0)
        + profiles.get("failed", 0) + int(regime.get("status") != "SUCCESS")
    )
    stage_failed = any(
        stage.get("status") == "FAILED"
        for stage in (flows, global_cues, profiles)
    )
    return {
        "status": "PARTIAL" if failures or stage_failed else "SUCCESS",
        "institutional_flows": flows, "global_cues": global_cues,
        "company_profiles": profiles, "market_regime": regime, "failures": failures,
    }


def _global_cue_shadow(repo, client, token: str, *, writer=None,
                       capture_context="US_CLOSE_WINDOW", now=None) -> dict:
    if capture_context == "US_CLOSE_WINDOW" and not is_us_close_capture_window(now):
        return {"status": "SKIPPED", "reason": "Outside the after-US-close capture window"}
    try:
        require_licence_acknowledgement()
    except LicenseAcknowledgementRequired as exc:
        repo.record_quality_event(
            "prospective_features", "WARNING", "LICENSE_ACK_REQUIRED", str(exc),
        )
        return {"status": "DISABLED", "reason": str(exc)}
    writer = writer or ProspectiveFeatureWriter(repo)
    instruments = fetch_global_instruments(client)
    known_excluded_gaps = list(getattr(instruments, "known_excluded_gaps", []))
    resolution_failures = list(getattr(instruments, "resolution_failures", []))
    for gap in known_excluded_gaps:
        repo.record_quality_event(
            "prospective_global_cues", "WARNING", "GLOBAL_CUE_PROXY_EXCLUDED",
            "A domestic proxy cue was excluded because no current contract was available",
            gap,
        )
    for failure in resolution_failures:
        repo.record_quality_event(
            "prospective_global_cues", "ERROR", "GLOBAL_CUE_PROXY_RESOLUTION_FAILED",
            "A domestic proxy instrument master could not be resolved",
            failure,
        )
    quote_result = fetch_global_quotes(
        client, token, [row["instrument_key"] for row in instruments],
    )
    global_quotes = quote_result["quotes"]
    for failure in quote_result["failures"]:
        status = failure.get("http_status")
        suffix = f" (HTTP {status})" if status is not None else ""
        repo.record_quality_event(
            "prospective_global_cues", "ERROR", "GLOBAL_QUOTE_FETCH_FAILED",
            f"Global quote collection failed for one configured instrument{suffix}",
            failure,
        )
    result = store_global_cues(
        writer, instruments, global_quotes, capture_context=capture_context,
    )
    result["fetch_failures"] = quote_result["failures"]
    result["known_excluded_gaps"] = known_excluded_gaps
    result["resolution_failures"] = resolution_failures
    if quote_result["requested"] and not global_quotes:
        result["status"] = "FAILED"
    elif (
        result.get("rejected", 0)
        or result.get("missing_quotes", 0)
        or resolution_failures
    ):
        result["status"] = "PARTIAL"
    else:
        result["status"] = "SUCCESS"
    result["capture_context"] = capture_context
    return result


class CollectorLease:
    """Distributed collector lease with fencing and background renewal."""

    def __init__(self, repo, *, ttl_seconds=180):
        self.repo = repo
        self.ttl_seconds = max(int(ttl_seconds), 30)
        self.owner_id = f"{socket.gethostname()}:{os.getpid()}:{os.urandom(6).hex()}"
        self.lease_name = "scheduled-evidence-collector"
        self.token = None
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = None

    def __enter__(self):
        lease = self.repo.acquire_collector_lease(
            self.lease_name, self.owner_id, ttl_seconds=self.ttl_seconds,
        )
        if not lease:
            raise RuntimeError("Another scheduled evidence collector owns the active lease")
        self.token = int(lease["fencing_token"])
        self._thread = threading.Thread(target=self._renew_loop, daemon=True)
        self._thread.start()
        return self

    def _renew_loop(self):
        while not self._stop.wait(max(self.ttl_seconds / 3, 10)):
            try:
                renewed = self.repo.renew_collector_lease(
                    self.lease_name, self.owner_id, self.token,
                    ttl_seconds=self.ttl_seconds,
                )
            except Exception:
                renewed = False
            if not renewed:
                self._lost.set()
                return

    def assert_valid(self):
        if self._lost.is_set():
            raise RuntimeError("Collector lease was lost; fenced worker stopped")

    def __exit__(self, *_):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self.token is not None:
            try:
                self.repo.release_collector_lease(self.lease_name, self.owner_id, self.token)
            except Exception:
                pass


def session() -> requests.Session:
    retry = Retry(
        total=4, connect=3, read=3, status=4, backoff_factor=0.8,
        status_forcelist=(408, 425, 429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}), respect_retry_after_header=True,
    )
    client = requests.Session()
    client.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10))
    client.headers.update({"Accept": "application/json", "User-Agent": "QuantTerminalCollector/19.0"})
    return client


def analytics_token() -> str:
    token = str(os.environ.get("UPSTOX_ANALYTICS_TOKEN") or os.environ.get("UPSTOX_TOKEN") or "").strip()
    if not token:
        raise RuntimeError("UPSTOX_ANALYTICS_TOKEN is not configured")
    return token


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def fetch_nse_universe(client: requests.Session) -> list[dict]:
    response = client.get(NSE_INSTRUMENTS, timeout=(5, 30))
    response.raise_for_status()
    payload = response.content
    if len(payload) > 80_000_000:
        raise ValueError("NSE instrument payload exceeded the safety limit")
    if payload[:2] == b"\x1f\x8b":
        payload = gzip.decompress(payload)
    records = json.loads(payload.decode("utf-8"))
    eligible = []
    for item in records:
        segment = str(item.get("segment") or item.get("exchange") or "").strip().upper()
        instrument_type = str(item.get("instrument_type") or "").strip().upper()
        series = str(item.get("series") or "EQ").strip().upper()
        symbol = str(item.get("trading_symbol") or item.get("tradingsymbol") or "").strip().upper()
        if segment != "NSE_EQ" or instrument_type not in {"EQ", "EQUITY"} or series != "EQ":
            continue
        if not symbol or symbol[0].isdigit() or not item.get("instrument_key"):
            continue
        normalized = dict(item)
        normalized.update(trading_symbol=symbol, exchange="NSE", segment="NSE_EQ")
        eligible.append(normalized)
    if len(eligible) < MINIMUM_UNIVERSE:
        raise ValueError(f"Only {len(eligible)} eligible NSE equities were loaded")
    return eligible


def fetch_quotes(client: requests.Session, token: str, keys: list[str]) -> list[dict]:
    requested = set(keys)
    by_key = {}
    for start in range(0, len(keys), QUOTE_BATCH_SIZE):
        chunk = keys[start:start + QUOTE_BATCH_SIZE]
        response = client.get(
            f"{UPSTOX_API}/v3/market-quote/ohlc",
            params={"instrument_key": ",".join(chunk), "interval": "1d"},
            headers=auth_headers(token), timeout=(5, 20),
        )
        if response.status_code in {401, 403}:
            raise PermissionError("Upstox rejected the Analytics Token")
        response.raise_for_status()
        data = response.json().get("data") or {}
        for response_key, item in data.items():
            if not isinstance(item, dict):
                continue
            record = dict(item)
            instrument_key = str(item.get("instrument_token") or response_key)
            if instrument_key not in requested:
                continue
            record["instrument_key"] = instrument_key
            by_key[instrument_key] = record
        # Deliberately stay below burst limits even if provider limits change.
        if start + QUOTE_BATCH_SIZE < len(keys):
            time.sleep(0.20)
    return [by_key[key] for key in keys if key in by_key]


def fetch_daily_history(client: requests.Session, token: str, instrument_key: str,
                        from_date, to_date=None) -> pd.DataFrame:
    to_date = to_date or dt.datetime.now(IST).date()
    encoded = urllib.parse.quote(str(instrument_key), safe="")
    url = f"{UPSTOX_API}/v3/historical-candle/{encoded}/days/1/{to_date}/{from_date}"
    response = client.get(url, headers=auth_headers(token), timeout=(5, 25))
    if response.status_code in {401, 403}:
        raise PermissionError("Upstox rejected the Analytics Token")
    response.raise_for_status()
    candles = (response.json().get("data") or {}).get("candles") or []
    rows = []
    for candle in candles:
        if len(candle) < 6:
            continue
        rows.append({
            "Date": pd.to_datetime(candle[0], errors="coerce"), "Open": candle[1], "High": candle[2],
            "Low": candle[3], "Close": candle[4], "Volume": candle[5],
            "OI": candle[6] if len(candle) > 6 else 0,
        })
    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows).dropna(subset=["Date"]).set_index("Date").sort_index()
    frame.index = frame.index.tz_localize(None) if frame.index.tz is None else frame.index.tz_convert(IST).tz_localize(None)
    return frame[~frame.index.duplicated(keep="last")]


def fetch_historical_minutes(client: requests.Session, token: str, instrument_key: str,
                             from_date, to_date=None) -> pd.DataFrame:
    """Fetch exact one-minute evidence (Upstox V3, available from Jan-2022)."""
    from_date = pd.Timestamp(from_date).date()
    to_date = pd.Timestamp(to_date or dt.datetime.now(IST).date()).date()
    encoded = urllib.parse.quote(str(instrument_key), safe="")
    rows = []
    chunk_start = from_date
    while chunk_start <= to_date:
        chunk_end = min(chunk_start + dt.timedelta(days=29), to_date)
        url = f"{UPSTOX_API}/v3/historical-candle/{encoded}/minutes/1/{chunk_end}/{chunk_start}"
        response = client.get(url, headers=auth_headers(token), timeout=(5, 40))
        if response.status_code in {401, 403}:
            raise PermissionError("Upstox rejected the Analytics Token")
        response.raise_for_status()
        candles = (response.json().get("data") or {}).get("candles") or []
        for candle in candles:
            if len(candle) < 6:
                continue
            rows.append({
                "Date": pd.to_datetime(candle[0], errors="coerce"), "Open": candle[1], "High": candle[2],
                "Low": candle[3], "Close": candle[4], "Volume": candle[5],
            })
        chunk_start = chunk_end + dt.timedelta(days=1)
    if not rows:
        return pd.DataFrame()
    frame = pd.DataFrame(rows).dropna(subset=["Date"]).set_index("Date").sort_index()
    frame.index = frame.index.tz_localize(IST).tz_localize(None) if frame.index.tz is None else frame.index.tz_convert(IST).tz_localize(None)
    return frame[~frame.index.duplicated(keep="last")]


PRODUCTION_LABEL_LIMIT = 40     # decisions attempted (fetched) per close run; ~4 Upstox requests for 15 sessions
PRODUCTION_PENDING_SCAN = 400   # pending rows read per run, never-tried first (deferred ones cost no request)
PRODUCTION_RETRY_DAYS = 60      # retried for this long after the estimated exit day, then no longer selected
PRODUCTION_BUDGET_SECONDS = 300.0


def _production_disposition(observation_id: str, notes: dict, stored: bool, failure: dict | None) -> tuple:
    """(observation_id, TARGET_VERSION, disposition, detail): labelled, else the first reason counted."""
    if stored:
        name = "labelled"
    elif failure is not None:
        name = "failed"
    else:
        name = next((reason for reason in (*NOT_LABELLED, "no_entry_window", "no_history", "duplicate_decision") if notes.get(reason)),
                    "unlabelled")
    messages = [f"{item.get('error_kind')}: {item.get('message')}".replace("\x00", "")[:200]
                for item in ([failure] if failure else []) + notes.get("basis_problems", [])][:3]
    counts = {key: value for key, value in notes.items() if key != "basis_problems"}
    detail = {"counts": counts, **({"messages": messages} if messages else {})}
    return (observation_id, TARGET_VERSION, name, json.dumps(detail, sort_keys=True))


def _store_production_label(repo, outcome_spine, decision: dict, label: dict, daily: pd.DataFrame, guard,
                            *, save: bool = True) -> None:
    """Save the label (unless already stored), then its OUTCOME_MATURED event with the horizon proof
    (the stock's sessions after the decision day, up to the label's last session)."""
    sessions = daily.loc[(daily.index.normalize() > pd.Timestamp(decision["as_of_date"]))
                         & (daily.index.normalize() <= pd.Timestamp(label["label_end_date"]))]
    session_closes, source_ids = [], []
    for session_at, session_row in sessions.iterrows():
        session_date = pd.Timestamp(session_at).date()
        session_closes.append(dt.datetime.combine(session_date, dt.time(15, 30), tzinfo=IST).astimezone(dt.timezone.utc))
        source_ids.append(hashlib.sha256(json.dumps({
            "instrument_key": decision["instrument_key"],
            "session_date": session_date.isoformat(),
            "ohlcv": {
                name: (None if pd.isna(session_row.get(name)) else float(session_row.get(name)))
                for name in ("Open", "High", "Low", "Close", "Volume")
            },
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
    guard()
    # The label first: it is idempotent (an equal row is accepted), so a failed outcome event leaves
    # the decision pending and the next run completes it; the reverse order would lose the label.
    if save:
        repo.save_prediction_target(decision["observation_id"], label)
    outcome_spine.outcome(
        decision_id=decision["observation_id"],
        outcome=str(label["outcome"]).upper(),
        outcome_at=pd.Timestamp(label["exit_timestamp"]).tz_localize(IST).to_pydatetime(),
        actual_forward_return=label["net_return"],
        completed_session_closes=session_closes,
        source_observation_ids=source_ids,
        actual_costs={
            "round_trip_bps": label["cost_bps"], "entry_quality": label["entry_quality"],
            "gross_return": label["gross_return"], "net_return": label["net_return"],
        },
    )


def _recover_stored_label(repo, outcome_spine, decision: dict, stored: Mapping, *, client, token: str,
                          fetch_daily, guard) -> None:
    """OUTCOME_MATURED for a label saved by an earlier run whose event failed; never re-labels.

    Re-labelling could now disagree (a corporate action since, a revised bar) and strand the stored
    row. The exit minute is not stored, so the event's outcome time is that session's close: never
    earlier than the real exit. One daily request gives the horizon proof.
    """
    label = {key: stored[key] for key in ("label_end_date", "outcome", "net_return", "gross_return",
                                          "cost_bps", "entry_quality")}
    label["exit_timestamp"] = f"{stored['outcome_date']}T15:30:00"
    daily = fetch_daily(client, token, decision["instrument_key"],
                        decision["as_of_date"] + dt.timedelta(days=1), pd.Timestamp(stored["label_end_date"]).date())
    _store_production_label(repo, outcome_spine, decision, label, daily, guard, save=False)


def update_matured_targets(repo: ProductionRepository, client: requests.Session, token: str,
                           *, limit=PRODUCTION_LABEL_LIMIT, today: dt.date | None = None,
                           fetch_daily=None, fetch_minutes=None, fetch_actions=None,
                           check_lease=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Close-mode maturation of app decisions: the shared label (TARGET_VERSION) and its OUTCOME_MATURED event.

    Each pending decision (a passed app decision stamped TARGET_VERSION, no outcome yet, at most
    PRODUCTION_RETRY_DAYS old, no final disposition) is labelled by
    `equity_stage2_maturation.label_production_decision`: the app's own trade plan on one-minute
    bars against NIFTY over the same minutes, with the corporate-action and price-basis guards. A
    decision whose horizon has not completed is deferred without any request. At most `limit`
    decisions are fetched and labelled per run, within PRODUCTION_BUDGET_SECONDS; the lease is
    checked before every decision and every write. Why a decision has no label is counted in
    `unlabelled` and kept as its disposition (stage2_shadow_dispositions, label version
    TARGET_VERSION); reasons in PRODUCTION_FINAL are never retried. Data problems (window, basis,
    unreadable corporate actions) are listed in `failures` with a quality event. A rejected token
    stops the step (FAILED) and lets the rest of the close run go on.
    """
    today = today or dt.datetime.now(IST).date()
    fetch_daily = fetch_daily or fetch_daily_history
    fetch_minutes = fetch_minutes or fetch_historical_minutes
    started = clock()
    def guard() -> None:
        """A lost lease (any check_lease error) raises LeaseLost before the next write."""
        _guard(check_lease)

    pending = repo.pending_observations(
        target_version=TARGET_VERSION, limit=PRODUCTION_PENDING_SCAN,
        exit_since=today - dt.timedelta(days=PRODUCTION_RETRY_DAYS), final_dispositions=list(PRODUCTION_FINAL),
        ready_before=today)
    summary = {"status": "SUCCESS", "pending": len(pending), "attempted": 0, "stored": 0, "failed": 0,
               "deferred": 0, "unlabelled": {}, "stopped": None, "failures": []}
    if not pending:
        return summary
    earliest = min(pd.Timestamp(row["as_of_date"]).date() for row in pending) - dt.timedelta(days=5)
    try:
        benchmark = fetch_daily(client, token, NIFTY_KEY, earliest, today - dt.timedelta(days=1))
    except PermissionError:
        summary.update(status="FAILED", stopped="TOKEN_REJECTED")
        summary["failures"].append({"error_kind": "PermissionError", "message": "Upstox rejected the token"})
        return summary
    benchmark = benchmark.loc[benchmark.index.normalize() < pd.Timestamp(today)] if not benchmark.empty else benchmark
    if benchmark.empty:
        raise ValueError("NIFTY benchmark history is empty")
    outcome_spine = DecisionEvidenceSpine(repo.append_evidence_event, repo)
    cache: dict = {}
    dispositions: list[tuple] = []
    extra = {} if fetch_actions is None else {"fetch_actions": fetch_actions}
    for observation in pending:
        if summary["attempted"] >= limit or clock() - started > PRODUCTION_BUDGET_SECONDS:
            summary["stopped"] = "LIMIT" if summary["attempted"] >= limit else "BUDGET"
            break
        guard()
        notes: dict = {}
        failure, stored, attempted = None, False, False
        try:
            decision = production_decision(observation, production_payload(repo, observation["observation_id"]))
            if observation.get("stored_label"):
                summary["attempted"] += 1
                attempted = True
                _recover_stored_label(repo, outcome_spine, decision, observation["stored_label"], client=client,
                                      token=token, fetch_daily=fetch_daily, guard=guard)
                summary["stored"] += 1
                stored = True
                dispositions.append(_production_disposition(str(observation["observation_id"]), notes, stored, None))
                continue
            label, daily = label_production_decision(
                repo, decision, cache=cache, client=client, token=token, today=today, benchmark=benchmark,
                fetch_daily=fetch_daily, fetch_minutes=fetch_minutes, notes=notes, sleep=sleep,
                check_lease=check_lease, **extra)
            if notes.get("deferred"):
                summary["deferred"] += 1
                continue   # nothing fetched, nothing to record
            summary["attempted"] += 1
            attempted = True
            for reason, count in notes.items():
                if reason != "basis_problems":
                    summary["unlabelled"][reason] = summary["unlabelled"].get(reason, 0) + count
            for problem in notes.get("basis_problems", []):
                summary["failures"].append(problem)
                guard()
                repo.record_quality_event("prediction_targets", "WARNING", "TARGET_EVIDENCE_PROBLEM",
                                          f"No label for observation {problem.get('observation_id')}", problem)
            if label is not None:
                _store_production_label(repo, outcome_spine, decision, label, daily, guard)
                summary["stored"] += 1
                stored = True
        except LeaseLost:
            raise
        except PermissionError:
            summary.update(status="FAILED", stopped="TOKEN_REJECTED")
            summary["failures"].append({"error_kind": "PermissionError", "message": "Upstox rejected the token"})
            break
        except DuplicateDecision:
            summary["attempted"] += 0 if attempted else 1
            notes["duplicate_decision"] = 1   # final: the evidence contract needs exactly one decision event
            summary["unlabelled"]["duplicate_decision"] = summary["unlabelled"].get("duplicate_decision", 0) + 1
        except ProviderRejected:
            summary["attempted"] += 0 if attempted else 1
            notes["provider_rejected"] = 1
            summary["unlabelled"]["provider_rejected"] = summary["unlabelled"].get("provider_rejected", 0) + 1
        except Exception as exc:
            summary["attempted"] += 0 if attempted else 1
            summary["failed"] += 1
            failure = {
                "observation_id": observation.get("observation_id"),
                "horizon": observation.get("horizon_sessions"),
                "error_kind": type(exc).__name__, "message": str(exc)[:300],
            }
            summary["failures"].append(failure)
            guard()
            repo.record_quality_event(
                "prediction_targets", "ERROR", "TARGET_GENERATION_FAILED",
                f"Target generation failed for observation {observation.get('observation_id')}", failure,
            )
        dispositions.append(_production_disposition(str(observation["observation_id"]), notes, stored, failure))
    if dispositions:
        try:
            save_dispositions(repo, dispositions, check_lease)
            summary["dispositions"] = len(dispositions)
        except LeaseLost:
            raise
        except Exception as exc:
            # Labels stand; without the rows, final reasons are retried until they expire.
            summary["status"] = "PARTIAL" if summary["status"] == "SUCCESS" else summary["status"]
            summary["failures"].append({"error_kind": "DispositionWriteFailed", "message": type(exc).__name__})
    # LESSON 12: a hold-back on unreadable data, an error or a time-budget stop must be loud.
    if summary["status"] == "SUCCESS" and (summary["failures"] or summary["stopped"] == "BUDGET"):
        summary["status"] = "PARTIAL"
    summary["failures"] = summary["failures"][:50]
    return summary


def close_run_status(result: Mapping) -> str:
    """PARTIAL when any close-mode step failed or partly failed (its own status or failure count), else SUCCESS."""
    bad = {"PARTIAL", "FAILED"}
    return "PARTIAL" if (
        result.get("targets", {}).get("failed", 0)
        or result.get("targets", {}).get("status") in bad
        or result.get("prospective_shadow", {}).get("status") in bad
        or result.get("global_cue_shadow", {}).get("status") in bad
        or result.get("corporate_actions", {}).get("failed", 0)
        or result.get("option_features", {}).get("status") in bad
        or any((result.get("scheduled_stage1", {}).get(step) or {}).get("status") in bad
               for step in ("stage2_shadow", "stage2_maturation", "order_book_shadow"))
    ) else "SUCCESS"


def update_corporate_actions(repo: ProductionRepository, client: requests.Session, token: str,
                             *, limit=100, shadow_writer=None) -> dict:
    candidates = repo.enrichment_candidates(
        "corporate_actions", limit=limit, refresh_days=30,
    )
    archived, shadow_stored, failed = 0, 0, 0
    for candidate in candidates:
        isin = candidate["isin"]
        try:
            response = client.get(
                f"{UPSTOX_API}/v2/fundamentals/{urllib.parse.quote(isin, safe='')}/corporate-actions",
                headers=auth_headers(token), timeout=(5, 20),
            )
            if response.status_code in {401, 403}:
                raise PermissionError("Upstox rejected the Analytics Token")
            response.raise_for_status()
            actions = response.json().get("data") or []
            if not isinstance(actions, list):
                raise ValueError("Upstox corporate-actions schema changed")
            archived += repo.archive_corporate_actions(isin, actions)
            if shadow_writer is not None:
                received = dt.datetime.now(dt.timezone.utc)
                shadow = shadow_writer.record(
                    instrument_key=candidate["instrument_key"],
                    definition=CORPORATE_ACTIONS,
                    value={"isin": isin, "actions": actions},
                    effective_at=received, available_at=received, observed_at=received,
                )
                if not shadow["stored"]:
                    raise ValueError("corporate action payload failed feature quality")
                shadow_stored += 1
            repo.mark_enrichment_checked(isin, "corporate_actions", "ok")
        except PermissionError:
            raise
        except Exception as exc:
            failed += 1
            repo.mark_enrichment_checked(isin, "corporate_actions", type(exc).__name__)
        time.sleep(0.15)
    return {"checked": len(candidates), "archived": archived,
            "shadow_stored": shadow_stored, "failed": failed}


def archive_mutual_funds(repo: ProductionRepository, client: requests.Session,
                         *, nav_file: str | None = None, include_disclosures=False) -> dict:
    result = load_amfi_open_nav(nav_file) if nav_file else download_amfi_open_nav(session=client)
    nav_count = repo.archive_mf_nav(result.records, source="AMFI NAVOpen.txt", source_hash=result.source_hash)
    summary = {**result.summary(), "nav_archived": nav_count, "disclosures_archived": 0}
    if not include_disclosures:
        return summary

    current = current_ranking_records(result)
    codes_by_name = {}
    for record in current:
        codes_by_name.setdefault(canonical_scheme_name(record["scheme_name"]), []).append(record)
    disclosures = []
    try:
        for ter in download_amfi_ter(session=client):
            matches = codes_by_name.get(ter["canonical_name"], [])
            if len(matches) != 1:
                continue
            disclosures.append({
                "scheme_code": matches[0]["scheme_code"], "scheme_name": matches[0]["scheme_name"],
                "category": matches[0]["category"], "effective_date": ter["effective_date"],
                "ter": ter["ter"], "regular_ter": ter["regular_ter"], "status": "active",
            })
    except Exception as exc:
        repo.record_quality_event(
            "mutual_funds", "WARNING", "TER_UNAVAILABLE",
            f"Official AMFI TER retrieval failed: {type(exc).__name__}",
        )
    if disclosures:
        summary["disclosures_archived"] += repo.archive_mf_disclosures(
            disclosures, source="AMFI official TER workbook",
        )
    category_aliases = {
        "Large Cap": ("large cap",), "Large & Mid Cap": ("large mid cap",),
        "Flexi Cap": ("flexi cap",), "Multi Cap": ("multi cap",),
        "Mid Cap": ("mid cap",), "Small Cap": ("small cap",), "ELSS (Tax Saver)": ("elss",),
        "Liquid": ("liquid",), "Overnight": ("overnight",), "Money Market": ("money market",),
        "Short Duration Debt": ("short duration",), "Low Duration Debt": ("low duration",),
        "Ultra Short Duration Debt": ("ultra short duration",), "Corporate Bond": ("corporate bond",),
        "Banking & PSU Debt": ("banking psu",), "Gilt": ("gilt",),
        "Balanced Advantage": ("balanced advantage", "dynamic asset allocation"),
        "Aggressive Hybrid": ("aggressive hybrid",),
    }
    for category_name, aliases in category_aliases.items():
        candidates = []
        for record in current:
            normalized_category = canonical_scheme_name(record.get("category"))
            if category_name == "Mid Cap" and "large mid cap" in normalized_category:
                continue
            if category_name == "Short Duration Debt" and (
                "ultra short duration" in normalized_category or "low duration" in normalized_category
            ):
                continue
            if not any(alias in normalized_category for alias in aliases):
                continue
            candidates.append({
                "schemeCode": record["scheme_code"], "schemeName": record["scheme_name"],
                "fundHouse": record.get("amc"),
            })
        if not candidates:
            continue
        try:
            official = mfr.fetch_official_disclosures(candidates, category_name, budget_seconds=15)
            rows = []
            for scheme_code, disclosure in (official.get("records") or {}).items():
                effective = (
                    disclosure.get("performance_as_of") or disclosure.get("risk_as_of")
                    or disclosure.get("document_date")
                )
                if not effective:
                    continue
                rows.append({
                    **disclosure, "scheme_code": scheme_code, "category": category_name,
                    "effective_date": effective,
                })
            if rows:
                summary["disclosures_archived"] += repo.archive_mf_disclosures(
                    rows, source="AMFI official performance and scheme summaries",
                )
            for message in official.get("errors") or []:
                repo.record_quality_event(
                    "mutual_funds", "WARNING", "AMFI_DISCLOSURE_PARTIAL", str(message),
                    {"category": category_name},
                )
        except Exception as exc:
            repo.record_quality_event(
                "mutual_funds", "WARNING", "AMFI_DISCLOSURE_UNAVAILABLE",
                f"Official disclosure retrieval failed: {type(exc).__name__}",
                {"category": category_name},
            )
    return summary


def resolve_mode(requested: str, now=None) -> str:
    if requested != "auto":
        return requested
    now = now or dt.datetime.now(IST)
    if now.weekday() == 5:
        return "weekly"
    return "open" if now.hour < 12 else "close"


def run(mode: str, *, nav_file=None) -> dict:
    """Run one collector mode under the fenced lease and record it as a collection run.

    The run is PARTIAL when a contained step (targets, shadow features, corporate actions, shadow
    Stage-2 or its maturation) reports failures; an uncontained error marks it FAILED and re-raises.
    """
    mode = resolve_mode(mode)
    token = analytics_token()
    repo = ProductionRepository(
        os.environ.get("DATABASE_URL"), schema_mode="validate", enforce_restricted_role=True,
    )
    client = session()
    lease_ttl = int(os.environ.get("COLLECTOR_LEASE_TTL_SECONDS", "180"))
    with CollectorLease(repo, ttl_seconds=lease_ttl) as lease:
        run_id = repo.start_run(
            mode, scheduled_for=dt.datetime.now(IST),
            metadata={"headless": True, "fencing_token": lease.token},
        )
        result = {"mode": mode, "fencing_token": lease.token}
        record_count = 0
        try:
            if mode == "scan":
                lease.assert_valid()
                scan_result = _scheduled_stage1(repo, client, token, run_id, lease=lease)
                result["scheduled_stage1"] = scan_result
                record_count += int(scan_result.get("scanner_observations", 0))
                record_count += int((scan_result.get("stage2_shadow") or {}).get("scanner_observations", 0))
                record_count += int((scan_result.get("stage2_maturation") or {}).get("stored", 0))
                lease.assert_valid()
                regime_result = _scan_regime_label(repo, client, token)
                result["market_regime"] = regime_result
                record_count += int(regime_result.get("stored", 0))
                lease.assert_valid()
                # A confirmed holiday (or other stage-1 skip) means no live chain: do not call the provider at all.
                option_result = ({"status": "SKIPPED", "stored": 0} if scan_result.get("status") == "SKIPPED"
                                 else _scan_option_features(repo, client, token))
                result["option_features"] = option_result
                record_count += int(option_result.get("stored", 0))
            if mode == "global":
                lease.assert_valid()
                global_result = _global_cue_shadow(
                    repo, client, token, capture_context="US_CLOSE_WINDOW",
                )
                result["global_cue_shadow"] = global_result
                record_count += int(global_result.get("stored", 0))
            if mode in {"open", "close", "all"}:
                lease.assert_valid()
                universe = fetch_nse_universe(client)
                universe_result = repo.archive_universe(universe, dt.datetime.now(IST).date())
                quotes = fetch_quotes(client, token, [row["instrument_key"] for row in universe])
                lease.assert_valid()
                quote_count = repo.archive_quotes(quotes, observed_at=dt.datetime.now(dt.timezone.utc))
                coverage = quote_count / len(universe) if universe else 0.0
                result.update(universe=universe_result, quotes=quote_count, quote_coverage=coverage)
                record_count += universe_result["count"] + quote_count
                if coverage < 0.90:
                    repo.record_quality_event(
                        "market_quotes", "ERROR", "QUOTE_COVERAGE_LOW",
                        f"Scheduled quote coverage was {coverage:.1%}; minimum is 90%",
                        {"universe": len(universe), "quotes": quote_count},
                    )
                    raise RuntimeError(f"Quote coverage {coverage:.1%} is below 90%")
            if mode in {"close", "all"}:
                lease.assert_valid()
                target_result = update_matured_targets(repo, client, token, check_lease=lease.assert_valid)
                result["targets"] = target_result
                record_count += target_result["stored"]
                mf_result = archive_mutual_funds(repo, client, nav_file=nav_file)
                result["mutual_funds"] = mf_result
                record_count += mf_result["nav_archived"]
                shadow_result = _post_close_shadow(repo, client, token)
                result["prospective_shadow"] = shadow_result
                record_count += (
                    int(shadow_result.get("institutional_flows", {}).get("stored", 0))
                    + int(shadow_result.get("global_cues", {}).get("stored", 0))
                    + int(shadow_result.get("company_profiles", {}).get("stored", 0))
                    + int(shadow_result.get("market_regime", {}).get("stored", 0))
                )
            if mode in {"weekly", "all"}:
                lease.assert_valid()
                if mode == "weekly":
                    universe = fetch_nse_universe(client)
                    universe_result = repo.archive_universe(universe, dt.datetime.now(IST).date())
                    result["universe"] = universe_result
                    record_count += universe_result["count"]
                shadow_writer = None
                try:
                    require_licence_acknowledgement()
                    shadow_writer = ProspectiveFeatureWriter(repo)
                except LicenseAcknowledgementRequired as exc:
                    repo.record_quality_event(
                        "prospective_features", "WARNING", "LICENSE_ACK_REQUIRED", str(exc),
                    )
                corporate_actions = update_corporate_actions(
                    repo, client, token, shadow_writer=shadow_writer,
                )
                result["corporate_actions"] = corporate_actions
                record_count += corporate_actions["archived"]
                mf_result = archive_mutual_funds(repo, client, nav_file=nav_file, include_disclosures=True)
                result["mutual_funds"] = mf_result
                record_count += mf_result["nav_archived"] + mf_result["disclosures_archived"]
            lease.assert_valid()
            run_status = close_run_status(result)
            result["status"] = run_status
            repo.finish_run(run_id, status=run_status, record_count=record_count, metadata=result)
            get_registry().record(
                "collector", mode, 0.0, ok=run_status == "SUCCESS",
                status=run_status, count=max(record_count, 1),
            )
            return result
        except Exception as exc:
            get_registry().record(
                "collector", mode, 0.0, ok=False, status=type(exc).__name__,
            )
            repo.finish_run(
                run_id, status="FAILED", record_count=record_count,
                error_kind=type(exc).__name__, error_message=str(exc), metadata=result,
            )
            raise


def main(argv=None) -> int:
    # Separate credentials and lifecycle: never run maintenance inside a scan or
    # pass its flags to the production collector/migration parser.
    import sys
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["--archive"]:
        from archive_maintenance import main as archive_main
        return archive_main(arguments[1:])
    configure_runtime_observability()
    parser = argparse.ArgumentParser(description="Collect durable market research evidence")
    parser.add_argument(
        "--mode", choices=("auto", "scan", "global", "open", "close", "weekly", "all"),
        default="auto",
    )
    parser.add_argument("--nav-file", help="Optional local AMFI NAV file for a controlled import")
    parser.add_argument("--check", action="store_true", help="Validate configuration and schema only")
    parser.add_argument("--migrate", action="store_true", help="Apply schema migrations with the owner-only URL")
    args = parser.parse_args(argv)
    if args.migrate:
        migration_url = str(os.environ.get("DATABASE_MIGRATION_URL") or "").strip()
        if not migration_url:
            print(json.dumps({"configured": False, "status": "DATABASE_MIGRATION_URL is not configured"}))
            return 1
        health = ProductionRepository(migration_url, schema_mode="migrate").health()
        print(json.dumps(health, default=str))
        return 0 if health.get("connected") else 1
    if args.check:
        health = ProductionRepository(
            os.environ.get("DATABASE_URL"), schema_mode="validate", enforce_restricted_role=True,
        ).health()
        print(json.dumps(health, default=str))
        return 0 if health.get("connected") else 1
    result = run(args.mode, nav_file=args.nav_file)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("status") == "SUCCESS" else 2


if __name__ == "__main__":
    raise SystemExit(main())

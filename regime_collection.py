"""Store the market regime label (`regime_context`) once per session, after the close, as a prospective research feature.

One record per run: Nifty 50 daily closes (and India VIX when it covers every one of those sessions, else 20-day realised
volatility) -> `regime_label` -> feature `market_regime_label` on the Nifty 50 key. It is conditioning information for later
studies only: nothing scores, ranks or trades on it (`consumed_by_scoring` is always False) and it never touches sealed archives.
The label describes the LAST COMPLETED session in the candles (the historical endpoint has no in-progress day); its date is
inside the stored value (`asof`) and is also the record's effective time (15:30 IST that day). Availability is the collector's
receipt time, so a reader at time T sees only labels received by T. A re-run adds another row for the same session (the
storage id includes available_at, as for every other feature); readers take the EARLIEST available_at per effective_at.

Loud failure (LESSON 12): fetch errors, stale or too-short history, misaligned VIX and rejected storage all return a status
other than SUCCESS and write a quality event; they are never silently skipped.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from decision_evidence import FeatureDefinition
from regime_context import RegimeError, regime_label

IST = ZoneInfo("Asia/Kolkata")
NIFTY_KEY = "NSE_INDEX|Nifty 50"
VIX_KEY = "NSE_INDEX|India VIX"
HISTORY_DAYS = 520   # about 360 sessions: 70 for the trend plus 253 for the volatility percentile, with room
VIX_WINDOW = 253     # volatility percentile: today plus the previous 252 levels
MAX_STALE_DAYS = 5   # newest candle older than this (weekend + holidays covered) is a data gap, not a label
REGIME_LABEL = FeatureDefinition(
    name="market_regime_label", version="trend50-vol252-v1", dtype="object",
    source="Upstox V3 daily candles (NIFTY 50, India VIX) labelled by regime_context",
    computation_logic="regime_context.regime_label: trend (50-day mean and 20-session slope) x volatility tercile (VIX else 20-day realised, 252-session percentile)",
    availability_rule="effective_at is 15:30 IST of the last completed session used; available_at is that run's collector receipt (a re-run adds a row; use the earliest)",
    maximum_age_seconds=MAX_STALE_DAYS * 24 * 3600,
)


def _closes(frame):
    """(dates, closes) oldest first from a daily frame with a Close column; empty when the frame is empty."""
    if frame is None or len(frame) == 0:
        return [], []
    dates = [stamp.date() for stamp in frame.index]
    return dates, [float(value) for value in frame["Close"]]


def _completed(frame, today):
    """Frame without any candle dated `today` (None and empty frames pass through)."""
    if frame is None or len(frame) == 0:
        return frame
    return frame[[stamp.date() < today for stamp in frame.index]]


def build_regime(nifty, vix) -> dict:
    """Pure: label from two daily frames (oldest first, Close column).

    The trend uses all Nifty closes. VIX drives the volatility state only if it has a value for each of the last 253 Nifty
    sessions (no gaps); otherwise the 20-day realised volatility of the index is used and `vol_source` says so.
    """
    dates, closes = _closes(nifty)
    if not closes:
        return {"status": "NO_INDEX_HISTORY", "label": None}
    by_date = dict(zip(*_closes(vix))) if vix is not None and len(vix) else {}
    window = dates[-VIX_WINDOW:]
    levels = [by_date[day] for day in window] if len(window) == VIX_WINDOW and all(day in by_date for day in window) else None
    if levels is not None and any(not 0 < value < float("inf") for value in levels):
        levels = None  # a zero/NaN VIX candle: use realised volatility instead
    try:
        result = regime_label(closes, levels, asof=dates[-1], vix_asof=dates[-1])
    except RegimeError:
        return {"status": "REGIME_INPUT_REJECTED", "label": None}
    result.update(asof=dates[-1].isoformat(), sessions_used=len(closes))
    return result


def collect_regime(repo, writer, client, token, fetch_daily, *, now=None) -> dict:
    """Fetch, label and store one regime record. Returns {"status": SUCCESS | NOT_COMPUTED | FAILED, ...}; never raises on data problems."""
    injected = now is not None   # tests pass a fixed clock; live runs stamp receipt after the fetches finish
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(IST).date()
    start = today - dt.timedelta(days=HISTORY_DAYS)
    try:
        nifty = fetch_daily(client, token, NIFTY_KEY, start, today)
    except Exception as exc:  # contained: one stage must not stop the close run
        return _fail(repo, "REGIME_INDEX_FETCH_FAILED", "FAILED", type(exc).__name__)
    try:
        vix = fetch_daily(client, token, VIX_KEY, start, today)
    except Exception as exc:  # realised volatility is the documented fallback
        repo.record_quality_event("prospective_regime", "WARNING", "REGIME_VIX_FETCH_FAILED",
                                  f"India VIX fetch failed ({type(exc).__name__}); realised volatility used", {})
        vix = None
    if now.astimezone(IST).time() < dt.time(15, 30):  # today's candle is still in progress: label the last completed session
        nifty, vix = _completed(nifty, today), _completed(vix, today)
    received = now if injected else dt.datetime.now(dt.timezone.utc)
    result = build_regime(nifty, vix)
    if vix is not None and len(vix) and result.get("status") == "OK" and result.get("vol_source") == "REALISED":
        repo.record_quality_event("prospective_regime", "WARNING", "REGIME_VIX_NOT_USED",
                                  "India VIX did not cover the volatility window cleanly; realised volatility used", {})
    if result.get("status") != "OK":
        return _fail(repo, "REGIME_NOT_COMPUTED", "NOT_COMPUTED", result.get("status"))
    asof = dt.date.fromisoformat(result["asof"])
    if (today - asof).days > MAX_STALE_DAYS:
        return _fail(repo, "REGIME_INDEX_HISTORY_STALE", "NOT_COMPUTED", f"last candle {asof}")
    effective = dt.datetime.combine(asof, dt.time(15, 30), IST)
    value = {key: result[key] for key in ("label", "trend", "vol", "vol_source", "vol_percentile", "status", "asof", "sessions_used")}
    value.update(consumed_by_scoring=False, snapshot_semantics="collector_receipt_time")
    stored = writer.record(instrument_key=NIFTY_KEY, definition=REGIME_LABEL, value=value,
                           effective_at=effective, available_at=received, observed_at=received)
    if not stored.get("stored"):
        return _fail(repo, "REGIME_STORE_REJECTED", "FAILED", "feature quality or storage rejected the record")
    return {"status": "SUCCESS", "stored": 1, "label": result["label"], "asof": value["asof"], "vol_source": value["vol_source"]}


def _fail(repo, code: str, status: str, detail) -> dict:
    """Record a loud quality event and return the failing stage result."""
    repo.record_quality_event("prospective_regime", "ERROR", code, f"Market regime label not stored: {detail}", {})
    return {"status": status, "stored": 0, "reason": code}

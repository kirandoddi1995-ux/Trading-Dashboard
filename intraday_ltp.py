"""Market-hours last-traded-price snapshots -> `quant_app.intraday_ltp` (observation only, never traded on).

WHY: the app's own live strip reads Upstox with the owner's token, but nothing stored a price between the two daily collector runs, so research and the
chat could not see how the Stage-2 candidates behave INSIDE the day. This job reads Upstox LTP v3 (the existing UPSTOX_ANALYTICS_TOKEN, GET only) every
5 minutes in the cash session for a small watch list: a few indices plus the symbols that passed Stage 2 on the latest scan date.
Small on purpose (free-storage cap): about 60 symbols x 75 runs a day, and rows older than RETENTION_DAYS are deleted by this job (its own table only).
Insert-only (`ON CONFLICT DO NOTHING` on instrument and 5-minute bucket), so a re-run or a late duplicate trigger is harmless.
Outside 09:15-15:35 IST, on a weekend or on a listed NSE holiday nothing is read and the run says SKIPPED (exit 0). A year the holiday calendar does not cover
is NOT read as a holiday: the run goes ahead, so add the new year to nifty_session_calendar.ANNUAL.
Failure model (each fails loudly, none stops the others): no token = exit 2; HTTP 401/403 = exit 1 with a fixed code and no token in any log; 429 or 5xx = one retry
after a short wait, then that batch is skipped (the next run is 5 minutes away) and exit 1; a price that is not a finite number in (0, 1e7) or an instrument that
was not asked for is dropped and counted; zero usable rows = exit 1; a database error rolls the insert back and is exit 1; a failed prune is a warning only.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import time
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

import fundamental_ingest as fi
import fundamental_load as fl
from nifty_session_calendar import cash_session

log = logging.getLogger("intraday_ltp")
IST = ZoneInfo("Asia/Kolkata")
LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"
INDEX_KEYS = ("NSE_INDEX|Nifty 50", "NSE_INDEX|Nifty Bank", "NSE_INDEX|India VIX", "BSE_INDEX|SENSEX", "NSE_INDEX|Nifty IT", "NSE_INDEX|Nifty Fin Service")
STAGE1, STAGE2 = "equity-stage1-scheduled-v1", "equity-stage2-scheduled-shadow-v1"          # the collector's own two stages (scheduled_collector, equity_stage2_collector): either one dates its newest scan, a scan started in the app does not
WATCH_SQL = (f"SELECT DISTINCT instrument_key FROM quant_app.scanner_observations WHERE stage2_pass AND strategy_version = '{STAGE2}' "
             f"AND as_of_date = (SELECT max(as_of_date) FROM quant_app.scanner_observations WHERE strategy_version IN ('{STAGE1}', '{STAGE2}'))")
INSERT_SQL = ("INSERT INTO quant_app.intraday_ltp (instrument_key, observed_at, last_price, prev_close, volume) "
              "VALUES (%(instrument_key)s, %(observed_at)s, %(last_price)s, %(prev_close)s, %(volume)s) ON CONFLICT (instrument_key, observed_at) DO NOTHING")
PRUNE_SQL = "DELETE FROM quant_app.intraday_ltp WHERE observed_at < %(cutoff)s"
RETENTION_DAYS = 7
BATCH = 100          # keys per request: keeps the URL short; 6 + ~70 candidates = one or two requests
MAX_KEYS = 300       # a runaway watch list is cut here, not sent
OPEN, CLOSE = dtime(9, 15), dtime(15, 35)
Get = Callable[[Sequence[str], str], "tuple[int | None, Any]"]


class LtpError(ValueError):
    """A provider answer that is not what it should be. Never stored."""


def in_window(now: datetime) -> tuple[bool, str]:
    """(run?, reason). Weekday cash session by clock and by the reviewed holiday calendar; an unreviewed year does not skip."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("clock must be timezone-aware")
    local = now.astimezone(IST)
    if local.weekday() >= 5:
        return False, "weekend"
    if not OPEN <= local.time() <= CLOSE:
        return False, "outside 09:15-15:35 IST"
    try:
        session = cash_session(local.date())
    except ValueError:
        return True, "calendar year not reviewed (not read as a holiday)"
    if session["kind"] == "CLOSED":
        return False, "NSE holiday"
    if session["kind"] == "SPECIAL":
        # Special-hours day: only inside its published windows (+5 min like CLOSE). Weekend specials never run (shortcut: weekday gate above).
        t = local.time()
        for start, end in session["windows"] or []:
            hs, ms = map(int, start.split(":"))
            he, me = map(int, end.split(":"))
            if dtime(hs, ms) <= t <= (datetime.combine(local.date(), dtime(he, me)) + timedelta(minutes=5)).time():
                return True, "ok"
        return False, "outside special-session window"
    return True, "ok"


def bucket(now: datetime) -> datetime:
    """The 5-minute slot a run belongs to (UTC), so a late or repeated run writes the same key."""
    utc = now.astimezone(timezone.utc)
    return utc.replace(minute=utc.minute - utc.minute % 5, second=0, microsecond=0)


def _num(value: Any) -> float | None:
    """A finite number (bool excluded) or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        if not math.isfinite(value):
            return None
        return float(value)
    except OverflowError:  # a JSON integer too large for a float
        return None


def parse(payload: Any, asked: Sequence[str], slot: datetime) -> tuple[list[dict[str, Any]], int]:
    """(rows, dropped). Wrong shape is an LtpError; one bad item is dropped and counted, not fatal."""
    if not isinstance(payload, Mapping) or payload.get("status") not in (None, "success"):
        raise LtpError("provider answer is not a success object")
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise LtpError("no data object in the answer")
    wanted = set(asked)
    rows: dict[str, dict[str, Any]] = {}
    dropped = 0
    for name, item in data.items():
        key = str(item.get("instrument_token") or name) if isinstance(item, Mapping) else ""
        price = _num(item.get("last_price")) if key else None
        if key not in wanted or price is None or not 0 < price < 1e7:
            dropped += 1
            continue
        prev, raw_volume = _num(item.get("cp")), item.get("volume")
        volume = raw_volume if isinstance(raw_volume, int) and not isinstance(raw_volume, bool) else None  # raw int: a float would round past bigint max
        rows[key] = {"instrument_key": key, "observed_at": slot, "last_price": price,
                     "prev_close": prev if prev is not None and 0 < prev < 1e7 else None,
                     "volume": volume if volume is not None and 0 <= volume <= 2**63 - 1 else None}
    return list(rows.values()), dropped


def collect(keys: Sequence[str], *, get: Get, token: str, slot: datetime, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Read every batch; one failed batch leaves only itself unread. Counts and codes only, never a token or a price in the summary."""
    out: dict[str, Any] = {"rows": [], "dropped": 0, "failed_batches": 0, "codes": []}
    for start in range(0, len(keys), BATCH):
        chunk = list(keys[start:start + BATCH])
        for attempt in (1, 2):
            code, body = get(chunk, token)
            if code in (401, 403):
                out["failed_batches"] += 1
                out["codes"].append("AUTH_REJECTED")
                return out  # the same token fails every batch; stop instead of repeating it
            if code == 200:
                try:
                    rows, dropped = parse(body, chunk, slot)
                except LtpError as exc:
                    out["failed_batches"] += 1
                    out["codes"].append(f"BAD_ANSWER:{exc}")
                    break
                out["rows"].extend(rows)
                out["dropped"] += dropped
                break
            if attempt == 1 and (code is None or code == 429 or code >= 500):
                sleep(3.0)
                continue
            out["failed_batches"] += 1
            out["codes"].append(f"HTTP_{code}" if code else "NETWORK")
            break
    return out


def run(*, get: Get, repo: Any | None, token: str, now: datetime, dry_run: bool, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One snapshot. Returns counts only."""
    go, why = in_window(now)
    summary: dict[str, Any] = {"dry_run": dry_run, "status": "OK" if go else "SKIPPED", "reason": why, "rows_new": 0}
    if not go:
        return summary
    watch: list[str] = []
    if repo is not None:
        with repo.connect() as conn, conn.cursor() as cur:
            cur.execute(WATCH_SQL)
            watch = [str(r[0]) for r in cur.fetchall() if r and r[0]]
    keys = list(dict.fromkeys([*INDEX_KEYS, *sorted(watch)]))[:MAX_KEYS]
    result = collect(keys, get=get, token=token, slot=bucket(now), sleep=sleep)
    summary.update(keys_asked=len(keys), rows_read=len(result["rows"]), dropped=result["dropped"], failed_batches=result["failed_batches"], codes=result["codes"])
    if not result["rows"]:
        summary["status"] = "FAILED"
        return summary
    if result["failed_batches"]:
        summary["status"] = "PARTIAL"
    if not dry_run and repo is not None:
        summary["rows_new"] = fi.insert_rows(repo, INSERT_SQL, result["rows"])
        try:
            with repo.connect() as conn, conn.cursor() as cur:
                cur.execute(PRUNE_SQL, {"cutoff": now.astimezone(timezone.utc) - timedelta(days=RETENTION_DAYS)})
                summary["pruned"] = max(cur.rowcount, 0)
                conn.commit()
        except Exception as exc:  # a failed prune must not hide a good snapshot
            log.warning("prune failed: %s", type(exc).__name__)
            summary["prune"] = "failed"
    return summary


def fetch(keys: Sequence[str], token: str) -> tuple[int | None, Any]:
    """GET one batch; (status, parsed JSON or None). Network errors give (None, None). The token only goes in the Authorization header of api.upstox.com."""
    import requests
    try:
        response = requests.get(LTP_URL, params={"instrument_key": ",".join(keys)}, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=(5, 20))
    except requests.RequestException as exc:
        log.warning("Upstox unreachable: %s", type(exc).__name__)
        return None, None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--dry-run` reads and parses but writes nothing. A real run needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    url = os.environ.get("DATABASE_URL", "")
    if not token or not (url or args.dry_run):
        log.error("UPSTOX_ANALYTICS_TOKEN%s is required", "" if args.dry_run else " and DATABASE_URL")
        return 2
    repo = fl.Db(url) if url else None
    try:
        summary = run(get=fetch, repo=repo, token=token, now=datetime.now(timezone.utc), dry_run=args.dry_run)
    except Exception as exc:  # database or driver failure: fixed code, no connection string in the log
        log.error("run failed: %s", type(exc).__name__)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["status"] in ("OK", "SKIPPED") else 1


if __name__ == "__main__":
    sys.exit(main())

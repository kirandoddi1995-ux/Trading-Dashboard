"""Free macro series from the FRED API (free key in the FRED_API_KEY secret) -> `quant_app.macro_series`: USD/INR, Brent crude, India's 10-year government bond yield, and for the world outside the US 10-year yield, the S&P 500 and the broad dollar index.

WHY: the research needs a few macro conditions with a point-in-time date. Checked on 20 Dec 2026: fredgraph.csv answers browsers but times out or answers 403 to scripts on a GitHub runner, so the documented API
(`api.stlouisfed.org/fred/series/observations`, JSON, "." for a missing day) is used with a free key. Without the key nothing is read and the run says so. The dollar index is the US central bank's broad one, not the traded DXY. Repo rate, CPI, IIP, PMI and GIFT Nifty are NOT here: no source was verified for them.
Stored, never traded on. Insert-only (`ON CONFLICT DO NOTHING`): a value FRED later revises is not overwritten, so the first value we saw stays (point in time).
`available_at` = observation date + a lag that is deliberately late (10 days for the daily series, which FRED posts weekly; 110 days for the monthly yield, which FRED posts about 2.5 months late);
`observed_at` is when this run saw it. A bad series raises MacroError and is not written; the other series still run, and one combined error is raised after the loop.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Sequence

import fundamental_ingest as fi
import fundamental_load as fl

log = logging.getLogger("macro_series")
URL = "https://api.stlouisfed.org/fred/series/observations?series_id={id}&observation_start={start}&file_type=json&api_key={key}"
# FRED posts the daily series weekly (a Monday value can reach it a week later), so 10 days is the safe "known by" lag.
# id -> (name, lag in days before the value counts as known, window in days read each run, lowest and highest value that can be real,
#        monthly: dated the 1st of the month, so the window starts on the 1st of its month)
SERIES: dict[str, tuple[str, int, int, float, float, bool]] = {
    "DEXINUS": ("usd_inr", 10, 21, 10.0, 300.0, False),
    "DCOILBRENTEU": ("brent_usd", 10, 21, 0.0, 500.0, False),
    "INDIRLTLT01STM": ("india_10y_yield", 110, 240, 0.0, 50.0, True),
    "DGS10": ("us_10y_yield", 10, 45, -5.0, 25.0, False),
    "SP500": ("sp500", 10, 45, 100.0, 100000.0, False),
    "DTWEXBGS": ("dollar_index_broad", 10, 45, 50.0, 300.0, False),
}
INSERT_SQL = ("INSERT INTO quant_app.macro_series (series_id, obs_date, value, available_at, source, observed_at) "
              "VALUES (%(series_id)s, %(obs_date)s, %(value)s, %(available_at)s, %(source)s, %(observed_at)s) ON CONFLICT (series_id, obs_date) DO NOTHING")
Get = Callable[[str], "tuple[int | None, bytes]"]


class MacroError(ValueError):
    """A series file that is not what it should be. Never stored."""


def parse(raw: bytes, series_id: str, start: date, today: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Rows for one series. Wrong header, unreadable or repeated or out-of-window date, a value that is not finite or is outside the plausible range,
    or a record that is not exactly two cells is a MacroError. An empty value is a missing day and is skipped."""
    if series_id not in SERIES:
        raise MacroError(f"unknown series {series_id!r}")
    name, lag, _, low, high, _ = SERIES[series_id]
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise MacroError(f"{series_id}: unreadable file ({exc})") from None
    records = doc.get("observations") if isinstance(doc, dict) else None
    if not isinstance(records, list):
        raise MacroError(f"{series_id}: no observations list in the answer")
    out: dict[date, dict[str, Any]] = {}
    seen: set[date] = set()
    for record in records:
        if not isinstance(record, dict) or not {"date", "value"} <= set(record):
            raise MacroError(f"{series_id}: a record lacks date or value: {str(record)[:80]}")
        try:
            day = datetime.strptime(str(record["date"]), "%Y-%m-%d").date()
        except ValueError:
            raise MacroError(f"{series_id}: unreadable date {record['date']!r}") from None
        if not start <= day <= today:
            raise MacroError(f"{series_id}: {day} is outside {start}..{today}")
        if day in seen:
            raise MacroError(f"{series_id}: {day} twice")
        seen.add(day)
        if str(record["value"]).strip() in ("", "."):
            continue
        try:
            value = float(record["value"])
        except (TypeError, ValueError):
            raise MacroError(f"{series_id}: unreadable value {record['value']!r}") from None
        if not math.isfinite(value) or not low <= value <= high:
            raise MacroError(f"{series_id}: {value} on {day} cannot be real (expected {low}..{high})")
        out[day] = {"series_id": series_id, "obs_date": day, "value": value, "source": f"fred/{series_id}", "observed_at": observed_at,
                    "available_at": max(datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=lag), observed_at)}
    return list(out.values())


def run(*, get: Get, repo: Any | None, today: date, now: datetime, dry_run: bool, key: str, days_back: int | None = None) -> dict[str, Any]:
    """Read every series; a bad or unreachable one leaves only itself unwritten. Raises one MacroError after the loop. Returns counts only."""
    summary: dict[str, Any] = {"dry_run": dry_run, "rows_offered": 0, "rows_new": 0, "status": {}}
    errors: list[str] = []
    for series_id, (name, _, window, _, _, monthly) in SERIES.items():
        start = today - timedelta(days=days_back or window)
        if monthly:
            start = start.replace(day=1)
        code, body = get(URL.format(id=series_id, start=start, key=key))
        if code != 200 or not body:
            summary["status"][name] = "missing" if code == 404 else "unavailable"
            continue
        try:
            rows = parse(body, series_id, start, today, observed_at=now)
        except MacroError as exc:
            summary["status"][name] = "bad"
            errors.append(str(exc))
            continue
        summary["status"][name] = "ok"
        summary["rows_offered"] += len(rows)
        if rows and not dry_run:
            summary["rows_new"] += fi.insert_rows(repo, INSERT_SQL, rows)
    if errors:
        raise MacroError("; ".join(errors))
    return summary


def fetch(url: str) -> tuple[int | None, bytes]:
    """HTTP GET with a short timeout; (status, body), or (None, b"") when the network failed."""
    if not re.fullmatch(r"https://api\.stlouisfed\.org/fred/series/observations\?series_id=[A-Z0-9]+&observation_start=\d{4}-\d{2}-\d{2}&file_type=json&api_key=[A-Za-z0-9]+", url):
        raise ValueError("only FRED series URLs are fetched")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trading-dashboard-research", "Accept": "application/json"}), timeout=30) as response:
            return response.status, response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        log.warning("FRED answered HTTP %s", exc.code)
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("FRED unreachable: %s", type(exc).__name__)
        return None, b""


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--days-back N` overrides each series' window, `--dry-run` writes nothing. A real run needs DATABASE_URL; FRED_API_KEY missing means skipped."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days-back", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.days_back is not None and not 1 <= args.days_back <= 3660:
        log.error("--days-back must be 1..3660")
        return 2
    url = os.environ.get("DATABASE_URL", "")
    if not args.dry_run and not url:
        log.error("DATABASE_URL is required for a real run")
        return 2
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        print("::warning::FRED_API_KEY is not set, so no macro series were read")
        print(json.dumps({"dry_run": args.dry_run, "skipped": "no FRED_API_KEY"}))
        return 0
    if not re.fullmatch(r"[A-Za-z0-9]+", key):
        log.error("FRED_API_KEY has characters a FRED key never has")
        return 2
    now = datetime.now(timezone.utc)
    repo = fl.Db(url) if url and not args.dry_run else None
    try:
        summary = run(get=fetch, repo=repo, today=now.date(), now=now, dry_run=args.dry_run, key=key, days_back=args.days_back)
    except MacroError as exc:
        log.error("bad series, the others were stored: %s", exc)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0 if set(summary["status"].values()) == {"ok"} else 1


if __name__ == "__main__":
    sys.exit(main())

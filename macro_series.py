"""Free macro series from FRED (no key) -> `quant_app.macro_series`: USD/INR, Brent crude and India's 10-year government bond yield.

WHY: the research needs a few macro conditions with a point-in-time date. Sources were checked on 20 Dec 2026: these three FRED series answer in the format below
(header `observation_date,<ID>`, an empty cell for a missing day). Repo rate, CPI, IIP, PMI, GIFT Nifty and the dollar index are NOT here: no source was verified for them.
Stored, never traded on. Insert-only (`ON CONFLICT DO NOTHING`): a value FRED later revises is not overwritten, so the first value we saw stays (point in time).
`available_at` = observation date + a lag that is deliberately late (2 days for daily series, 110 days for the monthly yield, which FRED posts about 2.5 months late);
`observed_at` is when this run saw it. A bad series raises MacroError and is not written; the other series still run, and one combined error is raised after the loop.
"""
from __future__ import annotations

import argparse
import csv
import io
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
URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={id}&cosd={start}"
# FRED posts the daily series weekly (a Monday value can reach it a week later), so 10 days is the safe "known by" lag.
# id -> (name, lag in days before the value counts as known, window in days read each run, lowest and highest value that can be real)
SERIES: dict[str, tuple[str, int, int, float, float]] = {
    "DEXINUS": ("usd_inr", 10, 21, 10.0, 300.0),
    "DCOILBRENTEU": ("brent_usd", 10, 21, 0.0, 500.0),
    "INDIRLTLT01STM": ("india_10y_yield", 110, 240, 0.0, 50.0),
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
    name, lag, _, low, high = SERIES[series_id]
    try:
        records = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    except (UnicodeError, csv.Error) as exc:
        raise MacroError(f"{series_id}: unreadable file ({exc})") from None
    if not records or records[0] != ["observation_date", series_id]:
        raise MacroError(f"{series_id}: header changed, got {records[0] if records else 'an empty file'}")
    out: dict[date, dict[str, Any]] = {}
    seen: set[date] = set()
    for cells in records[1:]:
        if not cells:
            continue
        if len(cells) != 2:
            raise MacroError(f"{series_id}: a record has {len(cells)} cells (partial file?)")
        try:
            day = datetime.strptime(cells[0], "%Y-%m-%d").date()
        except ValueError:
            raise MacroError(f"{series_id}: unreadable date {cells[0]!r}") from None
        if not start <= day <= today:
            raise MacroError(f"{series_id}: {day} is outside {start}..{today}")
        if day in seen:
            raise MacroError(f"{series_id}: {day} twice")
        seen.add(day)
        if cells[1].strip() == "":
            continue
        try:
            value = float(cells[1])
        except ValueError:
            raise MacroError(f"{series_id}: unreadable value {cells[1]!r}") from None
        if not math.isfinite(value) or not low <= value <= high:
            raise MacroError(f"{series_id}: {value} on {day} cannot be real (expected {low}..{high})")
        out[day] = {"series_id": series_id, "obs_date": day, "value": value, "source": f"fred/{series_id}", "observed_at": observed_at,
                    "available_at": datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=lag)}
    return list(out.values())


def run(*, get: Get, repo: Any | None, today: date, now: datetime, dry_run: bool, days_back: int | None = None) -> dict[str, Any]:
    """Read every series; a bad or unreachable one leaves only itself unwritten. Raises one MacroError after the loop. Returns counts only."""
    summary: dict[str, Any] = {"dry_run": dry_run, "rows_offered": 0, "rows_new": 0, "status": {}}
    errors: list[str] = []
    for series_id, (name, _, window, _, _) in SERIES.items():
        start = today - timedelta(days=days_back or window)
        code, body = get(URL.format(id=series_id, start=start))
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
    if not re.fullmatch(r"https://fred\.stlouisfed\.org/graph/fredgraph\.csv\?id=[A-Z0-9]+&cosd=\d{4}-\d{2}-\d{2}", url):
        raise ValueError("only FRED series URLs are fetched")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) trading-dashboard-research", "Accept": "text/csv,*/*"}), timeout=30) as response:
            return response.status, response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        log.warning("%s answered HTTP %s", url, exc.code)
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("%s unreachable: %r", url, exc)
        return None, b""


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--days-back N` overrides each series' window, `--dry-run` writes nothing. A real run needs DATABASE_URL."""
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
    now = datetime.now(timezone.utc)
    repo = fl.Db(url) if url and not args.dry_run else None
    try:
        summary = run(get=fetch, repo=repo, today=now.date(), now=now, dry_run=args.dry_run, days_back=args.days_back)
    except MacroError as exc:
        log.error("bad series, the others were stored: %s", exc)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0 if set(summary["status"].values()) == {"ok"} else 1


if __name__ == "__main__":
    sys.exit(main())

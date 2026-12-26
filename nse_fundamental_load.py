"""Load annual statements from NSE's own filings (results API + XBRL files) into `quant_app.fundamental_filings`. Free: no key, no credits.

Runs on GitHub Actions (`nse-fundamentals-load` workflow, manual): NSE refuses the sandbox but serves Actions. Per company one results-API call lists its annual
filings with real filing timestamps (`available_at`); per fiscal year and basis (consolidated/standalone) the newest New-format filing is downloaded and parsed by `nse_xbrl`.
Insert-only and resumable: companies loaded within `--max-age-days` are skipped (and not again before a newer annual filing can exist). Banks, NBFCs and insurers are left out.
A dry run (the workflow default) fetches and parses everything but writes nothing, and prints counts only, never figures. Nothing here places orders or touches the app.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping

import exchange_probe as ep
import fundamental_ingest as fi
import fundamental_load as fl
import nse_industry
import nse_xbrl

log = logging.getLogger("nse_fundamental_load")
SOURCE = "nse-xbrl/corporates-financial-results"
IST = timezone(timedelta(hours=5, minutes=30))
YEARS_PER_BASIS = 5
PACE_SECONDS = 1.0
STATE_SQL = ("SELECT symbol, max(observed_at), NULL, max(period_end) FROM quant_app.fundamental_filings "
             f"WHERE source LIKE '{SOURCE}%' GROUP BY symbol")
YEAR_END = re.compile(r"\bTo\s+(\d{1,2}-[A-Za-z]{3}-\d{4})\s*$")
Get = Callable[[str], tuple[int | None, bytes]]


class NseBlocked(RuntimeError):
    """NSE keeps refusing even after fresh cookies: every later company would fail the same way."""


def fiscal_end(record: Mapping[str, Any]) -> date | None:
    """Last day of the record's fiscal year from `financialYear` ("01-Apr-2023 To 31-Mar-2024"); None when it does not parse."""
    m = YEAR_END.search(str(record.get("financialYear") or ""))
    try:
        return datetime.strptime(m.group(1), "%d-%b-%Y").date() if m else None
    except ValueError:
        return None


def available_at(record: Mapping[str, Any]) -> datetime | None:
    """When the filing became public (IST text to UTC): the later of `filingDate` and `broadCastDate`; None when neither parses."""
    stamps = []
    for key, fmts in (("filingDate", ("%d-%b-%Y %H:%M",)), ("broadCastDate", ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"))):
        for fmt in fmts:
            try:
                stamps.append(datetime.strptime(str(record.get(key)), fmt).replace(tzinfo=IST))
                break
            except ValueError:
                continue
    return max(stamps).astimezone(timezone.utc) if stamps else None


def choose(records: list[Mapping[str, Any]]) -> list[tuple[date, str, Mapping[str, Any], datetime]]:
    """(fiscal end, basis, record, available_at) to load: non-bank annual records with an NSE XBRL link; per fiscal year and basis the New-format, then newest, filing; the latest YEARS_PER_BASIS years of each basis."""
    best: dict[tuple[date, str], tuple[tuple[bool, datetime], Mapping[str, Any], datetime]] = {}
    for r in records:
        end, seen = fiscal_end(r), available_at(r)
        if r.get("bank") != "N" or r.get("period") != "Annual" or end is None or seen is None or not ep.nse_url(r.get("xbrl")):
            continue
        basis = "consolidated" if r.get("consolidated") == "Consolidated" else "standalone"
        rank = (r.get("format") == "New", seen)
        if (end, basis) not in best or rank > best[(end, basis)][0]:
            best[(end, basis)] = (rank, r, seen)
    out = []
    for basis in ("consolidated", "standalone"):
        ends = sorted((e for e, b in best if b == basis), reverse=True)[:YEARS_PER_BASIS]
        out += [(e, basis, best[(e, basis)][1], best[(e, basis)][2]) for e in ends]
    return out


def RETRYABLE(status: int | None) -> bool:   # noqa: N802
    """True for an answer that may succeed on a later try: network error, 429, 5xx, or refused cookies (401/403). A 404 and other client errors are final."""
    return status is None or status == 429 or status >= 500 or status in (401, 403)


def load_company(symbol: str, get: Get, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Filing rows for one company from NSE (empty when it has no usable annual filings). A filing NSE does not serve (404) or that cannot be read is skipped for good; a download that fails for a retryable reason (network, 429, 5xx, refused cookies) raises, so the company is not stored half-loaded and is retried next run."""
    status, body = get(ep.results_url(symbol))
    if status != 200:
        raise RuntimeError(f"results API answered {status}")
    rows: list[dict[str, Any]] = []
    for end, basis, record, seen in choose(ep.records_of(body)):
        status, xml = get(record["xbrl"])
        if RETRYABLE(status):
            raise RuntimeError(f"filing download answered {status} for {end} {basis}")
        statements = nse_xbrl.statements(xml, end) if status == 200 else None
        if statements is None:
            diag = nse_xbrl.diagnose(xml, end) if status == 200 else {}
            why = "no 12-month profit-and-loss in file (quarter-format)" if diag.get("parsed") and not diag.get("annual_pl") else "unreadable or unbalanced"
            log.warning("%s %s %s: filing %s (status %s), skipped; %s", symbol, end, basis, why, status, json.dumps(diag, default=str) if diag else "")
            continue
        for statement, lines in statements.items():
            rows.append(fi.filing_row(symbol, end, basis, statement, lines, observed_at=observed_at, available_at=seen, source=SOURCE))
    return rows


def make_get(opener: ep.Opener, *, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Get:
    """A paced GET for NSE: fresh cookies from the home page first, again after a 401/403, a few backoff retries on 429/5xx or a network error (a 404 is final); NseBlocked when the home page itself keeps refusing."""
    last = [0.0]

    def prime() -> None:
        """Visit the home page for cookies; refuse to go on when it answers anything but 200 three times."""
        for attempt in range(3):
            seen = ep.fetch(opener, ep.NSE_HOME)
            if seen.get("status") == 200:
                return
            sleep(5 * (attempt + 1))
        raise NseBlocked(f"NSE home page refuses cookies (last answer: {seen.get('status') or seen.get('error')})")

    prime()

    def get(url: str) -> tuple[int | None, bytes]:
        """One paced request returning (status, body)."""
        got: dict[str, Any] = {}
        for attempt in range(4):
            wait = PACE_SECONDS - (clock() - last[0])
            if wait > 0:
                sleep(wait)
            got = ep.fetch(opener, url, referer=ep.NSE_HOME, keep_body=True)
            last[0] = clock()
            status = got.get("status")
            if status == 200 and "error" not in got:
                break
            if status in (401, 403):
                prime()
            elif RETRYABLE(status) or got.get("error") not in (None, "TooLarge"):          # a body that stalls after a 200 is a network error too
                sleep(3 * (attempt + 1))
            else:
                break   # 404 and the like: retrying cannot help
        return got.get("status") if "error" not in got else None, got.get("body", b"")
    return get


def loaded_state(repo: Any) -> dict[str, tuple[datetime, None, date]]:
    """{symbol: (latest observed_at, None, newest fiscal period end)} for companies already loaded from NSE."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(STATE_SQL)
        return {sym: (seen, None, end) for sym, seen, _, end in cur.fetchall()}


def run(members: Mapping[str, Mapping[str, str]], *, repo: Any | None, get: Get, limit: int, max_age_days: int = 90, symbols: list[str] | None = None,
        dry_run: bool = True, now: datetime | None = None, deadline: float | None = None, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """The whole load. Returns counts only (companies planned/loaded/skipped/failed, rows offered and new, per-line coverage). One company's failure is logged and the run goes on; a database refusal or NseBlocked stops it; no new company starts after `deadline`."""
    now = now or datetime.now(timezone.utc)
    state = loaded_state(repo) if repo is not None else {}
    todo = [(s, n) for s, n, _ in fl.plan(members, state, now=now, max_age_days=max_age_days, limit=len(members) + 1) if not symbols or s in symbols][:limit]
    summary: dict[str, Any] = {"planned": len(todo), "loaded": 0, "skipped": 0, "failed": 0, "rows_offered": 0, "rows_new": 0, "dry_run": dry_run}
    counts: dict[str, int] = {}
    for symbol, _name in todo:
        if deadline is not None and clock() >= deadline:
            summary["stopped_at_deadline"] = True
            break
        try:
            rows = load_company(symbol, get, observed_at=now)
            summary["rows_offered"] += len(rows)
            if not rows:
                summary["skipped"] += 1
                continue
            if not dry_run:
                try:
                    summary["rows_new"] += fi.insert_rows(repo, fi.FILINGS_SQL, rows)
                except Exception as exc:
                    summary["failed"] += 1
                    if str(getattr(exc, "sqlstate", "") or "")[:2] in fl.COMPANY_LOCAL_SQLSTATE:
                        log.error("%s: insert rejected its data: %s", symbol, exc)
                        continue
                    summary["aborted_on_database_error"] = True
                    log.error("%s: database refused the insert, run stopped: %s", symbol, exc)
                    break
            summary["loaded"] += 1
            for row in rows:   # coverage counts only what was stored (or, in a dry run, would be)
                for key in json.loads(row["lines"]):
                    counts[key] = counts.get(key, 0) + 1
        except NseBlocked as exc:
            summary["failed"] += 1
            summary["aborted_on_block"] = True
            log.error("%s: %s; run stopped", symbol, exc)
            break
        except Exception as exc:   # one company must not stop the run
            summary["failed"] += 1
            log.error("%s: %s", symbol, exc)
    summary["line_coverage"] = dict(sorted(counts.items()))
    return summary


def main(argv: list[str] | None = None) -> int:
    """CLI: `--limit`, `--max-age-days`, `--symbols A,B`, `--max-minutes`, `--dry-run`. A real run needs DATABASE_URL; a dry run needs nothing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--max-age-days", type=int, default=90)
    parser.add_argument("--max-minutes", type=int, default=120)
    parser.add_argument("--symbols", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url = os.environ.get("DATABASE_URL", "")
    if not args.dry_run and not url:
        log.error("DATABASE_URL is required for a real run")
        return 2
    members = nse_industry.members()
    if not members:
        log.error("nse_industries.json unusable")
        return 2
    try:
        get = make_get(ep.make_opener())
    except NseBlocked as exc:
        log.error("%s", exc)
        return 1
    repo = fl.Db(url) if url and not args.dry_run else None
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    summary = run(members, repo=repo, get=get, limit=args.limit, max_age_days=args.max_age_days, symbols=symbols or None, dry_run=args.dry_run, deadline=time.monotonic() + args.max_minutes * 60)
    print(json.dumps(summary, sort_keys=True))
    stopped = summary.get("aborted_on_block") or summary.get("aborted_on_database_error")
    return 1 if not args.dry_run and (stopped or (summary["planned"] and summary["failed"] == summary["planned"])) else 0


if __name__ == "__main__":
    sys.exit(main())

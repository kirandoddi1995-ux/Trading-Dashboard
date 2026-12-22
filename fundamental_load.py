"""Load company statements from Moneycontrol (through Firecrawl's Alexandria) into `quant_app.fundamental_filings`, within a credit budget.

Runs on GitHub Actions (`fundamentals-load` workflow, manual): the sandbox cannot reach the exports, and the payloads are too large to hand around.
Per company: find its Moneycontrol id (5 credits, once: the id is remembered in the stored rows' `source`), then fetch profit-loss, balance-sheet and
cash-flow (5 credits each, 5 fiscal years per call). Insert-only and resumable: companies loaded within `--max-age-days` are skipped. Banks, NBFCs and
insurers (NSE industry "Financial Services") are left out here; they need bank-format lines and their own loader.
`--dry-run` (the default in the workflow) prints the plan and spends nothing. Nothing here places orders or touches the app.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping

import fundamental_ingest as fi
import nse_industry

log = logging.getLogger("fundamental_load")
API = "https://api.firecrawl.dev/v2/scrape"
PROVIDER = "moneycontrol-com"
CREDITS_PER_CALL = 5
EXCLUDED_INDUSTRY = "Financial Services"
NEXT_ANNUAL_AFTER_DAYS = 425   # a year after the newest fiscal year end plus ~60 days of filing lag: before that no newer annual statement can exist
COMPANY_LOCAL_SQLSTATE = ("22", "23")   # data exception / integrity violation: only that company's rows are bad
SC_ID = re.compile(r"#sc_id=([A-Za-z0-9_]+)")
SUFFIXES = re.compile(r"\b(limited|ltd|incorporated|inc|corporation|corp|company|co|the)\b\.?", re.I)


def normalise(name: str) -> str:
    """Company name for matching: lower case, legal suffixes and punctuation removed."""
    return " ".join(re.sub(r"[^a-z0-9& ]", " ", SUFFIXES.sub(" ", name.lower().replace("&", " & "))).split())


def candidates(members: Mapping[str, Mapping[str, str]]) -> list[tuple[str, str]]:
    """(symbol, company name) for every member outside Financial Services, sorted by symbol."""
    return sorted((s, v.get("name") or s) for s, v in members.items() if v.get("industry") != EXCLUDED_INDUSTRY)


def pick_id(name: str, results: list[Mapping[str, Any]]) -> str | None:
    """The Moneycontrol id of the ONE stock result whose normalised name equals the company's; None when none or several match (a wrong company is worse than a missing one)."""
    exact = [r for r in results if r.get("kind", "stock") == "stock" and r.get("id") and normalise(str(r.get("name", ""))) == normalise(name)]
    return str(exact[0]["id"]) if len(exact) == 1 else None


class OutOfCredits(RuntimeError):
    """The provider answered HTTP 402: the Firecrawl account has no credits left, so every later call would fail too."""


class Budget:
    """Credit counter: `take()` is False once another call would pass the cap."""

    def __init__(self, cap: int):
        """Start with `cap` credits available."""
        self.cap, self.spent = cap, 0

    def take(self, credits: int = CREDITS_PER_CALL) -> bool:
        """Reserve credits for one call; False (and nothing reserved) if the cap would be exceeded."""
        if self.spent + credits > self.cap:
            return False
        self.spent += credits
        return True


def _reason(exc: urllib.error.HTTPError) -> str:
    """The first 200 characters of the provider's error body (to see why it refused), or '' when unreadable. Never includes request headers or the key."""
    try:
        return exc.read(200).decode("utf-8", "replace").replace("\n", " ")
    except Exception:   # noqa: BLE001 - diagnostics only
        return ""


def _retry_after(exc: urllib.error.HTTPError, *, default: float) -> float:
    """Seconds the provider asked us to wait (`Retry-After`, capped at 30), else `default` (also for NaN, infinity or junk)."""
    try:
        asked = float(exc.headers.get("Retry-After"))
    except (TypeError, ValueError, AttributeError):
        return default
    return min(max(asked, 0.0), 30.0) if math.isfinite(asked) else default


def firecrawl_call(capability: str, options: Mapping[str, Any], *, key: str, timeout: int = 60, retries: int = 4) -> Mapping[str, Any]:
    """One Alexandria call over HTTPS; returns the capability's `data`. Retries transient errors (429, 5xx, network) with a pause; raises RuntimeError otherwise."""
    body = json.dumps({"alexandria": {"provider": PROVIDER, "capability": capability, "options": dict(options)}}).encode()
    request_id = str(uuid.uuid4())   # one key for every retry of this call, so a replay after a timeout is not charged twice
    for attempt in range(retries + 1):
        request = urllib.request.Request(API, data=body, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "x-request-id": request_id})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:   # noqa: S310 - fixed https endpoint
                payload = json.load(response)
            result = payload["data"]["alexandria"][0]
            if result.get("error") or "data" not in result:
                raise RuntimeError(f"provider error: {result.get('error') or 'no data'}")
            return result["data"]
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries:
                raise (OutOfCredits if exc.code == 402 else RuntimeError)(f"HTTP {exc.code}: {_reason(exc)}".replace(key, "[key]")) from None
            pause = _retry_after(exc, default=3 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError):
            if attempt == retries:
                raise RuntimeError("network error") from None
            pause = 3 * (attempt + 1)
        time.sleep(pause)
    raise RuntimeError("unreachable")


PACE_SECONDS = 3.0   # still HTTP 429 at 1.5 s between requests


def paced(call: Callable[..., Mapping[str, Any]], seconds: float = PACE_SECONDS) -> Callable[..., Mapping[str, Any]]:
    """Wrap `call` so every request waits `seconds` first."""
    def slow(capability: str, options: Mapping[str, Any]) -> Mapping[str, Any]:
        """Pause, then make the call."""
        time.sleep(seconds)
        return call(capability, options)
    return slow


@contextlib.contextmanager
def _connect(url: str):
    """A psycopg connection closed on exit (imported late so tests and dry runs need no driver)."""
    import psycopg
    conn = psycopg.connect(url, connect_timeout=10)
    try:
        yield conn
    finally:
        conn.close()


class Db:
    """Minimal repository over DATABASE_URL: `connect()` as fundamental_ingest.insert_rows expects."""

    def __init__(self, url: str):
        """Remember the connection URL; nothing is opened yet."""
        self.url = url

    def connect(self):
        """Context manager yielding a connection."""
        return _connect(self.url)


STATE_SQL = ("SELECT symbol, max(observed_at), (array_agg(source ORDER BY observed_at DESC))[1], max(period_end) FROM quant_app.fundamental_filings "
             "WHERE statement IN ('profit-loss','balance-sheet','cash-flow') AND source LIKE 'moneycontrol-com/%' GROUP BY symbol")   # another producer's rows never count as this loader's completion


def loaded_state(repo: Any) -> dict[str, tuple[datetime, str | None, date]]:
    """{symbol: (latest observed_at, remembered Moneycontrol id or None, newest fiscal period end)} for companies already loaded."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(STATE_SQL)
        return {sym: (seen, (SC_ID.search(src or "") or [None, None])[1], end) for sym, seen, src, end in cur.fetchall()}


def due(entry: tuple[datetime, str | None, date | None], *, now: datetime, max_age_days: int) -> bool:
    """A loaded company is due again only when it was last bought over `max_age_days` ago AND a newer annual statement can exist (an unchanged refresh adds no row, so age alone would re-buy it every run)."""
    seen, _, end = entry
    return seen < now - timedelta(days=max_age_days) and (end is None or now.date() >= end + timedelta(days=NEXT_ANNUAL_AFTER_DAYS))


def plan(members: Mapping[str, Mapping[str, str]], state: Mapping[str, tuple[datetime, str | None, date | None]], *, now: datetime, max_age_days: int, limit: int) -> list[tuple[str, str, str | None]]:
    """(symbol, name, known id) for up to `limit` companies never loaded or due again (see `due`), never-loaded first."""
    todo = [(s, n, state.get(s, (None, None, None))[1]) for s, n in candidates(members) if s not in state or due(state[s], now=now, max_age_days=max_age_days)]
    todo.sort(key=lambda t: (t[0] in state, t[0]))
    return todo[:limit]


def load_company(symbol: str, name: str, sc_id: str | None, *, call: Callable[..., Mapping[str, Any]], budget: Budget, observed_at: datetime) -> tuple[list[dict[str, Any]], int]:
    """Fetch and parse one company: (filing rows, credits spent). Empty rows when the id is ambiguous, the budget cannot cover the calls, or any statement comes back empty (nothing partial is returned)."""
    spent = 0
    if sc_id is None:
        if not budget.take():
            return [], spent
        spent += CREDITS_PER_CALL
        # search without the legal suffix: the provider returns nothing for a name that ends in "Ltd."
        sc_id = pick_id(name, list(call("equities/search", {"query": normalise(name)}).get("results") or []))
        if sc_id is None:
            log.warning("%s: Moneycontrol id ambiguous or missing for %r, skipped", symbol, name)
            return [], spent
    if budget.cap - budget.spent < CREDITS_PER_CALL * len(fi.STATEMENTS):
        return [], spent
    rows: list[dict[str, Any]] = []
    for statement in fi.STATEMENTS:
        budget.take()
        spent += CREDITS_PER_CALL
        payload = call("equities/get_stock_financials", {"sc_id": sc_id, "statement": statement, "years": 5})
        built = fi.rows_from_payload(symbol, payload, statement, observed_at=observed_at)
        if not built:   # a company with one empty statement must not be stored (it would look fully loaded and never be retried)
            log.warning("%s: %s returned no usable rows, company not stored", symbol, statement)
            return [], spent
        rows += [dict(r, source=f"{fi.SOURCE}#sc_id={sc_id}") for r in built]
    return rows, spent


def run(members: Mapping[str, Mapping[str, str]], *, repo: Any | None, call: Callable[..., Mapping[str, Any]] | None, limit: int, max_credits: int, max_age_days: int = 90,
        dry_run: bool = True, now: datetime | None = None, deadline: float | None = None, clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """The whole load. Returns counts (companies planned/loaded/skipped/failed, rows new, credits spent). A company's failure is logged and the run goes on; a database refusal or an empty Firecrawl account (HTTP 402) stops the run at once; no new company starts once `clock()` passes `deadline` (so the summary prints before the job's own time limit kills the run)."""
    now = now or datetime.now(timezone.utc)
    state = loaded_state(repo) if repo is not None else {}
    todo = plan(members, state, now=now, max_age_days=max_age_days, limit=limit)
    summary = {"planned": len(todo), "loaded": 0, "skipped": 0, "failed": 0, "rows_new": 0, "credits": 0, "dry_run": dry_run,
               "worst_case_credits": sum(CREDITS_PER_CALL * (3 + (sc is None)) for _, _, sc in todo)}
    if dry_run:
        return summary
    budget = Budget(max_credits)
    for symbol, name, sc_id in todo:
        if deadline is not None and clock() >= deadline:
            summary["stopped_at_deadline"] = True
            break
        try:
            rows, spent = load_company(symbol, name, sc_id, call=call, budget=budget, observed_at=now)
            summary["credits"] += spent
            if not rows:
                summary["skipped"] += 1
                if budget.cap - budget.spent < CREDITS_PER_CALL * (len(fi.STATEMENTS) + (sc_id is None)):
                    break   # budget cannot cover another company
                continue
            try:
                summary["rows_new"] += fi.insert_rows(repo, fi.FILINGS_SQL, rows)
            except Exception as exc:
                summary["failed"] += 1
                if str(getattr(exc, "sqlstate", "") or "")[:2] in COMPANY_LOCAL_SQLSTATE:   # bad data in one company: go on
                    log.error("%s: insert rejected its data: %s", symbol, exc)
                    continue
                summary["aborted_on_database_error"] = True   # refusal, privilege or connection fault repeats for every company: stop before more credits are spent for nothing
                log.error("%s: database refused the insert, run stopped: %s", symbol, exc)
                break
            summary["loaded"] += 1
        except OutOfCredits as exc:   # the account is empty: every later company would fail the same way
            summary["failed"] += 1
            summary["aborted_on_credits"] = True
            log.error("%s: %s; run stopped", symbol, exc)
            break
        except Exception as exc:   # one company must not stop the run; its credits so far stay counted via the budget
            summary["failed"] += 1
            summary["credits"] = budget.spent
            log.error("%s: %s", symbol, exc)
    summary["credits"] = budget.spent
    return summary


def main(argv: list[str] | None = None) -> int:
    """CLI: `--limit`, `--max-credits`, `--max-age-days`, `--dry-run`. Needs FIRECRAWL_API_KEY and DATABASE_URL unless --dry-run (which uses neither and prices every company as never loaded)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--max-credits", type=int, default=500)
    parser.add_argument("--max-age-days", type=int, default=90)
    parser.add_argument("--max-minutes", type=int, default=120, help="stop starting new companies after this many minutes")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, key = os.environ.get("DATABASE_URL", ""), os.environ.get("FIRECRAWL_API_KEY", "")
    if not args.dry_run and not (url and key):
        log.error("DATABASE_URL and FIRECRAWL_API_KEY are required for a real run")
        return 2
    members = nse_industry.members()
    if not members:
        log.error("nse_industries.json unusable")
        return 2
    repo = Db(url) if url and not args.dry_run else None   # a dry run never touches the database
    call = paced(lambda cap, opts: firecrawl_call(cap, opts, key=key)) if not args.dry_run else None
    summary = run(members, repo=repo, call=call, limit=args.limit, max_credits=args.max_credits, max_age_days=args.max_age_days, dry_run=args.dry_run, deadline=time.monotonic() + args.max_minutes * 60)
    print(json.dumps(summary, sort_keys=True))
    failed_all = summary["planned"] and summary["failed"] == summary["planned"]
    return 1 if not args.dry_run and (failed_all or summary.get("aborted_on_database_error") or summary.get("aborted_on_credits")) else 0


if __name__ == "__main__":
    sys.exit(main())

"""What a company's own promoters bought and sold in the market: NSE's disclosures under the insider rules -> `exchange_daily_facts`, kind 'owner_trade', one row a trade.

Since 2 May 2026 the exchange's list holds only addresses; the trades are in one small file each (about 200 a week). A run reads the list of the last days and then only the files no run has read yet.
A plain fact, never a signal: whether such trades foretell anything is asked by PREREG22 (owner_trades.py, on the list of the years before), not here.
Failure model (written before the code):
- A file is read once: which ones were read is stored beside the trades (symbol '*'), in the same transaction, so a run that breaks off loses nothing and forgets nothing.
- The same trade is often told again days later: its key is made of the trade itself, so a reader can count it once, from the first time it was told.
- Gifts, transfers between promoters, pledges and staff options change no view of the company: only purchases and sales in the market are kept.
- The rupee figure is typed by hand and can be wrong by any factor: it is not kept; shares and dates are. Persons are named in the files: their names are not kept.
- A list without a single disclosure in a whole week, or a file without a readable trade, is broken, not quiet: named, and the run ends with exit 1.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import logging
import math
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Any

import exchange_daily as ed
import exchange_probe as ep

log = logging.getLogger("promoter_trades")

LIST = "https://www.nseindia.in/api/corporates-pit-gg?index=equities"
SOURCE = "nse-api/corporates-pit-gg"
WEEK, MAX_DAYS, FILES, MAX_FILES, BATCH = 7, 240, 400, 1200, 100          # FILES at one a second: under seven minutes
HOW = {("market purchase", "buy"): 1, ("market sale", "sell"): -1}
FIELD = re.compile(r"<([\w-]+:)(\w+)\b[^>]*?\bcontextRef=\"([^\"]+)\"[^>]*>([^<]*)</\1\2>")
KEPT = {"CategoryOfPerson": "who", "TypeOfInstrument": "what", "ModeOfAcquisitionOrDisposal": "mode", "SecuritiesAcquiredOrDisposedTransactionType": "side", "SecuritiesAcquiredOrDisposedNumberOfSecurity": "shares", "NameOfThePerson": "name",
        "DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyFromDate": "from", "DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate": "to",
        "SecuritiesHeldPostAcquistionOrDisposalPercentageOfShareholding": "after"}
READ_SQL = "SELECT detail FROM quant_app.exchange_daily_facts WHERE kind = 'owner_trade' AND symbol = '*'"
Get = Callable[[str], tuple[int | None, bytes]]


def _text(value: Any) -> str:
    """Small letters, single spaces."""
    return " ".join(str(value or "").casefold().split())


def _number(value: Any) -> float | None:
    """A finite number or None."""
    try:
        found = float(str(value).replace(",", ""))
    except ValueError:
        return None
    return found if math.isfinite(found) else None


def _day(value: Any) -> str | None:
    """'2026-12-18' when it is a day, else None."""
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        return None


def parse_list(raw: bytes, first: date, last: date) -> list[dict[str, Any]]:
    """The disclosures told from `first` to `last`, oldest first: number, symbol, when, address, whether it corrects an earlier one. FactError when there is none, or when not one can be read."""
    try:
        records = json.loads(raw.decode("utf-8", "replace"), strict=False)["data"]
        out = []
        for r in records:
            symbol, number, url = str(r.get("symbol") or "").strip(), str(r.get("appId") or ""), r.get("xmlFileName")
            try:
                at = datetime.strptime(str(r.get("broadcastDateTime")), "%d-%b-%Y %H:%M:%S")
            except ValueError:
                continue
            if ed.SYMBOL.fullmatch(symbol) and number.isdigit() and ep.nse_url(url):
                out.append({"number": number, "symbol": symbol, "at": at, "url": url, "corrects": str(r.get("typeOfSubmission")).casefold() == "revision"})
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ed.FactError(f"list of disclosures: {type(exc).__name__}") from exc
    if not out:
        raise ed.FactError(f"list of disclosures: {len(records)} lines, none readable, for {first} to {last}")
    return sorted(out, key=lambda r: (r["at"], int(r["number"])))


def parse_file(raw: bytes, told: Mapping[str, Any], *, observed_at: datetime) -> list[dict[str, Any]]:
    """The promoters' market trades in one disclosure: value = shares, sales negative; detail = the time it was told, the days of the trade, the part of the company the holder has after it (`after`, 0 to 1 as in the file: 0.9 is 90%). FactError when the file holds no trade of anybody."""
    trades: dict[str, dict[str, str]] = {}
    for _, tag, context, value in FIELD.findall(raw.decode("utf-8", "replace")):
        if tag in KEPT:
            trades.setdefault(context, {})[KEPT[tag]] = html.unescape(value).strip()
    if not any({"mode", "side", "shares"} <= set(t) for t in trades.values()):
        raise ed.FactError(f"disclosure {told['number']} of {told['symbol']}: no trade in it")
    rows = {}
    for t in trades.values():
        sign, shares = HOW.get((_text(t.get("mode")), _text(t.get("side")))), _number(t.get("shares"))
        if sign is None or not _text(t.get("who")).startswith("promoter") or not _text(t.get("what")).startswith("equity") or not shares or shares < 0:
            continue
        days = [_day(t.get(k)) for k in ("from", "to")]
        key = hashlib.sha256("|".join((told["symbol"], _text(t.get("name")), f"{sign * shares:.4f}", str(days))).encode()).hexdigest()[:12]
        detail = {"at": f"{told['at']:%H:%M}", "from": days[0], "to": days[1], "after": _number(t.get("after"))} | ({"corrects": True} if told["corrects"] else {})
        rows[key] = ed.row("owner_trade", told["at"].date(), told["symbol"], key=key, value=sign * shares, detail=detail, source=SOURCE, observed_at=observed_at)
    return list(rows.values())


def already_read(repo: Any) -> set[str]:
    """The numbers of the disclosures earlier runs have read."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(READ_SQL)
        return {n for (detail,) in cur.fetchall() for n in (json.loads(detail) if isinstance(detail, str) else detail or {}).get("read", ())}


def listed(get: Get, today: date, days: int, out: dict[str, Any]) -> list[dict[str, Any]]:
    """Every disclosure of at least the last `days` days, in whole weeks (a lone Sunday would look like a broken list), oldest first and each once."""
    found: dict[str, dict[str, Any]] = {}
    for back in range(0, days, WEEK):
        last = today - timedelta(days=back)
        first = last - timedelta(days=WEEK - 1)
        code, body = get(f"{LIST}&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}")
        if code != 200:
            out["unavailable"] += 1
            continue
        try:
            found |= {r["number"]: r for r in parse_list(body, first, last)}
        except ed.FactError as exc:
            out["errors"].append(str(exc))
    return sorted(found.values(), key=lambda r: (r["at"], int(r["number"])))


def run(get: Get, repo: Any | None, *, now: datetime, today: date, days: int = WEEK, files: int = FILES) -> dict[str, Any]:
    """Read the list, then up to `files` disclosures not read before, oldest first, storing every BATCH with the numbers read. A file that does not answer is tried again by the next run; one without a trade is named once. `repo` None: a dry run."""
    out: dict[str, Any] = {"listed": 0, "read": 0, "left": 0, "trades": 0, "rows_new": 0, "unavailable": 0, "errors": [], "dry_run": repo is None}
    todo = listed(get, today, days, out)
    before = already_read(repo) if repo is not None else set()
    todo, out["listed"] = [r for r in todo if r["number"] not in before], len(todo)
    out["left"] = max(len(todo) - files, 0)
    for start in range(0, len(todo[:files]), BATCH):
        rows, read = [], []
        for told in todo[start:min(start + BATCH, files)]:
            code, body = get(told["url"])
            if code != 200:
                out["unavailable"] += 1
                continue
            try:
                rows += parse_file(body, told, observed_at=now)
            except ed.FactError as exc:
                out["errors"].append(str(exc))          # said once: it is counted as read
            read.append(told["number"])
        out["read"], out["trades"] = out["read"] + len(read), out["trades"] + len(rows)
        if repo is not None and read:
            rows.append(ed.row("owner_trade", today, "*", key=read[0], value=float(len(read)), detail={"read": read}, source=SOURCE, observed_at=now))
            out["rows_new"] += ed.insert(repo, rows)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--days N` (how far back the list is read), `--files N` (most files of one run), `--dry-run`. A real run needs DATABASE_URL. Exit 1 when the list or a file was bad or did not answer."""
    import fundamental_load as fl
    import nse_fundamental_load as nfl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=WEEK)
    parser.add_argument("--files", type=int, default=FILES)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url = os.environ.get("DATABASE_URL", "")
    if not WEEK <= args.days <= MAX_DAYS or not 1 <= args.files <= MAX_FILES or not (args.dry_run or url):
        log.error("--days must be %d..%d, --files 1..%d, and a real run needs DATABASE_URL", WEEK, MAX_DAYS, MAX_FILES)
        return 2
    try:
        get = nfl.make_get(ep.make_opener())
    except nfl.NseBlocked as exc:
        log.error("%s", exc)
        return 1
    now = datetime.now(timezone.utc)
    out = run(get, None if args.dry_run else fl.Db(url), now=now, today=now.astimezone(ed.IST).date(), days=args.days, files=args.files)
    print(json.dumps(out, sort_keys=True))
    return 1 if out["errors"] or out["unavailable"] else 0


if __name__ == "__main__":
    sys.exit(main())

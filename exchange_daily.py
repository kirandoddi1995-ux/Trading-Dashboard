"""Free NSE daily files -> `quant_app.exchange_daily_facts`: delivery %, the F&O ban list, bulk and block deals, NIFTY 500 membership changes, participant-wise F&O open interest.

WHY: these are the cheap, official, point-in-time facts the research studies could not see (delivery %, ban status, big-client prints, index adds and drops).
They are stored, not traded on: a signal from any of them needs its own pre-registration first. Nothing here places orders or touches the app.

Runs on GitHub Actions (`exchange-daily` workflow): NSE refuses the sandbox but serves Actions. Parsers are pure and strict: a changed header or a figure that cannot be
real raises `FactError` (the run fails loudly) instead of storing a guess. A dash for delivery means "not reported" (trade-for-trade series) and is skipped, never stored as zero.
Insert-only; the key is (kind, trade_date, symbol, key), so a re-run adds nothing. Dry run (the workflow default) fetches and parses, writes nothing, prints counts only.
Free: no key, no credits. Delivery is kept for NIFTY 500 members only (about 500 rows a day) to stay inside the storage budget.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import math
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

import exchange_probe as ep
import fundamental_load as fl
import nse_fundamental_load as nfl
import nse_industry

log = logging.getLogger("exchange_daily")
IST = timezone(timedelta(hours=5, minutes=30))
ARCHIVE = "https://nsearchives.nseindia.com/"
SOURCE_DELIVERY = "nse-archives/sec_bhavdata_full"
SOURCE_BAN = "nse-archives/fo_secban"
SOURCE_BULK = "nse-archives/bulk"
SOURCE_BLOCK = "nse-archives/block"
SOURCE_INDEX = "nse-archives/ind_nifty500list"
SOURCE_PARTICIPANT = "nse-archives/fao_participant_oi"
BULK_URL = ARCHIVE + "content/equities/bulk.csv"
BLOCK_URL = ARCHIVE + "content/equities/block.csv"
KINDS = ("delivery", "fo_ban", "fo_ban_file", "bulk_deal", "block_deal", "index_add", "index_drop", "participant_oi",
         "surveillance", "price_band", "short_sale", "lending", "mwpl", "fo_chain", "cash_flow", "holder_filing", "results_date", "pre_open", "margin", "ex_date", "index_close",   # exchange_extras.py
         "etf", "ipo", "currency",   # other_segments.py
         "notice",   # company_notices.py
         "owner_trade",   # promoter_trades.py
         "closing_auction",   # closing_auction.py
         "alert")   # shortlist_alerts.py
MIN_COVERAGE = 0.8             # a delivery file naming under 80% of the universe is partial or the wrong file
MAX_DAYS_BACK = 40             # per run: about 20,000 rows, inside the storage admission allowance
SYMBOL = re.compile(r"[A-Z0-9&_.-]{1,20}")
ISIN = re.compile(r"IN[A-Z0-9]{10}")
SERIES = re.compile(r"[A-Z0-9]{1,3}")        # EQ for shares, other short codes for REITs and InvITs in the list
MEMBERS_RANGE = (500, 510)     # 500 stocks, and for some days after a demerger the new companies too; a list that lost rows would be stored as removals, so a shorter one is refused
STAND_IN = "DUMMY"             # NSE lists a demerged company under DUMMY... until its shares trade: no stock yet
# One statement for a whole day: a round trip per row made a 19-day load run past the job's time limit.
INSERT_SQL = """INSERT INTO quant_app.exchange_daily_facts (kind, trade_date, symbol, key, value, qty, detail, source, observed_at)
SELECT kind, trade_date, symbol, key, value, qty, detail, source, observed_at FROM jsonb_to_recordset(%s::jsonb)
AS r(kind text, trade_date date, symbol text, key text, value numeric, qty numeric, detail jsonb, source text, observed_at timestamptz)
ON CONFLICT (kind, trade_date, symbol, key) DO NOTHING"""


class FactError(ValueError):
    """A file that is not what it should be (header changed, impossible figure, wrong day). Never retried, never stored."""


def closed(day: date) -> bool:
    """Whether the reviewed calendar says the exchange was shut that day; a year without a calendar counts as open, so its bad files are still reported."""
    from nifty_session_calendar import cash_session
    try:
        return bool(cash_session(day)["kind"] == "CLOSED")
    except ValueError:
        return False


def delivery_url(day: date) -> str:
    """The security-wise bhavcopy with delivery for `day`."""
    return f"{ARCHIVE}products/content/sec_bhavdata_full_{day:%d%m%Y}.csv"


def row(kind: str, day: date, symbol: str, *, source: str, observed_at: datetime, key: str = "", value: float | None = None,
        qty: float | None = None, detail: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """One fact row; kind, symbol and the finite numbers are checked here so no producer can store a bad one."""
    if kind not in KINDS:
        raise FactError(f"unknown kind {kind!r}")
    if symbol != "*" and not SYMBOL.fullmatch(symbol):
        raise FactError(f"bad symbol {symbol!r}")
    for number in (value, qty):
        if number is not None and not math.isfinite(number):
            raise FactError("non-finite figure")
    return {"kind": kind, "trade_date": day, "symbol": symbol, "key": key, "value": value, "qty": qty, "source": source, "observed_at": observed_at,
            "detail": json.dumps(detail, sort_keys=True, separators=(",", ":")) if detail else None}


def _table(raw: bytes, needed: Sequence[str], what: str, *, aliases: Mapping[str, str] | None = None,
           skip: Callable[[list[str]], bool] | None = None) -> list[dict[str, str]]:
    """CSV rows keyed by normalised header (upper case, spaces and punctuation removed). Every `needed` column must exist, no two columns may
    normalise to the same name, and every record must be exactly as wide as the header (extra cells only if empty): otherwise FactError, so a
    changed or truncated file is refused. `skip` names records that are not data (a 'no records' line)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise FactError(f"{what}: not UTF-8") from None
    try:
        reader = csv.reader(io.StringIO(text), strict=True)          # a file cut inside a quoted cell is an error, not a shorter cell
        header = next(reader, None)
        if not header:
            raise FactError(f"{what}: empty file")
        names = [re.sub(r"[^A-Z0-9]", "", h.upper()) for h in header]
        names = [(aliases or {}).get(n, n) for n in names]
        missing = [n for n in needed if n not in names]
        if missing:
            raise FactError(f"{what}: header changed, missing {missing}")
        if len(set(names)) != len(names):
            raise FactError(f"{what}: header changed, duplicate columns after normalising")
        out = []
        for cells in reader:
            if not cells or not any(c.strip() for c in cells) or (skip is not None and skip(cells)):
                continue
            if len(cells) < len(names) or any(c.strip() for c in cells[len(names):]):
                raise FactError(f"{what}: a record has {len(cells)} cells, the header {len(names)} (partial file?)")
            out.append(dict(zip(names, (c.strip() for c in cells))))
    except csv.Error as exc:
        raise FactError(f"{what}: unreadable CSV ({exc})") from None
    return out


def _number(text: str, what: str) -> float | None:
    """A non-negative finite number, None for a dash or blank (not reported); anything else is a FactError."""
    if text in ("", "-"):
        return None
    try:
        value = float(text.replace(",", ""))
    except ValueError:
        raise FactError(f"{what}: unreadable figure {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise FactError(f"{what}: impossible figure {text!r}")
    return value


def _day(text: str, what: str) -> date:
    """dd-Mon-yyyy in any letter case."""
    try:
        return datetime.strptime(text.strip().title(), "%d-%b-%Y").date()
    except ValueError:
        raise FactError(f"{what}: unreadable date {text!r}") from None


def parse_delivery(raw: bytes, day: date, universe: Iterable[str] | None, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Delivery rows (value = delivery % of traded quantity, qty = delivered quantity) for series EQ of `universe` members on `day`.
    A row dated other than `day`, delivery above traded quantity or a percentage outside 0-100 is a FactError; a dash is skipped; a file naming
    under MIN_COVERAGE of the universe is a FactError (partial or wrong file)."""
    wanted = set(universe) if universe is not None else None
    out: dict[str, dict[str, Any]] = {}
    for cells in _table(raw, ("SYMBOL", "SERIES", "DATE1", "TTLTRDQNTY", "DELIVQTY", "DELIVPER"), "delivery file"):
        if cells["SERIES"] != "EQ" or (wanted is not None and cells["SYMBOL"] not in wanted):
            continue
        if _day(cells["DATE1"], "delivery file") != day:
            raise FactError(f"delivery file row dated {cells['DATE1']}, expected {day}")
        traded, delivered, pct = (_number(cells[k], "delivery file") for k in ("TTLTRDQNTY", "DELIVQTY", "DELIVPER"))
        if delivered is None or pct is None:
            continue
        if pct > 100 or traded is None or delivered > traded:
            raise FactError(f"delivery file: {cells['SYMBOL']} delivery above traded quantity or above 100%")
        if cells["SYMBOL"] in out:
            raise FactError(f"delivery file: {cells['SYMBOL']} twice in series EQ")
        extra = {k: _number(cells.get(col, ""), "delivery file") for k, col in (("trades", "NOOFTRADES"), ("turnover_lacs", "TURNOVERLACS"))}
        out[cells["SYMBOL"]] = row("delivery", day, cells["SYMBOL"], source=SOURCE_DELIVERY, observed_at=observed_at, value=pct, qty=delivered,
                                   detail={k: v for k, v in extra.items() if v is not None})
    if wanted and len(out) < MIN_COVERAGE * len(wanted):
        raise FactError(f"delivery file covers {len(out)} of {len(wanted)} universe stocks")
    return list(out.values())


PARTICIPANTS = ("CLIENT", "DII", "FII", "PRO")
PARTICIPANT_TOLERANCE = 5   # NSE's own 18 Dec 2026 file has Pro shorts 1 contract off their printed total; more than 5 is damage
PARTICIPANT_TITLE = re.compile(r"as on\s+([A-Za-z]{3,9}\s+\d{1,2},\s*\d{4})", re.IGNORECASE)
PARTICIPANT_LONG = ("FUTUREINDEXLONG", "FUTURESTOCKLONG", "OPTIONINDEXCALLLONG", "OPTIONINDEXPUTLONG", "OPTIONSTOCKCALLLONG", "OPTIONSTOCKPUTLONG")
PARTICIPANT_SHORT = tuple(name.replace("LONG", "SHORT") for name in PARTICIPANT_LONG)


def participant_url(day: date) -> str:
    """NSE's participant-wise open interest file (contracts held long and short by Client, DII, FII and Pro) for `day`."""
    return f"{ARCHIVE}content/nsccl/fao_participant_oi_{day:%d%m%Y}.csv"


def parse_participant_oi(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """12 rows per participant (symbol CLIENT / DII / FII / PRO, key = the column, value = contracts) from the file whose first line is a title dated `day`.
    A title for another day, a changed header, a missing or repeated participant, a participant whose long (or short) columns do not add to its
    total (within 5 contracts: the real file is sometimes 1 off), a TOTAL row that is not the sum of the four, or total long different from total short is a FactError, and nothing is stored."""
    head, _, body = raw.partition(b"\n")
    try:
        title = PARTICIPANT_TITLE.search(head.decode("utf-8-sig"))
    except UnicodeError:
        raise FactError("participant OI file: not UTF-8") from None
    if title is None:
        raise FactError("participant OI file: no 'as on <date>' title line")
    text = re.sub(r"\s+", " ", title[1]).replace(", ", ",").title()
    for fmt in ("%b %d,%Y", "%B %d,%Y"):
        try:
            titled = datetime.strptime(text, fmt).date()
            break
        except ValueError:
            continue
    else:
        raise FactError(f"participant OI file: unreadable title date {title[1]!r}")
    if titled != day:
        raise FactError(f"participant OI file is dated {titled}, expected {day}")
    columns = PARTICIPANT_LONG + PARTICIPANT_SHORT
    seen: dict[str, dict[str, float]] = {}
    for cells in _table(body, ("CLIENTTYPE",) + columns + ("TOTALLONGCONTRACTS", "TOTALSHORTCONTRACTS"), "participant OI file"):
        who = cells["CLIENTTYPE"].upper()
        if who not in PARTICIPANTS + ("TOTAL",):
            raise FactError(f"participant OI file: unknown client type {cells['CLIENTTYPE']!r}")
        if who in seen:
            raise FactError(f"participant OI file: {who} twice")
        figures = {c: _number(cells[c], "participant OI file") for c in columns + ("TOTALLONGCONTRACTS", "TOTALSHORTCONTRACTS")}
        if any(v is None for v in figures.values()):
            raise FactError(f"participant OI file: {who} has an empty figure")
        if (abs(sum(figures[c] for c in PARTICIPANT_LONG) - figures["TOTALLONGCONTRACTS"]) > PARTICIPANT_TOLERANCE
                or abs(sum(figures[c] for c in PARTICIPANT_SHORT) - figures["TOTALSHORTCONTRACTS"]) > PARTICIPANT_TOLERANCE):
            raise FactError(f"participant OI file: {who} columns do not add to its total")
        seen[who] = figures
    if set(seen) != set(PARTICIPANTS) | {"TOTAL"}:
        raise FactError(f"participant OI file: expected Client, DII, FII, Pro and Total, got {sorted(seen)}")
    for c in columns + ("TOTALLONGCONTRACTS", "TOTALSHORTCONTRACTS"):
        if abs(sum(seen[p][c] for p in PARTICIPANTS) - seen["TOTAL"][c]) > PARTICIPANT_TOLERANCE:
            raise FactError(f"participant OI file: TOTAL {c} is not the sum of the four participants")
    if abs(seen["TOTAL"]["TOTALLONGCONTRACTS"] - seen["TOTAL"]["TOTALSHORTCONTRACTS"]) > PARTICIPANT_TOLERANCE:
        raise FactError("participant OI file: total long differs from total short")
    return [row("participant_oi", day, who, source=SOURCE_PARTICIPANT, observed_at=observed_at, key=c, value=seen[who][c]) for who in PARTICIPANTS for c in columns]


def ban_url(day: date) -> str:
    """NSE's dated F&O ban file (the list in force for trade date `day`)."""
    return f"{ARCHIVE}archives/fo/sec_ban/fo_secban_{day:%d%m%Y}.csv"


BAN_TITLE = re.compile(r"Securities in Ban For Trade Date (\d{2}-[A-Z]{3}-\d{4}):?", re.IGNORECASE)


def parse_ban(raw: bytes, day: date) -> list[str]:
    """The banned symbols in NSE's file: a title line naming the trade date (it must be `day`), then `n,SYMBOL` lines numbered 1, 2, 3... An empty list is a
    title and nothing else (or a 'no securities' line). Anything else, including a wrong date, a gap in the numbering, a bad or repeated symbol or an
    extra cell, is a FactError."""
    try:
        lines = [ln.strip() for ln in raw.decode("utf-8-sig").splitlines() if ln.strip()]
    except UnicodeError:
        raise FactError("ban file: not UTF-8") from None
    title = BAN_TITLE.fullmatch(lines[0]) if lines else None
    if title is None:
        raise FactError("ban file: title line changed or file empty")
    if _day(title.group(1), "ban file") != day:
        raise FactError(f"ban file is for {title.group(1)}, expected {day}")
    if len(lines) == 2 and "," not in lines[1] and "NOSECURIT" in re.sub(r"[^A-Z]", "", lines[1].upper()):
        return []                                   # the no-securities notice is valid only as the file's sole body line
    symbols: list[str] = []
    for line in lines[1:]:
        cells = [c.strip() for c in line.split(",")]
        if len(cells) != 2 or cells[0] != str(len(symbols) + 1) or not SYMBOL.fullmatch(cells[1]) or cells[1] in symbols:
            raise FactError(f"ban file: unexpected line {line!r}")
        symbols.append(cells[1])
    return symbols


def ban_rows(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One `fo_ban` row per banned symbol plus one `fo_ban_file` row (symbol '*', value = how many, detail = the file's hash) so a day with nobody banned is still a recorded day."""
    rows = [row("fo_ban", day, s, source=SOURCE_BAN, observed_at=observed_at, value=1.0) for s in sorted(parse_ban(raw, day))]
    return [row("fo_ban_file", day, "*", source=SOURCE_BAN, observed_at=observed_at, value=float(len(rows)), detail={"sha256": hashlib.sha256(raw).hexdigest()}), *rows]


def parse_deals(raw: bytes, kind: str, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Bulk or block deal rows (value = trade price, qty = quantity, key = hash of the deal, detail = client, side, name). The file carries its own dates.
    A file with only a header or a 'no records' line is no deals, not an error; any other record that is short, long or has a bad symbol is a FactError."""
    if kind not in ("bulk_deal", "block_deal"):
        raise FactError(f"not a deal kind: {kind!r}")
    source = SOURCE_BULK if kind == "bulk_deal" else SOURCE_BLOCK
    aliases = {"TRADEPRICEWGHTAVGPRICE": "PRICE", "TRADEPRICE": "PRICE", "QUANTITYTRADED": "QTY", "BUYSELL": "SIDE"}
    out, seen = [], {}
    no_records = lambda cells: "NORECORD" in re.sub(r"[^A-Z]", "", cells[0].upper()) and not any(c.strip() for c in cells[1:])
    for cells in _table(raw, ("DATE", "SYMBOL", "CLIENTNAME", "SIDE", "QTY", "PRICE"), f"{kind} file", aliases=aliases, skip=no_records):
        if not SYMBOL.fullmatch(cells["SYMBOL"]):
            raise FactError(f"{kind} file: bad symbol {cells['SYMBOL']!r}")
        side = cells["SIDE"].upper()
        if side not in ("BUY", "SELL"):
            raise FactError(f"{kind} file: side {cells['SIDE']!r}")
        day, qty, price = _day(cells["DATE"], f"{kind} file"), _number(cells["QTY"], f"{kind} file"), _number(cells["PRICE"], f"{kind} file")
        if not qty or not price:
            raise FactError(f"{kind} file: deal without quantity or price")
        client = re.sub(r"\s+", " ", cells["CLIENTNAME"]).upper()
        key = hashlib.sha256(f"{cells['SYMBOL']}|{client}|{side}|{qty}|{price}".encode()).hexdigest()[:12]
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            key = f"{key}-{seen[key]}"                          # two identical deals in one file stay two rows; the same file read again gives the same keys
        out.append(row(kind, day, cells["SYMBOL"], source=source, observed_at=observed_at, key=key, value=price, qty=qty,
                       detail={"client": client, "side": side, "name": re.sub(r"\s+", " ", cells.get("SECURITYNAME", ""))}))
    return out


def parse_members(text: str) -> set[str]:
    """The NIFTY 500 constituents, strictly: needs Symbol, Series and ISIN Code columns; every record must be whole, series EQ, a valid symbol, a short series code (REITs are not EQ) and a valid ISIN,
    no symbol twice, and the count (without the stand-ins of a demerger) within MEMBERS_RANGE. Any doubt is a FactError, because a missing row would be stored as a removal from the index."""
    members: set[str] = set()
    for cells in _table(text.encode("utf-8"), ("SYMBOL", "SERIES", "ISINCODE"), "NIFTY 500 list"):
        symbol = cells["SYMBOL"]
        if symbol.startswith(STAND_IN):
            continue
        if not SYMBOL.fullmatch(symbol) or not SERIES.fullmatch(cells["SERIES"]) or not ISIN.fullmatch(cells["ISINCODE"]):
            raise FactError(f"NIFTY 500 list: bad row for {symbol!r} (series {cells['SERIES']!r}, ISIN {cells['ISINCODE']!r})")
        if symbol in members:
            raise FactError(f"NIFTY 500 list: {symbol} twice")
        members.add(symbol)
    if not MEMBERS_RANGE[0] <= len(members) <= MEMBERS_RANGE[1]:
        raise FactError(f"NIFTY 500 list: {len(members)} members, expected {MEMBERS_RANGE[0]}-{MEMBERS_RANGE[1]}")
    return members


def event_key(observed_at: datetime) -> str:
    """Key of an index change: the moment it was seen, so a symbol that leaves and re-joins on one day stores both events."""
    return f"{observed_at:%Y%m%dT%H%M%S%f}"


def membership_rows(old: Iterable[str] | None, new: Iterable[str], day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """NIFTY 500 changes against the set stored so far: `index_add` for symbols that joined, `index_drop` for those that left.
    With no stored set (`old` None) every member is written once as an add with key 'base'. An empty new list is a FactError."""
    new_set = set(new)
    if not new_set:
        raise FactError("index list is empty")
    if old is None:
        return [row("index_add", day, s, source=SOURCE_INDEX, observed_at=observed_at, key="base") for s in sorted(new_set)]
    old_set = set(old)
    key = event_key(observed_at)
    return ([row("index_add", day, s, source=SOURCE_INDEX, observed_at=observed_at, key=key) for s in sorted(new_set - old_set)]
            + [row("index_drop", day, s, source=SOURCE_INDEX, observed_at=observed_at, key=key) for s in sorted(old_set - new_set)])


def stored_members(events: Iterable[tuple[str, str, date, datetime]]) -> set[str] | None:
    """Current index set from stored (kind, symbol, trade_date, observed_at) add/drop events: the latest event per symbol (by date, then by the
    moment it was observed) decides; None when nothing is stored."""
    latest: dict[str, tuple[date, datetime, str]] = {}
    seen = False
    for kind, symbol, day, observed in events:
        seen = True
        if symbol not in latest or (day, observed) >= latest[symbol][:2]:
            latest[symbol] = (day, observed, kind)
    return {s for s, (_, _, kind) in latest.items() if kind == "index_add"} if seen else None


def weekdays_back(end: date, count: int) -> list[date]:
    """The `count` weekdays ending on `end`, oldest first. Holidays are found when the file answers 404."""
    out, day = [], end
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


Get = Callable[[str], "tuple[int | None, bytes]"]


def collect(day: date, *, get: Get, universe: Iterable[str], observed_at: datetime, deals: bool = True, errors: list[FactError] | None = None) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """All rows for one trading day and a status per file ('ok', 'missing' for a 404 or for whatever is posted on a holiday, or 'unavailable'); FactError on a bad file.
    Bulk and block files only ever hold the latest trading day, so the caller asks for them (`deals`) once per run. With `errors` given, a bad file is appended there (status 'bad') and the other files are still read and kept, so one bad file never costs the day's other rows; without it the first bad file raises."""
    rows: list[dict[str, Any]] = []
    status: dict[str, str] = {}
    plan: list[tuple[str, str, Callable[[bytes], list[dict[str, Any]]]]] = [
        ("delivery", delivery_url(day), lambda raw: parse_delivery(raw, day, universe, observed_at=observed_at)),
        ("ban", ban_url(day), lambda raw: ban_rows(raw, day, observed_at=observed_at)),
        ("participant_oi", participant_url(day), lambda raw: parse_participant_oi(raw, day, observed_at=observed_at))]
    if deals:
        plan += [("bulk", BULK_URL, lambda raw: parse_deals(raw, "bulk_deal", observed_at=observed_at)),
                 ("block", BLOCK_URL, lambda raw: parse_deals(raw, "block_deal", observed_at=observed_at))]
    for name, url, parse in plan:
        code, body = get(url)
        if code == 404:
            status[name] = "missing"
        elif code == 200:
            try:
                rows += parse(body)                             # an empty 200 is a broken download: the parser refuses it
                status[name] = "ok"
            except FactError as exc:
                if name not in ("bulk", "block") and closed(day):          # those two carry their own day. NSE posts the file of the session before once more on some holidays (25 Dec 2026): no data, no fault
                    status[name] = "missing"
                    continue
                if errors is None:
                    raise
                errors.append(FactError(f"{day} {name}: {exc}"))
                status[name] = "bad"
        else:
            status[name] = "unavailable"
    return rows, status


def load_events(repo: Any) -> list[tuple[str, str, date, datetime]]:
    """Stored (kind, symbol, trade_date, observed_at) index events."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT kind, symbol, trade_date, observed_at FROM quant_app.exchange_daily_facts WHERE kind IN ('index_add','index_drop')")
        return [tuple(r) for r in cur.fetchall()]


def insert(repo: Any, rows: Sequence[Mapping[str, Any]]) -> int:
    """Store the rows in one transaction; returns how many were new. A failure rolls everything back and is raised."""
    if not rows:
        return 0
    body = json.dumps([{**r, "trade_date": r["trade_date"].isoformat(), "observed_at": r["observed_at"].isoformat(), "detail": None if r["detail"] is None else json.loads(r["detail"])} for r in rows])
    with repo.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, (body,))
            new = max(cur.rowcount, 0)
        conn.commit()
    return new


def run(days: Sequence[date], *, get: Get, repo: Any | None, universe: Iterable[str], dry_run: bool, now: datetime, today: date) -> dict[str, Any]:
    """Collect and (unless dry_run) insert. Returns counts only. A FactError on one file leaves only that file unwritten; every other file and day is still collected and stored, and the run raises one FactError after the loop. A refused NIFTY 500 list likewise skips only the index events and the latest-day live universe, so the dated deal files are not lost.
    The live NIFTY 500 list is read first and, when it is whole, is the universe for the latest day's delivery file (earlier days use the committed list). The bulk and block deal files hold only the latest trading day, so they are read once, with the run's last day (a weekend run therefore gets Friday's deals)."""
    universe = list(universe)
    summary: dict[str, Any] = {"days": len(days), "rows_offered": 0, "rows_new": 0, "missing_days": 0, "files_unavailable": 0, "dry_run": dry_run, "per_kind": {}, "file_status": {}}
    code, body = get(nse_industry.URL)
    live: set[str] | None = None
    list_error: FactError | None = None
    if code == 200 and body:
        try:
            live = parse_members(body.decode("utf-8-sig"))
        except UnicodeError:
            list_error = FactError("NIFTY 500 list: not UTF-8")
        except FactError as exc:
            list_error = exc                       # the deal files hold only today, so the day loop still runs; the error is raised after it
    else:
        summary["files_unavailable"] += 1
    errors: list[FactError] = [list_error] if list_error is not None else []
    for day in days:
        rows, status = collect(day, get=get, universe=sorted(live) if live and day == days[-1] else universe, observed_at=now, deals=(day == days[-1]), errors=errors)
        summary["files_unavailable"] += sum(v == "unavailable" for v in status.values())
        summary["missing_days"] += status.get("delivery") == "missing"
        for name, state in status.items():
            counts = summary["file_status"].setdefault(name, {})
            counts[state] = counts.get(state, 0) + 1
        summary["rows_offered"] += len(rows)
        for r in rows:
            summary["per_kind"][r["kind"]] = summary["per_kind"].get(r["kind"], 0) + 1
        if rows and not dry_run:
            summary["rows_new"] += insert(repo, rows)
    if live:
        old = stored_members(load_events(repo)) if repo is not None else None
        rows = membership_rows(old, live, today, observed_at=now)
        summary["index_changes"] = len(rows) if old is not None else 0
        summary["rows_offered"] += len(rows)
        if rows and not dry_run:
            summary["rows_new"] += insert(repo, rows)
    if errors:
        raise FactError("; ".join(str(e) for e in errors))      # the run fails only after every good day was stored
    return summary


def probe_files(get: Get) -> dict[str, Any]:
    """First 160 bytes and status of the files whose layout is only seen on a trading day (the latest ban file and the bulk and block deal files),
    for the dry-run log, so a weekend or past-day dry run still shows their real header."""
    out: dict[str, Any] = {}
    for name, url in (("ban_latest", ARCHIVE + "content/fo/fo_secban.csv"), ("bulk", BULK_URL), ("block", BLOCK_URL)):
        code, body = get(url)
        out[name] = [code, body[:160].decode("utf-8", "replace") if body else ""]
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--days-back N` (weekdays ending today IST, default 1, at most MAX_DAYS_BACK), `--dry-run`. A real run needs DATABASE_URL."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days-back", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not 1 <= args.days_back <= MAX_DAYS_BACK:
        log.error("--days-back must be 1..%d", MAX_DAYS_BACK)
        return 2
    url = os.environ.get("DATABASE_URL", "")
    if not args.dry_run and not url:
        log.error("DATABASE_URL is required for a real run")
        return 2
    universe = sorted(nse_industry.members())
    if not universe:
        log.error("nse_industries.json unusable")
        return 2
    try:
        get = nfl.make_get(ep.make_opener())
    except nfl.NseBlocked as exc:
        log.error("%s", exc)
        return 1
    now = datetime.now(timezone.utc)
    today = now.astimezone(IST).date()
    repo = fl.Db(url) if url and not args.dry_run else None
    try:
        summary = run(weekdays_back(today, args.days_back), get=get, repo=repo, universe=universe, dry_run=args.dry_run, now=now, today=today)
    except FactError as exc:
        log.error("bad file, nothing further written: %s", exc)
        return 1
    if args.dry_run:
        summary["file_probe"] = probe_files(get)
    print(json.dumps(summary, sort_keys=True))
    return 1 if summary["files_unavailable"] else 0     # a required file that did not answer is a failed run (dry or real); a 404 is a holiday, not this


if __name__ == "__main__":
    sys.exit(main())

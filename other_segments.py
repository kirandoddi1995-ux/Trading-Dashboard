"""Exchange-traded funds, new share issues (IPO) and currency futures from NSE's own free lists, for `exchange_extras`. Stored, not traded on; parsers are pure.

Failure model (written before the code):
- A fund's own value (NAV) is told a day late. It is compared with the price of the SAME day: with today's price only when the value is today's, with the close before when it is older. A value older than MAX_NAV_DAYS gives no comparison.
- A fund without a value, a price or a 30-day change keeps a blank there, never zero.
- An IPO without a fixed price yet has no price: blank. A company that listed long ago is left out (LISTED_DAYS), so its later splits cannot distort 'issue price against now'.
- The load also runs in the morning, before the day's prices exist, and a stored row is never replaced: the IPO lists belong to the day of the newest equity file, so a morning or a holiday repeats the evening before and changes nothing. Without a file in FILE_DAYS days nothing is stored.
- A bid page without bids (a small company, bids not open yet) stores nothing and is no error; a page of another shape is one.
- Currency file of another day, or without a dollar future, is refused. Contracts nobody holds are left out: their closing prices are stale.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from typing import Any

import exchange_daily as ed

API = "https://www.nseindia.in/api/"
MIN_FUNDS = 150                  # NSE lists about 370; fewer means a partial answer
MAX_NAV_DAYS = 5
LISTED_DAYS = 180
SHARES = ("Equity", "SME")       # not bonds, REITs or InvITs
FILE_DAYS = 5                    # a long weekend
BID_DAYS = 1                     # the last bids are read on the evening of the last day and once more the day after
BIDDERS = {"1": "institutions", "2": "wealthy investors", "3": "small investors"}
PAIRS = ("USDINR", "EURINR", "GBPINR", "JPYINR", "EURUSD", "GBPUSD", "USDJPY")
CURRENCY_COLUMNS = ("TradDt", "FinInstrmTp", "TckrSymb", "XpryDt", "ClsPric", "PrvsClsgPric", "UndrlygPric", "OpnIntrst", "TtlTradgVol")
Rows = list[dict[str, Any]]
Plan = list[tuple[str, str, Callable[[bytes], Rows]]]


def _json(raw: bytes, what: str) -> Any:
    """The answer, or a FactError."""
    try:
        return json.loads(raw)
    except ValueError:
        raise ed.FactError(f"{what}: not JSON") from None


def _records(answer: Any, what: str) -> list[dict[str, Any]]:
    """A list of records, or a FactError."""
    if not isinstance(answer, list) or not all(isinstance(r, dict) for r in answer):
        raise ed.FactError(f"{what}: not a list of records")
    return answer


def _num(value: Any) -> float | None:
    """A number the exchange wrote, None for its blanks ('-', '', null) and for words."""
    try:
        number = float(str(value).replace(",", "").strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _day(text: Any) -> date | None:
    """'24-DEC-2026' as a date, None for a blank."""
    try:
        return datetime.strptime(str(text).strip()[:11].title(), "%d-%b-%Y").date()
    except ValueError:
        return None


def _round(value: float | None) -> float | None:
    """Two decimals keep the row small."""
    return None if value is None else round(value, 2)


def parse_funds(raw: bytes, *, observed_at: datetime) -> Rows:
    """One row of the day the answer names: symbol -> [price, value of what it holds, price above that value in %, change % of the day, of 30 days, of a year, traded crore, what it follows]."""
    answer = _json(raw, "ETF list")
    records = _records(answer.get("data") if isinstance(answer, dict) else None, "ETF list")
    day, told = _day(answer.get("timestamp")), _day(answer.get("navDate"))
    if day is None:
        raise ed.FactError("ETF list: no date")
    listed = {}
    for r in records:
        price, before, value = (_num(r.get(k)) for k in ("ltP", "prevClose", "nav"))
        same_day = price if told == day else before if told and timedelta(0) < day - told <= timedelta(days=MAX_NAV_DAYS) else None
        above = (same_day / value - 1.0) * 100.0 if same_day and value and value > 0 else None
        turnover = _num(r.get("trdVal"))
        listed[str(r.get("symbol"))] = [_round(price), value, _round(above), _round(_num(r.get("per"))), _round(_num(r.get("perChange30d"))), _round(_num(r.get("perChange365d"))),
                                        None if turnover is None else round(turnover / 1e7, 3), str(r.get("assets") or "").strip()[:60]]
    if len(listed) < MIN_FUNDS:
        raise ed.FactError(f"ETF list: only {len(listed)} funds")
    return [ed.row("etf", day, "*", key="", value=float(len(listed)), detail=dict(sorted(listed.items())), source="nse-api/etf", observed_at=observed_at)]


def parse_closes(raw: bytes, day: date, into: dict[str, float]) -> Rows:
    """Fill `into` with every share's close of `day` from the exchange's equity file, all or none; nothing is stored."""
    found = {}
    for r in _zipped(raw, ("TradDt", "TckrSymb", "ClsPric", "SctySrs"), "equity file"):
        if r["TradDt"] != day.isoformat():
            raise ed.FactError(f"equity file: a row of {r['TradDt']}")
        if r["SctySrs"] in ("EQ", "BE", "BZ", "SM", "ST", "SZ") and (close := _num(r["ClsPric"])):
            found[r["TckrSymb"]] = close
    if not found:
        raise ed.FactError("equity file: no share")
    into.update(found)
    return []


def parse_coming(raw: bytes, today: date, *, observed_at: datetime) -> Rows:
    """One row: symbol -> [company, 'Equity' or 'SME', first day, last day, price range, kind of issue] of the issues that open soon. An empty list is stored with value 0: a recorded 'none'."""
    listed = {}
    for r in _records(_json(raw, "coming issues"), "coming issues"):
        first, last = _day(r.get("issueStartDate")), _day(r.get("issueEndDate"))
        if first and last and r.get("series") in SHARES:
            listed[str(r["symbol"])] = [str(r.get("companyName") or "")[:80], r["series"], first.isoformat(), last.isoformat(), str(r.get("issuePrice") or ""), str(r.get("issueType") or "")]
    return [ed.row("ipo", today, "*", key="coming", value=float(len(listed)), detail=dict(sorted(listed.items())), source="nse-api/all-upcoming-issues", observed_at=observed_at)]


def parse_past(raw: bytes, today: date, closes: Mapping[str, float], *, observed_at: datetime) -> Rows:
    """One row: symbol -> [company, 'Equity' or 'SME', first day, last day, price range, issue price, listing day, last close] of the issues of the last LISTED_DAYS days."""
    listed = {}
    for r in _records(_json(raw, "past issues"), "past issues"):
        first, last, on = _day(r.get("ipoStartDate")), _day(r.get("ipoEndDate")), _day(r.get("listingDate"))
        if first and last and r.get("securityType") in SHARES and today - last <= timedelta(days=LISTED_DAYS):
            symbol = str(r["symbol"])
            listed[symbol] = [str(r.get("company") or r.get("companyName") or "")[:80], r["securityType"], first.isoformat(), last.isoformat(), str(r.get("priceRange") or ""),
                              _num(r.get("issuePrice")), on.isoformat() if on else None, closes.get(symbol) if on else None]
    if not listed:
        raise ed.FactError(f"past issues: none in {LISTED_DAYS} days")
    return [ed.row("ipo", today, "*", key="past", value=float(len(listed)), detail=dict(sorted(listed.items())), source="nse-api/public-past-issues", observed_at=observed_at)]


def parse_bids(raw: bytes, symbol: str, today: date, *, observed_at: datetime) -> Rows:
    """How many times each group asked for the shares kept for it: {'institutions': 1.3, ...}; `value` is the total."""
    answer = _json(raw, "bids")
    if not isinstance(answer, dict):
        raise ed.FactError("bids: not a record")
    times, total = {}, None
    for r in _records(answer.get("bidDetails") or [], "bids"):
        n = _num(r.get("noOfTime"))
        if n is None:
            continue
        if str(r.get("category")).strip().casefold() == "total":
            total = round(n, 2)
        elif name := BIDDERS.get(str(r.get("srNo")).strip()):
            times[name] = round(n, 2)
    return [ed.row("ipo", today, symbol, key="bids", value=total, detail=times, source="nse-api/ipo-detail", observed_at=observed_at)] if times and total is not None else []


def open_issues(raw: bytes, today: date) -> list[tuple[str, str]]:
    """(symbol, series) of the issues whose bids are worth reading: open now, or closed at most BID_DAYS ago. For the lists of current and of past issues."""
    out = []
    for r in _records(_json(raw, "issues"), "issues"):
        last = _day(r.get("ipoEndDate") or r.get("issueEndDate"))
        if last and today - last <= timedelta(days=BID_DAYS) and (kind := r.get("securityType") or r.get("series")) in (*SHARES, "EQ") and re.fullmatch(r"[A-Z0-9&_.-]{1,20}", str(r.get("symbol"))):
            out.append((str(r["symbol"]), "SME" if kind == "SME" else "EQ"))
    return out


def _zipped(raw: bytes, needed: tuple[str, ...], what: str) -> list[dict[str, str]]:
    """The rows of the one CSV in the zip."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            if len(names) != 1 or z.getinfo(names[0]).file_size > 60_000_000:
                raise ed.FactError(f"{what}: not one file of the usual size")
            reader = csv.DictReader(io.StringIO(z.read(names[0]).decode("utf-8-sig")))
            rows = list(reader)
    except (zipfile.BadZipFile, UnicodeError):
        raise ed.FactError(f"{what}: unreadable zip") from None
    if missing := [n for n in needed if n not in (reader.fieldnames or [])]:
        raise ed.FactError(f"{what}: header changed, missing {missing}")
    if any(r[n] is None for r in rows for n in needed):
        raise ed.FactError(f"{what}: a record is cut short")
    return rows


def currency_url(day: date) -> str:
    """NSE's end-of-day file of currency contracts."""
    return f"{ed.ARCHIVE}archives/cd/bhav/BhavCopy_NSE_CD_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def closes_url(day: date) -> str:
    """NSE's end-of-day file of shares."""
    return f"{ed.ARCHIVE}content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def parse_currency(raw: bytes, day: date, *, observed_at: datetime) -> Rows:
    """One row: pair -> [reference rate, nearest future held after today, its change %, its last day, open contracts of all months, contracts traded]."""
    found: dict[str, list[dict[str, str]]] = {}
    for r in _zipped(raw, CURRENCY_COLUMNS, "currency file"):
        if r["TradDt"] != day.isoformat():
            raise ed.FactError(f"currency file: a row of {r['TradDt']}")
        if r["FinInstrmTp"] == "CDF" and r["TckrSymb"] in PAIRS and (_num(r["OpnIntrst"]) or 0) > 0:
            found.setdefault(r["TckrSymb"], []).append(r)
    if "USDINR" not in found:
        raise ed.FactError("currency file: no dollar future")
    listed = {}
    for pair, rows in sorted(found.items()):
        later = sorted((r for r in rows if r["XpryDt"] > day.isoformat()), key=lambda r: r["XpryDt"])
        if later and (close := _num(later[0]["ClsPric"])):
            before = _num(later[0]["PrvsClsgPric"])
            listed[pair] = [_num(later[0]["UndrlygPric"]) or None, close, round((close / before - 1.0) * 100.0, 2) if before else None, later[0]["XpryDt"],
                            sum(_num(r["OpnIntrst"]) or 0 for r in later), sum(_num(r["TtlTradgVol"]) or 0 for r in later)]
    return [ed.row("currency", day, "*", key="", value=float(len(listed)), detail=listed, source="nse-archives/BhavCopy_NSE_CD", observed_at=observed_at)]


def latest_plan(today: date, *, observed_at: datetime) -> Plan:
    """The lists that only hold the present. The bid pages are added while the plan runs, because the lists before them name the open issues; the equity files come first: the newest one gives the closes and the day of the IPO lists."""
    closes: dict[str, float] = {}
    of: list[date] = []          # the day of the newest equity file, once it is read
    asked: set[str] = set()
    plan: Plan = []

    def newest(raw: bytes, day: date) -> Rows:
        """The closes of the first file that answers; older ones are passed over."""
        if not of:
            parse_closes(raw, day, closes)
            of.append(day)
        return []

    def bids(raw: bytes) -> None:
        """Ask for the bid page of each open issue once."""
        for symbol, series in open_issues(raw, of[0]) if of else ():
            if symbol not in asked:
                asked.add(symbol)
                plan.append(("ipo_bids", f"{API}ipo-detail?symbol={symbol.replace('&', '%26')}&series={series}", lambda page, s=symbol: parse_bids(page, s, of[0], observed_at=observed_at)))

    def current(raw: bytes) -> Rows:
        """Open issues: only their bids are stored."""
        bids(raw)
        return []

    def past(raw: bytes) -> Rows:
        """Finished issues, and the last bids of those that have just closed."""
        rows = parse_past(raw, of[0], closes, observed_at=observed_at) if of else []
        bids(raw)
        return rows
    plan += [("closes", closes_url(day), lambda raw, d=day: newest(raw, d)) for day in ed.weekdays_back(today, FILE_DAYS)[::-1]]
    plan += [("funds", API + "etf", lambda raw: parse_funds(raw, observed_at=observed_at)),
             ("ipo_coming", API + "all-upcoming-issues?category=ipo", lambda raw: parse_coming(raw, of[0], observed_at=observed_at) if of else []),
             ("ipo_current", API + "ipo-current-issue", current),
             ("ipo_past", API + "public-past-issues", past)]
    return plan

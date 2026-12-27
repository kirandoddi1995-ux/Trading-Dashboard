"""More free NSE daily files for `exchange_daily`: surveillance lists and series, circuit bands, short selling, stock lending, position limits, F&O figures per underlying, margin parameters,
index closes, FII / DII cash flows, large-holder filings, results dates, corporate actions (ex-dates), the pre-open auction, with `company_notices` the news that matters, and with `other_segments` ETFs, IPOs and currency futures.

Stored, not traded on. Parsers are pure and strict like `exchange_daily`'s: a changed header, a wrong day or an impossible figure raises FactError and nothing of that file is stored.
Lists that cover many stocks are stored as ONE row (symbol '*') whose detail maps symbol -> value, so a day costs a few kilobytes. A list that is empty is stored with value 0: a recorded 'nobody', not a gap.
Corporate actions: one market-wide answer covers every share, so nothing waits for a turn. Each past ex-date is one row; those near today are also one '*' calendar per reading.
Large-holder filings keep the promoter flag and the size, never the person's name.
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import os
import re
import sys
import zipfile
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Any

import company_notices as notices
import promoter_trades as owners
import exchange_daily as ed
import fo_chain
import index_analytics as ia
import other_segments as segments
import span_margin as margin

log = logging.getLogger("exchange_extras")

A = ed.ARCHIVE
API = "https://www.nseindia.in/api/"
EQUITY_SERIES = ("EQ", "BE", "BZ", "SM", "ST", "SZ")
NOT_LISTED = ("100", "", "NA", "-")          # NSE writes 100 for 'not under this measure'
MEASURES = {"GSM": "GSM", "LONGTERMADDITIONALSURVEILLANCEMEASURELONGTERMASM": "LTASM", "SHORTTERMADDITIONALSURVEILLANCEMEASURESHORTTERMASM": "STASM", "ESM": "ESM",
            "INSOLVENCYRESOLUTIONPROCESSIRP": "INSOLVENCY"}
MIN_LISTED = 2000               # NSE lists over 3,000 securities; fewer means a partial file
RESULT_DAYS_AHEAD = 30
ACTION_SERIES = (*EQUITY_SERIES, "IV", "RR")         # with REITs and InvITs; government bonds left out
ACTION_YEAR = 365                # days per request
ACTION_DAYS_AHEAD, ACTION_RECENT = 45, 7
MEETING = re.compile(r"(annual|extra\W*ordinary) general meeting", re.I)          # on its own it pays and changes nothing
MIN_ACTIONS = 500                # a year holds over 2,000; fewer means a partial answer
MAX_ACTION_YEARS = 10
MIN_INDICES = 80                # NSE publishes about 140
MAX_INDEX_DAYS = 400            # one small file a day: a year and a half of closes in about two megabytes
MAX_DAYS_BACK = 60              # about 0.2 MB a day


def _map_row(kind: str, day: date, key: str, listed: Mapping[str, Any], *, source: str, observed_at: datetime) -> dict[str, Any]:
    """One '*' row holding a whole list."""
    return ed.row(kind, day, "*", key=key, value=float(len(listed)), detail=dict(sorted(listed.items())), source=source, observed_at=observed_at)


def parse_surveillance(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One row per surveillance measure (symbol -> NSE's stage code) and one for series other than EQ (symbol -> series). The file has no date inside, so its name is trusted."""
    rows = ed._table(raw, ("SYMBOL", "SERIES", *MEASURES), "surveillance file")
    kept = [r for r in rows if r["SERIES"] in EQUITY_SERIES]
    if len(kept) < MIN_LISTED:
        raise ed.FactError(f"surveillance file: only {len(kept)} shares")
    lists: dict[str, dict[str, Any]] = {name: {} for name in (*MEASURES.values(), "SERIES")}
    for r in kept:
        for column, name in MEASURES.items():
            if r[column] not in NOT_LISTED:
                lists[name][r["SYMBOL"]] = r[column]
        if r["SERIES"] != "EQ":
            lists["SERIES"][r["SYMBOL"]] = r["SERIES"]
    return [_map_row("surveillance", day, name, listed, source="nse-archives/REG1_IND", observed_at=observed_at) for name, listed in lists.items()]


def parse_bands(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Circuit bands other than the usual 20% (symbol -> 2, 5 or 10; 0 = no fixed band, as for F&O stocks)."""
    kept = [r for r in ed._table(raw, ("SYMBOL", "SERIES", "BAND"), "band file") if r["SERIES"] in EQUITY_SERIES]
    if len(kept) < MIN_LISTED:
        raise ed.FactError(f"band file: only {len(kept)} shares")
    bands: dict[str, int] = {}
    for r in kept:
        text = r["BAND"].upper()
        band = 0 if text.startswith("NO") else int(text) if text in ("2", "5", "10", "20", "40") else None
        if band is None:
            raise ed.FactError(f"band file: band {r['BAND']!r}")
        if band != 20:
            bands[r["SYMBOL"]] = band
    return [_map_row("price_band", day, "", bands, source="nse-archives/sec_list", observed_at=observed_at)]


def parse_short_sales(raw: bytes, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Reported short sales in shares, filed under the trade date the file itself names (the session before)."""
    sold: dict[str, float] = {}
    days = set()
    for r in ed._table(raw, ("SYMBOLNAME", "TRADEDATE", "QUANTITY"), "short selling file"):
        days.add(ed._day(r["TRADEDATE"], "short selling file"))
        sold[r["SYMBOLNAME"]] = sold.get(r["SYMBOLNAME"], 0.0) + (ed._number(r["QUANTITY"], "short selling file") or 0.0)
    if len(days) > 1:
        raise ed.FactError("short selling file: more than one trade date")
    return [_map_row("short_sale", days.pop(), "", sold, source="nse-archives/shortselling", observed_at=observed_at)] if days else []


def parse_lending(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Shares out on loan at the end of the day, added over the lending months."""
    lent: dict[str, float] = {}
    for r in ed._table(raw, ("SECURITY", "OUTSTANDINGQUANTITYATTHEENDOFTHEDAY"), "stock lending file"):
        lent[r["SECURITY"]] = lent.get(r["SECURITY"], 0.0) + (ed._number(r["OUTSTANDINGQUANTITYATTHEENDOFTHEDAY"], "stock lending file") or 0.0)
    return [_map_row("lending", day, "", lent, source="nse-archives/slb_openpos", observed_at=observed_at)]


def parse_limits(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """How much of the market-wide position limit is used, in % (future-equivalent open interest over the limit): a stock enters the F&O ban above 95."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if len(names) != 1 or z.getinfo(names[0]).file_size > 5_000_000:
                raise ed.FactError("position limit file: not one CSV")
            text = z.read(names[0])
    except zipfile.BadZipFile:
        raise ed.FactError("position limit file: not a zip") from None
    used = {}
    for r in ed._table(text, ("DATE", "NSESYMBOL", "MWPL", "FUTUREEQUIVALENTOPENINTEREST"), "position limit file"):
        if ed._day(r["DATE"], "position limit file") != day:
            raise ed.FactError(f"position limit file: row dated {r['DATE']}, expected {day}")
        limit, held = ed._number(r["MWPL"], "position limit file"), ed._number(r["FUTUREEQUIVALENTOPENINTEREST"], "position limit file")
        if not limit or held is None:
            raise ed.FactError(f"position limit file: no limit for {r['NSESYMBOL']}")
        used[r["NSESYMBOL"]] = round(held / limit * 100.0, 2)
    if not used:
        raise ed.FactError("position limit file: no stocks")
    return [_map_row("mwpl", day, "", used, source="nse-archives/combineoi", observed_at=observed_at)]


def parse_chain(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One row per F&O underlying (see `fo_chain`)."""
    try:
        found = fo_chain.facts(raw, day)
    except fo_chain.ChainError as exc:
        raise ed.FactError(f"F&O file: {exc}") from None
    return [ed.row("fo_chain", day, name, detail=figures, source="nse-archives/BhavCopy_NSE_FO", observed_at=observed_at) for name, figures in found.items()]


def _records(raw: bytes, what: str, field: str | None = None) -> list[dict[str, Any]]:
    """The answer's list of records (the whole body, or its `field`); any other shape, such as an error object, is a FactError. A missing or null field is an empty list."""
    try:
        answer = json.loads(raw)
    except ValueError:
        raise ed.FactError(f"{what}: not JSON") from None
    if field is not None:
        answer = (answer.get(field) or []) if isinstance(answer, dict) else None
    if not isinstance(answer, list) or not all(isinstance(r, dict) for r in answer):
        raise ed.FactError(f"{what}: not a list of records")
    return answer


def _signed(value: Any, what: str) -> float:
    """A finite number that may be negative, commas allowed."""
    text = str(value).replace(",", "").strip()
    if not re.fullmatch(r"-?\d*\.?\d+", text):
        raise ed.FactError(f"{what}: unreadable figure {value!r}")
    return float(text)


def parse_cash_flows(raw: bytes, *, observed_at: datetime) -> list[dict[str, Any]]:
    """FII and DII cash-market net buying in crore for the day the answer names (value = net, detail = bought and sold). Bought minus sold must equal net."""
    rows = []
    for r in _records(raw, "FII/DII answer"):
        who = str(r.get("category", "")).upper()
        name = "DII" if who.startswith("DII") else "FII" if who.startswith("FII") else None
        if name is None:
            raise ed.FactError(f"FII/DII answer: category {who!r}")
        bought, sold, net = (_signed(r.get(k), "FII/DII answer") for k in ("buyValue", "sellValue", "netValue"))
        if abs(bought - sold - net) > 0.05:
            raise ed.FactError(f"FII/DII answer: {name} net is not bought minus sold")
        rows.append(ed.row("cash_flow", ed._day(str(r.get("date")), "FII/DII answer"), name, value=net, detail={"bought": bought, "sold": sold}, source="nse-api/fiidiiTradeReact", observed_at=observed_at))
    if sorted(r["symbol"] for r in rows) != ["DII", "FII"]:
        raise ed.FactError("FII/DII answer: not exactly one FII and one DII row")
    return rows


def parse_holder_filings(raw: bytes, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Takeover-rule filings by holders of 5% or more (value = change in % of shares, sales negative; detail = % held after, promoter or not, how). Names are not kept.
    A filing without a readable symbol or size is skipped: NSE leaves these fields free-form."""
    rows = []
    for r in _records(raw, "holder filings answer", "data"):
        symbol, number = str(r.get("symbol") or ""), str(r.get("application_no") or "")
        try:
            bought, sold = (abs(_signed(r.get(k), "x")) if r.get(k) not in (None, "", "-") else 0.0 for k in ("totAcqShare", "totSaleShare"))
            day = datetime.strptime(str(r.get("timestamp"))[:11], "%d-%b-%Y").date()
            after = _signed(r["totAftShare"], "x") if r.get("totAftShare") not in (None, "", "-") else None
        except (ed.FactError, ValueError):
            continue
        if not ed.SYMBOL.fullmatch(symbol) or not number or bought == sold:
            continue
        rows.append(ed.row("holder_filing", day, symbol, key=number, value=round(bought - sold, 4), source="nse-api/corporate-sast-reg29", observed_at=observed_at,
                           detail={"after": after, "promoter": str(r.get("promoterType") or "").upper() == "Y", "mode": str(r.get("acquisitionMode") or "")[:60]}))
    return rows


def parse_results_dates(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """The whole calendar as seen on `day`: symbol -> dates of the board meetings that will approve results. One row per reading (key = its UTC time; the newest one speaks), so a meeting that moved or was cancelled is gone from the next one.
    No meeting of any sort in a month is a broken answer, not a quiet month: refused."""
    records = _records(raw, "event calendar answer")
    if not records:
        raise ed.FactError("event calendar answer: no meetings at all")
    dates: dict[str, set[str]] = {}
    for r in records:
        if "financial result" in str(r.get("purpose") or "").casefold() and ed.SYMBOL.fullmatch(str(r.get("symbol") or "")):
            dates.setdefault(r["symbol"], set()).add(ed._day(str(r.get("date")), "event calendar answer").isoformat())
    return [_map_row("results_date", day, f"{observed_at:%H%M}", {s: sorted(d) for s, d in dates.items()}, source="nse-api/event-calendar", observed_at=observed_at)]


def parse_actions(raw: bytes, first: date, last: date, today: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """Dividends, splits, bonuses, rights, demergers of every share with an ex-date in `first`..`last`, in NSE's own words.
    One row per ex-date already reached (key = the words), so a date that moves before it arrives is never stored as history. When the window reaches past `today`, also one '*' calendar
    (symbol -> [[ex-date, words], ...] from ACTION_RECENT days ago on; key = the reading's UTC time, the newest speaks). A short answer, or one that does not reach its own end, is refused."""
    found: set[tuple[str, date, str]] = set()
    for r in _records(raw, "corporate actions answer"):
        symbol, when = str(r.get("symbol") or ""), str(r.get("exDate") or "-").strip()
        if r.get("series") in ACTION_SERIES and ed.SYMBOL.fullmatch(symbol) and when != "-":
            words = " ".join(str(r.get("subject") or "not named").split())[:200]
            if not MEETING.fullmatch(words):
                found.add((symbol, ed._day(when, "corporate actions answer"), words))
    reached = max((day for _, day, _ in found), default=first)
    if len(found) < MIN_ACTIONS or reached < min(last, today) - timedelta(days=2 * ACTION_RECENT) or any(not first <= day <= last for _, day, _ in found):
        raise ed.FactError(f"corporate actions answer: {len(found)} actions up to {reached} for {first} to {last}")
    source = "nse-api/corporates-corporateActions"
    rows = [ed.row("ex_date", day, symbol, key=words, source=source, observed_at=observed_at) for symbol, day, words in sorted(found) if day <= today]
    if last > today:
        near: dict[str, list[list[str]]] = {}
        for symbol, day, words in sorted(found):
            if day >= today - timedelta(days=ACTION_RECENT):
                near.setdefault(symbol, []).append([day.isoformat(), words])
        rows.append(_map_row("ex_date", today, f"{observed_at:%H%M%S}", near, source=source, observed_at=observed_at))
    return rows


def actions_plan(today: date, years: int, *, observed_at: datetime) -> Plan:
    """One request per year of corporate actions, the newest first (it also looks ACTION_DAYS_AHEAD days ahead)."""
    plan: Plan = []
    for back in range(years):
        first = today - timedelta(days=ACTION_YEAR * (back + 1) - 1)
        last = today - timedelta(days=ACTION_YEAR * back) if back else today + timedelta(days=ACTION_DAYS_AHEAD)
        plan.append(("corporate_actions", f"{API}corporates-corporateActions?index=equities&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}",
                     lambda raw, first=first, last=last: parse_actions(raw, first, last, today, observed_at=observed_at)))
    return plan


def parse_pre_open(raw: bytes, *, observed_at: datetime) -> list[dict[str, Any]]:
    """The 9:08 auction of the F&O stocks: symbol -> gap in % from the previous close, under the day the answer names."""
    records = _records(raw, "pre-open answer", "data")
    try:
        day = datetime.strptime(str(json.loads(raw)["timestamp"])[:11], "%d-%b-%Y").date()
        gaps = {}
        for r in records:
            m = r["metadata"]
            price, before = (ed._number(str(m[k]), "pre-open answer") if m.get(k) is not None else None for k in ("iep", "previousClose"))
            if price and before:
                gaps[str(m["symbol"])] = round((price / before - 1.0) * 100.0, 2)
    except (KeyError, TypeError, ValueError) as exc:
        raise ed.FactError(f"pre-open answer: {type(exc).__name__}") from None
    if len(gaps) < 100:
        raise ed.FactError(f"pre-open answer: only {len(gaps)} stocks")
    return [_map_row("pre_open", day, "FO", gaps, source="nse-api/market-data-pre-open", observed_at=observed_at)]


def index_url(day: date) -> str:
    """NSE's closing figures of every index."""
    return f"{A}content/indices/ind_close_all_{day:%d%m%Y}.csv"


def parse_indices(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One row: index name -> [close, change %, P/E, P/B, dividend yield %], None where NSE prints none. On some holidays NSE posts the day before once more: nothing to store."""
    rows, dropped = ia.parse_counted(raw.decode("utf-8", errors="replace"))
    if rows and all(r["date"] < day for r in rows):
        log.warning("index file of %s repeats an earlier day", day)
        return []
    listed = {r["name"]: [r[k] for k in ia.STORED] for r in rows if r["date"] == day}
    if len(listed) < MIN_INDICES or ia.BENCHMARK not in map(ia.key, listed):
        raise ed.FactError(f"index file: {len(listed)} indices of that day, {dropped} unreadable rows")
    return [_map_row("index_close", day, "", listed, source="nse-archives/ind_close_all", observed_at=observed_at)]


def index_plan(day: date, *, observed_at: datetime) -> Plan:
    """The index file of one day."""
    return [("indices", index_url(day), lambda raw: parse_indices(raw, day, observed_at=observed_at))]


Plan = list[tuple[str, str, Callable[[bytes], list[dict[str, Any]]]]]


def day_plan(day: date, *, observed_at: datetime) -> Plan:
    """(name, address, parser) of the dated files: these can be read for past days too."""
    return [("surveillance", f"{A}content/cm/REG1_IND{day:%d%m%y}.csv", lambda raw: parse_surveillance(raw, day, observed_at=observed_at)),
            ("bands", f"{A}content/equities/sec_list_{day:%d%m%Y}.csv", lambda raw: parse_bands(raw, day, observed_at=observed_at)),
            ("short_sales", f"{A}archives/equities/shortSelling/shortselling_{day:%d%m%Y}.csv", lambda raw: parse_short_sales(raw, observed_at=observed_at)),
            ("lending", f"{A}archives/slbs/open_pos/slb_openpos_{day:%d%m%Y}.csv", lambda raw: parse_lending(raw, day, observed_at=observed_at)),
            ("limits", f"{A}archives/nsccl/mwpl/combineoi_{day:%d%m%Y}.zip", lambda raw: parse_limits(raw, day, observed_at=observed_at)),
            ("fo_chain", fo_chain.url(day), lambda raw: parse_chain(raw, day, observed_at=observed_at)),
            ("margin_scan", margin.scan_url(day), lambda raw: margin.parse_scan(raw, day, observed_at=observed_at)),
            ("margin_elm", margin.elm_url(day), lambda raw: margin.parse_elm(raw, day, observed_at=observed_at)),
            ("currency", segments.currency_url(day), lambda raw: segments.parse_currency(raw, day, observed_at=observed_at)),
            *index_plan(day, observed_at=observed_at)]


def latest_plan(today: date, *, observed_at: datetime, action_years: int = 1, notice_days: int = notices.PERIOD, owner_days: int = owners.PERIOD) -> Plan:
    """The same for answers that are read once a run: those that only hold the present, the corporate actions of the last `action_years` years, the company news of the last `notice_days` days and the promoters' trades of the last `owner_days` days."""
    since, ahead = today - timedelta(days=5), today + timedelta(days=RESULT_DAYS_AHEAD)
    return [("cash_flows", API + "fiidiiTradeReact", lambda raw: parse_cash_flows(raw, observed_at=observed_at)),
            ("holder_filings", f"{API}corporate-sast-reg29?index=equities&from_date={since:%d-%m-%Y}&to_date={today:%d-%m-%Y}", lambda raw: parse_holder_filings(raw, observed_at=observed_at)),
            ("results_dates", f"{API}event-calendar?index=equities&from_date={today:%d-%m-%Y}&to_date={ahead:%d-%m-%Y}", lambda raw: parse_results_dates(raw, today, observed_at=observed_at)),
            ("pre_open", API + "market-data-pre-open?key=FO", lambda raw: parse_pre_open(raw, observed_at=observed_at)),
            *notices.plan(today, notice_days, observed_at=observed_at), *owners.plan(today, owner_days, observed_at=observed_at), *actions_plan(today, action_years, observed_at=observed_at)]


def run(days: Sequence[date], *, get: ed.Get, repo: Any | None, now: datetime, today: date, action_years: int = 1, index_days: Sequence[date] = (), notice_days: int = notices.PERIOD, owner_days: int = owners.PERIOD) -> dict[str, Any]:
    """Read every file of every day, then the present-only answers, storing each day as it is done (`repo` None: a dry run, nothing written). One bad or missing file never costs another:
    bad ones are listed in `errors` and unanswered ones counted in `unavailable`, after everything else was stored. A 404 is a holiday or a file not posted yet. `index_days`: days of which only the index file is read."""
    out: dict[str, Any] = {"days": len(days), "rows_offered": 0, "rows_new": 0, "unavailable": 0, "dry_run": repo is None, "per_kind": {}, "files": {}, "errors": []}
    segment_plan = segments.latest_plan(today, observed_at=now)          # grows while it is read: see there
    for label, plan in [*((str(d), day_plan(d, observed_at=now)) for d in days), *((str(d), index_plan(d, observed_at=now)) for d in index_days if d not in days), ("latest", latest_plan(today, observed_at=now, action_years=action_years, notice_days=notice_days, owner_days=owner_days)), ("segments", segment_plan)]:
        rows: list[dict[str, Any]] = []
        for name, url, parse in plan:
            code, body = get(url)
            state = "missing" if code == 404 else "ok" if code == 200 else "unavailable"
            if state == "ok":
                try:
                    rows += parse(body)
                except ed.FactError as exc:
                    shut = label[:1].isdigit() and ed.closed(date.fromisoformat(label))          # an older file posted once more on a holiday
                    state = "missing" if shut else "bad"
                    if not shut:
                        out["errors"].append(f"{label} {name}: {exc}")
                except Exception as exc:        # a shape no parser foresaw: named and skipped, so it never costs the other files
                    log.exception("%s %s", label, name)
                    state = "bad"
                    out["errors"].append(f"{label} {name}: {type(exc).__name__}")
            out["unavailable"] += state == "unavailable"
            counts = out["files"].setdefault(name, {})
            counts[state] = counts.get(state, 0) + 1
        for r in rows:
            out["per_kind"][r["kind"]] = out["per_kind"].get(r["kind"], 0) + 1
        out["rows_offered"] += len(rows)
        if repo is not None:
            out["rows_new"] += ed.insert(repo, rows)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: `--days-back N` (weekdays ending today IST), `--action-years N` (corporate-action history), `--index-days N` (weekdays of index closes), `--notice-days N` (company news), `--owner-days N` (promoters' trades), `--dry-run`. A real run needs DATABASE_URL. Exit 1 when any file was bad or did not answer."""
    import exchange_probe as ep
    import fundamental_load as fl
    import nse_fundamental_load as nfl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days-back", type=int, default=1)
    parser.add_argument("--action-years", type=int, default=1)
    parser.add_argument("--index-days", type=int, default=1)
    parser.add_argument("--notice-days", type=int, default=notices.PERIOD)
    parser.add_argument("--owner-days", type=int, default=owners.PERIOD)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url = os.environ.get("DATABASE_URL", "")
    if not 1 <= args.days_back <= MAX_DAYS_BACK or not 1 <= args.action_years <= MAX_ACTION_YEARS or not 1 <= args.index_days <= MAX_INDEX_DAYS or not notices.PERIOD <= args.notice_days <= notices.MAX_DAYS or not owners.PERIOD <= args.owner_days <= owners.MAX_DAYS or not (args.dry_run or url):
        log.error("--days-back must be 1..%d, --action-years 1..%d, --index-days 1..%d, --notice-days %d..%d, --owner-days %d..%d, and a real run needs DATABASE_URL", MAX_DAYS_BACK, MAX_ACTION_YEARS, MAX_INDEX_DAYS, notices.PERIOD, notices.MAX_DAYS, owners.PERIOD, owners.MAX_DAYS)
        return 2
    try:
        get = nfl.make_get(ep.make_opener())
    except nfl.NseBlocked as exc:
        log.error("%s", exc)
        return 1
    now = datetime.now(timezone.utc)
    today = now.astimezone(ed.IST).date()
    out = run(ed.weekdays_back(today, args.days_back), get=get, repo=None if args.dry_run else fl.Db(url), now=now, today=today, action_years=args.action_years,
              index_days=ed.weekdays_back(today, args.index_days), notice_days=args.notice_days, owner_days=args.owner_days)
    print(json.dumps(out, sort_keys=True))
    return 1 if out["errors"] or out["unavailable"] else 0


if __name__ == "__main__":
    sys.exit(main())

"""PREREG11: hold a stock for 20 sessions in the direction of its first reaction to results, 2016 to February 2025. Rules fixed in PREREG11_RESULTS_HOLD_2026-12-25.md.

`--check`: read everything and print what the data is like, never a result. `--study`: the registered look, once.
Research only: reads NSE's old daily files and lists (GET), stores nothing, prints counts, means and intervals, never a price.
Failure model (written before the code):
- Today's names would flatter the result: members come from each month's own futures file, prices from files that hold every stock of the day.
- A split read as a crash, or a crash read as a split: only the exchange's ex-dates change a return; what they do not explain is counted by `--check` with day and symbol and stays real.
- A company that changes its symbol or share code must not break in two, nor two companies melt into one: linked by both, and a day with two rows for one company is refused.
- A stock that stops trading must not vanish from the result: it keeps its last price.
- The day of the reaction is everything: the time is that of the announcement, never that of a data file.
- Nothing after the reaction may decide the guess: a test cuts the future off.
- A file that is missing must not pass for a holiday: it is one only when the futures file is missing too, and a year with under MIN_SESSIONS sessions ends the run.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import logging
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import corporate_actions_view as cav
import ex_date_adjuster as adj
import exchange_daily as ed
import exchange_extras as ex
import nse_fundamental_load as nse
import ranked_lists as rl
import reason_guesses as rg

log = logging.getLogger("results_hold")

PRICES = (dt.date(2015, 8, 1), dt.date(2025, 4, 4))
FIRST, LAST, HALF = dt.date(2016, 1, 1), dt.date(2025, 2, 28), dt.date(2021, 1, 1)
HELD, ALSO, COST_PCT = 20, (5, 10), 0.50
MIN_DAYS, MIN_MEMBERS, BLOCKS, SEED = 120, 60, (21, 63), 20261226
MIN_SESSIONS, MIN_ROWS, MIN_FUTURES = 235, 1000, 100
NEW_FILES = dt.date(2024, 7, 1)                       # from here on the exchange's files have the newer layout
BIG = 1.0 / 3.0
BREAKS = re.compile(r"demerg|arrangement|spin|\bright|capital\s+reduction|amalgam", re.I)
FUTURES = ("DERIVATIVES/{year}/{month}/fo{day}bhav.csv.zip", "fo/BhavCopy_NSE_FO_0_0_0_")
TOLD = ("financial result updates", "outcome of board meeting")
SHORT = {r"\bfv\b": "Face Value", r"\bsplt\b": "Split", r"\bfrm\b": "From", r"\bdiv(?:d|dend)?\b": "Dividend"}
HARMLESS = re.compile(r"general meeting|\b[ae]gm\b|interest|redemption|buy\W*back|book closure|\belection", re.I)
SHARES_OR_MONEY = re.compile(r"divid|bonus|split|consolid", re.I)
ARCHIVE = "https://nsearchives.nseindia.com/content/"
OLD_COLUMNS = {"SYMBOL": "symbol", "ISIN": "isin", "OPEN": "open", "CLOSE": "close"}
NEW_COLUMNS = {"TckrSymb": "symbol", "ISIN": "isin", "OpnPric": "open", "ClsPric": "close"}
Get = Callable[[str], "tuple[int | None, bytes]"]
Frame = pd.DataFrame
Rows = list[dict[str, str]]
Records = list[dict[str, Any]]
Lists = tuple[Records, Records, Records]
WAITS = (5, 20, 60)                                    # seconds before an unreadable list is asked for again


def _file(get: Get, old: str, new: str, day: dt.date) -> Rows | None:
    """The rows of the day's file, None when the exchange has none (a holiday); RuntimeError for any other answer."""
    path = f"{new}{day:%Y%m%d}_F_0000.csv.zip" if day >= NEW_FILES else f"historical/{old.format(year=day.year, month=f'{day:%b}'.upper(), day=f'{day:%d%b%Y}'.upper())}"
    code, body = get(ARCHIVE + path)
    if code == 404:
        return None
    if code != 200:
        raise RuntimeError(f"the file of {day} was not read ({code})")
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            return list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))
    except (zipfile.BadZipFile, UnicodeError, IndexError) as exc:
        raise RuntimeError(f"the file of {day} is unreadable ({type(exc).__name__})") from None


def day_prices(get: Get, day: dt.date) -> Rows | None:
    """Every EQ stock of the day: symbol, isin, open, close. None on a holiday."""
    rows = _file(get, "EQUITIES/{year}/{month}/cm{day}bhav.csv.zip", "cm/BhavCopy_NSE_CM_0_0_0_", day)
    if rows is None:
        return None
    new = day >= NEW_FILES
    columns, series = (NEW_COLUMNS, "SctySrs") if new else (OLD_COLUMNS, "SERIES")
    out = [{name: r[c].strip() for c, name in columns.items()} for r in rows if r.get(series, "").strip() == "EQ"]
    if len(out) < MIN_ROWS:
        raise RuntimeError(f"the file of {day} holds only {len(out)} stocks")
    return out


def day_members(get: Get, day: dt.date) -> set[str]:
    """The symbols with a stock future that day."""
    rows = _file(get, *FUTURES, day) or []
    out = {r["TckrSymb"].strip() for r in rows if r["FinInstrmTp"] == "STF"} if day >= NEW_FILES else {r["SYMBOL"].strip() for r in rows if r["INSTRUMENT"].strip() == "FUTSTK"}
    if len(out) < MIN_FUTURES:
        raise RuntimeError(f"the futures file of {day} names only {len(out)} stocks")
    return out


class Companies:
    """Which symbols and share codes are one company: every pair seen together joins two of them."""

    def __init__(self) -> None:
        """Nobody known yet."""
        self.up: dict[str, str] = {}

    def of(self, name: str) -> str:
        """The company's own name: always the same for all its symbols and codes."""
        while (above := self.up.setdefault(name, name)) != name:
            self.up[name] = name = self.up[above]
        return name

    def join(self, symbol: str, isin: str) -> None:
        """These two are one company."""
        a, b = self.of(symbol), self.of(isin)
        if a != b:
            self.up[max(a, b)] = min(a, b)

    def find(self, record: Mapping[str, Any]) -> str | None:
        """The company of one of the exchange's records, None when no price file knows it."""
        for name in (str(record.get("isin") or "").strip(), str(record.get("symbol") or "").strip()):
            if name in self.up:
                return self.of(name)
        return None


def read_prices(get: Get, first: dt.date, last: dt.date) -> tuple[Companies, Frame, Frame, Frame]:
    """(companies, opens, closes, members): one row a session, one column a company that ever had a future."""
    companies, days, member_names = Companies(), {}, {}
    for stamp in pd.bdate_range(first, last):
        day = stamp.date()
        rows = day_prices(get, day)
        if rows is None:
            if _file(get, *FUTURES, day) is not None:
                raise RuntimeError(f"{day} was no holiday: the futures file is there, the price file is not")
            continue
        days[stamp] = rows
        for r in rows:
            companies.join(r["symbol"], r["isin"])
        if (day.year, day.month) not in member_names:
            member_names[day.year, day.month] = day_members(get, day)
            log.info("%s: %s sessions", f"{day:%b %Y}", len(days))
    for year in range(first.year + 1, last.year):
        if (n := sum(d.year == year for d in days)) < MIN_SESSIONS:
            raise RuntimeError(f"only {n} sessions in {year}")
    ever = {companies.of(s) for names in member_names.values() for s in names}
    opens: dict[pd.Timestamp, dict[str, float]] = {}
    closes: dict[pd.Timestamp, dict[str, float]] = {}
    for stamp, rows in days.items():
        opens[stamp], closes[stamp] = {}, {}
        for r in rows:
            if (name := companies.of(r["symbol"])) in ever:
                if name in closes[stamp]:
                    raise RuntimeError(f"two prices for {r['symbol']} on {stamp.date()}")
                opens[stamp][name], closes[stamp][name] = float(r["open"]), float(r["close"])
    o, c = (pd.DataFrame.from_dict(x, orient="index").sort_index().sort_index(axis=1) for x in (opens, closes))
    members = pd.DataFrame([[name in month for name in c.columns] for month in ({companies.of(s) for s in member_names[d.year, d.month]} for d in c.index)], index=c.index, columns=c.columns)
    return companies, o.where(o > 0), c.where(c > 0), members


def _ask(get: Get, path: str, first: dt.date, last: dt.date) -> list[dict[str, Any]]:
    """NSE's records for these days. An answer that is empty or cannot be read (a page instead of the list, a cut one) is asked for again; RuntimeError when none of the tries is good.
    A stray control character or a byte that is no UTF-8 inside a company's text does not spoil the list."""
    for wait in (*WAITS, None):
        why = ""
        code, body = get(f"{ex.API}{path}&from_date={first:%d-%m-%Y}&to_date={last:%d-%m-%Y}")
        try:
            rows = json.loads(body.decode("utf-8", "replace"), strict=False) if code == 200 else []
        except ValueError as exc:
            rows, why = [], f", {exc}"
        if isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows):
            return rows
        log.warning("%s %s to %s: no list (%s, %s bytes%s)", path, first, last, code, len(body), why)
        if wait is not None:
            time.sleep(wait)
    raise RuntimeError(f"{path} {first} to {last}: no answer ({code}, {len(body)} bytes{why})")


def _pieces(first: dt.date, last: dt.date, length: int) -> Iterable[tuple[dt.date, dt.date]]:
    """The period in pieces of `length` days."""
    while first <= last:
        until = min(first + dt.timedelta(days=length - 1), last)
        yield first, until
        first = until + dt.timedelta(days=1)


def read_lists(get: Get, first: dt.date, last: dt.date, results_until: dt.date) -> Lists:
    """(meetings called for results, announcements that tell results, ex-dates), as the exchange gives them. Read before the hour of price files: a fault shows within minutes."""
    meetings = [r for a, b in _pieces(first, results_until, 28) for r in _ask(get, "corporate-board-meetings?index=equities", a, b)
                if re.search(r"\bresult", f"{r.get('bm_purpose')} {r.get('bm_desc')}", re.I)]
    told = [r for a, b in _pieces(first, results_until + dt.timedelta(days=1), 7) for r in _ask(get, "corporate-announcements?index=equities", a, b)
            if str(r.get("desc")).strip().casefold() in TOLD]
    actions = [r for a, b in _pieces(first, last, 182) for r in _ask(get, "corporates-corporateActions?index=equities", a, b)]
    log.info("%s results meetings, %s announcements, %s actions listed", len(meetings), len(told), len(actions))
    return meetings, told, actions


def read_results(companies: Companies, listed: Records, announcements: Records) -> dict[str, list[dt.datetime]]:
    """{company: when it told each quarter's results}: the first results or outcome announcement on the day of a board meeting called for results, or on the day after.
    Not the exchange's list of result filings: its time is that of the data file, sent in weeks later at first (Reliance's June 2016 quarter: told 15 July, stamped 29 September)."""
    meetings: dict[str, set[dt.date]] = defaultdict(set)
    for r in listed:
        if name := companies.find({"isin": r.get("sm_isin"), "symbol": r.get("bm_symbol")}):
            meetings[name].add(ed._day(str(r.get("bm_date")), "board meetings"))
    told: dict[str, list[dt.datetime]] = defaultdict(list)
    for r in announcements:
        if (name := companies.find({"isin": r.get("sm_isin"), "symbol": r.get("symbol")})) and (at := _stamp(r.get("an_dt"))):
            told[name].append(at)
    out = {}
    for name, days in meetings.items():
        firsts = {min(near) for day in days if (near := [at for at in told.get(name, ()) if 0 <= (at.date() - day).days <= 1])}
        out[name] = sorted(at.replace(tzinfo=nse.IST) for at in firsts)
    log.info("%s results meetings, %s of them with the time they were told", sum(map(len, meetings.values())), sum(map(len, out.values())))
    return out


def _stamp(text: Any) -> dt.datetime | None:
    """NSE's '28-Feb-2022 21:15:07'; None when it is not one."""
    try:
        return dt.datetime.strptime(str(text).strip(), "%d-%b-%Y %H:%M:%S")
    except ValueError:
        return None


def plain(words: str) -> str:
    """The purpose of an ex-date with the exchange's shorthand of earlier years written out ("Fv Splt Frm Rs 10 To Rs 2")."""
    out = " ".join(words.split())
    for short, long in SHORT.items():
        out = re.sub(short, long, out, flags=re.I)
    return out


def read_actions(companies: Companies, listed: Records) -> dict[str, list[dict[str, Any]]]:
    """{company: its ex-dates and what for}."""
    out: dict[str, dict[tuple[dt.date, str], None]] = defaultdict(dict)
    for r in listed:
        when, name = str(r.get("exDate") or "-").strip(), companies.find(r)
        if name and when != "-":
            out[name][ed._day(when, "corporate actions"), plain(str(r.get("subject") or ""))] = None
    return {name: [{"ex_date": day, "purpose": words, "observed_at": 0} for day, words in rows] for name, rows in out.items()}


def returns(close: Frame, actions: Mapping[str, Sequence[Mapping[str, Any]]]) -> Frame:
    """Each session's return with bonuses, splits and dividends worked in; blank on a day whose action cannot be. A session without a trade has 0, and the next one the whole move: an action during a halt waits for that day too."""
    held = close.ffill()
    shares, paid = pd.DataFrame(1.0, index=close.index, columns=close.columns), pd.DataFrame(0.0, index=close.index, columns=close.columns)
    for name, rows in actions.items():
        if name not in close.columns:
            continue
        traded = close.index[close[name].notna()]
        for day in sorted({r["ex_date"] for r in rows}):
            n = traded.searchsorted(pd.Timestamp(day))
            if n >= len(traded):
                continue
            at, today = traded[n], cav.combine([], [r for r in rows if r["ex_date"] == day])          # a corrected dividend counts once
            grown = cav.shares_after(today, day - dt.timedelta(days=1), day)
            unread = grown is None or any(BREAKS.search(r["purpose"]) or (re.search("dividend", r["purpose"], re.I) and not adj.NOT_SHARES.search(r["purpose"]) and adj.parse_purpose(r["purpose"]) is None) for r in today)
            paid.loc[at, name] += shares.loc[at, name] * sum(p["amount"] for r in today if (p := adj.parse_purpose(r["purpose"])) and p["kind"] == "DIVIDEND")
            shares.loc[at, name] *= np.nan if unread else grown
    return (held * shares + paid) / held.shift() - 1.0


def guesses(step: Frame, members: Frame, announced: Frame) -> tuple[Frame, Frame]:
    """(1 UP, -1 DOWN, 0 nothing; which stocks are usable) by session."""
    own = step.sub(step.where(members).mean(axis=1), axis=0)
    usual = own.shift().rolling(rg.USUAL, min_periods=rg.USUAL).std()
    size = (own / usual.where(usual > 0)).where(members)
    size = size.where(size.notna().sum(axis=1) >= MIN_MEMBERS)
    told = announced.reindex(index=step.index, columns=step.columns).eq(True)
    return (told & (size >= 1)).astype(int) - (told & (size <= -1)).astype(int), size.notna()


def outcome(step: Frame, opens: Frame, close: Frame, usable: Frame, held: int) -> Frame:
    """What a stock did more than the average usable member, in %, from the next open to the close `held` sessions on."""
    later = np.log1p(step).rolling(held - 1, min_periods=held - 1).sum().shift(-held)
    raw = ((close / opens).shift(-1) * np.exp(later) - 1.0) * 100.0
    raw = raw.where(usable)
    return raw.sub(raw.mean(axis=1), axis=0)


def look(result: Frame) -> dict[str, Any]:
    """The registered look on the guesses' results before cost."""
    daily = result.mean(axis=1).dropna()
    found: dict[str, Any] = {"days": len(daily), "guesses": int(result.notna().sum().sum())}
    if len(daily) < MIN_DAYS:
        return found | {"status": "TOO FEW DAYS"}
    net = daily - COST_PCT
    low, high = rl.interval(net.to_numpy(), BLOCKS, SEED)
    halves = [float(x.mean()) for x in (net[net.index < pd.Timestamp(HALF)], net[net.index >= pd.Timestamp(HALF)])]
    return found | {"status": "CANDIDATE" if low > 0 and all(h > 0 for h in halves) else "NOT SHOWN", "after_cost": float(net.mean()), "low": low, "high": high, "halves": halves}


def _described(result: Frame) -> dict[str, Any]:
    """Guesses, share right and the mean of the daily means, before cost."""
    return {"guesses": int(result.notna().sum().sum()), "right": rg.share_right(result), "mean": rg._mean(result)}


def study(step: Frame, opens: Frame, close: Frame, members: Frame, announced: Frame) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    side, usable = guesses(step, members, announced)
    results = {h: rg.scored(side, outcome(step, opens, close, usable, h)).loc[str(FIRST):str(LAST)] for h in (HELD, *ALSO)}
    mine, sides = results[HELD], side.loc[str(FIRST):str(LAST)]
    return {"version": "prereg11-v1", "period": f"{FIRST} to {LAST}", "look": look(mine),
            "described": {"all": _described(mine), "up": _described(mine.where(sides > 0)), "down": _described(mine.where(sides < 0)), **{f"after_{h}": _described(results[h]) for h in ALSO},
                          "years": {str(y): _described(mine[mine.index.year == y]) for y in sorted(set(mine.index.year))}}}


def check(step: Frame, close: Frame, members: Frame, announced: Frame, actions: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """What the data is like; no result."""
    side, usable = guesses(step, members, announced)
    inside = members & close.notna()
    big = step.where(members)[(step <= -BIG) | (step >= BIG)].stack()
    years = close.index.year
    odd = Counter(r["purpose"] for name in close.columns for r in actions.get(name, ()) if adj.parse_purpose(r["purpose"]) is None and not BREAKS.search(r["purpose"]) and (SHARES_OR_MONEY.search(r["purpose"]) or not HARMLESS.search(r["purpose"])))
    return {"unread_purposes": odd.most_common(60), "sessions": {str(y): int((years == y).sum()) for y in sorted(set(years))}, "members": {str(y): round(float(members[years == y].sum(axis=1).mean()), 1) for y in sorted(set(years))},
            "without_price": int((members & ~inside).sum().sum()), "usable": {str(y): round(float(usable[years == y].sum(axis=1).mean()), 1) for y in sorted(set(years))},
            "reactions": {str(y): int(announced.where(members, False)[years == y].sum().sum()) for y in sorted(set(years))}, "guesses": {str(y): int(side[years == y].ne(0).sum().sum()) for y in sorted(set(years))},
            "blank_returns": int((step.isna() & inside & close.shift().notna()).sum().sum()), "big_moves": [[str(d.date()), name, round(float(x), 2), [r["purpose"] for r in actions.get(name, ()) if abs((r["ex_date"] - d.date()).days) <= 5]] for (d, name), x in big.items()]}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs nothing but the exchange."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        get = nse.make_get(ep.make_opener())
        meetings, told, ex_dates = read_lists(get, *PRICES, LAST)
        companies, opens, close, members = read_prices(get, *PRICES)
        actions = read_actions(companies, ex_dates)
        announced = rg.reacting(read_results(companies, meetings, told), close.index)
        step = returns(close, actions)
        out = check(step, close, members, announced, actions) if args.check else study(step, opens, close, members, announced)
    except (RuntimeError, ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

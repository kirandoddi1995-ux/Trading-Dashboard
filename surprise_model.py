"""PREREG14: does the profit against the same quarter a year before tell which stocks do better the month after? Rules fixed in PREREG14_PROFIT_SURPRISE_2026-12-25.md.

`--collect`: the profits of the exchange's old result filings into small quarter files, for as many minutes as given; started again it goes on. `--check`: what they are like, never a result. `--study`: the registered look, once.
Prices, the stocks of a month, the portfolio, its cost and the verdict are those of month_model.py (PREREG12).
Research only: reads the exchange's public lists and pages (GET), no database, prints counts, means and intervals, never a price.
Failure model (written before the code):
- A profit must not be known before it was told: the time is that of the announcement, and a meeting belongs to the oldest quarter not told yet, so a doubt makes a profit look later, never earlier.
- A group's profit against the company alone would look like a jump: both quarters of a difference are on the same basis.
- A wrong unit (rupees for lakhs) is the biggest surprise of all: a figure that its own earnings per share and the company's other quarters both contradict is left out and counted.
- A company that is not listed any more, or changed its name, must not drop out: the filings are listed by day, not by today's names, and joined by the code or symbol of that day.
- The reading takes hours and will break off: each quarter's file is written whole or not at all.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote

import numpy as np
import pandas as pd

import exchange_extras as ex
import exchange_probe as ep
import month_model as mm
import nse_fundamental_load as nse
import results_hold as rh

log = logging.getLogger("surprise_model")

FILED = (dt.date(2010, 1, 1), dt.date(2025, 3, 31))          # when the filings listed here came in
QUARTERS = pd.period_range("2010Q1", "2024Q4", freq="Q")
TOLD = (dt.date(2015, 7, 1), dt.date(2025, 1, 31))
TOLD_BY, LATE, OLD = dt.time(15, 0), 125, 63                  # a quarter is told within LATE days; a surprise older than OLD sessions is not known
BEFORE, LEAST, NEEDED = 8, 4, 14                              # quarters behind the usual swing, the fewest known, and how far back a ranking reaches in all
SEED, UNIT, FAR = 20261229, 5.0, 10.0
GROUP, ALONE = "group", "alone"
LIST = "corporates-financial-results?index=equities&period=Quarterly"
ASK = (("params", "params"), ("seq_id", "seqNumber"), ("industry", "industry"), ("frOldNewFlag", "oldNewFlag"), ("ind", "indAs"), ("format", "format"))
NUMBER = r"\s*\|\s*(-?[\d,]*\.?\d+)\s*\|"
PROFITS = tuple(re.compile(re.escape(words) + NUMBER, re.IGNORECASE) for words in (
    "Net Profit / (Loss) after taxes, minority interest and share of profit / (loss) of associates", "Consolidated Net Profit (+) / Loss (-) for the period", "Consolidated Net Profit/Loss for the period",
    "Net Profit (+) / Loss (-) for the period", "Net Profit / (Loss) for the period"))
SHARES = {"eps": re.compile(r"(?:Basic EPS after Extraordinary items \(in Rs\.\)|Basic EPS for continued and discontinued operations|\(a\) Basic)" + NUMBER, re.IGNORECASE), "face": re.compile(r"Face Value \(in Rs\.\)" + NUMBER, re.IGNORECASE),
          "paid": re.compile(r"Paid-up Equity Share Capital(?: \(in Rs\.\))?" + NUMBER, re.IGNORECASE)}
COLUMNS = ["company", "basis", "profit", "eps", "face", "paid", "source"]
Frame = pd.DataFrame
Told = dict[str, dict[pd.Period, dt.datetime]]


# ---------------------------------------------------------------- reading
def number(text: Any) -> float | None:
    """A finite number or None."""
    try:
        value = float(str(text).replace(",", ""))
    except ValueError:
        return None
    return value if np.isfinite(value) else None


class Words(HTMLParser):
    """The text of a page in its order, without scripts and comments."""

    def __init__(self) -> None:
        """Nothing read yet."""
        super().__init__()
        self.found: list[str] = []

    def handle_data(self, data: str) -> None:
        """One piece of text; what stands in a script or style is none."""
        if self.cdata_elem is None and data.strip():
            self.found.append(" ".join(data.split()))


def from_page(body: bytes) -> dict[str, float | None] | None:
    """The figures of an old result page (lakhs), None without a profit."""
    reader = Words()
    reader.feed(body.decode("utf-8", "replace"))
    words = "| " + " | ".join(reader.found) + " |"
    found = next((m for p in PROFITS if (m := p.search(words))), None)
    if found is None:
        return None
    return {"profit": number(found[1]), **{k: number(m[1]) if (m := p.search(words)) else None for k, p in SHARES.items()}}


def from_answer(body: bytes) -> dict[str, float | None] | None:
    """The figures of the exchange's own detail answer (lakhs), None without a profit."""
    try:
        found = (json.loads(body.decode("utf-8", "replace"), strict=False) or {}).get("resultsData2")
    except (ValueError, AttributeError):
        return None
    if not isinstance(found, dict):
        return None
    first = lambda *names: next((v for n in names if (v := number(found.get(n))) is not None), None)
    if (profit := first("re_con_pro_loss", "re_net_profit")) is None:
        return None
    return {"profit": profit, "eps": first("re_basic_eps_for_cont_dic_opr", "re_basic_eps"), "face": first("re_face_val"), "paid": first("re_pdup")}


def read_filing(get: rh.Get, record: Mapping[str, Any]) -> dict[str, Any] | None:
    """The filing's figures: from the detail answer, for filings it does not know from the old page. None when neither has a profit; RuntimeError when the exchange cannot be read."""
    page = str(record.get("resultDetailedDataLink") or "")
    ways = [("answer", f"{ex.API}corporates-financial-results-data?index=equities&" + "&".join(f"{name}={quote(str(record.get(key) or ''))}" for name, key in ASK), from_answer)]
    if ep.nse_url(page):
        ways.append(("page", page, from_page))
        if record["quarter"] < pd.Period("2012Q3"):          # the detail answer does not go back that far
            ways.reverse()
    for source, url, read in ways:
        code, body = get(url)
        if nse.RETRYABLE(code):
            raise RuntimeError(f"a filing of {record.get('symbol')} was not read ({code})")
        if code == 200 and (found := read(body)):
            return found | {"source": source}
    return None


def listed(get: rh.Get, folder: Path) -> list[dict[str, Any]]:
    """Every filing of one quarter's own figures, with its quarter, basis and day; kept in the folder. Weeks without any filing are real (files were sent in later): they are counted."""
    if (path := folder / "list.json").exists():
        rows = json.loads(path.read_text(encoding="utf-8"))
    else:
        rows, empty = [], []
        for a, b in rh._pieces(*FILED, 14):
            for _ in range(3):
                code, body = get(f"{ex.API}{LIST}&from_date={a:%d-%m-%Y}&to_date={b:%d-%m-%Y}")
                part = json.loads(body.decode("utf-8", "replace"), strict=False) if code == 200 else None
                if isinstance(part, list) and part:
                    break
            if not isinstance(part, list):
                raise RuntimeError(f"the filings of {a} to {b} were not read ({code})")  # noqa: TRY004 - a refusal, not a wrong argument
            if not part:
                empty.append(str(a))
            rows += [{k: r.get(k) for k in ("symbol", "isin", "broadCastDate", "fromDate", "toDate", "consolidated", "cumulative", "resultDetailedDataLink", *dict(ASK).values())} for r in part]
        log.info("%s filings listed; no filing in the two weeks from %s", len(rows), ", ".join(empty) or "none")
        path.write_text(json.dumps(rows), encoding="utf-8")
    return [r for row in rows if (r := one_quarter(row))]


def one_quarter(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The record with its quarter, basis and time; None when it is not one quarter's own figures."""
    when, first, last = (pd.to_datetime(row.get(k), format=f, errors="coerce") for k, f in (("broadCastDate", "%d-%b-%Y %H:%M:%S"), ("fromDate", "%d-%b-%Y"), ("toDate", "%d-%b-%Y")))
    if pd.isna(when) or pd.isna(first) or pd.isna(last) or not 80 <= (last - first).days <= 100 or str(row.get("cumulative")).casefold() != "non-cumulative":
        return None
    quarter = last.to_period("Q")
    if last != quarter.end_time.normalize():
        return None
    return {**row, "quarter": quarter, "basis": GROUP if str(row.get("consolidated")).casefold() == "consolidated" else ALONE, "at": when, "day": str(when.date())}


def wanted(records: Sequence[Mapping[str, Any]], companies: mm.Companies, inside: Frame) -> dict[pd.Period, dict[tuple[str, str], list[Mapping[str, Any]]]]:
    """{quarter: {(company, basis): its filings, the first one first}} for every quarter a ranking can need. The company alone only where a difference cannot be made of two group figures."""
    months = inside.index.to_period("Q")
    need = {c: {q for m in months[inside[c].to_numpy()] for q in pd.period_range(m - NEEDED, m, freq="Q")} for c in inside.columns[inside.any()]}
    found: dict[pd.Period, dict[tuple[str, str], list[Mapping[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in sorted(records, key=lambda r: r["at"]):
        if (company := companies.find(r)) in need and r["quarter"] in need[company]:
            found[r["quarter"]][company, r["basis"]].append(r)
    group = {(c, q) for q, by in found.items() for c, basis in by if basis == GROUP}
    whole = lambda c, q: (c, q) in group and (c, q - 4) in group
    return {q: {(c, basis): rows for (c, basis), rows in by.items() if basis == GROUP or not whole(c, q) or (q + 4 in need[c] and not whole(c, q + 4))} for q, by in found.items()}


def collect(get: rh.Get, folder: Path, companies: mm.Companies, inside: Frame, minutes: float, clock: Callable[[], float] = time.monotonic) -> bool:
    """One file a quarter. True when all are there, False when the time was up."""
    folder.mkdir(parents=True, exist_ok=True)
    until = clock() + 60.0 * minutes
    for quarter, by in sorted(wanted(listed(get, folder), companies, inside).items()):
        if quarter not in QUARTERS or (path := folder / f"{quarter}.parquet").exists():
            continue
        rows = []
        for (company, basis), filings in sorted(by.items()):
            if clock() > until:
                log.info("the time is up in %s", quarter)
                return False
            found = next((f for r in filings if (f := read_filing(get, r))), None)          # the first version that can be read
            rows.append({"company": company, "basis": basis, **(found or {"profit": None, "source": "none"})})
        part = path.with_suffix(".part")
        pd.DataFrame(rows, columns=COLUMNS).to_parquet(part)
        part.replace(path)
        log.info("%s: %s filings read, %s without a profit", quarter, len(rows), sum(r["profit"] is None for r in rows))
    return True


# ---------------------------------------------------------------- the surprise
def profits(folder: Path) -> tuple[dict[str, Frame], dict[str, Any]]:
    """({basis: profit in lakhs, one row a quarter, one column a company}, what the files are like)."""
    parts = [pd.read_parquet(p).assign(quarter=pd.Period(p.stem)) for p in sorted(folder.glob("*.parquet"))]
    if not parts:
        raise RuntimeError("no profits were read yet")
    rows = pd.concat(parts, ignore_index=True)
    numbers = rows[["profit", "eps", "face", "paid"]].apply(pd.to_numeric, errors="coerce")
    rows[numbers.columns] = numbers
    own = rows["profit"] * rows["face"] / rows["paid"]                                       # earnings per share out of the filing's own shares
    against_shares = (rows["eps"].abs() >= 0.1) & (rows["paid"] > 0) & (rows["face"] > 0) & (np.log((own / rows["eps"]).abs().replace(0.0, np.nan)).abs() > np.log(UNIT))
    usual = rows["profit"].abs().groupby([rows["company"], rows["basis"]]).transform("median")
    against_others = np.log((rows["profit"].abs() / usual).where(usual > 0).replace(0.0, np.nan)).abs() > np.log(FAR)
    wrong = against_shares & against_others
    rows.loc[wrong, "profit"] = np.nan
    table = {b: rows[rows["basis"] == b].pivot(index="quarter", columns="company", values="profit").reindex(QUARTERS) for b in (GROUP, ALONE)}
    return table, {"filings": rows.groupby(rows["quarter"].map(lambda q: str(q.year)))["profit"].agg(["size", "count"]).T.to_dict("list"), "sources": dict(Counter(rows["source"])), "wrong_unit": int(wrong.sum()),
                   "against_shares_only": int((against_shares & ~against_others).sum())}


def surprises(table: Mapping[str, Frame]) -> Frame:
    """By quarter and company: the difference to the same quarter a year before, in units of its usual swing."""
    columns = table[GROUP].columns.union(table[ALONE].columns)
    group, alone = (table[b].reindex(columns=columns) for b in (GROUP, ALONE))
    d = (group - group.shift(4)).fillna(alone - alone.shift(4))
    usual = d.shift().rolling(BEFORE, min_periods=LEAST).std()
    return d / usual.where(usual > 0)


def when_told(times: Mapping[str, Sequence[dt.datetime]]) -> Told:
    """{company: {quarter: when it was told}}. Each results meeting tells the oldest quarter not told yet that ended before it, at most LATE days before."""
    out: Told = {}
    quarters = pd.period_range(pd.Period(TOLD[0], "Q") - 1, pd.Period(TOLD[1], "Q"), freq="Q")
    for company, row in times.items():
        left, mine = sorted(t.replace(tzinfo=None) for t in row), {}
        for q in quarters:
            end = q.end_time.normalize()
            at = next((t for t in left if end < pd.Timestamp(t).normalize() <= end + pd.Timedelta(days=LATE)), None)
            if at is not None:
                mine[q] = at
                left = [t for t in left if t > at]
        out[company] = mine
    return out


def known(surprise: Frame, told: Told, sessions: pd.DatetimeIndex, inside: Frame) -> Frame:
    """On each ranking day the surprise of the last quarter told by TOLD_BY; blank when older than OLD sessions, or never told."""
    out = pd.DataFrame(np.nan, index=inside.index, columns=inside.columns)
    for company in inside.columns[inside.any()].intersection(surprise.columns):
        mine = sorted((at, q) for q, at in told.get(company, {}).items())
        for day in inside.index[inside[company]]:
            by = day + pd.Timedelta(hours=TOLD_BY.hour, minutes=TOLD_BY.minute)
            last = next(((at, q) for at, q in reversed(mine) if at <= by), None)
            if last and sessions.searchsorted(day) - sessions.searchsorted(pd.Timestamp(last[0]).normalize()) <= OLD:
                out.loc[day, company] = surprise[company].get(last[1], np.nan)
    return out


# ---------------------------------------------------------------- check and look
def study(step: Frame, t: Mapping[str, Frame], inside: Frame, found: Frame) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    after = mm.month_returns(step, t["open"], t["close"], inside)
    span = mm.span(after)
    score = mm.ranked(found.where(inside)).where(inside)
    months = {name: mm.monthly(mm.held(score.loc[span], best, keep), after.loc[span], inside.loc[span]) for name, best, keep in (("surprise", mm.BEST, mm.KEEP), ("surprise_best_20", 20, 40))}
    net = mm.result(months["surprise"])
    return {"version": "prereg14-v1", "ranked": f"{span[0].date()} to {span[-1].date()}", "look": mm.look(net, SEED),
            "described": {**{name: mm._described(m) for name, m in months.items()}, "years": mm.by_held_year(net), "known": round(float(found.notna().loc[span].sum().sum() / inside.loc[span].sum().sum()), 3)}}


def check(inside: Frame, found: Frame, told: Told, facts: Mapping[str, Any]) -> dict[str, Any]:
    """What the profits are like; no result."""
    days = inside.index[(inside.index >= mm.FIRST) & (inside.index <= mm.LAST)]
    share = (found.notna() & inside).loc[days].sum(axis=1) / inside.loc[days].sum(axis=1)
    lag = pd.Series([(pd.Timestamp(at).normalize() - q.end_time.normalize()).days for row in told.values() for q, at in row.items()])
    by_year = {str(y): round(float(x.mean()), 3) for y, x in share.groupby(share.index.year)}
    return {**facts, "known": by_year, "enough": min(by_year.values()) >= 0.60, "days_until_told": lag.quantile([0.05, 0.5, 0.95]).round(0).tolist() if len(lag) else [],
            "size": np.round(np.nanpercentile(found.where(inside).loc[days].to_numpy(), [1, 5, 25, 50, 75, 95, 99]), 2).tolist()}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs nothing but the exchange and month_model.py's price files. Exit 3: the time was up, start it again."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--collect", type=float, metavar="MINUTES", help="read filings for that long")
    which.add_argument("--check", action="store_true", help="what they are like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--folder", type=Path, default=Path("old_profits"))
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        get = nse.make_get(ep.make_opener())
        companies, t, step, inside, _ = mm.ready(get, args.prices)
        if args.collect is not None:
            return 0 if collect(get, args.folder, companies, inside, args.collect) else 3
        missing = [str(q) for q in wanted(listed(get, args.folder), companies, inside) if q in QUARTERS and not (args.folder / f"{q}.parquet").exists()]
        if missing:
            raise RuntimeError(f"not read yet: {', '.join(sorted(missing))}")
        meetings, announced, _ = rh.read_lists(get, *TOLD, TOLD[1])
        dated = lambda rows, key, form: [{**r, "day": str(at.date())} for r in rows if not pd.isna(at := pd.to_datetime(str(r.get(key)).strip(), format=form, errors="coerce"))]
        told = when_told(rh.read_results(companies, dated(meetings, "bm_date", "%d-%b-%Y"), dated(announced, "an_dt", "%d-%b-%Y %H:%M:%S")))
        table, facts = profits(args.folder)
        found = known(surprises(table), told, t["close"].index, inside)
        out = check(inside, found, told, facts)
        if args.study:
            if not out["enough"]:
                raise RuntimeError(f"under 60% known in a year: {out['known']}")
            out = study(step, t, inside, found)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

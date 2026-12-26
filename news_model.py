"""PREREG13: does the wording of a company's announcements tell which stocks do better the month after? Rules fixed in PREREG13_NEWS_WORDS_2026-12-25.md.

`--collect`: the exchange's old announcements into small quarter files. `--check`: what they are like, never a result. `--study`: the registered look, once.
Prices, the stocks of a month, the portfolio, its cost and the verdict are those of month_model.py (PREREG12).
Research only: reads the exchange's public lists (GET), no database, prints counts, words, means and intervals, never a price.
Failure model (written before the code):
- An announcement told after the ranking must not help it: only what was told by TOLD_BY on the ranking day counts.
- The words must not be chosen with later months in view: the list of words is made anew each year from the months already sold.
- The model would learn names instead of news: the words of a company's own name are taken out of its announcements.
- A company that was talked about a lot is not a better one: a word counts once, however often it was said.
- A broken list must not pass for a quiet week: an empty or unreadable answer is asked for again and then ends the run.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import sparse

import month_model as mm
import nse_fundamental_load as nse
import results_hold as rh

log = logging.getLogger("news_model")

NEWS = (dt.date(2012, 4, 1), dt.date(2025, 1, 31))
TOLD_BY, WINDOWS = dt.time(15, 0), 3                   # the announcements since the third ranking day before
PENALTY, WORDS, IN_MONTHS, SEEN = 1.0, 2000, 12, 100    # a word counts when that many stocks of a month had it, in that many months
SEED = 20261228
WORD = re.compile(r"[a-z]{3,}")
TEXT = 1500                                            # letters kept of an announcement
Frame = pd.DataFrame
Said = list[dict[str, frozenset[str]]]                  # for each ranking day {company: the words said since the one before}


def collect(get: rh.Get, folder: Path, first: dt.date, last: dt.date) -> None:
    """One file a quarter: symbol, isin, name, time, text. A quarter that is there is left alone."""
    folder.mkdir(parents=True, exist_ok=True)
    for quarter in pd.period_range(first, last, freq="Q"):
        if (path := folder / f"{quarter}.parquet").exists():
            continue
        begin, end = max(quarter.start_time.date(), first), min(quarter.end_time.date(), last)
        rows, unread = [], 0
        days = pd.date_range(begin, end)
        for piece in np.array_split(days, max(1, len(days) // 7)):          # a week or a little more each: a rest of one Sunday has no announcements and reads like a broken list
            a, b = pd.Timestamp(piece[0]).date(), pd.Timestamp(piece[-1]).date()
            for r in rh._ask(get, "corporate-announcements?index=equities", a, b):
                if (at := rh._stamp(r.get("an_dt"))) is None:
                    unread += 1
                    continue
                rows.append((*(str(r.get(k) or "").strip() for k in ("symbol", "sm_isin", "sm_name")), at, f"{r.get('desc') or ''} {r.get('attchmntText') or ''}"[:TEXT]))
        if unread > 0.01 * (len(rows) + unread):
            raise RuntimeError(f"{quarter}: {unread} announcements without a readable time")
        part = path.with_suffix(".part")
        pd.DataFrame(rows, columns=["symbol", "isin", "name", "at", "text"]).drop_duplicates().to_parquet(part)
        part.replace(path)
        log.info("%s: %s announcements", quarter, len(rows))


def words(text: str, name: str) -> set[str]:
    """The words of a text, without those of the company's name."""
    return set(WORD.findall(text.lower())) - set(WORD.findall(name.lower()))


def said(folder: Path, companies: mm.Companies, inside: Frame) -> tuple[Said, dict[str, Any]]:
    """(the words said about each stock of the month in the window that ends on each ranking day, what the lists are like)."""
    ends = inside.index + pd.Timedelta(hours=TOLD_BY.hour, minutes=TOLD_BY.minute)
    ever = set(inside.columns[inside.any()])
    out: list[dict[str, set[str]]] = [defaultdict(set) for _ in ends]
    by_year, unknown = Counter(), 0
    for quarter in pd.period_range(*NEWS, freq="Q"):
        if not (path := folder / f"{quarter}.parquet").exists():
            raise RuntimeError(f"the announcements of {quarter} were never read")
        rows = pd.read_parquet(path)
        at = np.searchsorted(ends, rows["at"].to_numpy(), side="left")          # told at the very minute still counts
        for m, day, symbol, isin, name, text in zip(at, rows["at"].dt.strftime("%Y-%m-%d"), rows["symbol"], rows["isin"], rows["name"], rows["text"]):
            company = companies.find({"isin": isin, "symbol": symbol, "day": day})
            unknown += company is None
            if m < len(ends) and company in ever:
                out[m][company] |= words(text, f"{name} {symbol}")
        by_year.update({str(y): int(n) for y, n in rows["at"].dt.year.value_counts().items()})
        log.info("%s read", path.stem)
    return [{c: frozenset(w) for c, w in month.items()} for month in out], {"announcements": dict(by_year), "of_no_known_company": unknown}


def windows(month: Said, columns: Sequence[str], inside: np.ndarray) -> list[dict[int, frozenset[str]]]:
    """For each ranking day {number of a stock of the month: its words over the last WINDOWS windows}."""
    return [{i: frozenset().union(*(month[k].get(columns[i], frozenset()) for k in range(max(0, m - WINDOWS + 1), m + 1))) for i in np.flatnonzero(inside[m])} for m in range(len(month))]


def vocabulary(texts: Sequence[Mapping[int, frozenset[str]]]) -> dict[str, int]:
    """The WORDS commonest words of these months that at least SEEN stocks had in all and that came up in at least IN_MONTHS months."""
    total, months = Counter(), Counter()
    for month in texts:
        count = Counter(w for ws in month.values() for w in ws)
        total.update(count)
        months.update(count.keys())
    good = sorted((-n, w) for w, n in total.items() if n >= SEEN and months[w] >= IN_MONTHS)
    return {w: i for i, (_, w) in enumerate(good[:WORDS])}


def table(month: Mapping[int, frozenset[str]], known: Mapping[str, int]) -> np.ndarray:
    """One row a stock, one column a word: 1 said, 0 not, less the month's mean."""
    cells = [(row, known[w]) for row, ws in enumerate(month.values()) for w in ws if w in known]
    x = sparse.csr_matrix((np.ones(len(cells)), tuple(zip(*cells)) if cells else ([], [])), shape=(len(month), len(known))).toarray()
    return x - x.mean(axis=0)


def scores(texts: Sequence[Mapping[int, frozenset[str]]], after: Frame, inside: Frame) -> tuple[Frame, pd.Series]:
    """(each stock's score by ranking day, the last weights). A ranking learns from the months sold on or before its day: all but the last two; the words are chosen from the same months at the first ranking of a year."""
    target = mm.ranked(after.reindex(inside.index).where(inside)).to_numpy()
    first = int(np.argmax(inside.any(axis=1).to_numpy()))
    out = np.full(inside.shape, np.nan)
    known: dict[str, int] = {}
    a = b = weights = np.zeros(0)
    done = 0
    for m in range(first + mm.LEARN + 1, len(inside)):
        if not known or inside.index[m].year != inside.index[m - 1].year:
            known, done = vocabulary(texts[first:m - 1]), first
            a, b = np.zeros((len(known), len(known))), np.zeros(len(known))
        for k in range(done, m - 1):
            x = table(texts[k], known)
            a += x.T @ x / len(x)
            b += x.T @ target[k][list(texts[k])] / len(x)
        done, n = m - 1, m - 1 - first
        weights = np.linalg.solve(a / n + PENALTY * np.eye(len(known)), b / n)
        out[m][list(texts[m])] = table(texts[m], known) @ weights
    return pd.DataFrame(out, index=inside.index, columns=inside.columns), pd.Series(weights, index=list(known)).sort_values()


def study(step: Frame, t: Mapping[str, Frame], inside: Frame, month: Said) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    after = mm.month_returns(step, t["open"], t["close"], inside)
    texts = windows(month, list(inside.columns), inside.to_numpy())
    score, weights = scores(texts, after, inside)
    span = mm.span(after)
    ways = {"words": mm.held(score.loc[span], mm.BEST, mm.KEEP), "words_best_20": mm.held(score.loc[span], 20, 40)}
    months = {name: mm.monthly(hold, after.loc[span], inside.loc[span]) for name, hold in ways.items()}
    net = mm.result(months["words"])
    return {"version": "prereg13-v1", "ranked": f"{span[0].date()} to {span[-1].date()}", "look": mm.look(net, SEED),
            "described": {**{name: mm._described(m) for name, m in months.items()}, "years": mm.by_held_year(net), **mm.sorting(score, after, inside, span), **mm.big_and_small(ways["words"], after, inside, t["value"]), "bad_months": mm.bad_months(months["words"]), "worst_words": list(weights.index[:25]), "best_words": list(weights.index[::-1][:25])}}


def check(inside: Frame, month: Said, facts: Mapping[str, Any]) -> dict[str, Any]:
    """What the announcements are like; no result."""
    texts = windows(month, list(inside.columns), inside.to_numpy())
    share = pd.Series([np.mean([bool(w) for w in m.values()]) if m else np.nan for m in texts], index=inside.index).dropna()
    length = pd.Series([np.mean([len(w) for w in m.values()]) if m else np.nan for m in texts], index=inside.index).dropna()
    known = vocabulary(texts)
    by_year = lambda s: {str(y): round(float(x.mean()), 3) for y, x in s.groupby(s.index.year)}
    return {**facts, "stocks_with_words": by_year(share), "words_a_stock": by_year(length), "words_kept": len(known), "commonest": list(known)[:60], "rarest_kept": list(known)[-40:]}


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs nothing but the exchange and month_model.py's price files."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--collect", action="store_true", help="the exchange's old announcements, quarter by quarter")
    which.add_argument("--check", action="store_true", help="what they are like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--folder", type=Path, default=Path("old_news"))
    parser.add_argument("--prices", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        get = nse.make_get(ep.make_opener())
        if args.collect:
            collect(get, args.folder, *NEWS)
            return 0
        companies, t, step, inside, _ = mm.ready(get, args.prices)
        month, facts = said(args.folder, companies, inside)
        out = check(inside, month, facts) if args.check else study(step, t, inside, month)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

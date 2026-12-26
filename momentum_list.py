"""PREREG4 momentum factor list (claude/PREREG4_2026-12-04_momentum_list.md, v1).

Research only: reads NSE's public lists and Upstox daily candles; no database, no orders.

At a cut-off date C (NSE's reviews use 31 May and 30 Nov) it ranks the eligible Nifty 200 stocks (Nifty 200
member, in NSE's F&O lot-size list, >= MIN_CLOSES daily closes up to C) by the Normalised Momentum Score that
NSE's Nifty200 Momentum 30 index describes, and prints the top 30 for two variants:

  sigma  = stdev (sample) of the last 252 daily log returns x sqrt(252)
  A      r6 = C_t / C_{t-126} - 1, r12 = C_t / C_{t-252} - 1            (NSE wording; primary)
  B      r6 = C_{t-21} / C_{t-147} - 1, r12 = C_{t-21} / C_{t-273} - 1  (last month skipped, MSCI convention)
  z      z-score of r6 / sigma and of r12 / sigma across the eligible set (population sd), each winsorised at
         +-3; Z = 0.5 z6 + 0.5 z12; score = 1 + Z if Z >= 0 else 1 / (1 - Z)

Modes: rank (above; the report is frozen: saved to the project and committed as momentum_lists/<C>.json),
f1 (a frozen report vs NSE's list for THAT review; PASS needs an overlap >= 24 of exactly 30 symbols: from NSE's
constituent file only from C + 31 days, when it has switched; or, PREREG4 v1.2, from NSE's announcement any day
after C: the file still in force minus the press release's exclusions plus its inclusions, refused unless that
arithmetic holds; a later file-based run confirms it; never from C + 183 days) and f2 (one finished month: equal-weight price return
of the variant A top 30 in force minus Nifty 200's, plus the official index's for context). Every stock must have
a close on each of NIFTY's last 274 sessions up to C (a gap or stale feed is a failure, not a shift). A stock
with a one-day move beyond the jump guard inside its window is left out (missed corporate-action adjustment) and
counted; more than 5% of the eligible stocks left out or failed to load makes the run INCOMPLETE (counts only, no
list). Fail closed, loudly.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import math
import os
import statistics
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

import pandas as pd

import share_codes

LOGGER = logging.getLogger("momentum_list")

VERSION = "prereg4-momentum-list-v1"
NIFTY200_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv"
FO_LOTS_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
MOMENTUM_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty200Momentum30_list.csv"   # in force
NIFTY200_KEY = "NSE_INDEX|Nifty 200"                 # Upstox instrument master, checked 4 Dec 2026
MOMENTUM_INDEX_KEY = "NSE_INDEX|Nifty200Momentm30"    # the official index (F2, descriptive)
TOP = 30
SHOWN = 45                       # ranks 31-45 printed too (buffer context)
PASS_OVERLAP = 24
YEAR, HALF, MONTH = 252, 126, 21
MIN_CLOSES = YEAR + MONTH + 1    # C_{t-273} must exist (variant B)
JUMP = math.log(1.35)            # |one-day log return| above this: left out (corporate-action risk)
MAX_LEFT_OUT = 0.05
WINSOR = 3.0
HISTORY_DAYS = 450               # calendar days requested: > MIN_CLOSES sessions
F1_WAIT_DAYS = 31                # NSE's review takes effect ~4 weeks after the cut-off: F1 before that reads the old list
F1_LAST_DAYS = 183               # from the next cut-off on, NSE's list may already be the next review's
F1_SWITCHED_DAYS = 45            # v1.3: by C + 45 NSE's file has switched (effective closes: 30 Dec 2025, 27 Jun 2025)
F2_DAYS = 70                     # calendar days of bars requested for one month
FIRST_REVIEW = dt.date(2026, 11, 30)     # PREREG4's first cut-off: from its review on, a missing report is loud
STALE_DAYS = 7                   # NIFTY's last bar this long before C: the data are not there yet
VARIANTS = {"A": 0, "B": MONTH}  # variant -> sessions skipped at the end


def normalised(z: float) -> float:
    """NSE / MSCI normalised score: 1 + Z above zero, 1 / (1 - Z) below."""
    return 1.0 + z if z >= 0 else 1.0 / (1.0 - z)


def _zscores(values: Mapping[str, float]) -> dict[str, float]:
    """Population z-scores, winsorised at +-WINSOR (all zero when every value is equal)."""
    mean = statistics.fmean(values.values())
    sd = statistics.pstdev(values.values())
    if sd == 0:
        return dict.fromkeys(values, 0.0)
    return {key: max(-WINSOR, min(WINSOR, (value - mean) / sd)) for key, value in values.items()}


def inputs(closes: pd.Series) -> dict[str, Any] | None:
    """sigma and both variants' returns from one stock's closes (oldest first, cut at C), or None when the
    history is too short. `jump` is True when a one-day move inside the window breaks the guard."""
    values = [float(v) for v in closes.dropna().tolist()]
    if len(values) < MIN_CLOSES or any(v <= 0 for v in values[-MIN_CLOSES:]):
        return None
    window = values[-MIN_CLOSES:]
    logs = [math.log(b / a) for a, b in zip(window, window[1:])]
    sigma = statistics.stdev(logs[-YEAR:]) * math.sqrt(YEAR)
    out: dict[str, Any] = {"sigma": sigma, "jump": any(abs(r) > JUMP for r in logs)}
    for name, skip in VARIANTS.items():
        end = window[-1 - skip]
        out[name] = (end / window[-1 - skip - HALF] - 1.0, end / window[-1 - skip - YEAR] - 1.0)
    return out


def rank(stock_inputs: Mapping[str, Mapping[str, Any]], variant: str) -> list[dict[str, Any]]:
    """Every stock ranked by normalised momentum score for one variant (ties: higher Z, then symbol)."""
    usable = {s: v for s, v in stock_inputs.items() if v["sigma"] > 0}
    if not usable:
        return []
    z6 = _zscores({s: v[variant][0] / v["sigma"] for s, v in usable.items()})
    z12 = _zscores({s: v[variant][1] / v["sigma"] for s, v in usable.items()})
    rows = []
    for symbol, v in usable.items():
        z = 0.5 * z6[symbol] + 0.5 * z12[symbol]
        rows.append({"symbol": symbol, "score": normalised(z), "z": z, "r6": v[variant][0], "r12": v[variant][1],
                     "sigma": v["sigma"]})
    rows.sort(key=lambda r: (-r["score"], -r["z"], r["symbol"]))
    return rows


def fo_symbols(text: str) -> set[str]:
    """Symbols in NSE's F&O lot-size CSV (second column, padded with spaces; header and index rows skipped)."""
    symbols = set()
    for line in text.splitlines()[1:]:
        cells = [c.strip().upper() for c in line.split(",")]
        if len(cells) > 1 and cells[1] and cells[1] != "SYMBOL":
            symbols.add(cells[1])
    return symbols


def build(members: Sequence[tuple[str, str]], fo: set[str], cutoff: dt.date,
          load: Callable[[str], pd.DataFrame], sessions: Sequence[pd.Timestamp]) -> dict[str, Any]:
    """The run's report: counts and both variants' lists. `sessions` are NIFTY's trading days up to C: a
    stock must have a close on every one of the last MIN_CLOSES of them (a gap, a stale feed or a bad
    price is a failure, never a silent shift of t-126 / t-252); one whose history starts later is short."""
    if len(sessions) < MIN_CLOSES:
        raise ValueError(f"only {len(sessions)} NIFTY sessions up to the cut-off")
    window = pd.DatetimeIndex(sessions[-MIN_CLOSES:])
    eligible = sorted((s, k) for s, k in members if s in fo)
    failed: dict[str, str] = {}
    short, jumped, stock_inputs = [], [], {}
    for symbol, key in eligible:
        try:
            frame = load(key)
            closes = frame["Close"].dropna()   # cut at C by the reindex to NIFTY sessions below
        except PermissionError:
            raise
        except Exception as exc:   # counted, and the run is INCOMPLETE past MAX_LEFT_OUT
            LOGGER.warning("history for %s failed: %s", symbol, type(exc).__name__)
            failed[symbol] = f"load: {type(exc).__name__}"
            continue
        if closes.empty or closes.index[0] > window[0]:
            short.append(symbol)
            continue
        aligned = closes.reindex(window)
        if aligned.isna().any():
            failed[symbol] = f"missing {int(aligned.isna().sum())} of the last {MIN_CLOSES} sessions"
        elif (aligned <= 0).any():
            failed[symbol] = "non-positive close"
        else:
            got = inputs(aligned)
            if got["sigma"] <= 0:
                failed[symbol] = "zero volatility"
            elif got["jump"]:
                jumped.append(symbol)
            else:
                stock_inputs[symbol] = got
    report: dict[str, Any] = {
        "version": VERSION, "cutoff": cutoff.isoformat(), "window": [window[0].date().isoformat(),
                                                                       window[-1].date().isoformat()],
        "members": len(members), "members_sha256": _digest(sorted(members)), "fo_sha256": _digest(sorted(fo)),
        "members_list": [list(pair) for pair in sorted(members)],
        "fo_eligible": len(eligible), "not_fo": sorted(s for s, _k in members if s not in fo),
        "ranked": len(stock_inputs), "failed": dict(sorted(failed.items())),
        "short_history": sorted(short), "jump_guarded": sorted(jumped)}
    left_out = len(failed) + len(jumped)
    if not eligible or left_out > MAX_LEFT_OUT * len(eligible) or len(stock_inputs) < SHOWN:
        report["status"] = "INCOMPLETE"
        return report
    report["status"] = "COMPLETE"
    for variant in VARIANTS:
        rows = rank(stock_inputs, variant)
        report[f"variant_{variant}"] = {
            "top": [r["symbol"] for r in rows[:TOP]], "next": [r["symbol"] for r in rows[TOP:SHOWN]],
            "rank": {r["symbol"]: position for position, r in enumerate(rows, 1)},
            "rows": [{k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()} for r in rows[:SHOWN]]}
    return report


def _digest(value: Any) -> str:
    """sha256 of the JSON form (lists sorted by the caller)."""
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def official_symbols(rows: Sequence[tuple[str, str]]) -> list[str]:
    """NSE's published list for F1: exactly TOP distinct symbols, or the wrong list was read."""
    symbols = [s for s, _k in rows]
    if len(symbols) != TOP or len(set(symbols)) != TOP:
        raise ValueError(f"official list has {len(symbols)} rows / {len(set(symbols))} symbols, not {TOP}")
    return sorted(symbols)


def announced_symbols(current: Sequence[str], excluded: Sequence[str], included: Sequence[str],
                      universe: Collection[str]) -> list[str]:
    """PREREG4 v1.2: NSE's list for a review from its announcement = the list in force (`current`) minus the press
    release's exclusions plus its inclusions. Refused when the file has already switched or the transcription is
    wrong: every exclusion must be in force, no inclusion may be, every inclusion must be in the Nifty 200 list
    the rank run used (`universe`: the index is drawn from it, so a typo is caught), the counts must match, no
    symbol twice. A real but wrong symbol can still pass: the file-based F1 from C + 31 days confirms or replaces."""
    problems = []
    if len(set(excluded)) != len(excluded) or len(set(included)) != len(included):
        problems.append("a symbol is listed twice")
    if missing := sorted(set(excluded) - set(current)):
        problems.append(f"exclusions not in the list in force (switched already?): {', '.join(missing)}")
    if present := sorted(set(included) & set(current)):
        problems.append(f"inclusions already in the list in force: {', '.join(present)}")
    if outside := sorted(set(included) - set(universe)):
        problems.append(f"inclusions not in the rank run's Nifty 200 list (typo?): {', '.join(outside)}")
    if not excluded:
        problems.append("no exclusions: an announcement of this review changes the list")
    if len(excluded) != len(included):
        problems.append(f"{len(excluded)} exclusions but {len(included)} inclusions")
    if problems:
        raise ValueError("; ".join(problems))
    return official_symbols([(s, "") for s in (set(current) - set(excluded)) | set(included)])


def fidelity(report: dict[str, Any], official: Sequence[str], url: str) -> None:
    """F1 into each variant: overlap with NSE's list (PASS >= PASS_OVERLAP), each miss with our rank or why
    it was not ranked."""
    report["official"] = {"url": url, "symbols_sha256": _digest(sorted(official)), "symbols": sorted(official)}
    why = {s: "failed: " + r for s, r in report["failed"].items()}
    why |= {s: "short history" for s in report["short_history"]} | {s: "jump guard" for s in report["jump_guarded"]}
    why |= {s: "not in the F&O list" for s in report["not_fo"]}
    for variant in VARIANTS:
        section = report[f"variant_{variant}"]
        top = set(section["top"])
        missed = sorted(set(official) - top)
        section["f1"] = {"overlap": len(top & set(official)), "pass": len(top & set(official)) >= PASS_OVERLAP,
                         "missed": {s: section["rank"].get(s, why.get(s, "not in the Nifty 200 list"))
                                    for s in missed},
                         "extra": sorted(top - set(official))}


def _client():
    """The network client: a plain requests session."""
    import requests   # imported here so the pure functions above need no network library
    return requests.Session()


def _today() -> dt.date:
    """Today in IST (the cut-off and F1 checks)."""
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()


def _previous_month_end(day: dt.date) -> dt.date:
    """Last calendar day of the month before `day`'s month (the default cut-off / F2 month)."""
    return day.replace(day=1) - dt.timedelta(days=1)


def _sessions(load: Callable[[str], pd.DataFrame], nifty_key: str, until: dt.date) -> list[pd.Timestamp]:
    """NIFTY's trading days up to `until`; refused when its bars end more than STALE_DAYS before it."""
    sessions = [d for d in load(nifty_key).index if d <= pd.Timestamp(until)]
    if not sessions or sessions[-1] < pd.Timestamp(until - dt.timedelta(days=STALE_DAYS)):
        raise RuntimeError(f"NIFTY bars end {sessions[-1].date() if sessions else 'nowhere'}, before {until}")
    return sessions


def month_record(report: Mapping[str, Any], month: str, load: Callable[[str], pd.DataFrame],
                 sessions: Sequence[pd.Timestamp]) -> dict[str, Any]:
    """F2: equal-weight price return of the frozen list (variant A top 30) over one calendar month, minus Nifty
    200's over the same sessions (start = last session before the month, end = its last session; Nifty 200 needs a
    close on both, else the record cannot be made yet). A stock with no
    close on the start session, or a one-day move beyond the jump guard inside the month (a missed corporate-action
    adjustment), makes the record INCOMPLETE; one that stops trading counts from its last close (listed)."""
    first = dt.date.fromisoformat(month + "-01")
    before = [d for d in sessions if d < pd.Timestamp(first)]
    inside = [d for d in sessions if d >= pd.Timestamp(first)]
    if not before or not inside:
        raise ValueError(f"no NIFTY session before or inside {month}")
    start, end = before[-1], inside[-1]
    keys = dict(report["members_list"])
    symbols = report["variant_A"]["top"]

    ended_early, jumped = [], []

    def change(key: str, symbol: str = "") -> float | None:
        """Close-to-close return from `start` to the last close on or before `end` (None: no start close; for an
        index, also no close on `end`: it must span exactly the list's sessions)."""
        closes = load(key)["Close"].dropna()
        if start not in closes.index or (not symbol and end not in closes.index):
            return None
        window = closes[(closes.index >= start) & (closes.index <= end)]
        if symbol and window.index[-1] < end:
            ended_early.append(symbol)
        if symbol and any(abs(math.log(b / a)) > JUMP for a, b in zip(window, window.iloc[1:])):
            jumped.append(symbol)
        return float(window.iloc[-1] / closes[start] - 1.0)

    returns = {s: change(keys[s], s) for s in symbols}
    failed = sorted(s for s, r in returns.items() if r is None)
    benchmark = change(NIFTY200_KEY)
    if benchmark is None:
        raise RuntimeError("Nifty 200 has no close on the start or end session: rerun when its bars are there")
    try:
        official = change(MOMENTUM_INDEX_KEY)
    except Exception as exc:   # descriptive only: the record stands without it
        LOGGER.warning("official index return unavailable: %s", type(exc).__name__)
        official = None
    record: dict[str, Any] = {
        "version": VERSION, "month": month, "list_cutoff": report["cutoff"], "list": symbols,
        "list_sha256": _digest(symbols), "start_session": start.date().isoformat(),
        "end_session": end.date().isoformat(), "failed": failed, "ended_early": sorted(ended_early),
        "jump_guarded": sorted(jumped),
        "status": "INCOMPLETE" if failed or jumped or len(symbols) != TOP else "COMPLETE"}
    if record["status"] == "COMPLETE":
        mean = statistics.fmean(returns.values())
        record |= {"returns": {s: round(r, 6) for s, r in returns.items()}, "list_return": round(mean, 6),
                   "nifty200_return": round(benchmark, 6), "difference": round(mean - benchmark, 6),
                   "official_index_return": None if official is None else round(official, 6),
                   "minus_official_index": None if official is None else round(mean - official, 6)}
    return record


def frozen_reports(folder: str) -> list[dict[str, Any]]:
    """Every frozen rank report in `folder` (momentum_lists/<cut-off>.json), in file-name (= cut-off) order. A file whose name
    is not its own cut-off is refused (a mislabelled list must never be read as another review's)."""
    import glob
    reports = []
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(path, encoding="utf-8") as handle:
            report = json.load(handle)
        if os.path.basename(path) != f"{report.get('cutoff')}.json":
            raise ValueError(f"{path} holds the report for cut-off {report.get('cutoff')}")
        reports.append(report)
    return reports


def review_in_force(month: str) -> dt.date:
    """The NSE review whose list holds in `month`: the latest 31 May / 30 Nov cut-off with C + F1_WAIT_DAYS on or
    before the month's first day."""
    first = dt.date.fromisoformat(month + "-01")
    cutoffs = [dt.date(y, mo, d) for y in (first.year - 1, first.year) for mo, d in ((5, 31), (11, 30))]
    return max(c for c in cutoffs if c + dt.timedelta(days=F1_WAIT_DAYS) <= first)


def current_list(reports: Sequence[Mapping[str, Any]], month: str) -> tuple[Mapping[str, Any] | None, str, int]:
    """(list, reason, exit code) for `month`. Only the review in force counts, never an older list: its frozen
    report must exist with an F1 PASS. Before any frozen report: nothing yet (0). Review failed F1: the lane is
    withdrawn (0). Report or F1 result missing for a review from FIRST_REVIEW on: someone must commit it (1)."""
    review = review_in_force(month).isoformat()
    match = [r for r in reports if r["cutoff"] == review]
    if not match:
        if review < FIRST_REVIEW.isoformat():
            return None, f"no list before PREREG4's first review ({FIRST_REVIEW}): nothing to record", 0
        return None, f"the frozen report for the {review} review is missing: commit it, then run f2 for {month}", 1
    f1 = match[0].get("variant_A", {}).get("f1")
    if f1 is None:
        return None, f"the {review} review has no F1 result yet: run f1, commit, then f2 for {month}", 1
    if f1.get("pass") is not True:
        return None, f"the {review} review failed F1: the lane is withdrawn, nothing to record", 0
    return match[0], f"list of the {review} review", 0


def _emit(report: Mapping[str, Any], out: str) -> None:
    """Print the JSON report and, with --out, write it too."""
    text = json.dumps(report, indent=1, sort_keys=True)
    print(text)
    if out:
        with open(out, "w", encoding="utf-8") as handle:
            handle.write(text)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI, three modes. rank: rank at --cutoff (default: last day of the previous month) and print the report to
    freeze. f1: compare a frozen --report with NSE's list (its constituent file, or v1.2 its announcement: the
    file in force with --excluded / --included from --announcement-url; --replace to replace a recorded result).
    f2: one month's record (--month, default
    the previous month) of the list in force, from a frozen --report or, with --report-folder, the latest frozen
    report with an F1 PASS. Exit 0 done (F1 / F2 results inside), 1 INCOMPLETE / F1 not computable, 2 refused."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("rank", "f1", "f2"), default="rank")
    parser.add_argument("--cutoff", type=dt.date.fromisoformat, help="rank: cut-off date C (YYYY-MM-DD)")
    parser.add_argument("--report", default="", help="f1 / f2: a frozen rank report (JSON)")
    parser.add_argument("--report-folder", default="", help="f2: folder of frozen reports; the list in force is used")
    parser.add_argument("--official-url", default="", help="f1: NSE's constituent CSV (default: nsearchives)")
    parser.add_argument("--announcement-url", default="", help="f1 (v1.2): NSE's press release for this review")
    parser.add_argument("--excluded", default="", help="f1 (v1.2): the press release's exclusions, comma-separated")
    parser.add_argument("--included", default="", help="f1 (v1.2): the press release's inclusions, comma-separated")
    parser.add_argument("--replace", action="store_true", help="f1: replace a recorded result with a different list")
    parser.add_argument("--month", default="", help="f2: YYYY-MM (default: the previous month)")
    parser.add_argument("--out", default="", help="also write the result (JSON) here")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    today = _today()
    if args.mode == "f1":
        return _f1(args, today)
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")
    if not token:
        print("UPSTOX_ANALYTICS_TOKEN is not set", file=sys.stderr)
        return 2
    import stage2_rule_replay as replay   # the replay's NSE list parser and its retrying Upstox loader

    client = _client()
    if args.mode == "f2":
        return _f2(args, today, client, token, replay)
    cutoff = args.cutoff or _previous_month_end(today)
    if cutoff > today:
        print(f"cut-off {cutoff} is in the future", file=sys.stderr)
        return 2
    members = replay.index_members(client, NIFTY200_URL, minimum=180, name="Nifty 200")
    response = client.get(FO_LOTS_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    response.raise_for_status()
    fo = fo_symbols(response.text)
    if len(fo) < 100:
        raise RuntimeError(f"F&O list looks wrong: {len(fo)} symbols")
    load = lambda key: replay.load_bars(client, token, key, today=cutoff, days=HISTORY_DAYS)  # noqa: E731
    report = build(members, fo, cutoff, load, _sessions(load, replay.NIFTY_KEY, cutoff))
    report["lists_downloaded"] = today.isoformat()   # members / F&O lists are as of this day, not of C
    _emit(report, args.out)
    return 0 if report["status"] == "COMPLETE" else 1


def _f1(args: argparse.Namespace, today: dt.date) -> int:
    """F1 on a frozen report, only while NSE's list for that review can be read: from its constituent file once it
    has switched (C + 31 days; v1.3: a first F1 from the file also needs the file to differ from the previous
    review's official list, see _unswitched), or from its announcement (v1.2: --announcement-url with the press
    release's --excluded and --included) any day after C; never from C + 183 days. A recorded result is never
    moved quietly (its f1_run day is when the paper portfolio switches): see _earlier_result."""
    announced = bool(args.announcement_url or args.excluded or args.included)
    if not args.report or (announced and not (args.announcement_url.startswith("https://") and args.excluded
                                              and args.included)):
        print("f1 needs --report (and, from NSE's announcement, an https --announcement-url with both --excluded "
              "and --included)", file=sys.stderr)
        return 2
    with open(args.report, encoding="utf-8") as handle:
        report = json.load(handle)
    cutoff = dt.date.fromisoformat(report["cutoff"])
    first = cutoff + dt.timedelta(days=1 if announced else F1_WAIT_DAYS)
    last = cutoff + dt.timedelta(days=F1_LAST_DAYS)
    if report.get("status") != "COMPLETE":
        print("the frozen report is not COMPLETE", file=sys.stderr)
        return 2
    if not first <= today < last:
        source = "announcement" if announced else "constituent file"
        print(f"F1 for this review reads NSE's {source} only from {first} until before {last}", file=sys.stderr)
        return 2
    import stage2_rule_replay as replay

    url = args.official_url or MOMENTUM_URL
    try:
        current = official_symbols(replay.index_members(_client(), url, minimum=1, name="official"))
        if announced:
            excluded, included = _symbols(args.excluded), _symbols(args.included)
            official = announced_symbols(current, excluded, included, {s for s, _k in report["members_list"]})
        else:
            official = current
            if "f1" not in report.get("variant_A", {}) and (refusal := _unswitched(args.report, cutoff, current,
                                                                                   today)):
                print(refusal, file=sys.stderr)
                return 2
        if "f1" in report.get("variant_A", {}):
            code = _earlier_result(report, official, url, today, announced=announced, replace=args.replace)
            if code is not None:          # 0: the recorded result and its day stand; 2: refused, nothing written
                if code == 0:
                    report.pop("f1_error", None)
                    _emit(report, args.out)
                return code
        fidelity(report, official, args.announcement_url if announced else url)
        report["official"]["basis"] = "announcement" if announced else "constituents"
        if announced:
            report["official"] |= {"constituents_url": url, "excluded": sorted(excluded), "included": sorted(included)}
        report["f1_run"] = today.isoformat()
        report.pop("f1_error", None)
        code = 0
    except Exception as exc:   # the frozen ranking is still printed; F1 is reported as not computable
        if "f1" in report.get("variant_A", {}):   # a recorded result stays as it is: nothing is written
            print(f"F1 not computable, the recorded result is unchanged: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return 1
        report["f1_error"] = f"{type(exc).__name__}: {exc}"
        code = 1
    _emit(report, args.out)
    return code


def previous_cutoff(cutoff: dt.date) -> dt.date:
    """The review cut-off before `cutoff` (31 May <-> 30 Nov)."""
    return dt.date(cutoff.year, 5, 31) if cutoff.month == 11 else dt.date(cutoff.year - 1, 11, 30)


def _unswitched(report_path: str, cutoff: dt.date, current: Sequence[str], today: dt.date) -> str:
    """PREREG4 v1.3: why a first constituent-file F1 must not run now ('' = it may). NSE's file can still hold the
    previous review's list after C + 31 days; scoring against it would record the wrong review. Before
    C + F1_SWITCHED_DAYS the file must differ from the list NSE published for the previous review (its official
    list, frozen next to this report); without that list on record (the first review), F1 comes from the
    announcement (the file confirms it) or waits until then. From C + F1_SWITCHED_DAYS the file is taken as
    switched: NSE's changes take effect within about four weeks, and a file still equal to the previous list then
    means NSE changed nothing (no announcement could be scored either: it has no exclusion)."""
    if today >= cutoff + dt.timedelta(days=F1_SWITCHED_DAYS):
        return ""
    path = os.path.join(os.path.dirname(report_path), f"{previous_cutoff(cutoff).isoformat()}.json")
    try:
        with open(path, encoding="utf-8") as handle:
            before = json.load(handle)["official"]["symbols"]
    except (OSError, ValueError, KeyError, TypeError):
        return (f"no list of the previous review ({previous_cutoff(cutoff)}) on record to tell whether NSE's file "
                "has switched: run F1 from NSE's announcement (the file then confirms it), or from the file from "
                f"{cutoff + dt.timedelta(days=F1_SWITCHED_DAYS)}")
    if sorted(current) == sorted(before):
        return ("NSE's file still holds the previous review's list (not switched yet): run again later (taken as "
                f"switched from {cutoff + dt.timedelta(days=F1_SWITCHED_DAYS)})")
    return ""


def _earlier_result(report: dict[str, Any], official: Sequence[str], url: str, today: dt.date, *, announced: bool,
                    replace: bool) -> int | None:
    """A rerun on a report that already holds an F1 result. Its f1_run day moves the paper portfolio's switch, so:
    - after an announcement-based result, the first file-based run from C + 31 confirms it (same list: it stands)
      or replaces it (kept in f1_confirmed); a file still holding the list from before the announcement is refused
      (NSE's file has not switched yet: comparing with it would score the previous review);
    - otherwise (including any run after that confirmation) the same list keeps the result and its day (the rerun
      is logged in f1_rechecked), and a different list (a corrected transcription, a changed file) is refused
      unless `replace`, the old result then kept in f1_history with its confirmation and rechecks.
    Returns 0 (stands), 2 (refused) or None (the caller computes and records the new result)."""
    earlier = report["official"]
    same = earlier["symbols_sha256"] == _digest(sorted(official))
    old = {"official": earlier, "f1_run": report.get("f1_run"),
           "f1": {v: report[v]["f1"] for v in ("variant_A", "variant_B") if "f1" in report.get(v, {})}}
    if not announced and earlier.get("basis") == "announcement" and "f1_confirmed" not in report:
        before = (set(earlier["symbols"]) - set(earlier["included"])) | set(earlier["excluded"])
        if not same and set(official) == before:
            print("NSE's file still holds the list from before the announcement (not switched yet): run again later",
                  file=sys.stderr)
            return 2
        report["f1_confirmed"] = {"run": today.isoformat(), "url": url, "same_list": same}
        if same:
            return 0
        report["f1_confirmed"]["replaced"] = old
        return None
    if same:
        report.setdefault("f1_rechecked", []).append(today.isoformat())
        return 0
    if not replace:
        print("NSE's list differs from the recorded F1 result: rerun with --replace to replace it (the old result is "
              "kept in f1_history)", file=sys.stderr)
        return 2
    old |= {key: report.pop(key) for key in ("f1_confirmed", "f1_rechecked") if key in report}
    report.setdefault("f1_history", []).append(old)
    return None


def _symbols(text: str) -> list[str]:
    """Comma-separated NSE symbols (spaces ignored); anything else is refused."""
    symbols = [s.strip() for s in text.split(",") if s.strip()]
    if bad := [s for s in symbols if not s.replace("&", "").replace("-", "").isalnum() or s != s.upper()]:
        raise ValueError(f"not NSE symbols: {', '.join(bad)}")
    return symbols


def _codes_now(today: dt.date) -> dict[str, str]:
    """Today's share codes, for a list stock that a split gave a new one (Bosch, 23 Dec 2026: the provider refuses the old code and
    the month could not be recorded). {} without the database: the old codes are read and a refused one still stops the run."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return {}
    import fundamental_load as fl
    return share_codes.read(fl.Db(url), today)


def _f2(args: argparse.Namespace, today: dt.date, client, token: str, replay) -> int:
    """F2 for one finished month: the list in force against Nifty 200 (and the official index, descriptive)."""
    month = args.month or _previous_month_end(today).strftime("%Y-%m")
    month_end = _previous_month_end((dt.date.fromisoformat(month + "-01") + dt.timedelta(days=32)).replace(day=1))
    if month_end >= today:
        print(f"{month} is not over yet", file=sys.stderr)
        return 2
    if args.report:
        with open(args.report, encoding="utf-8") as handle:
            reports = [json.load(handle)]
        if reports[0].get("cutoff") != review_in_force(month).isoformat():
            print(f"{args.report} is not the list in force in {month} (review {review_in_force(month)})",
                  file=sys.stderr)
            return 2
    elif args.report_folder:
        reports = frozen_reports(args.report_folder)
    else:
        print("f2 needs --report or --report-folder", file=sys.stderr)
        return 2
    report, reason, code = current_list(reports, month)
    print(f"{month}: {reason}", file=sys.stderr if code else sys.stdout)
    if report is None:
        return code
    codes = _codes_now(today)
    now = {key: share_codes.key_now(key, symbol, codes) for symbol, key in report["members_list"]}
    load = lambda key: replay.load_bars(client, token, now.get(key, key), today=month_end, days=F2_DAYS)  # noqa: E731
    record = month_record(report, month, load, _sessions(load, replay.NIFTY_KEY, month_end))
    record["new_codes"] = {symbol: now[key] for symbol, key in report["members_list"] if symbol in record["list"] and now[key] != key}
    _emit(record, args.out)
    return 0 if record["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main())

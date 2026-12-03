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

F1 (fidelity): with --official-url (NSE's list for THIS review: refused before C + 31 days and from C + 183 days,
and it must hold exactly 30 symbols), each variant's top 30 is compared with it; PASS needs an overlap >= 24. Every stock must
have a close on each of NIFTY's last 274 sessions up to C (a gap or stale feed is a failure, not a shift). A stock with a one-day move beyond the jump guard inside its window is left out
(unadjusted split / bonus risk) and counted; more than 5% of the eligible stocks left out or failed to load
makes the run INCOMPLETE (counts only, no list). Fail closed, loudly.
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
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

LOGGER = logging.getLogger("momentum_list")

VERSION = "prereg4-momentum-list-v1"
NIFTY200_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv"
FO_LOTS_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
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


def fidelity(report: dict[str, Any], official: Sequence[str], url: str) -> None:
    """F1 into each variant: overlap with NSE's list (PASS >= PASS_OVERLAP), each miss with our rank or why
    it was not ranked."""
    report["official"] = {"url": url, "symbols_sha256": _digest(sorted(official))}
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


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: rank at --cutoff, and F1 with --official-url. Exit 0 COMPLETE (F1 result in the report),
    1 INCOMPLETE or F1 not computable, 2 refused (no token, cut-off in the future, F1 outside its dates)."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cutoff", required=True, type=dt.date.fromisoformat, help="cut-off date C (YYYY-MM-DD)")
    parser.add_argument("--official-url", default="", help="NSE's constituent CSV for this review (F1); empty: none")
    parser.add_argument("--out", default="", help="also write the report (JSON) here")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")
    if not token:
        print("UPSTOX_ANALYTICS_TOKEN is not set", file=sys.stderr)
        return 2
    today = _today()
    if args.cutoff > today:
        print(f"cut-off {args.cutoff} is in the future", file=sys.stderr)
        return 2
    first, last = args.cutoff + dt.timedelta(days=F1_WAIT_DAYS), args.cutoff + dt.timedelta(days=F1_LAST_DAYS)
    if args.official_url and not first <= today < last:
        print(f"F1 for this review reads NSE's list only from {first} until before {last}", file=sys.stderr)
        return 2
    import stage2_rule_replay as replay   # the replay's NSE list parser and its retrying Upstox loader

    client = _client()
    members = replay.index_members(client, NIFTY200_URL, minimum=180, name="Nifty 200")
    response = client.get(FO_LOTS_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    response.raise_for_status()
    fo = fo_symbols(response.text)
    if len(fo) < 100:
        raise RuntimeError(f"F&O list looks wrong: {len(fo)} symbols")
    load = lambda key: replay.load_bars(client, token, key, today=args.cutoff, days=HISTORY_DAYS)  # noqa: E731
    sessions = [d for d in load(replay.NIFTY_KEY).index if d <= pd.Timestamp(args.cutoff)]
    if not sessions or sessions[-1] < pd.Timestamp(args.cutoff - dt.timedelta(days=STALE_DAYS)):
        raise RuntimeError(f"NIFTY bars end {sessions[-1].date() if sessions else 'nowhere'}, before the cut-off")
    report = build(members, fo, args.cutoff, load, sessions)
    code = 0 if report["status"] == "COMPLETE" else 1
    if args.official_url and code == 0:
        try:
            official = official_symbols(replay.index_members(client, args.official_url, minimum=1, name="official"))
            fidelity(report, official, args.official_url)
        except Exception as exc:   # the list is still printed; F1 is reported as not computable
            report["f1_error"] = f"{type(exc).__name__}: {exc}"
            code = 1
    text = json.dumps(report, indent=1, sort_keys=True)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    return code


if __name__ == "__main__":
    sys.exit(main())

"""Replay of the VCP swing setup on ~8 years of Upstox daily bars (research only, PREREG 6 Dec 2026).
The same pass also measures NSE's intraday vs overnight drift (intraday_drift.py, its own question).

WHY: the live Stage-2 rule gives 0 Buys, and all four Stage-2 replay variants keep its 15-session horizon
and ATR stops. market-lab's swing study (23 setups x 7 exits, 5 years, NIFTY 500 + F&O) kept one setup:
the VCP tightening break with a NIFTY 200-day gate, a 3R target and a 40-session limit (swing_setups.py
holds the rules). With risk of 6-13% a 3R target is ~18-40%, Kiran's 20-30% per trade. Their numbers come
from Yahoo data and their own code; this replays the rules on our data, our outcome engine and our costs.

PRE-REGISTERED (frozen 6 Dec 2026, before any run; SWING_SETUP_PREREG_2026-12-06.md):
  vcp-mkt200-3r40-v1  swing_setups rules, signal only while NIFTY closes above its SMA200
  vcp-3r40-v1         the same rules without the NIFTY gate (measures what the gate adds)
  universe            the current NIFTY 500 (stage2_rule_replay `members`; survivorship: disclosed)
  data                the members file's as_of, 3,000 days of history (stage2's `recent` period)
  signal              every session's close is checked; entry at the next session's open (D)
  outcome             stage2_rule_replay.outcome over 40 NIFTY sessions from D: stop first, gap stop at the
                      open, target never improved; net of 30/60/100 bp; excess = minus NIFTY's return
                      from D's open to the exit day's close
  Buys                non-overlapping per stock and variant (no new Buy until the previous one exits)
  baseline            every 5th session per stock (stage2's offsets): buy D's open, sell after 40 sessions
  verdict per variant SHOW_KIRAN only when ALL hold on a complete run: >= 30 Buys; mean net at 100 bp > 0;
                      mean excess at 60 bp > 0 and above the baseline's; excess at 60 bp positive in at least
                      half of the calendar years with >= 5 Buys. Otherwise NOT_SHOWN. Neither is a live
                      change: the live rule is app.py (pinned); any change is Kiran's decision.

LIMITS: survivorship (current members), daily bars only (a bar touching both levels counts as a stop),
dividends not adjusted, Buys cluster on dates (t-stats overstate certainty), costs are scenarios.
An incomplete run is blind: counts only, no outcome statistic.

SIDE EFFECTS: none on the database. Reads Upstox daily candles (read-only) at stage2's bounded rate and
sleeps through the 10:07 / 14:37 IST scans; files only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import statistics
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

import intraday_drift
import price_guard
import stage2_rule_replay as s2
import swing_setups as setups

LOGGER = logging.getLogger("swing_setup_replay")
VERSION = "swing-setup-replay-v1.3"   # v1.1 (6 Dec): skipped entries counted; v1.2 (7 Dec): only the
                                      # pre-registered universe and history make a complete run (both before any run);
                                      # v1.3 (20 Dec): price_guard vetoes windows holding a bar that cannot be real
UNIVERSE, DAYS = "nifty500", 3000   # pre-registered: the current NIFTY 500, 3,000 days of history
GATED, UNGATED = "vcp-mkt200-3r40-v1", "vcp-3r40-v1"
VARIANTS = (GATED, UNGATED)
BASELINE = "baseline-open-40-sessions"
SKIPPED = "skipped-entry"      # a signal with no valid trade (open at or below the stop, or risk over 25%)
VETOED = "vetoed-window"       # a trade or baseline window holding a bar price_guard flags (counted, never silent)
SIGNAL_LOOKBACK = 60           # sessions before a signal that price_guard also checks (stop and ATR read them)
MIN_YEAR_BUYS = 5
WARMUP = 253            # sessions before the first possible signal (a 252-session high, then one close)


def replay_stock(ticker: str, bars: pd.DataFrame, nifty: pd.DataFrame) -> list[dict]:
    """Every counted Buy of both variants for one stock, and its baseline rows."""
    f = setups.features(bars)
    flags = price_guard.bar_flags(bars)
    up = setups.market_up(nifty).reindex(bars.index).fillna(False).astype(bool)
    sessions = set(nifty.index)
    rows: list[dict] = []
    busy = {variant: -1 for variant in VARIANTS}
    for signal_index in [i for i, fired in enumerate(f["signal"].to_numpy()) if fired]:
        start = signal_index + 1
        if start >= len(bars) or bars.index[start] not in sessions:
            continue
        entry, stop = float(bars["Open"].iloc[start]), float(f["stop"].iloc[signal_index])
        trade = setups.levels(entry, stop)
        if trade is None:   # not traded (market-lab's rule), but counted so a gap-down skip is visible
            rows.append({"ticker": ticker, "variant": SKIPPED, "day": str(bars.index[start].date()),
                         "reason": "OPEN_AT_OR_BELOW_STOP" if entry <= stop else "INVALID_OR_RISK_OVER_25PCT"})
            continue
        for variant in VARIANTS:
            if start <= busy[variant] or (variant == GATED and not up.iloc[signal_index]):
                continue
            result = s2.outcome(bars, start, trade[0], trade[1], nifty, setups.HORIZON)
            if result is None:
                continue
            suspect = price_guard.first_suspect(bars, signal_index, result["exit_index"],
                                                lookback=SIGNAL_LOOKBACK, flags=flags)
            if suspect:   # not traded: a bar in the lookback or the holding window cannot be real
                rows.append({"ticker": ticker, "variant": VETOED, "of": variant, "day": str(bars.index[start].date()),
                             "reason": suspect[1]})
                continue
            busy[variant] = result.pop("exit_index")
            rows.append({"ticker": ticker, "variant": variant, "day": str(bars.index[start].date()),
                         "risk_pct": (1 - trade[0] / float(bars["Open"].iloc[start])) * 100, **result})
    for start in range(s2.stock_offset(ticker), len(bars), s2.STEP):
        if start >= WARMUP and bars.index[start] in sessions:
            base = s2.baseline(bars, start, nifty, setups.HORIZON)
            if base.get("pass"):
                rows.append({"ticker": ticker, "variant": BASELINE, "day": str(bars.index[start].date()), **base})
            elif base.get("category") == "SuspectPriceBar":
                rows.append({"ticker": ticker, "variant": VETOED, "of": BASELINE, "day": str(bars.index[start].date()),
                             "reason": base["reason"]})
    return rows


def _excess(rows: Sequence[Mapping[str, Any]], bp: float) -> list[float]:
    """Net excess vs NIFTY in % after a `bp` round trip, per row."""
    return [r["gross_pct"] - bp / 100 - r["nifty_pct"] for r in rows]


def _variant(buys: Sequence[Mapping[str, Any]], baseline_60: Mapping[str, Any]) -> dict:
    """Outcome statistics and the pre-registered verdict for one variant's Buys."""
    entry: dict[str, Any] = {"buys": len(buys),
                             "exit_reasons": {k: sum(r["reason"] == k for r in buys) for k in sorted({r["reason"] for r in buys})},
                             "median_risk_pct": round(statistics.median([r["risk_pct"] for r in buys]), 2) if buys else None,
                             "median_sessions": statistics.median([r["sessions"] for r in buys]) if buys else None}
    for bp in s2.COSTS_BPS:
        entry[f"net_{int(bp)}bp"] = s2._stats([r["gross_pct"] - bp / 100 for r in buys])
        entry[f"excess_{int(bp)}bp"] = s2._stats(_excess(buys, bp))
    years = {y: s2._stats(_excess([r for r in buys if r["day"][:4] == y], 60)) for y in sorted({r["day"][:4] for r in buys})}
    entry["excess_60bp_by_year"] = years
    counted = [y for y in years.values() if y["n"] >= MIN_YEAR_BUYS]
    checks = {"min_buys": len(buys) >= s2.MIN_TRADES,
              "net_100bp_positive": entry["net_100bp"].get("mean", -1) > 0,
              "excess_60bp_positive": entry["excess_60bp"].get("mean", -1) > 0,
              "beats_baseline_60bp": bool(baseline_60.get("n")) and entry["excess_60bp"].get("mean", -1e9) > baseline_60["mean"],
              "half_years_positive": bool(counted) and 2 * sum(y["mean"] > 0 for y in counted) >= len(counted)}
    entry["checks"], entry["verdict"] = checks, "SHOW_KIRAN" if all(checks.values()) else "NOT_SHOWN"
    return entry


def summarise(rows: Sequence[Mapping[str, Any]], *, complete: bool) -> dict:
    """The report: per variant statistics and verdict, the baseline, and the gate's effect. Incomplete:
    counts only (blind)."""
    by = {v: [r for r in rows if r["variant"] == v] for v in (*VARIANTS, BASELINE)}
    skipped = [r["reason"] for r in rows if r["variant"] == SKIPPED]
    vetoed = [r for r in rows if r["variant"] == VETOED]
    head = {"version": VERSION, "horizon_sessions": setups.HORIZON, "costs_bps": list(s2.COSTS_BPS),
            "stocks": len({r["ticker"] for r in rows}), "complete": complete,
            "skipped_entries": {k: skipped.count(k) for k in sorted(set(skipped))},
            "vetoed_windows": {of: price_guard.summarise_vetoes([r["reason"] for r in vetoed if r["of"] == of])
                               for of in sorted({r["of"] for r in vetoed})}}
    if not complete:
        return {**head, "variants": {v: {"buys": len(by[v])} for v in VARIANTS}, "baseline_rows": len(by[BASELINE])}
    baseline_60 = s2._stats(_excess(by[BASELINE], 60))
    variants = {v: _variant(by[v], baseline_60) for v in VARIANTS}
    gated, ungated = variants[GATED]["excess_60bp"], variants[UNGATED]["excess_60bp"]
    gate_effect = round(gated["mean"] - ungated["mean"], 3) if gated.get("n") and ungated.get("n") else None
    return {**head, "variants": variants, "baseline_excess_60bp": baseline_60, "gate_effect_excess_60bp": gate_effect}


def run_shard(client, token: str, *, shard: int, shards: int, members_file: Path, days: int, out: Path) -> dict:
    """Replay this shard's stocks from the `members` file (stage2_rule_replay members) and write rows."""
    listing = s2.read_members(members_file)
    universe, today = listing["members"], listing["as_of"] or dt.date.today()
    end = pd.Timestamp(today)
    nifty = s2.load_bars(client, token, s2.NIFTY_KEY, today=today, days=days)
    nifty = nifty[nifty.index <= end]
    rows, failed, drift = [], [], {}
    for symbol, key in s2._shard(universe, shard, shards):
        try:
            bars = s2.load_bars(client, token, key, today=today, days=days)
            bars = bars[bars.index <= end]
            rows.extend(replay_stock(symbol, bars, nifty))
            drift[symbol] = intraday_drift.stock_years(bars)   # same bars: the drift study needs no extra request
        except PermissionError:
            raise
        except Exception as exc:  # one stock's failure is listed, never silent
            failed.append({"symbol": symbol, "error": type(exc).__name__})
    out.write_text(json.dumps({"version": VERSION, "shard": shard, "shards": shards, "universe": listing["universe"],
                               "universe_sha256": s2.universe_digest(universe), "universe_size": len(universe),
                               "as_of": str(today), "days": days, "rows": rows, "drift": drift, "failed": failed},
                              default=str))
    return {"stocks": len(s2._shard(universe, shard, shards)), "failed": len(failed), "rows": len(rows)}


def problems(headers: Sequence[Mapping[str, Any]], failed: int) -> list[str]:
    """Why a set of shard files is not one complete run (empty when it is)."""
    found = []
    if {h.get("version") for h in headers} != {VERSION}:
        found.append("versions differ from " + VERSION)
    for key in ("shards", "universe_sha256", "universe_size", "as_of", "days"):
        if len({json.dumps(h.get(key)) for h in headers}) != 1:
            found.append(f"shards disagree on {key}")
    for key, want in (("universe", UNIVERSE), ("days", DAYS)):   # another universe or window is not the pre-registered run
        if any(h.get(key) != want for h in headers):
            found.append(f"{key} is not the pre-registered {want}")
    total = headers[0].get("shards") if headers else None
    if not isinstance(total, int) or sorted(h.get("shard") for h in headers) != list(range(total)):
        found.append("not every shard is present exactly once")
    size = headers[0].get("universe_size") if headers else 0
    if not size or failed / size > s2.MAX_FAILED_SHARE:
        found.append(f"{failed} of {size} stocks failed (over {s2.MAX_FAILED_SHARE:.0%})")
    return found


def summarise_files(files: Sequence[Path], out: Path) -> int:
    """Merge shard files, write the report and print it."""
    payloads = [json.loads(Path(p).read_text()) for p in files]
    rows = [r for p in payloads for r in p["rows"]]
    failed = sum(len(p.get("failed", [])) for p in payloads)
    found = problems(payloads, failed)
    drift = {s: y for p in payloads for s, y in p.get("drift", {}).items()}
    as_of = str(payloads[0].get("as_of")) if payloads else ""
    report = {**summarise(rows, complete=not found), "problems": found, "fetch_failures": failed,
              "intraday_drift": intraday_drift.summarise(drift, as_of) if not found else {"stocks": len(drift)},
              "universe_sha256": sorted({str(p.get("universe_sha256")) for p in payloads}),
              "as_of": sorted({str(p.get("as_of")) for p in payloads})}
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """`run` one shard (needs UPSTOX_ANALYTICS_TOKEN) or `summarise` shard files into the report."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--shard", type=int, required=True)
    run.add_argument("--shards", type=int, required=True)
    run.add_argument("--members-file", type=Path, required=True)
    run.add_argument("--days", type=s2._days_arg, default=s2.PERIODS["recent"]["days"])
    run.add_argument("--out", type=Path, required=True)
    summary = sub.add_parser("summarise")
    summary.add_argument("files", type=Path, nargs="+")
    summary.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "summarise":
        return summarise_files(args.files, args.out)
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")
    if not token:
        print("UPSTOX_ANALYTICS_TOKEN is not set", file=sys.stderr)
        return 2
    import requests
    print(json.dumps(run_shard(requests.Session(), token, shard=args.shard, shards=args.shards,
                               members_file=args.members_file, days=args.days, out=args.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

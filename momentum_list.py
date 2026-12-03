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

F1 (fidelity): with --official-url, each variant's top 30 is compared with NSE's published constituent list;
PASS needs an overlap >= 24. A stock with a one-day move beyond the jump guard inside its window is left out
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
OFFICIAL_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty200Momentum30_list.csv"
TOP = 30
SHOWN = 45                       # ranks 31-45 printed too (buffer context)
PASS_OVERLAP = 24
YEAR, HALF, MONTH = 252, 126, 21
MIN_CLOSES = YEAR + MONTH + 1    # C_{t-273} must exist (variant B)
JUMP = math.log(1.35)            # |one-day log return| above this: left out (corporate-action risk)
MAX_LEFT_OUT = 0.05
WINSOR = 3.0
HISTORY_DAYS = 450               # calendar days requested: > MIN_CLOSES sessions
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
          load: Callable[[str], pd.DataFrame], official: Sequence[str] | None = None) -> dict[str, Any]:
    """The run's report: counts, both variants' lists and (with `official`) F1 overlaps."""
    eligible = sorted((s, k) for s, k in members if s in fo)
    failed, short, jumped, stock_inputs = [], [], [], {}
    for symbol, key in eligible:
        try:
            frame = load(key)
            closes = frame.loc[frame.index <= pd.Timestamp(cutoff), "Close"]
        except PermissionError:
            raise
        except Exception as exc:   # counted, and the run is INCOMPLETE past MAX_LEFT_OUT
            LOGGER.warning("history for %s failed: %s", symbol, type(exc).__name__)
            failed.append(symbol)
            continue
        got = inputs(closes)
        if got is None:
            short.append(symbol)
        elif got["jump"]:
            jumped.append(symbol)
        else:
            stock_inputs[symbol] = got
    digest = hashlib.sha256(json.dumps(sorted(members)).encode()).hexdigest()
    report: dict[str, Any] = {
        "version": VERSION, "cutoff": cutoff.isoformat(), "members": len(members), "members_sha256": digest,
        "fo_eligible": len(eligible), "ranked": len(stock_inputs), "failed": sorted(failed),
        "short_history": sorted(short), "jump_guarded": sorted(jumped)}
    left_out = len(failed) + len(jumped)
    if not eligible or left_out > MAX_LEFT_OUT * len(eligible) or len(stock_inputs) < SHOWN:
        report["status"] = "INCOMPLETE"
        return report
    report["status"] = "COMPLETE"
    for variant in VARIANTS:
        rows = rank(stock_inputs, variant)[:SHOWN]
        section: dict[str, Any] = {"top": [r["symbol"] for r in rows[:TOP]],
                                   "next": [r["symbol"] for r in rows[TOP:SHOWN]],
                                   "rows": [{k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()}
                                            for r in rows]}
        if official is not None:
            overlap = sorted(set(section["top"]) & set(official))
            section["f1"] = {"overlap": len(overlap), "pass": len(overlap) >= PASS_OVERLAP,
                             "missed": sorted(set(official) - set(section["top"])),
                             "extra": sorted(set(section["top"]) - set(official))}
        report[f"variant_{variant}"] = section
    return report


def _client():
    import requests   # imported here so the pure functions above need no network library
    return requests.Session()


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: rank at --cutoff (and F1 with --official-url); exit 0 COMPLETE, 1 INCOMPLETE, 2 no token."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cutoff", required=True, type=dt.date.fromisoformat, help="cut-off date C (YYYY-MM-DD)")
    parser.add_argument("--official-url", default="", help="NSE constituent CSV to compare with (F1); empty: none")
    parser.add_argument("--out", default="", help="also write the report (JSON) here")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")
    if not token:
        print("UPSTOX_ANALYTICS_TOKEN is not set", file=sys.stderr)
        return 2
    import stage2_rule_replay as replay   # the replay's NSE list parser and its retrying Upstox loader

    client = _client()
    members = replay.index_members(client, NIFTY200_URL, minimum=180, name="Nifty 200")
    response = client.get(FO_LOTS_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    response.raise_for_status()
    fo = fo_symbols(response.text)
    if len(fo) < 100:
        raise RuntimeError(f"F&O list looks wrong: {len(fo)} symbols")
    official = None
    if args.official_url:
        official = [s for s, _k in replay.index_members(client, args.official_url, minimum=TOP, name="official")]
    report = build(members, fo, args.cutoff,
                   lambda key: replay.load_bars(client, token, key, today=args.cutoff, days=HISTORY_DAYS),
                   official)
    text = json.dumps(report, indent=1, sort_keys=True)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    return 0 if report["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main())

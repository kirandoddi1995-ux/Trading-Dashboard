"""NSE's own industry for every NIFTY 500 stock, so sector caps group like with like.

WHY: app.py's NSE_SECTOR_MAP names 93 tickers and every other stock is "Unclassified", so the top-10
diversifier (quantitative_services.optimize_portfolio, 30% sector cap) treats hundreds of unrelated
companies as ONE sector: at most 3 of the 10 picks can be any of them. NSE's NIFTY 500 constituent file
carries an Industry column for every member. That is NSE's classification, not one we invent.

`refresh` (the nse-industries workflow) writes nse_industries.json from that file; the file is committed
by a reviewed change, like the momentum lists. `industry(symbol)` reads it. A stock the file does not
name keeps the caller's label (for most: "Unclassified", which keeps its old cap). Missing or malformed
file: every stock keeps the caller's label (today's behaviour), never an error inside a scan.

Reads only NSE's public list; no database, no orders, no network at import.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import functools
import io
import json
import logging
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

LOGGER = logging.getLogger("nse_industry")
URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"   # as stage2_rule_replay.NIFTY500_URL
SNAPSHOT = Path(__file__).resolve().with_name("nse_industries.json")
MIN_MEMBERS = 400
SYMBOL = re.compile(r"[A-Z0-9&-]{1,20}")
ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def parse(text: str) -> dict[str, dict[str, str]]:
    """NSE's constituent CSV -> {symbol: {"industry", "isin", "name"}}. Rows without a valid symbol, ISIN or
    industry are dropped; fewer than MIN_MEMBERS valid rows means the file looks wrong (raises)."""
    rows: dict[str, dict[str, str]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        symbol = (row.get("Symbol") or "").strip()
        isin = (row.get("ISIN Code") or "").strip()
        industry = " ".join((row.get("Industry") or "").split())
        if SYMBOL.fullmatch(symbol) and ISIN.fullmatch(isin) and industry:
            rows[symbol] = {"industry": industry, "isin": isin, "name": " ".join((row.get("Company Name") or symbol).split())}
    if len(rows) < MIN_MEMBERS:
        raise ValueError(f"NIFTY 500 list looks wrong: {len(rows)} valid rows")
    return rows


def snapshot(rows: Mapping[str, Mapping[str, str]], fetched: dt.date) -> dict:
    """The committed file's content: source, fetch day, size and the sorted members."""
    return {"source": URL, "fetched": fetched.isoformat(), "members": len(rows),
            "industries": {symbol: dict(rows[symbol]) for symbol in sorted(rows)}}


@functools.cache
def members(path: Path = SNAPSHOT) -> dict[str, dict[str, str]]:
    """The committed snapshot's members ({} when missing or malformed: callers keep their own labels)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload["industries"]
        if not isinstance(rows, dict) or len(rows) < MIN_MEMBERS:
            raise ValueError("too few members")
        return {str(s): {"industry": str(v["industry"]), "isin": str(v["isin"]), "name": str(v.get("name") or s)}
                for s, v in rows.items()
                if SYMBOL.fullmatch(str(s)) and ISIN.fullmatch(str(v.get("isin", ""))) and str(v.get("industry", "")).strip()}
    except FileNotFoundError:   # e.g. a release build without the JSON: say so once (members() is cached)
        LOGGER.warning("nse_industries.json missing: sectors keep the app's labels")
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        LOGGER.warning("nse_industries.json unusable (%s): sectors keep the app's labels", type(exc).__name__)
        return {}


def industry(symbol: object) -> str | None:
    """NSE's industry for `symbol` (an NSE trading symbol), None when the snapshot does not name it."""
    row = members().get(str(symbol or "").strip().upper())
    return row["industry"] if row else None


def fetch(client) -> str:
    """NSE's NIFTY 500 constituent CSV as text (raises on an HTTP error)."""
    response = client.get(URL, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv"}, timeout=30)
    response.raise_for_status()
    return response.text


def changes(old: Mapping[str, Mapping[str, str]], new: Mapping[str, Mapping[str, str]]) -> dict[str, list]:
    """What a refresh changes against the committed file, for the reviewer: added, removed, re-labelled."""
    return {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)),
            "relabelled": sorted(s for s in set(old) & set(new) if old[s] != new[s])}


def main(argv: Sequence[str] | None = None) -> int:
    """`refresh --out FILE`: fetch NSE's list, write the snapshot, print what changed against the committed one."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    refresh = sub.add_parser("refresh")
    refresh.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import requests
    rows = parse(fetch(requests.Session()))
    diff = changes(members(), rows)       # before writing: --out may be the committed file itself
    args.out.write_text(json.dumps(snapshot(rows, dt.date.today()), indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"members": len(rows), "industries": len({r["industry"] for r in rows.values()}),
                      **{k: len(v) for k, v in diff.items()}}))
    print(json.dumps(diff))
    return 0


if __name__ == "__main__":
    sys.exit(main())

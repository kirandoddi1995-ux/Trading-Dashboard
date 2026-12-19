"""Index analytics from NSE `ind_close_all_<ddmmyyyy>.csv` daily files (all NSE indices, one row each).

Descriptive research display only: returns, breadth, valuation context and relative strength. Nothing here scores, ranks to a trade or feeds a model;
a hypothesis must be pre-registered before any of it is read as a signal. Pure functions, no network, no database, no file written."""
from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime
from statistics import median
from typing import Any, Iterable, Mapping

BENCHMARK = "nifty 50"
NUMBERS = {"Closing Index Value": "close", "Change(%)": "change_pct", "P/E": "pe", "P/B": "pb", "Div Yield": "div_yield", "Turnover (Rs. Cr.)": "turnover_cr"}
SECTOR_WORDS = ("bank", "it", "auto", "pharma", "fmcg", "metal", "realty", "energy", "media", "psu", "financial", "healthcare", "oil", "consumer", "infra", "services", "chemicals", "defence")


def _num(text: str | None) -> float | None:
    """A finite float from a CSV cell, None for '-', blanks, text and NaN/INF."""
    try:
        value = float(str(text).replace(",", "").strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def key(name: str) -> str:
    """Case- and space-insensitive index key (NSE spells 'Nifty Midcap 50' and 'NIFTY Midcap 100' differently)."""
    return " ".join(name.casefold().split())


def parse_counted(text: str) -> tuple[list[dict[str, Any]], int]:
    """(rows, dropped) from one NSE file: rows {name, key, date, close, change_pct, pe, pb, div_yield, turnover_cr}; dropped counts data lines without a name, a parsable date or a finite close. Other missing cells are None."""
    rows, dropped = [], 0
    for raw in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        name = (raw.get("Index Name") or "").strip()
        try:
            day = datetime.strptime((raw.get("Index Date") or "").strip(), "%d-%m-%Y").date()
        except ValueError:
            dropped += 1
            continue
        row = {field: _num(raw.get(column)) for column, field in NUMBERS.items()}
        if name and row["close"] is not None:
            rows.append({"name": name, "key": key(name), "date": day, **row})
        else:
            dropped += 1
    return rows, dropped


def parse_close_csv(text: str) -> list[dict[str, Any]]:
    """Rows from one NSE file (see parse_counted); unusable rows are left out."""
    return parse_counted(text)[0]


def merge(files: Iterable[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """All rows of several files, one per (index, date); where two files hold the same pair the later file wins. Sorted by date then name."""
    best: dict[tuple[str, date], dict[str, Any]] = {}
    for rows in files:
        for r in rows:
            best[(r["key"], r["date"])] = r
    return sorted(best.values(), key=lambda r: (r["date"], r["key"]))


def breadth(day_rows: list[dict[str, Any]]) -> dict[str, float | int | None]:
    """How many indices of one day rose, fell or were flat, and the share that rose (None when no index has a change)."""
    changes = [r["change_pct"] for r in day_rows if r["change_pct"] is not None]
    up, down = sum(c > 0 for c in changes), sum(c < 0 for c in changes)
    return {"indices": len(changes), "up": up, "down": down, "flat": len(changes) - up - down, "share_up": round(up / len(changes), 4) if changes else None}


def valuation(day_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Indices with a P/E on one day, each with its P/E percentile (0-100, share of the day's indices with a lower or equal P/E) and its ratio to the median P/E. Descriptive: a cheap index can stay cheap."""
    have = [r for r in day_rows if r["pe"] is not None and r["pe"] > 0]
    mid = median(r["pe"] for r in have) if have else None
    return [{"name": r["name"], "pe": r["pe"], "pb": r["pb"], "div_yield": r["div_yield"],
             "pe_percentile": round(100 * sum(o["pe"] <= r["pe"] for o in have) / len(have), 1), "pe_vs_median": round(r["pe"] / mid, 3)}
            for r in sorted(have, key=lambda r: r["pe"])]


def period_returns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per index with at least two dates: percent return from its first to its last close in `rows`, the days between, and the excess over Nifty 50 across the same dates (None when Nifty 50 lacks them).
    Closes of different dates are compared as given: no dividend or corporate-action adjustment, and total-return indices are not mixed with price indices."""
    by_key: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_key.setdefault(r["key"], []).append(r)
    bench = {r["date"]: r["close"] for r in by_key.get(BENCHMARK, [])}
    out = []
    for k, series in by_key.items():
        series.sort(key=lambda r: r["date"])
        first, last = series[0], series[-1]
        if len(series) < 2 or first["close"] <= 0:
            continue
        ret = 100 * (last["close"] / first["close"] - 1)
        b0, b1 = bench.get(first["date"]), bench.get(last["date"])
        excess = ret - 100 * (b1 / b0 - 1) if b0 and b1 else None
        out.append({"name": last["name"], "kind": kind(last["name"]), "from": first["date"], "to": last["date"], "days": (last["date"] - first["date"]).days, "return_pct": round(ret, 2),
                    "excess_vs_nifty50_pct": None if excess is None else round(excess, 2)})
    return sorted(out, key=lambda r: -r["return_pct"])


def kind(name: str) -> str:
    """'volatility', 'leveraged' (inverse, leverage, futures), 'debt' (G-Sec, bond, rate), 'usd', 'total_return' (TR/TRI, dividends included) or 'equity' (price index): only 'equity' rows are compared with Nifty 50, a price index."""
    k = key(name)
    for label, words in (("volatility", ("vix",)), ("leveraged", ("inverse", "leverage", "futures")), ("debt", ("g-sec", "bond", "rate index")), ("usd", (" usd",))):
        if any(w in f" {k}" for w in words):
            return label
    return "total_return" if {"tr", "tri"} & set(k.split()) or "total return" in k else "equity"


def sector_like(name: str) -> bool:
    """True when the index name carries a sector word (whole-word match: 'IT' must not match 'Midcap')."""
    words = set(key(name).replace("-", " ").split())
    return bool(words & set(SECTOR_WORDS))


def latest_day(rows: Iterable[Mapping[str, Any]]) -> date | None:
    """The newest date in the rows, None when empty."""
    return max((r["date"] for r in rows), default=None)


def report(texts: list[str]) -> dict[str, Any]:
    """Everything the page shows from the uploaded files' texts: the latest day, its breadth and valuation (equity indices only), period returns over all uploaded days (equity only), and the counts of files read and rows dropped."""
    parsed = [parse_counted(t) for t in texts]
    files = [p[0] for p in parsed]
    rows = merge(files)
    day = latest_day(rows)
    last = [r for r in rows if r["date"] == day and kind(r["name"]) == "equity"]
    return {"files": len(texts), "files_with_rows": sum(bool(f) for f in files), "dropped_rows": sum(p[1] for p in parsed), "days": sorted({r["date"] for r in rows}), "latest": day,
            "breadth": breadth(last) if day else None, "valuation": valuation(last), "returns": [r for r in period_returns(rows) if r["kind"] == "equity"]}

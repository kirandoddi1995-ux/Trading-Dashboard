"""Index analytics from NSE `ind_close_all_<ddmmyyyy>.csv` daily files (all NSE indices, one row each).

`exchange_extras` stores one row a day of them (kind `index_close`); the page can also read files the user uploads.
Descriptive research display only: returns, breadth, valuation context and relative strength. Nothing here scores, ranks to a trade or feeds a model;
a hypothesis must be pre-registered before any of it is read as a signal. `read` is the only impure function (one READ ONLY transaction)."""
from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime
from statistics import median
from typing import Any, Iterable, Mapping

import fo_positioning as fop

BENCHMARK = "nifty 50"
NUMBERS = {"Closing Index Value": "close", "Change(%)": "change_pct", "P/E": "pe", "P/B": "pb", "Div Yield": "div_yield", "Turnover (Rs. Cr.)": "turnover_cr"}
DAYS_SQL = "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'index_close' AND symbol = '*' AND trade_date >= %s ORDER BY trade_date"
STORED = ("close", "change_pct", "pe", "pb", "div_yield")          # the order of the figures in a stored row
WINDOWS = {"1 week %": 5, "1 month %": 21, "3 months %": 63, "6 months %": 126, "1 year %": 250}          # sessions
MAIN_SECTORS = frozenset({"nifty auto", "nifty bank", "nifty chemicals", "nifty consumer durables", "nifty energy", "nifty fmcg", "nifty healthcare index", "nifty healthcare", "nifty it", "nifty infrastructure", "nifty media", "nifty metal", "nifty oil & gas", "nifty pharma", "nifty private bank", "nifty psu bank", "nifty realty"})
USUAL, TURN, TRAIL = 50, 10, 4          # sessions of the mean, sessions of the change, weeks of the trail
PLACES = {(True, True): "ahead and gaining", (True, False): "ahead, losing its lead", (False, False): "behind and falling back", (False, True): "behind, catching up"}
MIN_PE_DAYS = 60                  # fewer days say little about where a P/E usually is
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


def read(repo: Any, since: date) -> list[dict[str, Any]]:
    """The stored days from `since` on."""
    return fop._read(repo, {"days": (DAYS_SQL, (since,))})["days"]


def stored_rows(days: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The same rows from stored days ({trade_date, detail: name -> figures in the order of STORED}); an index without a usable close is left out."""
    return [{"name": name, "key": key(name), "date": d["trade_date"], "turnover_cr": None, **dict(zip(STORED, map(_finite, figures)))}
            for d in days for name, figures in (d["detail"] or {}).items() if isinstance(figures, list) and len(figures) == len(STORED) and _finite(figures[0]) is not None]


def _finite(value: Any) -> float | None:
    """A finite float, None for anything else."""
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def trends(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every equity index of the newest day by name: its change, its return over WINDOWS (sessions of Nifty 50; blank when it has no close on that very day), three months against Nifty 50, its P/E and
    where that P/E stands among its own stored days (100 = the highest). Price indices: dividends are left out."""
    closes: dict[str, dict[date, dict[str, Any]]] = {}
    for r in rows:
        closes.setdefault(r["key"], {})[r["date"]] = r
    sessions = sorted(closes.get(BENCHMARK, {}))
    if not sessions:
        return []

    def change(k: str, back: int) -> float | None:
        """The return in % over the last `back` sessions."""
        then = closes[k].get(sessions[-1 - back]) if len(sessions) > back else None
        return round((closes[k][sessions[-1]]["close"] / then["close"] - 1.0) * 100.0, 2) if then and then["close"] > 0 else None
    out = []
    for k in sorted(closes):
        now = closes[k].get(sessions[-1])
        if now is None or kind(now["name"]) != "equity":
            continue
        moves = {label: change(k, back) for label, back in WINDOWS.items()}
        market, own = change(BENCHMARK, WINDOWS["3 months %"]), moves["3 months %"]
        ratios = [r["pe"] for r in closes[k].values() if r["pe"] is not None and r["pe"] > 0]
        placed = now["pe"] is not None and now["pe"] > 0 and len(ratios) >= MIN_PE_DAYS
        out.append({"index": now["name"], "close": now["close"], "day %": now["change_pct"], **moves, "3 months vs Nifty 50": None if own is None or market is None else round(own - market, 2),
                    "P/E": now["pe"], "P/E place in its own days": round(100.0 * sum(p <= now["pe"] for p in ratios) / len(ratios)) if placed else None})
    return out


def rotation(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where each main sector stands beside the Nifty 50 (the "relative rotation" picture, as in OpenBB and on many terminals), with the last TRAIL weeks:
    [{sector, day, ahead, turning, place}]. ahead: its price in Nifty 50s against that figure's mean of USUAL sessions, in %; turning: how much `ahead` changed in the last TURN sessions. A sector without a close on one of the days needed is left out.
    A description of what was; whether a sector that leads goes on leading was not tested here."""
    closes: dict[str, dict[date, float]] = {}
    names: dict[str, str] = {}
    for r in rows:
        if r["key"] in MAIN_SECTORS or r["key"] == BENCHMARK:
            closes.setdefault(r["key"], {})[r["date"]] = r["close"]
            names[r["key"]] = r["name"]
    sessions = sorted(closes.get(BENCHMARK, {}))
    need = USUAL + TURN + 5 * TRAIL
    if len(sessions) < need:
        return []
    sessions, out = sessions[-need:], []
    for k in sorted(names):
        if k == BENCHMARK or any(not closes[k].get(d) for d in sessions):
            continue
        ratio = [closes[k][d] / closes[BENCHMARK][d] for d in sessions]
        ahead = [100.0 * (ratio[n] / (sum(ratio[n - USUAL + 1:n + 1]) / USUAL) - 1.0) for n in range(USUAL - 1, need)]
        for back in range(5 * TRAIL, -1, -5):
            at = len(ahead) - 1 - back
            now, turning = ahead[at], ahead[at] - ahead[at - TURN]
            out.append({"sector": names[k].replace("Nifty ", "").replace("NIFTY ", ""), "day": sessions[USUAL - 1 + at], "ahead": round(now, 2), "turning": round(turning, 2), "place": PLACES[(now >= 0, turning >= 0)]})
    return out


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

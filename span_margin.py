"""An ESTIMATE of the margin the exchange blocks for one F&O position, from NSE Clearing's own daily parameters (no orders, no account).

The rules are NSE Clearing's published ones (nseclearing.in, risk management, equity derivatives, margins and NSCCL SPAN, read 23 Dec 2026):
- SPAN margin: the largest loss of the whole position over 16 cases: the price at 0, 1/3, 2/3 and all of the day's scan range up and down, each with volatility up and down, plus twice the range up and down counted at 35%.
  The net value of the options (bought minus sold) is taken off: a bought option helps, a sold one adds what buying it back costs. An index option over nine months away is tested over at least 17.7%.
- Extreme loss margin on top, at the underlying's last close: a % for every sold option (more when it is far out of the money, 2% more on an index option's expiry day, 5% on an index option over nine months away) and for every future
  (whose own close is not stored; the underlying's stands in for it).
Why it is only an estimate: one volatility is typed for all legs where the exchange uses one per expiry; calendar spreads, extra margins on very volatile or concentrated stocks and the broker's own add-ons are not covered.
Every leg is taken to have the same expiry, as on the page. Checked against the exchange's own arrays of 22 Dec 2026: the cases agree within 0.2 rupees on a loss of 2,377.
"""
from __future__ import annotations

import html
import io
import math
import re
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

import exchange_daily as ed
from iv_surface import black_scholes_price

KIND = "margin"
MAX_XML = 120_000_000                    # the file is 56 MB unzipped
MIN_NAMES = 150                          # about 240 underlyings; fewer means a partial file
MOVES = (0.0, 1 / 3, -1 / 3, 2 / 3, -2 / 3, 1.0, -1.0)
EXTREME_MOVE, EXTREME_SHARE = 2.0, 0.35
LOOK_DAYS = 2                            # the exchange values the position two days on
RATE = math.log(1.08)                    # the file's own 8% a year
INDICES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI")
INDEX_ELM = (2.0, 3.0)                   # normal, far out of the money
FAR = {True: 0.10, False: 0.30}          # index, stock: this far out of the money is 'far'
EXPIRY_DAY_ELM = 2.0
LONG_DAYS, LONG_ELM, LONG_SCAN = 274, 5.0, 17.7   # an index option over nine months away: its rate and its smallest scan range, in %
MAX_AGE_DAYS = 7
READ_SQL = """SELECT DISTINCT ON (key) key, trade_date, detail FROM quant_app.exchange_daily_facts
WHERE kind = 'margin' AND symbol = '*' AND trade_date > %s ORDER BY key, trade_date DESC"""


def scan_url(day: date) -> str:
    """The end-of-day SPAN parameter file."""
    return f"{ed.ARCHIVE}archives/nsccl/span/nsccl.{day:%Y%m%d}.s.zip"


def elm_url(day: date) -> str:
    """The extreme loss margin rates of a trade date."""
    return f"{ed.ARCHIVE}archives/exp_lim/ael_{day:%d%m%Y}.csv"


def parse_scan(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One '*' row: underlying -> [scan range in % of its price, volatility range in points, its price]. Only the underlyings' own blocks are read; the contracts' price arrays are not stored."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            if len(names) != 1 or z.getinfo(names[0]).file_size > MAX_XML:
                raise ed.FactError("SPAN file: not one file of the usual size")
            text = z.read(names[0])
    except zipfile.BadZipFile:
        raise ed.FactError("SPAN file: not a zip") from None
    made = re.search(rb"<created>(\d{8})", text[:2000])
    if not made or made[1].decode() != f"{day:%Y%m%d}":
        raise ed.FactError(f"SPAN file: not made on {day}")
    found: dict[str, list[float]] = {}
    for block in re.findall(rb"<phyPf>(.*?)</phyPf>", text, re.DOTALL):
        cells = [re.search(rb"<" + tag + rb">\s*([^<]+?)\s*</" + tag + rb">", block) for tag in (b"pfCode", b"p", b"priceScan", b"volScan")]
        if not all(cells):
            raise ed.FactError("SPAN file: an underlying without price or scan range")
        name = html.unescape(cells[0][1].decode())          # the file writes M&amp;M
        price, scan, vol = (ed._number(c[1].decode(), "SPAN file") or 0.0 for c in cells[1:])
        if not 0 < scan < price or not 0 < vol < 1:
            raise ed.FactError(f"SPAN file: impossible figures for {name}")
        found[name] = [round(scan / price * 100.0, 4), round(vol * 100.0, 4), price]
    if len(found) < MIN_NAMES:
        raise ed.FactError(f"SPAN file: only {len(found)} underlyings")
    return [ed.row(KIND, day, "*", key="scan", value=float(len(found)), detail=dict(sorted(found.items())), source="nse-archives/nsccl-span", observed_at=observed_at)]


def parse_elm(raw: bytes, day: date, *, observed_at: datetime) -> list[dict[str, Any]]:
    """One '*' row: symbol -> [normal rate, far out-of-the-money rate] in %. The day stands in the header."""
    stamp = f"TRADEDATE{day:%d%b%Y}".upper()
    if stamp not in re.sub(r"[^A-Z0-9]", "", raw.split(b"\n", 1)[0].decode("utf-8-sig", errors="replace").upper()):
        raise ed.FactError(f"extreme loss margin file: not for {day}")
    rates: dict[str, dict[str, float]] = defaultdict(dict)
    for r in ed._table(raw, ("SYMBOL", "INSTRUMENTTYPE", "TOTALAPPLICABLEELM"), "extreme loss margin file"):
        rate = ed._number(r["TOTALAPPLICABLEELM"], "extreme loss margin file")
        if r["INSTRUMENTTYPE"] not in ("OTH", "OTM") or rate is None or rate > 100 or r["INSTRUMENTTYPE"] in rates[r["SYMBOL"]]:
            raise ed.FactError(f"extreme loss margin file: unexpected row for {r['SYMBOL']}")
        rates[r["SYMBOL"]][r["INSTRUMENTTYPE"]] = rate
    if len(rates) < MIN_NAMES or any(len(v) != 2 for v in rates.values()):
        raise ed.FactError(f"extreme loss margin file: {len(rates)} symbols, or one without both rates")
    return [ed.row(KIND, day, "*", key="elm", value=float(len(rates)), detail={s: [v["OTH"], v["OTM"]] for s, v in sorted(rates.items())}, source="nse-archives/ael", observed_at=observed_at)]


def netted(legs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Bought and sold units of the same contract cancel: the exchange margins the net. A future's traded price plays no part."""
    groups: dict[tuple, list[Mapping[str, Any]]] = defaultdict(list)
    for leg in legs:
        groups[leg["kind"], None if leg["kind"] == "FUT" else leg["strike"]].append(leg)
    sizes = {contract: sum(x["sign"] * x["units"] for x in same) for contract, same in groups.items()}
    return [{"kind": kind, "strike": strike, "size": size} for (kind, strike), size in sizes.items() if size]


def _worth(net: Sequence[Mapping[str, Any]], spot: float, days: float, volatility: float) -> float:
    """Value of the netted legs at a price: options by Black-Scholes (their pay-off when no time is left), futures as the price itself."""
    total = 0.0
    for leg in net:
        k = leg["strike"]
        if leg["kind"] == "FUT":
            each = spot
        elif days <= 0:
            each = max(spot - k, 0.0) if leg["kind"] == "CE" else max(k - spot, 0.0)
        else:
            each = black_scholes_price(spot, k, days / 365.0, volatility, option_type=leg["kind"], risk_free_rate=RATE)
        total += leg["size"] * each
    return total


def far_strikes(legs: Sequence[Mapping[str, Any]], close: float) -> list[float]:
    """The strikes (a future's traded price) under half or over double the last close: almost certainly typed for another underlying."""
    return sorted({leg["strike"] for leg in legs if not close / 2 <= leg["strike"] <= close * 2})


def estimate(legs: Sequence[Mapping[str, Any]], *, symbol: str, spot: float, days: float, volatility_pct: float, scan: Sequence[float], elm: Sequence[float] | None, expires_today: bool = False) -> dict[str, float]:
    """{"span", "extreme", "total"} in rupees for the cleaned legs of `option_strategy.clean`. `scan` and `elm` are one underlying's stored figures; an index without its own rate uses the published 2% and 3%."""
    index = symbol in INDICES
    if elm is None and not index:
        raise ValueError(f"no extreme loss margin rate is stored for {symbol}")
    normal, far = elm if elm is not None else INDEX_ELM
    net = netted(legs)
    options = [leg for leg in net if leg["kind"] != "FUT"]
    long_dated, close = index and days > LONG_DAYS, scan[2]
    reach, vol, step = spot * max(scan[0], LONG_SCAN if long_dated and options else 0.0) / 100.0, volatility_pct / 100.0, scan[1] / 100.0
    now = _worth(net, spot, days, vol)
    losses = [now - _worth(net, spot + move * reach, days - LOOK_DAYS, max(vol + shift, 0.001)) for move in MOVES for shift in (step, -step)]
    losses += [EXTREME_SHARE * (now - _worth(net, max(spot + side * EXTREME_MOVE * reach, 0.01), days - LOOK_DAYS, vol)) for side in (1, -1)]
    span = max(0.0, max(losses) - _worth(options, spot, days, vol))
    extreme = 0.0
    for leg in net:
        if leg["kind"] == "FUT":
            extreme += abs(leg["size"]) * close * normal / 100.0
        elif leg["size"] < 0:
            out_by = (leg["strike"] / close - 1.0) * (1 if leg["kind"] == "CE" else -1)
            rate = LONG_ELM if long_dated else (far if out_by > FAR[index] + 1e-9 else normal) + (EXPIRY_DAY_ELM if index and expires_today else 0.0)
            extreme += -leg["size"] * close * rate / 100.0
    return {"span": span, "extreme": extreme, "total": span + extreme}


def read(repo: Any, today: date) -> dict[str, Any]:
    """{"scan", "elm", "scan_day", "elm_day"} of the newest stored files, in one READ ONLY transaction after the repository's checks; {} when either is missing or over a week old."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        found = {key: (day, detail) for key, day, detail in conn.execute(READ_SQL, (today - timedelta(days=MAX_AGE_DAYS),)).fetchall()}
    return {k: v for key, (day, detail) in found.items() for k, v in ((key, detail), (key + "_day", day))} if {"scan", "elm"} <= set(found) else {}

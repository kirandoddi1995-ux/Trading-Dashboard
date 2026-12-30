"""One row of F&O facts per underlying and day, worked out from NSE's end-of-day F&O file (UDiFF bhavcopy): futures basis, rollover and build-up, put-call ratio, max pain,
heaviest call and put strikes, at-the-money implied volatility and an estimate of dealer gamma.

Descriptive research facts: nothing here is a signal, scored or an order. Pure (bytes in, dicts out).
Failure model (written before the code):
- Wrong day, changed header, unreadable or negative number, not one CSV in the zip, or a zip that unpacks past MAX_BYTES -> ChainError, nothing stored.
- An underlying with no live future or no open options gets only the parts that can be worked out; a part that cannot is left out, never zero.
- A contract that expires on the file's own day is finished: it is left out of every figure (its open interest is about to vanish).
- Two prices of different moments make no basis: on 30 December 2026 the closing auction moved 56 stocks by more than 1.5%, and "future vs spot" showed that move. So a stock gets no `basis_pct` from this file since AUCTION_FROM; the page works it out from the last normal price (`closing_auction.py`).
  The volatility is not touched by it: its forward is the future of the same expiry.
- Dealer gamma: nobody publishes who holds what. `gamma_crore` ASSUMES dealers are long every call and short every put (the usual convention). The sign can be wrong.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import zipfile
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
from scipy.special import ndtr

RATE = 0.06
AUCTION_FROM = dt.date(2026, 8, 3)          # since then a stock with futures closes by auction, minutes away from the prices its future's close is made of
MAX_BYTES = 60_000_000
NEEDED = ("TradDt", "FinInstrmTp", "TckrSymb", "FininstrmActlXpryDt", "StrkPric", "OptnTp", "ClsPric", "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst", "ChngInOpnIntrst")
FUTURES, OPTIONS = ("STF", "IDF"), ("STO", "IDO")
CRORE = 1e7
BUILDUP = {(True, True): "long build-up", (False, True): "short build-up", (True, False): "short covering", (False, False): "long unwinding"}


class ChainError(ValueError):
    """A file that is not what it should be. Never stored."""


def url(day: dt.date) -> str:
    """NSE's F&O end-of-day file for `day`."""
    return f"https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def _num(text: str, what: str, *, signed: bool = False) -> float:
    """A finite number (blank is 0), non-negative unless `signed`; anything else is a ChainError."""
    try:
        value = float(text or 0)
    except ValueError:
        raise ChainError(f"{what}: unreadable figure {text!r}") from None
    if not math.isfinite(value) or (value < 0 and not signed):
        raise ChainError(f"{what}: impossible figure {text!r}")
    return value


def read(raw: bytes, day: dt.date) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """{underlying: {"futures": [...], "options": [...]}} of the contracts still alive after `day`."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            if len(names) != 1 or z.getinfo(names[0]).file_size > MAX_BYTES:
                raise ChainError("the zip does not hold exactly one file of the usual size")
            text = z.read(names[0]).decode("utf-8-sig")
    except (zipfile.BadZipFile, UnicodeError) as exc:
        raise ChainError(f"unreadable zip ({type(exc).__name__})") from None
    reader = csv.DictReader(io.StringIO(text))
    missing = [n for n in NEEDED if n not in (reader.fieldnames or [])]
    if missing:
        raise ChainError(f"header changed, missing {missing}")
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for r in reader:
        if any(r[n] is None for n in NEEDED):          # a record cut short, unlike a cell left blank
            raise ChainError(f"line {reader.line_num}: the record is cut short")
        if r["TradDt"] != day.isoformat():
            raise ChainError(f"row dated {r['TradDt']!r}, expected {day}")
        try:
            expiry = dt.date.fromisoformat(r["FininstrmActlXpryDt"])
        except (TypeError, ValueError):
            raise ChainError(f"unreadable expiry {r['FininstrmActlXpryDt']!r}") from None
        kind, name = r["FinInstrmTp"], r["TckrSymb"]
        if kind not in FUTURES + OPTIONS:
            raise ChainError(f"unknown instrument type {kind!r}")
        if expiry <= day:
            continue
        item = {"expiry": expiry, "close": _num(r["ClsPric"], name), "prev": _num(r["PrvsClsgPric"], name), "settle": _num(r["SttlmPric"], name),
                "spot": _num(r["UndrlygPric"], name), "oi": _num(r["OpnIntrst"], name), "oi_change": _num(r["ChngInOpnIntrst"], name, signed=True), "stock": kind in ("STF", "STO")}
        if kind in OPTIONS:
            if r["OptnTp"] not in ("CE", "PE"):
                raise ChainError(f"{name}: option type {r['OptnTp']!r}")
            item |= {"strike": _num(r["StrkPric"], name), "call": r["OptnTp"] == "CE"}
        out.setdefault(name, {"futures": [], "options": []})["options" if kind in OPTIONS else "futures"].append(item)
    if not out:
        raise ChainError("no live contracts in the file")
    return out


def futures_part(futures: Iterable[Mapping[str, Any]], *, basis: bool = True) -> dict[str, Any]:
    """Nearest future against the spot (basis %, only when both are of the same moment), share of open interest already in later months (rollover %), total open interest, and the price / open-interest build-up word."""
    live = sorted((f for f in futures if f["close"] > 0), key=lambda f: f["expiry"])
    if not live:
        return {}
    near, total = live[0], sum(f["oi"] for f in live)
    out: dict[str, Any] = {"future": near["close"], "future_oi": total, "future_expiry": near["expiry"].isoformat()}
    if basis and near["spot"] > 0:
        out["basis_pct"] = round((near["close"] / near["spot"] - 1.0) * 100.0, 3)
    if total > 0:
        out["rollover_pct"] = round((total - near["oi"]) / total * 100.0, 2)
    change = sum(f["oi_change"] for f in live)
    if near["prev"] > 0 and near["close"] != near["prev"] and change != 0:
        out["buildup"] = BUILDUP[near["close"] > near["prev"], change > 0]
        out["future_oi_change"] = change
    return out


def max_pain(strikes: np.ndarray, calls: np.ndarray, puts: np.ndarray) -> float:
    """The strike at which all open options together would be worth the least at expiry (the lowest such strike on a tie)."""
    s = strikes[:, None]
    worth = (np.maximum(s - strikes[None, :], 0) * calls[None, :] + np.maximum(strikes[None, :] - s, 0) * puts[None, :]).sum(axis=1)
    return float(strikes[int(np.argmin(worth))])


def _black(forward: float, strikes: np.ndarray, years: float, vol: np.ndarray, call: np.ndarray) -> np.ndarray:
    """Black-76 option prices."""
    root = vol * math.sqrt(years)
    d1 = np.log(forward / strikes) / root + root / 2
    discount = math.exp(-RATE * years)
    value = discount * (forward * ndtr(d1) - strikes * ndtr(d1 - root))
    return np.where(call, value, value - discount * (forward - strikes))


def implied_vols(forward: float, strikes: np.ndarray, years: float, prices: np.ndarray, call: np.ndarray) -> np.ndarray:
    """Implied volatility of each option by bisection between 1% and 500%; NaN where the price is outside what any volatility in that range gives."""
    low, high = np.full(len(strikes), 0.01), np.full(len(strikes), 5.0)
    possible = (_black(forward, strikes, years, low, call) <= prices) & (prices <= _black(forward, strikes, years, high, call)) & (prices > 0)
    for _ in range(50):
        mid = (low + high) / 2
        under = _black(forward, strikes, years, mid, call) < prices
        low, high = np.where(under, mid, low), np.where(under, high, mid)
    return np.where(possible, (low + high) / 2, np.nan)


def options_part(options: Iterable[Mapping[str, Any]], day: dt.date, forward: float | None) -> dict[str, Any]:
    """Nearest expiry only: put-call ratio of open interest, max pain, heaviest call and put strikes, at-the-money volatility (mean of the call and the put nearest the forward) and the gamma estimate
    (crore of underlying dealers would have to trade for a 1% move, calls counted positive and puts negative). `forward`: the future of the same expiry, else the spot grown at RATE."""
    held = [o for o in options if o["strike"] > 0]
    if not held:
        return {}
    expiry = min(o["expiry"] for o in held)
    near = [o for o in held if o["expiry"] == expiry]
    strikes = np.array(sorted({o["strike"] for o in near}))
    at = {k: i for i, k in enumerate(strikes)}
    calls, puts = np.zeros(len(strikes)), np.zeros(len(strikes))
    for o in near:
        (calls if o["call"] else puts)[at[o["strike"]]] += o["oi"]
    out: dict[str, Any] = {"option_expiry": expiry.isoformat(), "call_oi": float(calls.sum()), "put_oi": float(puts.sum())}
    if calls.sum() > 0:
        out |= {"pcr": round(float(puts.sum() / calls.sum()), 3), "call_wall": float(strikes[int(np.argmax(calls))])}
    if puts.sum() > 0:
        out["put_wall"] = float(strikes[int(np.argmax(puts))])
    if calls.sum() + puts.sum() > 0:
        out["max_pain"] = max_pain(strikes, calls, puts)
    spot, years = near[0]["spot"], (expiry - day).days / 365.0
    if spot <= 0:
        return out
    forward = forward or spot * math.exp(RATE * years)
    k, call, price, oi = (np.array([o[f] for o in near]) for f in ("strike", "call", "settle", "oi"))
    vol = implied_vols(forward, k, years, price, call.astype(bool))
    middle = strikes[int(np.argmin(abs(strikes - forward)))]
    atm = vol[(k == middle) & np.isfinite(vol)]
    if len(atm) == 2:
        out["atm_iv"] = round(float(atm.mean()) * 100.0, 2)
    good = np.isfinite(vol) & (oi > 0)
    if oi[good].sum() >= 0.8 * oi.sum() > 0:          # an estimate missing over a fifth of the open interest is not shown
        root = vol[good] * math.sqrt(years)
        d1 = np.log(forward / k[good]) / root + root / 2
        gamma = np.exp(-d1 ** 2 / 2) / math.sqrt(2 * math.pi) / (spot * root)
        out["gamma_crore"] = round(float((np.where(call[good], 1.0, -1.0) * gamma * oi[good]).sum() * spot ** 2 * 0.01 / CRORE), 2)
    return out


def facts(raw: bytes, day: dt.date) -> dict[str, dict[str, Any]]:
    """{underlying: figures} for one day's file. `spot` is the file's own underlying price."""
    out = {}
    for name, held in sorted(read(raw, day).items()):
        spot = max((c["spot"] for part in held.values() for c in part), default=0.0)
        nearest = min((o["expiry"] for o in held["options"] if o["strike"] > 0), default=None)
        forward = next((f["settle"] for f in held["futures"] if f["expiry"] == nearest and f["settle"] > 0), None)
        figures = futures_part(held["futures"], basis=day < AUCTION_FROM or not any(f["stock"] for f in held["futures"])) | options_part(held["options"], day, forward)
        if figures:
            out[name] = ({"spot": spot} if spot > 0 else {}) | figures
    return out

"""Paper portfolio of the PREREG4 momentum list: a research display, never an order.

Rules (fixed 4 Dec 2026, before any list is in force; the official PREREG4 measure stays F2 in
momentum_list.py and this display never changes it):
- Which list: each calendar month holds the list that momentum_list.current_list gives F2 for that month (the
  latest NSE review whose frozen report passed F1; never an older list). A review that failed F1 = cash. A
  month whose list is not settled yet (F1 not run / not committed, report missing) STOPS the portfolio at the
  last close before that month: what to hold is unknown, so nothing is traded or marked until it is settled
  (the history never changes afterwards).
- When it trades: when a month's list differs from the one held (the first list, a new review, or cash), at
  the close of the first NIFTY session on or after the day that review's F1 check can be read (C + 31 days:
  31 Dec for a 30 Nov review, 1 Jul for a 31 May review), so it never uses a result before it exists. F2
  starts at the close before the month: the same day for November reviews, one session earlier for May ones.
  It trades to equal rupee weight across the list in whole shares, sells first, then buys; a stock that stays
  in the list is left alone when within BAND (5%) of its equal share (no dust trades). Between changes it
  holds: no monthly re-weighting (F2 is an equal-weight monthly mean, so the two differ slightly).
- Positions are keyed by instrument key (ISIN): a rename with the same ISIN is not traded; a new ISIN (e.g. a
  face-value split) is a sale of the old key at its last close and a purchase of the new one.
- Known limit: the history is recomputed from Upstox's daily candles on every page load (nothing is stored).
  If Upstox stops serving an old ISIN (a split, merger or delisting of any name of any list in force, held or
  not), the page fails closed and names that stock: an empty answer, or one that does not reach back to the
  stock's first trade day (needed_from), counts as a failure, so history is never silently rewritten. The
  permanent fix is stored history (a monthly snapshot committed by the F2 job, or a database table): Kiran's
  choice, to be decided before the 1 Jul 2027 switch.
- Marking: each session's close; a stock without a close that day keeps its last close (stale, shown). On a
  trade day: a list stock without that day's close is not bought (or, when held, not re-weighted); a dropped
  stock without it is sold at its last close (shown); a list stock dearer than its equal share gets no share
  (shown). Price returns only (no dividends), as F2 and NSE's price-return index. A one-day move beyond
  momentum_list.JUMP while held is flagged (a missed corporate-action adjustment would distort the value).
- Costs (equity delivery; rates checked 4 Dec 2026): STT 0.1% on buy and on sell; stamp duty 0.015% on buy;
  NSE transaction charge 0.00297%; SEBI fee 0.0001%; GST 18% on brokerage + transaction charge + SEBI fee;
  inputs: brokerage per order, slippage per side, depository (DP) charge per sell order (incl. GST).
  Sources: https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies ,
  https://www.nseindia.com/static/invest/first-time-investor-stamp-duty-charges-taxes , NSE circular
  NSE/FATAX/73524 (31 Mar 2026: from 1 Apr 2026 only derivative STT changed; delivery stays 0.1%).
"""
from __future__ import annotations

import datetime as dt
import math
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import pandas as pd

import momentum_list as ml

STT = 0.001                  # both sides, delivery
STAMP_BUY = 0.00015
EXCHANGE = 0.0000297         # NSE equity transaction charge
SEBI = 0.000001              # 10 rupees per crore
GST = 0.18                   # on brokerage + exchange + SEBI
DEFAULT_CAPITAL = 2_000_000.0  # ~66,700 rupees per name: the dearest names of the first list fit one share
DEFAULT_BROKERAGE = 20.0     # rupees per order
DEFAULT_SLIPPAGE = 0.0005    # 0.05% of the traded value per side
DEFAULT_DP = 20.0            # rupees per sell order (depository charge incl. GST; varies by broker)
BAND = 0.05                  # a kept stock within 5% of its equal share is not traded
LOAD_PAD_DAYS = 15           # calendar days loaded before the first trade day
LOAD_ATTEMPTS = 2


def order_cost(value: float, side: str, *, brokerage: float, slippage: float, dp_charge: float = 0.0) -> float:
    """Rupee cost of one delivery order of `value` rupees (BUY or SELL), rounded to paise."""
    if side not in ("BUY", "SELL") or not value > 0 or min(brokerage, slippage, dp_charge) < 0:
        raise ValueError(f"bad order: {side} {value} brokerage {brokerage} slippage {slippage} dp {dp_charge}")
    fees = brokerage + value * (EXCHANGE + SEBI)
    cost = fees * (1 + GST) + value * (STT + slippage + (STAMP_BUY if side == "BUY" else 0.0))
    return round(cost + (dp_charge if side == "SELL" else 0.0), 2)


def first_month() -> dt.date:
    """First day of the first month a PREREG4 list can be in force (FIRST_REVIEW + F1_WAIT_DAYS, then the next
    month start): 1 Jan 2027."""
    ready = ml.FIRST_REVIEW + dt.timedelta(days=ml.F1_WAIT_DAYS)
    start = ready.replace(day=1)
    return start if start == ready else (start + dt.timedelta(days=32)).replace(day=1)


def month_lists(reports: Sequence[Mapping[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    """Each month from first_month() to today's month: the list F2 would use (or None), why, and whether the
    month is unsettled (current_list's exit code 1: F1 or the report still to be committed). A review whose F1
    window has closed without a result counts as withdrawn (cash), so the portfolio cannot stop forever."""
    months, month = [], first_month()
    while month <= today:
        label = month.strftime("%Y-%m")
        report, reason, code = ml.current_list(reports, label)
        review = ml.review_in_force(label)
        if code and today >= review + dt.timedelta(days=ml.F1_LAST_DAYS):   # F1 can no longer be run
            reason, code = (f"the {review} review was not checked against NSE's list in time (F1 closes "
                            f"{ml.F1_LAST_DAYS} days after the cut-off): treated as withdrawn"), 0
        months.append({"month": label, "report": report, "reason": reason, "missing": code != 0})
        month = (month + dt.timedelta(days=32)).replace(day=1)
    return months


def needed_from(months: Sequence[Mapping[str, Any]]) -> dict[str, dt.date]:
    """Instrument key -> the earliest trade day it can be needed (its first list's C + F1_WAIT_DAYS): its loaded
    history must reach back to it, or a truncated answer would silently drop an old purchase."""
    first: dict[str, dt.date] = {}
    for entry in months:
        if entry["report"]:
            members = dict(entry["report"]["members_list"])
            ready = dt.date.fromisoformat(entry["report"]["cutoff"]) + dt.timedelta(days=ml.F1_WAIT_DAYS)
            for symbol in entry["report"]["variant_A"]["top"]:
                first.setdefault(members[symbol], ready)
    return first


def needed_keys(months: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Instrument key -> symbol of every stock the lists of `months` hold (what the page must load). No list
    follows an unsettled month: a review's F1 window closes before the next review's list can be in force."""
    keys: dict[str, str] = {}
    for entry in months:
        if entry["report"]:
            members = dict(entry["report"]["members_list"])
            keys |= {members[s]: s for s in entry["report"]["variant_A"]["top"]}
    return keys


def upstox_loader(token: str, *, today: dt.date, days: int, attempts: int = LOAD_ATTEMPTS,
                  pause: float = 1.0) -> Callable[[str], pd.DataFrame]:
    """Daily bars as the app reads them (fetch_daily_candles), indexed by IST date; a failed request is retried
    once after `pause` seconds (a rejected token never is) and the last failure is raised."""
    import requests
    from equity_stage2_collector import fetch_daily_candles
    from stage2_rule_replay import daily_index

    session = requests.Session()

    def load(key: str) -> pd.DataFrame:
        """One key's bars."""
        for attempt in range(1, attempts + 1):
            try:
                return daily_index(fetch_daily_candles(session, token, key, days, today=today))
            except PermissionError:
                raise
            except Exception:
                if attempt >= attempts:
                    raise
                time.sleep(pause)
        raise AssertionError("unreachable")
    return load


def nifty_sessions(load: Callable[[str], pd.DataFrame], today: dt.date) -> list[pd.Timestamp]:
    """NIFTY's sessions up to `today` (F2's calendar); refused when its bars end more than STALE_DAYS before."""
    from equity_stage2_collector import NIFTY_KEY
    return ml._sessions(load, NIFTY_KEY, today)


def load_days(today: dt.date) -> int:
    """Calendar days of history the simulation needs on `today`."""
    return max((today - first_month()).days + LOAD_PAD_DAYS, 30)


def simulate(months: Sequence[Mapping[str, Any]], load: Callable[[str], pd.DataFrame],
             sessions: Sequence[pd.Timestamp], *, capital: float = DEFAULT_CAPITAL,
             brokerage: float = DEFAULT_BROKERAGE, slippage: float = DEFAULT_SLIPPAGE,
             dp_charge: float = DEFAULT_DP) -> dict[str, Any]:
    """Run the paper portfolio through `months` (from month_lists) on NIFTY's `sessions` (up to today)."""
    if not capital > 0:
        raise ValueError("capital must be positive")
    sessions = sorted(pd.Timestamp(s) for s in sessions)
    closes: dict[str, pd.Series] = {}
    costs_in = {"brokerage": brokerage, "slippage": slippage, "dp_charge": dp_charge}
    buy_rate = STT + STAMP_BUY + (EXCHANGE + SEBI) * (1 + GST) + slippage
    fixed = brokerage * (1 + GST)

    def series(key: str) -> pd.Series:
        """Close series of `key`, loaded once."""
        if key not in closes:
            closes[key] = load(key)["Close"].dropna().sort_index()
        return closes[key]

    def last_close(key: str, day: pd.Timestamp) -> tuple[float, pd.Timestamp] | None:
        """(close, its date) on or before `day`, or None when there is none."""
        known = series(key).loc[:day]
        return (float(known.iloc[-1]), known.index[-1]) if len(known) else None

    holdings: dict[str, dict[str, Any]] = {}       # instrument key -> symbol, shares, invested, since
    state: dict[str, Any] = {"cash": float(capital), "costs": 0.0}
    trades: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    nav: list[dict[str, Any]] = []
    bases: dict[str, float | None] = {}

    def trade(day: pd.Timestamp, key: str, symbol: str, side: str, shares: int, price: float,
              stale: bool) -> None:
        """Book one order: cash, invested amount and costs; refuses a negative cash balance."""
        value = shares * price
        cost = order_cost(value, side, **costs_in)
        position = holdings.setdefault(key, {"symbol": symbol, "shares": 0, "invested": 0.0, "since": day})
        if side == "BUY":
            state["cash"] -= value + cost
            position["invested"] += value + cost
            position["shares"] += shares
        else:
            position["invested"] *= 1 - shares / position["shares"]
            position["shares"] -= shares
            state["cash"] += value - cost
            if position["shares"] == 0:
                del holdings[key]
        state["costs"] += cost
        trades.append({"date": day.date().isoformat(), "symbol": symbol, "key": key, "side": side,
                       "shares": shares, "price": round(price, 2), "value": round(value, 2), "cost": cost,
                       "stale_price": stale})
        if state["cash"] < -0.005:
            raise AssertionError(f"cash went negative on {day.date()}: {state['cash']}")

    def note(kind: str, day: pd.Timestamp, symbol: str, **detail: Any) -> None:
        """Something the page must show next to the portfolio."""
        notes.append({"kind": kind, "date": day.date().isoformat(), "symbol": symbol} | detail)

    def rebalance(day: pd.Timestamp, report: Mapping[str, Any] | None) -> None:
        """Trade at `day`'s close to equal rupee weight across `report`'s list (cash when None)."""
        members = dict(report["members_list"]) if report else {}
        target = [(s, members[s]) for s in report["variant_A"]["top"]] if report else []
        for symbol, key in target:                  # same ISIN, new name: a rename, not a trade
            if key in holdings:
                holdings[key]["symbol"] = symbol
        prices = {k: last_close(k, day) for k in set(holdings) | {k for _, k in target}}
        value = state["cash"] + sum(h["shares"] * prices[k][0] for k, h in holdings.items())
        desired: dict[str, int] = {}
        for symbol, key in target:
            quote, current = prices[key], holdings.get(key, {}).get("shares", 0)
            if quote is None or quote[1] != day:      # no close on the trade day: cannot trade it
                desired[key] = current
                note("not_rebalanced" if current else "not_bought", day, symbol)
                continue
            budget = value / len(target) - fixed
            want = max(0, math.floor(budget / (quote[0] * (1 + buy_rate))))
            if current and abs(want - current) <= BAND * want:
                want = current
            if want == 0:
                note("too_expensive", day, symbol, price=round(quote[0], 2), share=round(budget, 2))
            desired[key] = want
        for key in sorted(holdings, key=lambda k: holdings[k]["symbol"]):
            excess = holdings[key]["shares"] - desired.get(key, 0)
            if excess > 0:
                price, when = prices[key]
                if when != day:
                    note("sold_at_old_close", day, holdings[key]["symbol"], close_date=when.date().isoformat())
                trade(day, key, holdings[key]["symbol"], "SELL", excess, price, when != day)
        for symbol, key in target:
            shares = desired[key] - holdings.get(key, {}).get("shares", 0)
            if shares <= 0:
                continue
            price = prices[key][0]
            shares = min(shares, math.floor((state["cash"] - fixed) / (price * (1 + buy_rate))))
            if shares > 0:
                trade(day, key, symbol, "BUY", shares, price, False)

    def benchmark(key: str, day: pd.Timestamp) -> tuple[float, pd.Timestamp] | None:
        """A benchmark's close on or before `day`; None when it cannot be loaded (descriptive only)."""
        try:
            return last_close(key, day)
        except Exception:
            return None

    def mark(day: pd.Timestamp) -> dict[str, Any]:
        """Portfolio value at `day`'s close, with both benchmarks scaled to the same capital."""
        value = state["cash"] + sum(h["shares"] * last_close(k, day)[0] for k, h in holdings.items())
        row = {"date": day.date().isoformat(), "portfolio": round(value, 2)}
        for name, key in (("nifty200", ml.NIFTY200_KEY), ("official_index", ml.MOMENTUM_INDEX_KEY)):
            quote = benchmark(key, day) if bases.get(key) else None
            row[name] = None if quote is None else round(capital * quote[0] / bases[key], 2)
        return row

    run: dict[str, Any] = {"held": None, "start": None}

    def switch(day: pd.Timestamp, report: Mapping[str, Any] | None) -> None:
        """Trade to `report`'s list (cash when None) at `day`'s close; that close's row shows the result."""
        rebalance(day, report)
        run["held"] = report["cutoff"] if report else None
        if run["start"] is None:
            run["start"] = day
            for key in (ml.NIFTY200_KEY, ml.MOMENTUM_INDEX_KEY):
                quote = benchmark(key, day)
                bases[key] = quote[0] if quote and quote[1] == day else None
        if nav and nav[-1]["date"] == day.date().isoformat():
            nav[-1] = mark(day)
        else:
            nav.append(mark(day))

    halted, waiting = None, None
    for entry in months:
        if entry["missing"]:
            halted = {"month": entry["month"], "reason": entry["reason"]}
            break
        first = pd.Timestamp(entry["month"] + "-01")
        if not any(s < first for s in sessions):
            raise ValueError(f"no NIFTY session before {entry['month']}")
        report = entry["report"]
        day = None
        if (report["cutoff"] if report else None) != run["held"] and (run["start"] is not None or report):
            # the first close on or after the day its F1 check can be read (no look-ahead)
            ready = pd.Timestamp(ml.review_in_force(entry["month"]) + dt.timedelta(days=ml.F1_WAIT_DAYS))
            day = next((s for s in sessions if s >= ready), None)
            if day is None:                  # that close does not exist yet: nothing more to do today
                waiting = {"date": ready.date().isoformat(), "list": report["cutoff"] if report else None}
                break
            if day < first:                  # e.g. 31 Dec for January: marked last month, traded now
                switch(day, report)
                day = None
        for s in (s for s in sessions if first <= s < first + pd.offsets.MonthBegin(1)):
            if s == day:
                switch(s, report)
            elif run["start"] is not None:
                nav.append(mark(s))

    held, start = run["held"], run["start"]
    if start is None:
        reason = (halted or (months[-1] if months else {})).get("reason") or (
            f"the first list can be in force from {first_month():%B %Y}, after its check against NSE's list")
        if waiting and not halted:
            reason = (f"the {waiting['list']} list is bought at the first close on or after {waiting['date']}")
        return {"status": "NOT_STARTED", "reason": reason, "months": _month_rows(months)}
    last = pd.Timestamp(nav[-1]["date"])
    positions = []
    for key, h in sorted(holdings.items(), key=lambda item: item[1]["symbol"]):
        price, when = last_close(key, last)
        value = h["shares"] * price
        positions.append({"symbol": h["symbol"], "key": key, "shares": h["shares"], "last_price": round(price, 2),
                          "last_close": when.date().isoformat(), "stale": when != last,
                          "value": round(value, 2), "invested": round(h["invested"], 2),
                          "pnl": round(value - h["invested"], 2)})
    total = nav[-1]["portfolio"]
    for row in positions:
        row["weight"] = round(row["value"] / total, 4) if total else 0.0
    return {"status": "RUNNING", "list_cutoff": held, "halted": halted, "next_switch": waiting,
            "start_session": start.date().isoformat(),
            "last_session": nav[-1]["date"], "capital": capital, "value": total,
            "cash": round(state["cash"], 2), "costs": round(state["costs"], 2), "nav": nav,
            "positions": positions, "trades": trades, "notes": notes,
            "jumps": _jumps(holdings, series, last), "months": _month_rows(months)}


def _jumps(holdings: Mapping[str, Mapping[str, Any]], series: Callable[[str], pd.Series],
           last: pd.Timestamp) -> list[dict[str, Any]]:
    """Held stocks with a one-day move beyond momentum_list.JUMP since they were bought (a missed adjustment?)."""
    flagged = []
    for key, h in sorted(holdings.items(), key=lambda item: item[1]["symbol"]):
        window = series(key).loc[h["since"]:last]
        for (_, a), (b_day, b) in zip(window.items(), list(window.items())[1:]):
            if abs(math.log(b / a)) > ml.JUMP:
                flagged.append({"symbol": h["symbol"], "date": b_day.date().isoformat(),
                                "move": round(b / a - 1, 4)})
    return flagged


def _month_rows(months: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The month table shown with the portfolio: month, list cut-off (cash / pending), reason."""
    return [{"month": m["month"],
             "list": m["report"]["cutoff"] if m["report"] else ("pending" if m["missing"] else "cash"),
             "reason": m["reason"]} for m in months]

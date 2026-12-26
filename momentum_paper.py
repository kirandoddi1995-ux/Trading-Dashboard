"""Paper portfolio of the PREREG4 momentum list: a research display, never an order.

Rules (fixed 4 Dec 2026, before any F1 run; PREREG4 v1.2; the official PREREG4 measure stays F2 in
momentum_list.py and this display never changes it):
- Which list, and when: each NSE review (30 Nov 2026, then every 31 May / 30 Nov) acts once its frozen report
  holds an F1 result: PASS -> its list, FAIL -> cash, at the close of the first NIFTY session AFTER the F1 run
  day (the run's time of day is not recorded, so that day's own close may come before it: no look-ahead). F1 can
  be read from NSE's announcement, about three weeks before NSE's list takes effect, so the portfolio can switch
  before the official index does. A review not yet checked keeps whatever is held (NSE's index also holds the
  old list until its switch); one still unchecked when its F1 window closes (C + 183 days) is treated as
  withdrawn: cash from the first close on or after that day. If two switches fall on one session, the later
  review's wins.
- How it trades: to equal rupee weight across the list in whole shares, sells first, then buys; a stock that
  stays in the list is left alone when its value is within BAND (5%) of its equal share in rupees (no dust
  trades; whole-share sizing alone would halve a 2-share position of a dear stock). Sales that bring cash go
  first: one costing more than it brings (a collapsed price) is paid from the others; a batch that cannot cover
  its costs is refused. Between switches it holds: no monthly re-weighting (F2 is an equal-weight monthly mean of
  the list in force from C + 31 days, so the two differ).
- A report's F1 day must be one momentum_list can write (announcement from C + 1, constituent file from C + 31,
  before C + 183, not after today), or the page fails closed: the files are read from main.
- Positions are keyed by instrument key (ISIN): a rename with the same ISIN is not traded; a new ISIN (e.g. a
  face-value split) is a sale of the old key at its last close and a purchase of the new one.
- Known limit: the history is recomputed from Upstox's daily candles on every page load (nothing is stored).
  If Upstox stops serving an old ISIN (a split, merger or delisting of any name of any list in force, held or
  not), the page fails closed and names that stock: an empty answer, or one that does not reach back to the
  stock's first trade day (needed_from), counts as a failure, so history is never silently rewritten. The
  permanent fix is stored history (a monthly snapshot committed by the F2 job, or a database table): Kiran's
  choice, to be decided before the 1 Jul 2027 switch. Likewise, if a file-based F1 after C + 31 replaces an
  announcement-based result (PREREG4 v1.2: a different list), the switch moves to the new F1 date and the
  history from the old one is recomputed (the report keeps both, under f1_confirmed; the page says so). A switch
  is shown once its F1 result is committed: committed after the next close, the rows from that close appear
  then (run F1 after 15:30 IST and commit it before the next close to avoid it).
- Marking: each session's close; a stock without a close that day keeps its last close (stale, shown). On a
  trade day: a list stock without that day's close is not bought (or, when held, not re-weighted); a dropped
  stock without it is sold at its last close (shown); a list stock dearer than its equal share gets no share
  (shown). Price returns only (no dividends), as F2 and NSE's price-return index. A one-day move beyond
  momentum_list.JUMP while held is flagged (a missed corporate-action adjustment would distort the value), and stays
  flagged after the stock is sold.
- Costs (equity delivery; rates checked 4 Dec 2026, NSE charge corrected 15 Dec 2026): STT 0.1% on buy and on sell;
  stamp duty 0.015% on buy; NSE transaction charge + IPFT 0.00307% (NSE circular NSE/FA/73061, from 1 Mar 2026);
  SEBI fee 0.0001%; GST 18% on brokerage + transaction charge + SEBI fee;
  inputs: brokerage per order, slippage per side, depository (DP) charge per sell order (incl. GST).
  Sources: https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies ,
  https://www.nseindia.com/static/invest/first-time-investor-stamp-duty-charges-taxes , NSE circular
  NSE/FATAX/73524 (31 Mar 2026: from 1 Apr 2026 only derivative STT changed; delivery stays 0.1%).

Comparison line (pre-registered 6 Dec 2026, before any list is held; descriptive, never the PREREG4 measure):
the same lists and trading rules, but at each switch close and at each calendar month's first close the
portfolio holds cash while NIFTY 50 closes below its 200-session average (no history yet: cash), and the list
in force otherwise (heysanjeevv/market-lab lab/swing_pf.py `momentum`, regime=True). simulate(regime=...).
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
EXCHANGE = 0.0000307         # NSE cash charge, total: 306.99 + IPFT 0.01 rupees per crore (NSE/FA/73061, from 1 Mar 2026)
SEBI = 0.000001              # 10 rupees per crore
GST = 0.18                   # on brokerage + exchange + SEBI
DEFAULT_CAPITAL = 2_000_000.0  # ~66,700 rupees per name: the dearest names of the first list fit one share
DEFAULT_BROKERAGE = 20.0     # rupees per order
DEFAULT_SLIPPAGE = 0.0005    # 0.05% of the traded value per side
DEFAULT_DP = 20.0            # rupees per sell order (depository charge incl. GST; varies by broker)
BAND = 0.05                  # a kept stock within 5% of its equal share is not traded
LOAD_PAD_DAYS = 15           # calendar days loaded before the first trade day
LOAD_ATTEMPTS = 2
REGIME_DAYS = 330            # extra calendar days of NIFTY for its 200-session average at the first switch
# The rank / F1 / F2 workflow commits the frozen reports on main; the live app runs from the `release` branch.
REPORTS_URL = "https://raw.githubusercontent.com/kirandoddi1995-ux/Trading-Dashboard/main/momentum_lists/{cutoff}.json"
MAX_REPORT_BYTES = 5_000_000


def order_cost(value: float, side: str, *, brokerage: float, slippage: float, dp_charge: float = 0.0) -> float:
    """Rupee cost of one delivery order of `value` rupees (BUY or SELL), rounded to paise."""
    if side not in ("BUY", "SELL") or not value > 0 or min(brokerage, slippage, dp_charge) < 0:
        raise ValueError(f"bad order: {side} {value} brokerage {brokerage} slippage {slippage} dp {dp_charge}")
    fees = brokerage + value * (EXCHANGE + SEBI)
    cost = fees * (1 + GST) + value * (STT + slippage + (STAMP_BUY if side == "BUY" else 0.0))
    return round(cost + (dp_charge if side == "SELL" else 0.0), 2)


def reviews_until(today: dt.date) -> list[dt.date]:
    """NSE's review cut-offs from FIRST_REVIEW that are before `today` (30 Nov, then 31 May / 30 Nov)."""
    cutoffs, cutoff = [], ml.FIRST_REVIEW
    while cutoff < today:
        cutoffs.append(cutoff)
        cutoff = dt.date(cutoff.year + 1, 5, 31) if cutoff.month == 11 else dt.date(cutoff.year, 11, 30)
    return cutoffs


def _is_rank_report(report: Mapping[str, Any]) -> bool:
    """The shape momentum_list's rank / f1 runs write, for every field the page reads without a guard. An INCOMPLETE
    rank has no variant_A (shown as 'no check yet'); a COMPLETE one lists its top 30 among its members."""
    members = report.get("members_list")
    if not (isinstance(report.get("ranked"), int) and isinstance(report.get("jump_guarded"), list)
            and isinstance(members, list) and all(isinstance(m, list) and len(m) == 2 for m in members)
            and all(isinstance(report.get(k, {}), dict) for k in ("official", "f1_confirmed"))):
        return False
    if report.get("status") != "COMPLETE":
        return report.get("status") == "INCOMPLETE" and "variant_A" not in report
    section = report.get("variant_A")
    return (isinstance(section, dict) and isinstance(section.get("top"), list) and bool(section["top"])
            and set(section["top"]) <= {m[0] for m in members} and isinstance(section.get("rows"), list)
            and bool(section["rows"]) and all(isinstance(r, dict) for r in section["rows"]))


def published_reports(today: dt.date, *, get: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """The frozen reports committed on main (REPORTS_URL) for every review cut-off before `today`, in cut-off order.
    A cut-off with no file yet (HTTP 404) is left out, as a file missing from the folder is, except the first review,
    which is on main: its 404 means the source is gone (repository private, folder moved, branch renamed) and raises,
    as any other answer, a redirect, an oversized or unreadable body, or another cut-off's report does (the page
    fails closed)."""
    import json

    import requests
    get = get or requests.get
    reports = []
    for cutoff in reviews_until(today):
        url = REPORTS_URL.format(cutoff=cutoff.isoformat())
        response = get(url, timeout=(5, 20), allow_redirects=False)
        if response.status_code == 404 and cutoff != ml.FIRST_REVIEW:
            continue
        if response.status_code != 200:
            raise RuntimeError(f"{cutoff} list: HTTP {response.status_code}")
        if len(response.content) > MAX_REPORT_BYTES:
            raise ValueError(f"{cutoff} list: {len(response.content)} bytes, over {MAX_REPORT_BYTES}")
        report = json.loads(response.content)
        if not isinstance(report, dict) or report.get("cutoff") != cutoff.isoformat():
            raise ValueError(f"{cutoff} list: the file holds another cut-off's report")
        if not _is_rank_report(report):
            raise ValueError(f"{cutoff} list: not a rank report (fields the page reads are missing)")
        reports.append(report)
    return reports


def _f1_day(report: Mapping[str, Any], cutoff: dt.date, today: dt.date) -> dt.date:
    """The F1 run day of a report holding an F1 result, refused (ValueError) unless momentum_list could have
    written it: from NSE's announcement from C + 1, from its constituent file from C + F1_WAIT_DAYS, before
    C + F1_LAST_DAYS, and not after today. The page reads these files from main, so a hand-edited day must not
    move the paper switch (it acts at the first close after this day)."""
    basis = report.get("official", {}).get("basis")
    first = cutoff + dt.timedelta(days={"announcement": 1, "constituents": ml.F1_WAIT_DAYS}.get(basis, 0))
    try:
        day = dt.date.fromisoformat(report.get("f1_run") or "")
    except (TypeError, ValueError):
        day = None
    if first == cutoff or day is None or not first <= day < cutoff + dt.timedelta(days=ml.F1_LAST_DAYS) \
            or day > today:
        raise ValueError(f"{cutoff} list: F1 day {report.get('f1_run')!r} ({basis!r} basis) is not one the F1 "
                         "run can write")
    return day


def review_events(reports: Sequence[Mapping[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    """Each review up to today: status pass / fail / pending / unchecked, the list it brings (pass only), the
    day after which the portfolio acts on it (`after`; None while pending) and why."""
    by_cutoff = {r["cutoff"]: r for r in reports}
    rows = []
    for cutoff in reviews_until(today):
        report = by_cutoff.get(cutoff.isoformat())
        f1 = (report or {}).get("variant_A", {}).get("f1")
        closes = cutoff + dt.timedelta(days=ml.F1_LAST_DAYS)
        row = {"review": cutoff.isoformat(), "report": None, "after": None,
               "checked": report.get("f1_run") if f1 else None}
        if f1:
            row["after"] = _f1_day(report, cutoff, today)
            row["status"] = "pass" if f1["pass"] else "fail"
            row["report"] = report if f1["pass"] else None
            row["reason"] = (f"matched NSE's list on {f1['overlap']} of {ml.TOP} on {row['checked']}"
                             + ("" if f1["pass"] else f" (pass = {ml.PASS_OVERLAP}): not shown, cash"))
        elif today >= closes:
            row["after"] = closes - dt.timedelta(days=1)   # acts at the first close on or after `closes`
            row["status"] = "unchecked"
            row["reason"] = f"not checked against NSE's list by {closes}: treated as withdrawn, cash"
        else:
            row["status"] = "pending"
            row["reason"] = ((f"its last check against NSE's list failed ({report['f1_error']})"
                              if report and report.get("f1_error") else "its check against NSE's list has not run yet")
                             + ("" if report else " (frozen report not committed yet)")
                             + f"; possible until {closes - dt.timedelta(days=1)}")
        rows.append(row)
    return rows


def needed_from(reviews: Sequence[Mapping[str, Any]]) -> dict[str, dt.date]:
    """Instrument key -> the earliest day its list can be acted on (its F1 run day): its loaded history must
    reach back to it, or a truncated answer would silently drop an old purchase."""
    first: dict[str, dt.date] = {}
    for row in reviews:
        if row["report"]:
            members = dict(row["report"]["members_list"])
            for symbol in row["report"]["variant_A"]["top"]:
                first.setdefault(members[symbol], row["after"])
    return first


def needed_keys(reviews: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Instrument key -> symbol of every stock the passed lists hold (what the page must load)."""
    keys: dict[str, str] = {}
    for row in reviews:
        if row["report"]:
            members = dict(row["report"]["members_list"])
            keys |= {members[s]: s for s in row["report"]["variant_A"]["top"]}
    return keys


def upstox_loader(token: str, *, today: dt.date, days: int, attempts: int = LOAD_ATTEMPTS,
                  pause: float = 1.0, client: Any = None) -> Callable[[str], pd.DataFrame]:
    """Daily bars as the app reads them (fetch_daily_candles), indexed by IST date; a failed request is retried
    once after `pause` seconds (a rejected token never is) and the last failure is raised. `client` is a requests-like object (candle_relay)."""
    import requests
    from daily_candles import daily_index, fetch_daily_candles

    session = client or requests.Session()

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
    from daily_candles import NIFTY_KEY
    return ml._sessions(load, NIFTY_KEY, today)


def load_days(today: dt.date) -> int:
    """Calendar days of history the simulation needs on `today`."""
    return max((today - ml.FIRST_REVIEW).days + LOAD_PAD_DAYS, 30)


def simulate(reviews: Sequence[Mapping[str, Any]], load: Callable[[str], pd.DataFrame],
             sessions: Sequence[pd.Timestamp], *, capital: float = DEFAULT_CAPITAL,
             brokerage: float = DEFAULT_BROKERAGE, slippage: float = DEFAULT_SLIPPAGE,
             dp_charge: float = DEFAULT_DP, regime: Mapping[pd.Timestamp, bool] | None = None) -> dict[str, Any]:
    """Run the paper portfolio through `reviews` (from review_events) on NIFTY's `sessions` (up to today).
    `regime` (nifty_regime): the comparison line, cash while NIFTY is below its 200-session average."""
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
    held_periods: list[tuple[str, str, pd.Timestamp, pd.Timestamp]] = []   # sold out: key, symbol, since, until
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
                held_periods.append((key, symbol, position["since"], day))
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
            share = value / len(target)
            if current and abs(current * quote[0] - share) <= BAND * share:   # within the band in rupees: kept
                desired[key] = current
                continue
            budget = share - fixed
            want = max(0, math.floor(budget / (quote[0] * (1 + buy_rate))))
            if want == 0:
                note("too_expensive", day, symbol, price=round(quote[0], 2), share=round(budget, 2))
            desired[key] = want
        sells = []
        for key in sorted(holdings, key=lambda k: holdings[k]["symbol"]):
            excess = holdings[key]["shares"] - desired.get(key, 0)
            if excess > 0:
                price, when = prices[key]
                if when != day:
                    note("sold_at_old_close", day, holdings[key]["symbol"], close_date=when.date().isoformat())
                losing = excess * price < order_cost(excess * price, "SELL", **costs_in)
                sells.append((losing, holdings[key]["symbol"], key, excess, price, when != day))
        # a sale costing more than it brings (a collapsed price) is paid from the others' proceeds: it goes last
        for _losing, symbol, key, excess, price, stale in sorted(sells, key=lambda s: (s[0], s[1])):
            trade(day, key, symbol, "SELL", excess, price, stale)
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
        nav.append(mark(day))

    plan: dict[pd.Timestamp, Mapping[str, Any] | None] = {}
    trade_days: dict[str, str] = {}
    waiting: list[dict[str, Any]] = []
    for row in reviews:
        if row["after"] is None:             # pending: keep what is held
            continue
        if not sessions or sessions[0].date() > row["after"]:
            raise ValueError(f"NIFTY's sessions start after {row['after']}: the {row['review']} switch is unknown")
        day = next((s for s in sessions if s.date() > row["after"]), None)
        if day is None:     # that close does not exist yet (nor any later review's: they come in order)
            waiting.append({"after": row["after"].isoformat(), "list": row["review"] if row["report"] else None})
            continue
        plan[day] = row["report"]           # one session, two switches: the later review wins
        trade_days[row["review"]] = day.date().isoformat()
    if regime is not None:
        plan = gated_plan(plan, sessions, regime)
    for s in sessions:
        target = plan.get(s)
        if s in plan and (target["cutoff"] if target else None) != run["held"] and (
                run["start"] is not None or target):
            switch(s, target)                # nothing to sell before the first list: cash stays cash
        elif run["start"] is not None:
            nav.append(mark(s))

    held, start = run["held"], run["start"]
    rows = _review_rows(reviews, trade_days, waiting)
    if start is None:
        buy = next((w for w in waiting if w["list"]), None)
        reason = (f"the {buy['list']} list is bought at the first close after {buy['after']}" if buy else
                  reviews[-1]["reason"] if reviews else f"the first NSE review is {ml.FIRST_REVIEW}")
        return {"status": "NOT_STARTED", "reason": reason, "next_switches": waiting, "reviews": rows}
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
    return {"status": "RUNNING", "list_cutoff": held, "next_switches": waiting,
            "start_session": start.date().isoformat(),
            "last_session": nav[-1]["date"], "capital": capital, "value": total,
            "cash": round(state["cash"], 2), "costs": round(state["costs"], 2), "nav": nav,
            "positions": positions, "trades": trades, "notes": notes,
            "jumps": _jumps(held_periods + [(k, h["symbol"], h["since"], last) for k, h in holdings.items()],
                            series), "reviews": rows}


def nifty_regime(load: Callable[[str], pd.DataFrame]) -> dict[pd.Timestamp, bool]:
    """Per NIFTY 50 session: its close above its 200-session average (False until 200 sessions exist).
    `load` must reach REGIME_DAYS further back than the portfolio's own history."""
    from daily_candles import NIFTY_KEY
    closes = load(NIFTY_KEY)["Close"].dropna().sort_index()
    return {pd.Timestamp(day): bool(up) for day, up in (closes > closes.rolling(200).mean()).items()}


def gated_plan(plan: Mapping[pd.Timestamp, Mapping[str, Any] | None], sessions: Sequence[pd.Timestamp],
               regime: Mapping[pd.Timestamp, bool]) -> dict[pd.Timestamp, Mapping[str, Any] | None]:
    """The comparison line's switches: at every switch close and every month's first close, the list in force
    while NIFTY is above its average there, else cash. A check close missing from `regime` (its NIFTY history
    read apart from `sessions` and ending earlier) refuses the line: missing data is not "below"."""
    gated: dict[pd.Timestamp, Mapping[str, Any] | None] = {}
    in_force, previous = None, None
    for day in sessions:
        if day in plan:
            in_force = plan[day]
        if day in plan or previous is None or day.month != previous.month:
            if day not in regime:
                raise ValueError(f"no NIFTY 200-day reading for the check close {day.date()}")
            gated[day] = in_force if regime[day] else None
        previous = day
    return gated


def _jumps(periods: Sequence[tuple[str, str, pd.Timestamp, pd.Timestamp]],
           series: Callable[[str], pd.Series]) -> list[dict[str, Any]]:
    """One-day moves beyond momentum_list.JUMP while held (a missed adjustment?), in every holding period
    (key, symbol, bought, sold or last session): a position sold since keeps its warning, as the move is in
    the history and in its sale."""
    flagged = []
    for key, symbol, since, until in sorted(periods, key=lambda p: (p[1], p[2])):
        window = series(key).loc[since:until]
        for (_, a), (b_day, b) in zip(window.items(), list(window.items())[1:]):
            if abs(math.log(b / a)) > ml.JUMP:
                flagged.append({"symbol": symbol, "date": b_day.date().isoformat(), "move": round(b / a - 1, 4)})
    return flagged


def _review_rows(reviews: Sequence[Mapping[str, Any]], trade_days: Mapping[str, str],
                 waiting: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The review table shown with the portfolio: review, status, F1 run day, the close from which it is followed, why."""
    rows = []
    for row in reviews:
        traded = trade_days.get(row["review"])
        if traded is None and row["after"] is not None and waiting:
            traded = f"first close after {row['after']}"
        rows.append({"review": row["review"], "status": row["status"], "checked": row["checked"],
                     "from_close": traded, "reason": row["reason"]})
    return rows

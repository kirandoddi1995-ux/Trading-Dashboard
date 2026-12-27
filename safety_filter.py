"""Safety notes beside each stored candidate and ranked name: reasons to look twice before trading it, from facts the project already stores.

It LABELS, it never removes, reorders or scores a candidate: gating or ranking needs a pre-registration first. Every threshold is a convention taken from the 20 Dec 2026 research list, not a tested rule.
Failure model (written before the code):
- A stock outside NIFTY 500 has no delivery row: it is reported as NOT CHECKED, never as clean. The same holds for a stale or missing ban file and for too short a history.
- A fact row with a missing or non-finite number is skipped and never read as zero.
- A ranked name stored without a price is checked on everything but its price; its turnover then needs the exchange's own figure.
- A failed read raises to the caller, which shows the candidates without notes and says so.
- The last quarter's result or the ownership of a stock is not on file, or the newest quarter ended over RESULT_DAYS ago: named under 'not checked'; a change on a year ago or a quarter ago that cannot be worked out says nothing.
- Company news is stored only for the kinds `company_notices` knows; when no news of any stock was stored lately the load stopped: named under 'not checked', because silence would look clean.
- The market-wide lists (surveillance, series, circuit bands, F&O limits, results dates, ex-dates) cover every NSE share; a list that is missing or old is named under 'not checked'.
Pure except `read_facts`, which uses one READ ONLY transaction. No network, no orders.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import fundamentals_view as fv
import momentum_paper as paper

CRORE = 1e7
LACS = 1e5
TURNOVER_FLOOR_CR = 20.0        # average rupees traded a day, in crore
PRICE_FLOOR = 50.0
SESSIONS = 20                   # sessions a normal day is measured on
MIN_SESSIONS = 15
SPIKE_Z = 2.5                   # delivery % this many standard deviations above normal
VOLUME_Z = 2.0
FLAT_MOVE = 0.005               # average traded price up less than 0.5% on the day
FRESH_DAYS = 5                  # calendar days after which the newest exchange file is too old to speak for today
EX_BEFORE, EX_AFTER = 4, 1      # calendar days: an ex-date up to 4 days ahead, or yesterday
BULK_DAYS = 5
MOVED_PCT = 4.5                 # live price this far from the stored entry, or from the last close
HOLDER_DAYS, HOLDER_PCT = 30, 0.5   # a promoter sale filed in this many calendar days, of at least this % of the company
COST_ORDER_VALUE = 100_000.0
LOOKBACK_DAYS = 45
RESULTS_AHEAD = 7               # calendar days
NARROW_BAND = 5                 # a circuit band this narrow or narrower can lock a stop out
LIMIT_WARNING = 85.0            # % of the market-wide position limit; the ban starts at 95
LAST_SESSIONS = 4               # before a stock contract expires: the exchange raises the delivery margin over these days
PIN_PCT = 1.0                   # last close this near a strike with the most open options
RESULT_DAYS = 200               # a newest quarter that ended longer ago says nothing about now
PROFIT_FELL = -50.0             # % on a year ago
PROMOTER_CUT = -1.0             # percentage points on the quarter before
NEWS_DAYS = {2: 30, 1: 7}       # calendar days a loud (2) and a quieter (1) piece of company news is repeated; weight 0 is shown on the company page only
NIFTY_CHANGE, MSCI_CHANGE = ((3, 9), 3), ((2, 5, 8, 11), 5)          # (months, last sessions of the month that carry a note)
WATCHLISTS = {"GSM": "GSM", "LTASM": "long-term ASM", "STASM": "short-term ASM", "ESM": "ESM", "INSOLVENCY": "insolvency"}

FACTS_SQL = """SELECT kind, symbol, trade_date, key, value, qty, detail FROM quant_app.exchange_daily_facts
WHERE trade_date >= %s AND ((symbol = ANY(%s) AND (kind IN ('delivery', 'bulk_deal', 'block_deal', 'holder_filing', 'index_add', 'index_drop', 'notice')
OR (kind = 'fo_chain' AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain')))) OR kind IN ('fo_ban', 'fo_ban_file')) ORDER BY trade_date, observed_at"""
# The results and ex-date calendars are stored once per reading: their key (the time) is dropped, so only the newest reading comes back.
LISTS_SQL = """SELECT DISTINCT ON (kind, name) kind, name AS key, detail FROM (SELECT *, CASE WHEN kind IN ('results_date', 'ex_date') THEN '' ELSE key END AS name FROM quant_app.exchange_daily_facts
WHERE kind IN ('surveillance', 'price_band', 'mwpl', 'results_date', 'ex_date') AND symbol = '*' AND trade_date >= %s) f ORDER BY kind, name, trade_date DESC, observed_at DESC"""
# The same lists cut down to one share in the database: a page of one stock does not need 3,000 names.
ONE_LIST_SQL = LISTS_SQL.replace("name AS key, detail FROM", "name AS key, jsonb_strip_nulls(jsonb_build_object(%s::text, detail -> %s::text)) AS detail FROM", 1)
VOLUME_SQL = "SELECT instrument_key, trade_date, max_captured_volume FROM quant_app.market_daily_volumes WHERE instrument_key = ANY(%s) AND trade_date >= %s ORDER BY trade_date"
QUARTERS_SQL = "SELECT symbol, period_end, basis, available_at, observed_at, lines FROM quant_app.fundamental_filings WHERE period_type = 'quarterly' AND symbol = ANY(%s) AND period_end >= %s"
HOLDERS_SQL = "SELECT symbol, quarter_end, available_at, observed_at, holding_pct FROM quant_app.shareholding_snapshots WHERE symbol = ANY(%s) AND quarter_end >= %s"
NEWS_DAY_SQL = "SELECT max(trade_date) AS day FROM quant_app.exchange_daily_facts WHERE kind = 'notice'"
ACTIONS_SQL = "SELECT isin, action_type, ex_date FROM quant_app.corporate_actions WHERE isin = ANY(%s) AND ex_date BETWEEN %s AND %s ORDER BY ex_date"


def _num(value: Any) -> float | None:
    """A positive finite number (Decimal and int included), else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def read_facts(repo: Any, symbols: Sequence[str], keys: Sequence[str], today: dt.date, *, only: str | None = None) -> dict[str, list[dict[str, Any]]]:
    """{"facts", "volumes", "actions", "lists", "quarters", "holders", "news_day"}: the stored rows the checks need for these stocks, in one READ ONLY transaction after the repository's role and schema checks.
    `only`: for a page of this one stock. The market-wide lists hold its entries alone, and its quarters and owners, which that page has already, are not read again."""
    since = today - dt.timedelta(days=LOOKBACK_DAYS)
    isins = [k.split("|", 1)[1] for k in keys if "|" in k]
    queries = {"facts": (FACTS_SQL, (since, list(symbols))), "volumes": (VOLUME_SQL, (list(keys), since)),
               "actions": (ACTIONS_SQL, (isins, today - dt.timedelta(days=EX_AFTER), today + dt.timedelta(days=EX_BEFORE))),
               "lists": (ONE_LIST_SQL if only else LISTS_SQL, ((only, only) if only else ()) + (today - dt.timedelta(days=FRESH_DAYS),)),
               "quarters": (QUARTERS_SQL, (list(symbols), today - dt.timedelta(days=RESULT_DAYS + 380))), "holders": (HOLDERS_SQL, (list(symbols), today - dt.timedelta(days=RESULT_DAYS + 100))), "news_day": (NEWS_DAY_SQL, ())}
    if only:
        del queries["quarters"], queries["holders"]
    repo.ensure_schema()
    out = {}
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        for name, (sql, params) in queries.items():
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description]
            out[name] = [dict(zip(names, r)) for r in cur.fetchall()]
    return out


def delivery_days(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One dict per usable delivery row, oldest first: day, delivery %, shares traded, rupees traded, average price paid, average rupees per trade. A row missing any input is left out."""
    out = []
    for r in rows:
        detail = r.get("detail") or {}
        pct, delivered, trades, lacs = (_num(v) for v in (r["value"], r["qty"], detail.get("trades"), detail.get("turnover_lacs")))
        if pct is None or delivered is None or trades is None or lacs is None:
            continue
        traded, rupees = delivered / pct * 100.0, lacs * LACS
        out.append({"day": r["trade_date"], "pct": pct, "traded": traded, "rupees": rupees, "price": rupees / traded, "ticket": rupees / trades})
    return sorted(out, key=lambda d: d["day"])


def _z(value: float, history: Sequence[float]) -> float:
    """How many standard deviations `value` sits above its history (0 for a history that never varies)."""
    spread = statistics.stdev(history)
    return (value - statistics.fmean(history)) / spread if spread > 0 else 0.0


def footprint(days: Sequence[Mapping[str, Any]]) -> list[str] | None:
    """Notes from the newest delivery day against the up-to-20 sessions before it; None when that history is too short to say anything."""
    if len(days) < MIN_SESSIONS + 1:
        return None
    last, past = days[-1], days[-1 - SESSIONS:-1]
    move = last["price"] / past[-1]["price"] - 1.0
    notes = []
    if _z(last["pct"], [d["pct"] for d in past]) > SPIKE_Z and move < FLAT_MOVE:
        notes.append("delivery jumped but the price did not rise")
    if _z(last["traded"], [d["traded"] for d in past]) > VOLUME_Z and abs(move) < FLAT_MOVE and last["ticket"] < statistics.fmean(d["ticket"] for d in past):
        notes.append("heavy volume in small trades with no price move")
    return notes


def round_trips(rows: Iterable[Mapping[str, Any]]) -> bool:
    """True when one client appears on both sides of the stock's bulk deals on one day."""
    sides: dict[tuple, set] = {}
    for r in rows:
        detail = r.get("detail") or {}
        client = str(detail.get("client") or "").strip().casefold()
        if client:
            sides.setdefault((r["trade_date"], client), set()).add(str(detail.get("side") or "").upper())
    return any({"BUY", "SELL"} <= s for s in sides.values())


def _turnover_crore(days: Sequence[Mapping[str, Any]], volumes: Sequence[Mapping[str, Any]], entry: float | None, fresh: dt.date) -> float | None:
    """Average crore traded a day: the exchange's own figure when stored, else stored volume times the entry price; None when neither has five days ending on or after `fresh`."""
    for history in ([(d["day"], d["rupees"]) for d in days], [(r["trade_date"], v * entry) for r in volumes if entry and (v := _num(r["max_captured_volume"])) is not None]):
        if len(history) >= 5 and history[-1][0] >= fresh:
            return statistics.fmean(rupees for _, rupees in history[-SESSIONS:]) / CRORE
    return None


def listed(symbol: str, stored: Mapping[str, Sequence[Mapping[str, Any]]], today: dt.date) -> tuple[list[str], list[str]]:
    """(notes, gaps) from the lists that cover every NSE share: surveillance, series, circuit band, F&O position limit, results dates and ex-dates."""
    lists = {(r["kind"], r["key"]): r.get("detail") or {} for r in stored["lists"]}
    notes, gaps = [], []
    if not all(("surveillance", k) in lists for k in (*WATCHLISTS, "SERIES")):
        gaps.append("surveillance")
    notes += [f"on the {name} list (stage {lists['surveillance', k][symbol]})" for k, name in WATCHLISTS.items() if symbol in lists.get(("surveillance", k), {})]
    series = lists.get(("surveillance", "SERIES"), {}).get(symbol)
    if series:
        notes.append(f"series {series}: " + ("small-company board, few buyers" if series in ("SM", "ST", "SZ") else "delivery only, no same-day exit"))
    if ("price_band", "") not in lists:
        gaps.append("circuit band")
    band = lists.get(("price_band", ""), {}).get(symbol, 20)
    if 0 < band <= NARROW_BAND:
        notes.append(f"{band}% circuit: a stop may not fill")
    if ("mwpl", "") not in lists:
        gaps.append("F&O limit")
    used = lists.get(("mwpl", ""), {}).get(symbol, 0)
    if used >= LIMIT_WARNING:
        notes.append(f"{used:.0f}% of the F&O limit used: ban risk")
    if ("results_date", "") not in lists:
        gaps.append("results date")
    meetings = (dt.date.fromisoformat(d) for d in lists.get(("results_date", ""), {}).get(symbol, ()))
    notes += [f"results {d:%d %b}" for d in meetings if -1 <= (d - today).days <= RESULTS_AHEAD]
    if ("ex_date", "") not in lists:
        gaps.append("ex-dates")
    notes += [f"ex-date {d:%d %b}: {words[:60]}" for day, words in lists.get(("ex_date", ""), {}).get(symbol, ()) if -EX_AFTER <= ((d := dt.date.fromisoformat(day)) - today).days <= EX_BEFORE]
    return notes, gaps


def owners(facts: Iterable[Mapping[str, Any]], symbol: str, today: dt.date) -> list[str]:
    """Notes on who left: the largest single promoter sale filed lately, and a stock that has left the NIFTY 500.
    Filings are never added up (two members of one group can report the same shares) and transfers between promoters are not sales."""
    rows = [r for r in facts if r["symbol"] == symbol]
    sales = [r for r in rows if r["kind"] == "holder_filing" and r["value"] is not None and (today - r["trade_date"]).days <= HOLDER_DAYS
             and (d := r.get("detail") or {}).get("promoter") and "inter" not in str(d.get("mode") or "").casefold()]
    notes = []
    if sales and (largest := min(sales, key=lambda r: float(r["value"])))["value"] <= -HOLDER_PCT:
        notes.append(f"a promoter filed a sale of {-float(largest['value']):.1f}% of the company ({largest['trade_date']:%d %b})")
    moves = sorted((r for r in rows if r["kind"] in ("index_add", "index_drop")), key=lambda r: r["trade_date"])          # same day: the order read, which is by time seen
    if moves and moves[-1]["kind"] == "index_drop":
        notes.append(f"left the NIFTY 500 ({moves[-1]['trade_date']:%d %b}): index funds sell")
    return notes


def company_news(facts: Iterable[Mapping[str, Any]], symbol: str, today: dt.date) -> list[str]:
    """What the company or the exchange announced lately that is a reason to look twice; the same thing said twice counts once, on its newest day."""
    latest: dict[str, dt.date] = {}
    for r in facts:
        what = (r.get("detail") or {}).get("what")
        if r["kind"] == "notice" and r["symbol"] == symbol and what and r["value"] is not None and 0 <= (today - r["trade_date"]).days <= NEWS_DAYS.get(int(r["value"]), -1):
            latest[what] = max(r["trade_date"], latest.get(what, r["trade_date"]))
    return [f"{what} ({day:%d %b})" for what, day in sorted(latest.items(), key=lambda item: item[1], reverse=True)]


def _finite(value: Any) -> bool:
    """A usable number, losses included."""
    return value is not None and math.isfinite(value)


def last_quarter(symbol: str, stored: Mapping[str, Sequence[Mapping[str, Any]]], today: dt.date) -> tuple[list[str], list[str]]:
    """(notes, gaps) from the newest quarterly result and the newest ownership table."""
    now, notes, gaps = dt.datetime.combine(today + dt.timedelta(days=1), dt.time(), dt.timezone.utc), [], []

    def recent(table: Any) -> bool:
        """Whether the first row is a quarter that still speaks."""
        return table is not None and len(table) > 0 and (today - dt.date.fromisoformat(str(table.index[0]))).days <= RESULT_DAYS
    results = fv.quarter_history(stored["quarters"], symbol, now)
    if recent(results) and _finite(results["net profit"].iloc[0]):          # a quarter kept without its profit was not checked
        profit, change = results["net profit"].iloc[0], results["profit vs year ago %"].iloc[0]
        if profit < 0:
            notes.append(f"made a loss in the quarter to {dt.date.fromisoformat(results.index[0]):%b %Y}")
        elif round(change, 6) <= PROFIT_FELL:
            notes.append(f"profit of the quarter to {dt.date.fromisoformat(results.index[0]):%b %Y} fell {-change:.0f}% on a year ago")
    else:
        gaps.append("last results")
    held = fv.owner_history([r for r in stored["holders"] if r["symbol"] == symbol], now).get(symbol)
    if recent(held):
        cut = fv.owner_screen({symbol: held})["promoters vs last quarter"].iloc[0]
        if round(cut, 6) <= PROMOTER_CUT:          # 63.1 less 64.1 is a hair above -1 in floats
            notes.append(f"promoters hold {-cut:.1f} points less than a quarter before")
    else:
        gaps.append("ownership")
    return notes, gaps


def _sessions_left(today: dt.date, expiry: dt.date) -> int | None:
    """NSE sessions from today up to and including `expiry`; None in a year whose holidays are not loaded."""
    from nifty_session_calendar import cash_session
    try:
        return sum(cash_session(today + dt.timedelta(days=i))["kind"] != "CLOSED" for i in range((expiry - today).days + 1))
    except ValueError:
        return None


def near_expiry(facts: Iterable[Mapping[str, Any]], symbol: str, today: dt.date) -> list[str]:
    """Notes for the last sessions before the stock's own contracts expire: delivery, and a price that sat on a heavily held strike. Empty for a stock without contracts or when the stored figures are old."""
    newest = [r for r in facts if r["kind"] == "fo_chain" and r["symbol"] == symbol and (today - r["trade_date"]).days <= FRESH_DAYS]
    detail = (newest[-1].get("detail") if newest else None) or {}
    soon = {}
    for kind in ("option", "future"):          # the two can expire in different months
        day = detail.get(f"{kind}_expiry")
        if day and today <= (expiry := dt.date.fromisoformat(day)) and (left := _sessions_left(today, expiry)) is not None and left <= LAST_SESSIONS:
            soon[kind] = expiry
    if not soon:
        return []
    what = "futures and options" if len(set(soon.values())) == 1 and len(soon) == 2 else " and ".join(f"{k}s" for k in soon)
    notes = [f"its {what} expire {min(soon.values()):%d %b}: settled in shares, so the margin rises before it"]
    spot = _num(detail.get("spot"))
    near = {name: strike for name in ("call_wall", "put_wall", "max_pain") if spot and (strike := _num(detail.get(name))) and round(abs(strike / spot - 1.0) * 100.0, 6) <= PIN_PCT} if "option" in soon else {}
    walls = [strike for name, strike in near.items() if name != "max_pain"]
    if near:
        spoken = f"the heavy {min(walls, key=lambda s: abs(s - spot)):,.0f} strike" if walls else f"the {near['max_pain']:,.0f} strike where open options lose the most (max pain)"
        notes.append(f"last close within {PIN_PCT:.0f}% of {spoken}: the price can stick there until expiry")
    return notes


def _banned(symbol: str, facts: Sequence[Mapping[str, Any]], today: dt.date) -> bool | None:
    """Whether the newest ban file names the stock; None when there is no recent file, or none for that very day unless the exchange is known to be closed: the list changes every day."""
    fresh = today - dt.timedelta(days=FRESH_DAYS if _sessions_left(today, today) == 0 else 0)
    files = [r["trade_date"] for r in facts if r["kind"] == "fo_ban_file"]
    if not files or max(files) < fresh:
        return None
    return any(r["kind"] == "fo_ban" and r["symbol"] == symbol and r["trade_date"] == max(files) for r in facts)


def reasons(row: Mapping[str, Any], stored: Mapping[str, Sequence[Mapping[str, Any]]], today: dt.date) -> tuple[list[str], list[str]]:
    """(reasons to look twice, what could not be judged) for one candidate or ranked name (keys symbol, key, entry; entry None when no price is stored)."""
    symbol, key, entry = row["symbol"], str(row.get("key") or ""), _num(row["entry"])
    facts, fresh = stored["facts"], today - dt.timedelta(days=FRESH_DAYS)
    notes, gaps = listed(symbol, stored, today)
    days = delivery_days(r for r in facts if r["kind"] == "delivery" and r["symbol"] == symbol)
    crore = _turnover_crore(days, [r for r in stored["volumes"] if r["instrument_key"] == key], entry, fresh)
    banned = _banned(symbol, facts, today)
    seen = footprint(days) if days and days[-1]["day"] >= fresh else None
    gaps += [name for name, missing in (("turnover", crore is None), ("F&O ban", banned is None), ("delivery", seen is None)) if missing]
    if crore is not None and crore < TURNOVER_FLOOR_CR:
        notes.append(f"thin: about {crore:.1f} crore a day")
    if entry is not None and entry < PRICE_FLOOR:
        notes.append(f"price under {PRICE_FLOOR:.0f}")
    if banned:
        notes.append("F&O ban: no new futures or options")
    notes += seen or []
    notes += owners(facts, symbol, today)
    notes += near_expiry(facts, symbol, today)
    notes += company_news(facts, symbol, today)
    if "news_day" in stored and not any(r["day"] and (today - r["day"]).days <= FRESH_DAYS for r in stored["news_day"]):
        gaps.append("company news")
    if "quarters" in stored:
        said, missing = last_quarter(symbol, stored, today)
        notes, gaps = notes + said, gaps + missing
    if round_trips(r for r in facts if r["kind"] == "bulk_deal" and r["symbol"] == symbol and r["trade_date"] >= today - dt.timedelta(days=BULK_DAYS)):
        notes.append("one client bought and sold in bulk")
    if "ex-dates" in gaps and "|" in key:          # no fresh exchange calendar: name what the older per-stock table knows, still marked not checked
        notes += [f"{r['action_type'].lower()} ex-date {r['ex_date']:%d %b}" for r in stored["actions"] if r["isin"] == key.split("|", 1)[1]]
    return notes, gaps


def check(row: Mapping[str, Any], stored: Mapping[str, Sequence[Mapping[str, Any]]], today: dt.date) -> dict[str, str]:
    """{"look twice", "not checked"}: `reasons` as plain text for a table, empty when there is nothing to say."""
    notes, gaps = reasons(row, stored, today)
    return {"look twice": "; ".join(notes), "not checked": ", ".join(gaps)}


def after_costs(entry: float, stop: float, target: float, value: float = COST_ORDER_VALUE) -> float:
    """Reward to risk once delivery charges, tax, brokerage and slippage (`momentum_paper` rates) come off the win and add to the loss, for an order of about `value` rupees."""
    shares = value / entry
    def cost(price: float, side: str) -> float:
        """One order's cost per share."""
        dp = paper.DEFAULT_DP if side == "SELL" else 0.0
        return paper.order_cost(shares * price, side, brokerage=paper.DEFAULT_BROKERAGE, slippage=paper.DEFAULT_SLIPPAGE, dp_charge=dp) / shares
    buy = cost(entry, "BUY")
    return (target - entry - buy - cost(target, "SELL")) / (entry - stop + buy + cost(stop, "SELL"))


def live_note(row: Mapping[str, Any], quote: Mapping[str, Any] | None) -> str:
    """Where the live price stands against the stored levels: past the stop or target, far from the entry, or near it."""
    last = _num((quote or {}).get("last"))
    if last is None:
        return "no live price"
    if last <= row["stop"]:
        return "at or below the stop: this setup is over"
    if last >= row["target"]:
        return "at or above the target: this move is done"
    gap = round((last / row["entry"] - 1.0) * 100.0, 6)          # so exactly 4.5% is not lost to binary rounding
    return f"{gap:+.1f}% from the entry" + (": too far to chase" if gap >= MOVED_PCT else "")


def moves_speak(now: dt.datetime) -> bool:
    """True from 09:08 to 15:30 IST on an NSE session day. Outside it the provider still compares with an earlier close (seen 23 Dec 2026 at 08:24), so yesterday's move would pass for today's."""
    local = now.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    return dt.time(9, 8) <= local.time() < dt.time(15, 30) and _session_day(local.date())


def _session_day(day: dt.date) -> bool:
    """Whether NSE holds its regular session that day; a year whose holiday list is not loaded counts as no: nothing is flagged on a guess."""
    from nifty_session_calendar import cash_session
    try:
        return cash_session(day)["kind"] == "REGULAR"
    except ValueError:
        return False


def move_note(quote: Mapping[str, Any] | None) -> str:
    """A flag for a stock now MOVED_PCT or more from its last close, else empty. The size of a smaller move is not given: ranked names are under a forward test whose results nobody reads early."""
    change = (quote or {}).get("change_pct")
    if change is None:
        return "no live price"
    return f"{change:+.1f}% from the last close: too far to chase, look for news" if abs(change) >= MOVED_PCT else ""


def expiry_note(today: dt.date) -> str:
    """A line for a NIFTY expiry day or the day before it; also says when the reviewed calendar has run out, so silence never means 'no expiry'."""
    import event_calendar
    if today > event_calendar.LAST_SUPPORTED_DAY:
        return "NIFTY expiry days are not known here: the exchange holiday list for this year is not loaded."
    days = {e.event_at.astimezone(event_calendar.IST).date() for e in event_calendar.nifty_expiry_events()}
    if today in days:
        return "NIFTY expiry today: prices can stick near a heavy strike and then jump in the last hour. Breakouts are less reliable."
    if today + dt.timedelta(days=1) in days:
        return "NIFTY expiry is tomorrow."
    return ""


def lane_paused(lane: str, newest: dt.date, today: dt.date) -> bool:
    """Whether the pause around a monthly expiry explains EVERY session without a list since `newest`: options in the week before it, futures in the five sessions after it.
    One session outside the pause, another list, or a year without a reviewed calendar: no, and the missing list stays a warning."""
    import event_calendar
    import ranked_lists
    if lane not in ("options", "futures") or today > event_calendar.LAST_SUPPORTED_DAY:
        return False
    expiries = [e.event_at.astimezone(event_calendar.IST).date() for e in event_calendar.nifty_expiry_events() if "_MONTHLY_" in e.event_id]
    missing = [d for d in (newest + dt.timedelta(days=i) for i in range(1, (today - newest).days)) if _session_day(d)]
    if lane == "options":
        return bool(missing) and all(any(0 <= (e - d).days < ranked_lists.MIN_EXPIRY_DAYS for e in expiries) for d in missing)
    after = {d for e in expiries for d in [x for x in (e + dt.timedelta(days=i) for i in range(20)) if _session_day(x)][:ranked_lists.OI_DAYS + 1]}
    return bool(missing) and after.issuperset(missing)


def index_note(today: dt.date) -> str:
    """A line for the sessions around an index change: index funds then trade near the close whatever the price is. Empty in a year whose holidays are not loaded (`expiry_note` says so)."""
    first = today.replace(day=1)
    days = [d for d in (first + dt.timedelta(days=i) for i in range(31)) if d.month == today.month and _session_day(d)]
    for (months, last), text in ((NIFTY_CHANGE, "NIFTY indices swap stocks on {:%d %b}: index funds trade the names that join or leave near the close, mostly the session before. Price and volume of those stocks say little."),
                                 (MSCI_CHANGE, "MSCI swaps stocks near the end of this month (its own notice names the day): foreign index funds trade at that close, so prices and volume can jump without news.")):
        if today.month in months and today in days[-last:]:
            return text.format(days[-1])
    return ""

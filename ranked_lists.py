"""Ranked daily lists, one fixed rule per segment, stored each evening before the next session opens (PREREG5_RANKED_LISTS_2026-12-22.md, version prereg5-v1).

UNPROVEN by construction: a list is a hypothesis under a forward test. Nothing here is a signal, an order or advice, and no average result is computed before a registered look (`verdict` refuses).
A change to any constant or rule below is a new VERSION that starts at zero days.
Failure model (written before the code):
- A stock with a short, gapped or jumpy history, or whose bars stand on another price basis than the exchange file (an unhandled bonus or split), is left out and counted; over MAX_LEFT_OUT of them stores nothing.
- Upstox history does not hold the current day in the evening: the day's own price comes from the stored F&O file; a bar already dated that day is replaced by it.
- A missing exchange or index file, too few stocks, or an expiry too near: that lane says why and stores nothing. One lane never costs another; only NIFTY's own bars are shared by all (they give the session dates), and without them the run fails loudly and the next one tries again.
- A late run would know the next session: refused from 09:00 IST of the weekday after the list day.
- Rejected token: raised at once, never retried 200 times. The first stored list of a day is final (insert-only).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence, Set
from typing import Any

import numpy as np
import pandas as pd

import exchange_daily as ed
import index_analytics as ia

log = logging.getLogger("ranked_lists")

VERSION = "prereg5-v1"
QUALITY_VERSION, QUALITY_FROM = "prereg5-quality-v2", dt.date(2027, 1, 1)          # the same rule on the right equity (rules file, 26 Dec 2026); the one list of v1 stays stored and is not continued
INDEX_NAMES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI")
SECTORS = ("Nifty Auto", "Nifty Bank", "Nifty Energy", "Nifty FMCG", "Nifty Healthcare Index", "Nifty IT", "Nifty Media", "Nifty Metal", "Nifty Oil & Gas", "Nifty Pharma", "Nifty Private Bank",
           "Nifty PSU Bank", "Nifty Realty")
TOP, SECTOR_TOP, QUALITY_TOP = 10, 3, 20
YEAR, VOL_DAYS, OI_DAYS, SECTOR_DAYS = 252, 20, 5, 126
MIN_EXPIRY_DAYS, FILING_MONTHS = 7, 18
MIN_STOCKS, MAX_LEFT_OUT, BASIS_GAP, JUMP = 60, 0.10, 0.01, (0.74, 1.35)
HISTORY_DAYS = 400              # calendar days asked for: more than 252 sessions
HELD = {"swing": 10, "futures": 5, "options": 10, "sectors": 21, "quality": 126}
COST_PCT = {"swing": 0.60, "futures": 0.40, "options": 0.0, "sectors": 0.40, "quality": 0.60}
TITLES = {
    "swing": ("Swing: 10 stocks nearest their yearly high", "F&O stocks by last close against the highest close of 252 sessions. Tested over 10 sessions against all ranked stocks."),
    "futures": ("Futures: open interest building up", "Largest 5-session growth in futures open interest: 10 among stocks that rose (long side) and 10 among stocks that fell (short side). Tested over 5 sessions, long minus short. No list in the week after a monthly expiry."),
    "options": ("Options: dear and cheap volatility", "Implied volatility divided by the last 20 days' realised volatility: the 10 dearest and the 10 cheapest. Only described: it asks whether dear volatility really was too high, not whether an option trade pays. No list in the last week before the monthly expiry."),
    "sectors": ("Sectors: 3 strongest NSE sector indices", "126-session return of 13 sector indices, followed over 21 sessions against all 13. Only described: most of them cannot be bought directly."),
    "quality": ("Long term: 20 quality companies", "High return on capital, cash behind the profit and low debt, from the latest annual filing; financial companies are left out. One list a month, held 126 sessions; only described, never called an edge. Counted anew from January 2027: before, the debt of some companies was held against an equity that included other owners' money."),
}
SIDES = {"long": "buy side", "short": "sell side", "rich": "dear", "cheap": "cheap"}
LOOKS, DRAWS, SEED, USABLE = (125, 250), 10_000, 20261222, 0.8
QUALITY_LOOK = 24                # monthly lists
BLOCKS = (21, 63)                # list days, besides twice the holding period
JUDGED = ("swing", "futures")    # the other lanes are described only

FACTS_SQL = "SELECT symbol, detail FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date = %s"
DAY_SQL = "SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain'"
INSERT_SQL = """INSERT INTO quant_app.ranked_lists (lane, version, list_date, members, universe, observed_at)
VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s) ON CONFLICT (lane, version, list_date) DO NOTHING"""
MONTH_SQL = "SELECT count(*) FROM quant_app.ranked_lists WHERE lane = 'quality' AND version = %s AND list_date >= %s"
PAGE_SQL = """SELECT lane, version, list_date, members, jsonb_array_length(universe) AS ranked, count(*) OVER (PARTITION BY lane, version) AS days,
row_number() OVER (PARTITION BY lane, version ORDER BY list_date DESC) AS newest FROM quant_app.ranked_lists WHERE version = ANY(%s)"""


def version_of(lane: str) -> str:
    """The version a lane's lists are stored and counted under."""
    return QUALITY_VERSION if lane == "quality" else VERSION


class NoList(ValueError):
    """Why a lane has no list today: said in the log, nothing stored."""


def _row(symbol: str, side: str, rank: int, score: float, price: float | None = None) -> dict[str, Any]:
    """One list member."""
    return {"symbol": symbol, "side": side, "rank": rank, "score": round(float(score), 6), "price": price}


def _pick(scores: Mapping[str, float], side: str, count: int, *, low: bool = False, prices: Mapping[str, float] | None = None) -> list[dict[str, Any]]:
    """The `count` highest (or lowest) scores, ties in symbol order."""
    order = sorted(scores, key=lambda s: (scores[s] if low else -scores[s], s))[:count]
    return [_row(s, side, i, scores[s], (prices or {}).get(s)) for i, s in enumerate(order, start=1)]


def closes_to(day: dt.date, sessions: Sequence[dt.date], bars: pd.DataFrame, spot: float, before: float) -> pd.Series:
    """The closes of the 251 `sessions` before `day` (NIFTY's own, every one must be there), then the exchange file's own price for `day`. `before` = that file's price one session earlier: the provider's close of that session must agree with it.
    NoList names the check that failed."""
    close = bars["Close"].astype(float).reindex(pd.DatetimeIndex(sessions))
    if not (np.isfinite(close) & (close > 0)).all():
        raise NoList("a session without a usable close")
    if abs(close.iloc[-1] / before - 1.0) > BASIS_GAP + 1e-9:          # so exactly 1% is not lost to binary rounding
        raise NoList("another price basis than the exchange file")
    out = pd.concat([close, pd.Series([spot], index=[pd.Timestamp(day)])])
    if not (out / out.shift()).iloc[1:].between(JUMP[0] - 1e-9, JUMP[1] + 1e-9).all():
        raise NoList("a one-day jump")
    return out


def checked(day: dt.date, sessions: Sequence[dt.date], chain: Mapping[str, Mapping[str, Any]], previous: Mapping[str, Mapping[str, Any]], bars: Mapping[str, pd.DataFrame]) -> dict[str, pd.Series]:
    """{stock: its 252 closes} for every F&O stock with bars. NoList when more than MAX_LEFT_OUT fail a check or fewer than MIN_STOCKS remain."""
    if len(sessions) < YEAR - 1:
        raise NoList("the index history is too short")
    good, bad = {}, {}
    names = [s for s in sorted(chain) if s not in INDEX_NAMES]
    for s in names:
        spot, before = chain[s].get("spot"), previous.get(s, {}).get("spot")
        try:
            if s not in bars or not spot or not before:
                raise NoList("no bars or no exchange price")
            good[s] = closes_to(day, sessions[-(YEAR - 1):], bars[s], float(spot), float(before))
        except NoList as exc:
            bad[s] = str(exc)
    if bad:
        log.info("left out: %s", bad)
    if len(good) < MIN_STOCKS or len(bad) > MAX_LEFT_OUT * len(names):
        raise NoList(f"{len(bad)} of {len(names)} stocks failed the data checks")
    return good


def swing(closes: Mapping[str, pd.Series]) -> list[dict[str, Any]]:
    """Nearest to the highest close of the year."""
    return _pick({s: float(c.iloc[-1] / c.max()) for s, c in closes.items()}, "long", TOP, prices={s: float(c.iloc[-1]) for s, c in closes.items()})


def futures(closes: Mapping[str, pd.Series], chain: Mapping[str, Mapping[str, Any]], earlier: Mapping[str, Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(members, stocks ranked): largest growth in open interest among the risers (long) and among the fallers (short) of the last OI_DAYS sessions.
    NoList when a monthly expiry fell inside those sessions: open interest then moves for calendar reasons."""
    expiries = [{day[s].get("future_expiry") for s in closes if s in day} for day in (chain, earlier)]
    if expiries[0] != expiries[1]:
        raise NoList("a monthly expiry fell inside the window")
    sides: dict[str, dict[str, float]] = {"long": {}, "short": {}}
    for s, c in closes.items():
        now, then = chain[s].get("future_oi"), earlier.get(s, {}).get("future_oi")
        move = float(c.iloc[-1] / c.iloc[-1 - OI_DAYS] - 1.0)
        if now and then and move != 0:
            sides["long" if move > 0 else "short"][s] = float(now) / float(then) - 1.0
    if min(len(v) for v in sides.values()) < TOP:
        raise NoList(f"only {len(sides['long'])} risers and {len(sides['short'])} fallers")
    if sum(map(len, sides.values())) < MIN_STOCKS:
        raise NoList(f"only {sum(map(len, sides.values()))} stocks with open interest on both days")
    prices = {s: float(c.iloc[-1]) for s, c in closes.items()}
    return [r for side, scores in sides.items() for r in _pick(scores, side, TOP, prices=prices)], sorted([*sides["long"], *sides["short"]])


def realised_vol(closes: pd.Series, days: int = VOL_DAYS) -> float:
    """Yearly volatility in % of the last `days` daily log returns."""
    return float(np.log(closes).diff().iloc[-days:].std(ddof=1) * math.sqrt(252) * 100.0)


def options(day: dt.date, closes: Mapping[str, pd.Series], chain: Mapping[str, Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(members, stocks ranked): implied over realised volatility, richest and cheapest. `iv` is kept with each member: the result needs it.
    A stock whose expiry is too near failed a data check: it counts with those already missing from `closes`."""
    scores: dict[str, float] = {}
    names = [s for s in chain if s not in INDEX_NAMES]
    near = [s for s in closes if (e := chain[s].get("option_expiry")) and (dt.date.fromisoformat(e) - day).days < MIN_EXPIRY_DAYS]
    if len(names) - len(closes) + len(near) > MAX_LEFT_OUT * len(names):
        raise NoList(f"{len(names) - len(closes)} of {len(names)} stocks failed the data checks and {len(near)} expire in under {MIN_EXPIRY_DAYS} days")
    for s, c in closes.items():
        iv, vol = chain[s].get("atm_iv"), realised_vol(c)
        if iv and chain[s].get("option_expiry") and vol > 0 and s not in near:
            scores[s] = float(iv) / vol
    if len(scores) < MIN_STOCKS:
        raise NoList(f"only {len(scores)} stocks with an implied and a realised volatility")
    prices = {s: float(closes[s].iloc[-1]) for s in scores}
    rows = _pick(scores, "rich", TOP, prices=prices) + _pick(scores, "cheap", TOP, low=True, prices=prices)
    return [{**r, "iv": float(chain[r["symbol"]]["atm_iv"])} for r in rows], sorted(scores)


def sector_closes(raw: bytes, day: dt.date) -> dict[str, float]:
    """Close of each of the 13 indices from NSE's daily index file; every one must be there, dated `day`."""
    found = {r["key"]: r["close"] for r in ia.parse_close_csv(raw.decode("utf-8-sig", errors="replace")) if r["date"] == day and r["close"] > 0}
    missing = [n for n in SECTORS if ia.key(n) not in found]
    if missing:
        raise NoList(f"index file of {day} lacks {missing}")
    return {n: found[ia.key(n)] for n in SECTORS}


def sectors(now: Mapping[str, float], then: Mapping[str, float]) -> list[dict[str, Any]]:
    """Strongest sector indices over SECTOR_DAYS sessions."""
    return _pick({n: now[n] / then[n] - 1.0 for n in SECTORS}, "long", SECTOR_TOP, prices=now)


def quality(day: dt.date, table: pd.DataFrame, financial: Set[str] = frozenset()) -> tuple[list[dict[str, Any]], list[str]]:
    """(members, stocks ranked): mean percentile rank of return on capital, cash behind the profit, and low debt. `financial` companies are left out: these ratios do not describe a bank."""
    columns = ["roce", "cash_conversion_cfo_to_profit", "debt_to_equity"]
    if table.empty or any(c not in table for c in columns):
        raise NoList("no filings with the three ratios")
    table = table[~table.index.isin(financial)]
    recent = table[pd.to_datetime(table["fy_end"]) >= pd.Timestamp(day) - pd.DateOffset(months=FILING_MONTHS)]
    values = recent[columns].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if len(values) < MIN_STOCKS:
        raise NoList(f"only {len(values)} companies with a recent filing and all three ratios")
    ranks = pd.concat([values["roce"].rank(pct=True), values["cash_conversion_cfo_to_profit"].rank(pct=True), (-values["debt_to_equity"]).rank(pct=True)], axis=1).mean(axis=1)
    return _pick({str(s): float(v) for s, v in ranks.items()}, "long", QUALITY_TOP), sorted(map(str, values.index))


def in_time(day: dt.date, now: dt.datetime) -> bool:
    """True until 09:00 IST of the weekday after `day` (a holiday there only makes this stricter)."""
    after = day + dt.timedelta(days=1)
    while after.weekday() >= 5:
        after += dt.timedelta(days=1)
    return now.astimezone(ed.IST) < dt.datetime.combine(after, dt.time(9, 0), tzinfo=ed.IST)


# ---------------------------------------------------------------- result of a list day, and the registered look

def day_result(lane: str, day: dt.date, members: Sequence[Mapping[str, Any]], universe: Sequence[str], bars: Mapping[str, pd.DataFrame], sessions: Sequence[dt.date]) -> float | None:
    """One list day's result in % (volatility points for options) BEFORE cost: next session's open to the close of the last held session. None while it is not finished or when under 80% of a side can be priced.
    `sessions` = the market's own session dates (NIFTY's): every name enters and leaves on the same two days, and a name without a bar there has no price."""
    held = pd.DatetimeIndex([d for d in sessions if d > day][:HELD[lane]])
    if len(held) < HELD[lane]:
        return None

    def outcome(row: Mapping[str, Any]) -> float | None:
        """One name's return, or implied minus later realised volatility."""
        frame = bars.get(row["symbol"])
        if frame is None:
            return None
        if lane == "options":
            closes = frame["Close"].astype(float).reindex(held.insert(0, pd.Timestamp(day)))
            return row["iv"] - realised_vol(closes, len(held)) if (closes > 0).all() else None
        first, last = float(frame["Open"].get(held[0], math.nan)), float(frame["Close"].get(held[-1], math.nan))
        return (last / first - 1.0) * 100.0 if first > 0 and last > 0 else None

    def side(rows: Sequence[Mapping[str, Any]]) -> float | None:
        """Equal-weight mean of a side, None when too few of it can be priced."""
        found = [v for v in map(outcome, rows) if v is not None and math.isfinite(v)]
        return float(np.mean(found)) if rows and len(found) >= USABLE * len(rows) else None

    plus = side([r for r in members if r["side"] in ("long", "rich")])
    minus = side([r for r in members if r["side"] in ("short", "cheap")]) if lane in ("futures", "options") else side([{"symbol": s} for s in universe])
    return None if plus is None or minus is None else plus - minus


def interval(x: np.ndarray, blocks: Sequence[int], seed: int) -> tuple[float, float]:
    """Circular block bootstrap of the mean of `x`: the lowest 0.5% point and the highest 99.5% point over all block lengths."""
    ends = []
    for block in blocks:
        starts = np.random.default_rng(seed).integers(0, len(x), size=(DRAWS, math.ceil(len(x) / block)))
        ends.append(np.percentile([x[(s[:, None] + np.arange(block)).ravel()[:len(x)] % len(x)].mean() for s in starts], [0.5, 99.5]))
    return float(min(e[0] for e in ends)), float(max(e[1] for e in ends))


def verdict(lane: str, results: Sequence[float]) -> dict[str, Any]:
    """The registered look on finished list days, oldest first. The interval is the widest of three block lengths. Lanes outside JUDGED are described, never judged. Before its first look a lane gives only a count: no average, so nobody can peek. Quality has one look, at 24 monthly lists, and only the mean of those."""
    look = max((n for n in LOOKS if len(results) >= n), default=None)
    if lane == "quality":
        look = QUALITY_LOOK if len(results) >= QUALITY_LOOK else None
    if look is None:
        return {"status": "COUNTING", "days": len(results), "needed": QUALITY_LOOK if lane == "quality" else LOOKS[0]}
    x = np.asarray(results[:look], dtype=float)
    net = x - COST_PCT[lane]
    if lane == "quality":          # lists that overlap for six months: an interval would claim more than they hold
        return {"status": "DESCRIBED", "days": look, "mean": float(net.mean())}
    (low, high), mean = interval(net, (2 * HELD[lane], *BLOCKS), SEED), float(net.mean())
    status = "DESCRIBED" if lane not in JUDGED else "EDGE" if low > 0 and mean - COST_PCT[lane] > 0 else "REVERSED" if high < 0 else "NOT SHOWN"
    return {"status": status, "days": look, "mean": mean, "low": low, "high": high}


# ---------------------------------------------------------------- the evening run

def _facts(repo: Any, day: dt.date) -> dict[str, dict[str, Any]]:
    """{underlying: stored F&O figures} of one day; NoList when that day is not stored."""
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(FACTS_SQL, (day,))
        found = {s: d for s, d in cur.fetchall()}
    if not found:
        raise NoList(f"no F&O figures stored for {day}")
    return found


def _bars(keys: Mapping[str, str], load: Callable[[str], pd.DataFrame], pause: float) -> dict[str, pd.DataFrame]:
    """Daily bars per stock; a stock that cannot be read is left out (and then counted by `checked`). A rejected token is raised."""
    out = {}
    for symbol, key in sorted(keys.items()):
        try:
            out[symbol] = load(key)
        except PermissionError:
            raise
        except Exception as exc:
            log.warning("%s: bars not read (%s)", symbol, type(exc).__name__)
        time.sleep(pause)
    return out


def index_url(day: dt.date) -> str:
    """NSE's all-indices closing file."""
    return f"{ed.ARCHIVE}content/indices/ind_close_all_{day:%d%m%Y}.csv"


def _sector_file(get: ed.Get, day: dt.date) -> dict[str, float]:
    """The 13 closes of one day."""
    code, body = get(index_url(day))
    if code != 200:
        raise NoList(f"index file of {day} not available ({code})")
    return sector_closes(body, day)


def build(repo: Any, *, load: Callable[[str], pd.DataFrame], get: ed.Get, members: Mapping[str, Mapping[str, str]], filings: Callable[[], pd.DataFrame], now: dt.datetime, pause: float = 0.25) -> dict[str, Any]:
    """Make and store every lane's list for the newest stored day. {"day", "stored": {lane: new or not}, "no_list": {lane: reason}}."""
    started = time.monotonic()
    with repo.connect() as conn, conn.cursor() as cur:
        cur.execute(DAY_SQL)
        day = cur.fetchone()[0]
        if day is None:
            raise NoList("no F&O figures are stored")
        cur.execute(MONTH_SQL, (QUALITY_VERSION, day.replace(day=1)))
        quality_done = cur.fetchone()[0] > 0
    if not in_time(day, now):
        raise NoList(f"too late for {day}: the next session may have begun")
    sessions = [d.date() for d in load("NSE_INDEX|Nifty 50").index if d.date() < day] + [day]
    if len(sessions) < YEAR:
        raise NoList(f"NIFTY's own history holds {len(sessions)} sessions, {YEAR} needed: the source is broken")
    lists: dict[str, tuple[list, list]] = {}
    why: dict[str, str] = {}

    def attempt(lane: str, make: Callable[[], tuple[list, list]]) -> None:
        """Keep the lane's list or the reason there is none."""
        try:
            lists[lane] = make()
        except NoList as exc:
            why[lane] = str(exc)

    try:
        chain = {s: d for s, d in _facts(repo, day).items() if s in members}          # the registered universe: a stock outside the NIFTY 500 list is no failure
        previous = _facts(repo, sessions[-2])
        closes = checked(day, sessions[:-1], chain, previous, _bars({s: "NSE_EQ|" + members[s]["isin"] for s in chain}, load, pause))
    except NoList as exc:
        why |= dict.fromkeys(("swing", "futures", "options"), str(exc))
    else:
        attempt("swing", lambda: (swing(closes), sorted(closes)))
        attempt("futures", lambda: futures(closes, chain, _facts(repo, sessions[-1 - OI_DAYS])))
        attempt("options", lambda: options(day, closes, chain))
    attempt("sectors", lambda: (sectors(_sector_file(get, day), _sector_file(get, sessions[-1 - SECTOR_DAYS])), list(SECTORS)))
    if day < QUALITY_FROM:
        why["quality"] = f"its new count begins on {QUALITY_FROM}"
    elif quality_done:
        why["quality"] = "this month's list is stored"
    else:
        attempt("quality", lambda: quality(day, filings(), {s for s, m in members.items() if m["industry"] == "Financial Services"}))
    now += dt.timedelta(seconds=time.monotonic() - started)          # reading the prices takes minutes: the cutoff holds when the lists are written, not when the run began
    if not in_time(day, now):
        raise NoList(f"too late for {day}: the prices took until {now.astimezone(ed.IST):%H:%M}")
    stored = {}
    with repo.connect() as conn:
        with conn.cursor() as cur:
            for lane, (rows, universe) in lists.items():
                cur.execute(INSERT_SQL, (lane, version_of(lane), day, json.dumps(rows), json.dumps(universe), now))
                stored[lane] = cur.rowcount > 0
        conn.commit()
    return {"day": day.isoformat(), "stored": stored, "no_list": why}


def table(members: Sequence[Mapping[str, Any]], notes: Mapping[str, Mapping[str, str]] | None = None) -> pd.DataFrame:
    """A list as shown: side, rank, name, that name's `notes` (column -> text) beside it, score, price that day. Notes never remove or reorder a name."""
    return pd.DataFrame([{"side": SIDES[r["side"]], "rank": r["rank"], "name": r["symbol"], **(notes or {}).get(r["symbol"], {}), "score": round(r["score"], 3), "price that day": r["price"]} for r in members])


def read_page(repo: Any) -> dict[str, dict[str, Any]]:
    """{lane: its newest list, that list's day, stocks ranked, list days stored} for the page (the quality lane's old version only until its new one has a list), in one READ ONLY transaction after the repository's role and schema checks."""
    repo.ensure_schema()
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        cur = conn.execute("SELECT * FROM (" + PAGE_SQL + ") q WHERE newest = 1", ([VERSION, QUALITY_VERSION],))
        names = [d[0] for d in cur.description]
        return {r["lane"]: r for r in sorted((dict(zip(names, row)) for row in cur.fetchall()), key=lambda r: r["version"] == version_of(r["lane"]))}          # a lane's own version last: it wins


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: a real run needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN; `--dry-run` only checks that NSE's index files still hold the 13 sectors. Exit 1 when the run failed; having no list to make yet is not a failure."""
    import exchange_probe as ep
    import nse_fundamental_load as nfl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    url, token = os.environ.get("DATABASE_URL", ""), os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")
    if not args.dry_run and not (url and token):
        log.error("a real run needs DATABASE_URL and UPSTOX_ANALYTICS_TOKEN")
        return 2
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(ed.IST).date()
    try:
        if args.dry_run:
            return _dry_run(nfl.make_get(ep.make_opener()), today)
        import fundamental_load as fl
        import fundamentals_view as fv
        import momentum_paper as paper
        import nse_industry
        import share_codes
        repo = fl.Db(url)

        reader: list[ed.Get] = []

        def get(url: str) -> tuple[int, bytes]:
            """NSE's file, the reader opened at the first call: a refusal by NSE costs the sectors lane only."""
            try:
                if not reader:
                    reader.append(nfl.make_get(ep.make_opener()))
                return reader[0](url)
            except nfl.NseBlocked as exc:
                raise NoList(f"NSE refused: {exc}") from exc

        def filings() -> pd.DataFrame:
            """Ratios of the latest filed year."""
            with repo.connect() as conn:
                cur = conn.execute(fv.FILINGS_SQL)
                names = [d[0] for d in cur.description]
                return fv.ratio_table([dict(zip(names, r)) for r in cur.fetchall()], "consolidated", as_of=now)[0]
        members = share_codes.current(nse_industry.members(), share_codes.read(repo, today))
        now = dt.datetime.now(dt.timezone.utc)          # again: the cutoff and the stored time include that read
        out = build(repo, load=paper.upstox_loader(token, today=today, days=HISTORY_DAYS), get=get, members=members, filings=filings, now=now)
    except NoList as exc:          # the first evening run can come before NSE posts the F&O file: the second one makes the lists
        log.warning("no lists this run: %s", exc)
        return 0
    except (nfl.NseBlocked, PermissionError) as exc:
        log.error("%s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


def _dry_run(get: ed.Get, today: dt.date) -> int:
    """The newest index file of the last week and one half a year older: both must hold every sector."""
    for start in (today, today - dt.timedelta(days=183)):
        for back in range(8):
            day = start - dt.timedelta(days=back)
            try:
                found = _sector_file(get, day)
            except NoList as exc:
                log.info("%s", exc)
                continue
            print(json.dumps({"index_file": day.isoformat(), "sectors": len(found)}))
            break
        else:
            log.error("no usable index file in the week before %s", start)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

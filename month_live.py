"""PREREG15: the two plain monthly lists, made on the last session of each month and stored once. Rules fixed in PREREG15_MONTH_LISTS_2026-12-25.md.

Reads the exchange's public files (GET) and the stored yearly accounts; writes one row a list into quant_app.ranked_lists (insert-only). No order, no advice, no result: the results are worked out only at the registered looks.
Failure model (written before the code):
- A list written after the next session began would know its prices: refused from 09:00 of the next weekday (`ranked_lists.in_time`), looked at when it is written.
- The month's last session must be known from the calendar, not from what the files hold: a missing file would make an earlier day look like the last one.
- Files kept from an earlier run could be half a quarter: nothing is kept, each run reads its year and a half anew (about 1,100 small files, 20 minutes).
- A run that broke off in the evening must be repeated: started after each run of the exchange files' job (evening, night, morning); only the morning one, the last chance, reports a missing file as a failure.
- Accounts published later must not count: only what was public at the time of the run.
- The months kept aside must not be looked at early or twice in other ways: the first look refuses before LOOK_FROM, on any other number of months, and has no choices.
- Few known accounts would make "cheap" mean "has accounts here": what is not stored is read from the exchange, and under MIN_KNOWN of the stocks there is no second list.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import logging
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import exchange_daily as ed
import fundamentals_view as fv
import month_model as mm
import nse_fundamental_load as nse
import nse_quarterly_load as nq
import ranked_lists as rl
import results_hold as rh
from swing_setups import closed_day

log = logging.getLogger("month_live")

LANE, VERSIONS = "models", {"sum13": "prereg15-sum13", "sum14": "prereg15-sum14"}
BACK_DAYS, MIN_KNOWN = 560, 0.70
ASIDE, RANKED, MONTHS, LOOK_FROM = (dt.date(2024, 1, 1), dt.date(2027, 1, 8)), ("2025-02-01", "2026-11-30"), 22, dt.date(2027, 1, 2)          # prices read, rankings judged, how many, not before
COST = {"large": 0.0025, "others": 0.0050}          # a side
BEFORE_SQL = "SELECT list_date, members FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date DESC LIMIT 1"


def next_session(day: dt.date) -> dt.date:
    """The next day on which the exchange opens."""
    day += dt.timedelta(days=1)
    while day.weekday() > 4 or closed_day(day):
        day += dt.timedelta(days=1)
    return day


def window(day: dt.date) -> dt.date:
    """The first day of the files and ex-dates a run reads."""
    return pd.Period(day - dt.timedelta(days=BACK_DAYS), "Q").start_time.date()


def read_prices(get: rh.Get, folder: Path, day: dt.date) -> tuple[Any, ...]:
    """`month_model.ready` for the year and a half up to `day`, which is its last ranking day."""
    first = window(day)
    if mm.day_rows(get, day) is None:
        raise rl.NoList(f"the exchange's file of {day} is not there yet")
    mm.collect(get, folder, first, day)
    return mm.ready(get, folder, (first, day), pd.Timestamp(day))


def stored(repo: Any, day: dt.date) -> bool:
    """Whether both lists of `day` are there."""
    with repo.connect() as conn:
        return all((row := conn.execute(BEFORE_SQL, (LANE, version)).fetchone()) and row[0] >= day for version in VERSIONS.values())


def newest_year(body: bytes) -> list[nq.Filing]:
    """The company's newest yearly filing, the group's when it has one for that year. (The weekly load takes the basis of the newest quarter: a new group without a yearly file would have none here.)"""
    years = [f for f in nq._listed(body) if f.end.month == 3]
    last = [f for f in years if f.end == max(y.end for y in years)]
    basis = "consolidated" if any(f.basis == "consolidated" for f in last) else "standalone"
    return nq._newest([f for f in last if f.basis == basis], nq.RESULTS_SINCE)


YEARLY = dataclasses.replace(nq.KINDS["annual"], listed=newest_year, own=None)


def accounts(repo: Any, get: rh.Get, symbols: set[str], now: dt.datetime) -> list[dict[str, Any]]:
    """The yearly filings of these stocks: the stored ones and, for stocks without any, the exchange's own files, read now and not stored (the stored set feeds other counted lists)."""
    with repo.connect() as conn:
        cur = conn.execute(fv.FILINGS_SQL)
        names = [d[0] for d in cur.description]
        rows = [r for row in cur.fetchall() if (r := dict(zip(names, row)))["symbol"] in symbols]
    missing = sorted(symbols - {r["symbol"] for r in rows if r["statement"] == "profit-loss"})
    unread = []
    for symbol in missing:
        try:
            found, _ = nq.load_company(YEARLY, symbol, get, {}, now)
        except nse.NseBlocked:
            raise
        except Exception as exc:          # noqa: BLE001 - one company must not cost the others
            log.warning("%s: accounts not read (%s)", symbol, type(exc).__name__)
            unread.append(symbol)
            continue
        rows += [{**r, "lines": json.loads(r["lines"])} for r in found]
    log.info("accounts of %s stocks stored, %s looked for at the exchange, %s of them not read", len(symbols) - len(missing), len(missing), len(unread))
    return rows


def cheap(repo: Any, get: rh.Get, close: Mapping[str, float], actions: Mapping[str, Sequence[Mapping[str, Any]]], now: dt.datetime) -> pd.Series:
    """{symbol: yearly profit per share for 100 rupees of price}, only accounts public at `now`, on today's shares (`actions`: {symbol: the exchange's ex-dates})."""
    today = now.astimezone(ed.IST).date()
    filed = [r for r in accounts(repo, get, set(close), now) if r["period_end"] >= window(today) - dt.timedelta(days=1)]          # an older year may have had a bonus since then that `actions` does not reach
    ex_dates = [{"symbol": s, **r} for s in close for r in actions.get(s, ())]
    group, own = (fv.ratio_table(filed, basis, dict(close), as_of=now, ex_dates=ex_dates, until=today)[0] for basis in ("consolidated", "standalone"))
    found = {s: float(y) for table in (own, group) if "earnings_yield" in table for s, y in table["earnings_yield"].dropna().items()}          # the group last: it wins
    return pd.Series(found, dtype=float)


def sums(step: pd.DataFrame, t: Mapping[str, pd.DataFrame], inside: pd.DataFrame, value: pd.Series) -> dict[str, pd.Series]:
    """{list: the score of each of the month's stocks}; `value`: `cheap` by company. Too few known accounts leave the second list out."""
    day = inside.index[-1]
    marks = mm.signals(step, t["value"], t["share"], inside)
    plain = sum(sign * marks[name].loc[day] for name, sign in mm.SIGNS.items()).where(inside.loc[day]).dropna()
    known = value.reindex(plain.index)
    log.info("%s stocks, accounts known for %s", len(plain), known.notna().sum())
    out = {"sum13": plain}
    if known.notna().mean() >= MIN_KNOWN:
        out["sum14"] = plain + mm.ranked(known.to_frame().T).iloc[0]
    return out


def members(score: pd.Series, before: pd.Index, symbols: Mapping[str, str], large: set[str]) -> list[dict[str, Any]]:
    """The 50 stocks as stored: symbol, the company's own code, place, score, whether it is one of the 100 most traded."""
    place = score.rank(ascending=False, method="first")
    return [{"symbol": symbols[c], "company": c, "rank": int(place[c]), "score": round(float(score[c]), 6), "large": c in large} for c in sorted(mm.choose(score, before), key=place.get)]


def run(repo: Any, get: rh.Get, folder: Path, day: dt.date, now: dt.datetime, clock: Any, dry: bool = False) -> dict[str, Any]:
    """Make the lists of `day` and store those not stored yet. `dry`: counts only, nothing stored."""
    companies, t, step, inside, actions = read_prices(get, folder, day)
    symbols = {name: symbol for symbol, name in companies.by_symbol.items()}
    close = t["close"].iloc[-1]
    month = {symbols[c]: c for c in inside.columns[inside.iloc[-1]]}
    value = cheap(repo, get, {s: float(close[c]) for s, c in month.items()}, {s: actions.get(c, ()) for s, c in month.items()}, now)
    value.index = [month[s] for s in value.index]
    scores = sums(step, t, inside, value)
    usual = t["value"].fillna(0.0).rolling(mm.HALF_YEAR, min_periods=mm.HALF_YEAR).median().iloc[-1]
    large = set(usual[scores["sum13"].index].nlargest(mm.LARGE).index)
    out: dict[str, Any] = {"day": day.isoformat(), "stocks": len(scores["sum13"]), "accounts": int(value.notna().sum()), "shares_known": int((t["shares"].iloc[-1] > 0).sum()), "lists": {}}
    for name, score in scores.items():
        with repo.connect() as conn, conn.cursor() as cur:
            cur.execute(BEFORE_SQL, (LANE, VERSIONS[name]))
            row = cur.fetchone()
            if row and row[0] >= day:
                out["lists"][name] = "stored already"
                continue
            rows = members(score, pd.Index([m["company"] for m in row[1]] if row else []), symbols, large)
            kept = len({m["company"] for m in rows} & {m["company"] for m in (row[1] if row else [])})
            if not dry:
                if not rl.in_time(day, written := clock()):
                    raise rl.NoList(f"too late for {day}: the next session may have begun")
                cur.execute(rl.INSERT_SQL, (LANE, VERSIONS[name], day, json.dumps(rows), json.dumps(sorted(symbols[c] for c in score.index)), written))
                conn.commit()
            out["lists"][name] = {"stocks": len(rows), "kept": kept, "large": sum(m["large"] for m in rows)}
    return out


def lead(hold: pd.DataFrame, after: pd.DataFrame, inside: pd.DataFrame, large: pd.DataFrame) -> pd.DataFrame:
    """By month, as fractions: what the held stocks made, the average stock, the share traded, and its cost at COST for the 100 most traded stocks of the month and for all others. The first purchase and the last sale are in it."""
    weight = hold.div(hold.sum(axis=1), axis=0)
    mine = (weight * after.where(hold)).sum(axis=1)
    grown = (weight * (1.0 + after.where(hold, 0.0))).div(1.0 + mine, axis=0)
    moved = (weight - grown.shift().fillna(0.0)).abs()
    moved.iloc[-1] += grown.iloc[-1]
    return pd.DataFrame({"mine": mine, "average": after.where(inside).mean(axis=1), "traded": moved.sum(axis=1), "cost": (moved * np.where(large, COST["large"], COST["others"])).sum(axis=1)})


def after_the_open(hold: pd.DataFrame, t: Mapping[str, pd.DataFrame], large: pd.DataFrame) -> dict[str, Any]:
    """What waiting would have changed: on the day after each ranking, the day's average price (rupees by shares traded) against the open, in %, for the stocks bought and those sold. Bought below 0 or sold above 0: the open was the worse moment."""
    step = (t["value"] / t["shares"].where(t["shares"] > 0) / t["open"] - 1.0) * 100.0
    sessions, before = t["open"].index, hold.shift().eq(True)
    then = pd.DataFrame(step.to_numpy()[sessions.get_indexer(hold.index) + 1], index=hold.index, columns=hold.columns)
    out = {}
    for name, traded in (("bought", hold & ~before), ("sold", before & ~hold)):
        for size, group in (("large", large), ("others", ~large)):
            known = then.where(traded & group).stack().dropna()
            out[f"{name}_{size}"] = {"trades": len(known), "mean": float(known.mean()), "middle": float(known.median())} if len(known) else {"trades": 0}
    return out


def first_look(step: pd.DataFrame, t: Mapping[str, pd.DataFrame], inside: pd.DataFrame) -> dict[str, Any]:
    """PREREG15's first look at `sum13` on the rankings kept aside: closed at 0 or below after cost, otherwise it goes on. Nothing is shown by it either way."""
    marks, after = mm.signals(step, t["value"], t["share"], inside), mm.month_returns(step, t["open"], t["close"], inside)
    days = after.loc[slice(*RANKED)].index
    if len(days) != MONTHS:
        raise RuntimeError(f"{len(days)} months to judge, not {MONTHS}")
    score = sum(sign * marks[name] for name, sign in mm.SIGNS.items()).where(inside).loc[days]
    hold, usual = mm.held(score), t["value"].fillna(0.0).rolling(mm.HALF_YEAR, min_periods=mm.HALF_YEAR).median().loc[days]
    large = usual.where(inside.loc[days]).rank(axis=1, ascending=False, method="first") <= mm.LARGE
    months = lead(hold, after.loc[days], inside.loc[days], large)
    net = (months["mine"] - months["average"] - months["cost"]) * 100.0
    worst = months["average"].nsmallest(mm.WORST)
    return {"version": VERSIONS["sum13"], "ranked": f"{days[0].date()} to {days[-1].date()}", "months": len(net), "after_cost": float(net.mean()), "status": "GOES ON" if net.mean() > 0 else "CLOSED",
            "described": {**mm.big_and_small(hold, after.loc[days], inside.loc[days], t["value"]), "traded": float(months["traded"].mean()), "after_the_open": after_the_open(hold, t, large), "worst_months": [[str(d.date()), round(float(x) * 100.0, 2), round(float(net[d]), 2)] for d, x in worst.items()]}}


def main(argv: list[str] | None = None) -> int:
    """CLI. Needs DATABASE_URL. On any day but a month's last session it says so and ends well; `--dry-run` takes the newest finished session and stores nothing."""
    import exchange_probe as ep
    import fundamental_load as fl
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--dry-run", action="store_true")
    which.add_argument("--first-look", action="store_true", help="the registered first look at sum13: once, in January 2027")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.first_look:
        if dt.datetime.now(ed.IST).date() < LOOK_FROM:
            log.error("the first look is not before %s", LOOK_FROM)
            return 2
        try:
            with tempfile.TemporaryDirectory() as folder:
                get = nse.make_get(ep.make_opener())
                mm.collect(get, Path(folder), *ASIDE)
                _, t, step, inside, _ = mm.ready(get, Path(folder), ASIDE)
                print(json.dumps(first_look(step, t, inside), sort_keys=True))
        except (RuntimeError, nse.NseBlocked, ed.FactError) as exc:
            log.error("broke off: %s", exc)
            return 1
        return 0
    if not (url := os.environ.get("DATABASE_URL", "")):
        log.error("DATABASE_URL is required")
        return 2
    def clock() -> dt.datetime:
        """Now."""
        return dt.datetime.now(dt.UTC)
    now = clock()
    local = now.astimezone(ed.IST)
    day = local.date() if local.time() >= dt.time(18) else local.date() - dt.timedelta(days=1)          # the files come in the evening
    while day.weekday() > 4 or closed_day(day):
        day -= dt.timedelta(days=1)
    if not args.dry_run and next_session(day).month == day.month:
        log.info("%s is not the last session of its month: no list", day)
        return 0
    try:
        repo = fl.Db(url)
        if not args.dry_run and stored(repo, day):
            log.info("both lists of %s are stored", day)
            return 0
        with tempfile.TemporaryDirectory() as folder:
            print(json.dumps(run(repo, nse.make_get(ep.make_opener()), Path(folder), day, now, clock, args.dry_run), sort_keys=True))
    except rl.NoList as exc:
        log.warning("no list this run: %s", exc)
        return 0 if local.date() == day else 1          # in the evening a later run may still make it
    except (RuntimeError, nse.NseBlocked, ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

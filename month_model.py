"""PREREG12: one trained model that ranks stocks once a month and holds the best 50, 2016 to February 2025. Rules fixed in PREREG12_MONTH_MODEL_2026-12-25.md.

`--collect`: the exchange's old daily files into small quarter files (what is there already is not asked for again). `--check`: what the data is like, never a result. `--study`: the registered look, once.
Research only: reads the exchange's public files and lists (GET), no database, prints counts, means and intervals, never a price.
Failure model (written before the code):
- Today's names would flatter the result: the 500 stocks of a month come from that month's own trading.
- The model must not learn from a month that is not over: it learns only from months whose sale lies on or before the day of the ranking; a test changes the future and wants the same ranking.
- A stock ranked at a close cannot be bought at that close: in and out at the first open of a month.
- Trading eats the result: the cost is charged on what is really bought and sold, the drift of the weights included; the average stock it is measured against pays nothing.
- A stock that stops trading keeps its last price and stays in the result; how many there were is counted.
- Two companies that used one symbol one after the other must not melt into one: the share code decides; `--check` names these symbols.
- A quarter that broke off must not pass for a whole one: its file is written under another name first.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import ex_date_adjuster as adj
import nse_fundamental_load as nse
import ranked_lists as rl
import results_hold as rh

log = logging.getLogger("month_model")

PRICES = (dt.date(2011, 9, 12), dt.date(2025, 3, 7))         # from about here on the files name each share code
FIRST, LAST, HALF = pd.Timestamp("2015-12-01"), pd.Timestamp("2025-01-31"), pd.Timestamp("2020-07-01")     # days of the ranking; the month after is the one held
MANY, LEAST_VALUE, BEST, KEEP = 500, 1e7, 50, 100
YEAR, HALF_YEAR, MONTH, QUARTER, TRADED, AWAY = 252, 126, 21, 63, 240, 60
PENALTY, SIDE_COST, LEARN = 0.02, 0.0025, 36
MONTHS, BLOCKS, SEED, POINTS = 110, (3, 6, 12), 20261227, (2.5, 97.5)
LARGE, WORST = 100, 3
# Ex-dates the exchange's list lacks. Words that cannot be read as a ratio, on purpose: the step to that open then counts as the average stock's (`month_returns`).
MISSING = ({"isin": "INE484C01014", "symbol": "TIDEWATER", "exDate": "16-Mar-2016", "subject": "Bonus or split not on the list: the price fell to a quarter, 20% is the most a day allows"},)
BUSY = 3.0                                                    # times the usual traded value
DELIVERY, MOST_WITHOUT = "https://archives.nseindia.com/archives/equities/mto/MTO_{day}.DAT", 5          # days of a quarter that may lack it
SIGNS = {"strength_year": 1, "strength_half": 1, "last_month": -1, "near_high": 1, "swings": -1, "biggest_day": -1, "hard_to_trade": 1, "size": -1,
         "busier": 1, "steady": 1, "busy_days": 1, "delivered": 1, "delivered_more": 1}          # what is published about each; used only for the plain version
Frame = pd.DataFrame


# ---------------------------------------------------------------- the files
def delivered(get: rh.Get, day: dt.date) -> dict[str, float]:
    """{symbol: share of the traded stock that was delivered}, series EQ. Empty when two tries bring no such file; the exchange sometimes sends a web page with status 200 in its place."""
    for _ in range(2):
        code, body = get(DELIVERY.format(day=f"{day:%d%m%Y}"))
        rows = [[x.strip() for x in line.split(",")] for line in body.decode("utf-8", "replace").splitlines()] if code == 200 else []
        found = {r[2]: float(r[5]) / float(r[4]) for r in rows if len(r) == 7 and r[0] == "20" and r[3] == "EQ" and r[4].isdigit() and r[5].isdigit() and int(r[4]) > 0}
        if len(found) >= rh.MIN_ROWS // 2:
            return found
        log.warning("no delivery file for %s (%s, %s bytes, %s stocks)", day, code, len(body), len(found))
    return {}


def day_rows(get: rh.Get, day: dt.date) -> Frame | None:
    """Every EQ share of the day: symbol, isin, open, close, value (rupees traded), shares (traded), share (delivered). None when the exchange was closed."""
    rows = rh._file(get, "EQUITIES/{year}/{month}/cm{day}bhav.csv.zip", "cm/BhavCopy_NSE_CM_0_0_0_", day)
    if rows is None:
        if day.weekday() < 5 and rh._file(get, *rh.FUTURES, day) is not None:
            raise RuntimeError(f"{day} was no holiday: the futures file is there, the price file is not")
        return None
    new = day >= rh.NEW_FILES
    columns, series = (rh.NEW_COLUMNS | {"TtlTrfVal": "value"}, "SctySrs") if new else (rh.OLD_COLUMNS | {"TOTTRDVAL": "value"}, "SERIES")
    traded = "TtlTradgVol" if new else "TOTTRDQTY"
    out = pd.DataFrame([{name: r[c].strip() for c, name in columns.items()} | {"shares": r.get(traded, "")} for r in rows if r.get(series, "").strip() == "EQ"])
    if len(out) < rh.MIN_ROWS:
        if day.weekday() > 4:                                 # Sunday 11 November 2012: a file with 14 stocks, no session
            log.warning("%s: %s stocks on a weekend, not counted as a session", day, len(out))
            return None
        raise RuntimeError(f"the file of {day} holds only {len(out)} stocks")
    out = out[out["isin"].str.startswith("INE")].astype({"open": float, "close": float, "value": float})
    out["shares"] = pd.to_numeric(out["shares"], errors="coerce")          # only described by PREREG15's looks: never a reason to refuse a file
    out.insert(0, "day", pd.Timestamp(day))
    return out.assign(share=out["symbol"].map(delivered(get, day)).astype(float))


def collect(get: rh.Get, folder: Path, first: dt.date, last: dt.date) -> None:
    """One file a quarter. A quarter that is there is left alone. Every day of the week is asked for: the exchange opened on some Saturdays and Sundays (budgets, Diwali, tests of its second site)."""
    folder.mkdir(parents=True, exist_ok=True)
    days = pd.date_range(first, last)
    for quarter in days.to_period("Q").unique():
        if (path := folder / f"{quarter}.parquet").exists():
            continue
        found = [rows for d in days[days.to_period("Q") == quarter] if (rows := day_rows(get, d.date())) is not None]
        if (without := sum(rows["share"].isna().all() for rows in found)) > MOST_WITHOUT:
            raise RuntimeError(f"{quarter}: {without} days without a delivery file")
        part = path.with_suffix(".part")
        pd.concat(found, ignore_index=True).to_parquet(part)
        part.replace(path)
        log.info("%s: %s sessions", quarter, len(found))


class Companies:
    """Who is who, day by day: a share code keeps its company; a new code belongs to the company whose symbol it carries, unless that company trades under another symbol the same day or has not traded for AWAY sessions. Nothing later changes what was said before."""

    def __init__(self) -> None:
        """Nobody known yet."""
        self.by_code: dict[str, str] = {}
        self.by_symbol: dict[str, str] = {}
        self.last: dict[str, int] = {}                        # the session each company last traded in
        self.code: dict[str, str] = {}                        # each company's newest share code
        self.past: dict[str, list[tuple[str, str]]] = {}      # whose each symbol and code was, and since when
        self.sessions = 0
        self.reused: dict[str, str] = {}                      # symbols that went to another company, and when

    def day(self, day: str, pairs: Sequence[tuple[str, str]]) -> list[str]:
        """The company of each (symbol, share code) of the day; never the same one twice."""
        self.sessions += 1
        out: dict[str, str] = {}
        for _, code in sorted(pairs, key=lambda p: self.code.get(self.by_code.get(p[1], "")) != p[1]):          # a company's newest code first
            if (name := self.by_code.get(code)) is not None:
                if name in out.values():                      # two codes once taken for one company trade side by side: the older one goes its own way from today
                    name = self.by_code[code] = f"{code} from {day}"
                out[code] = name
        taken = set(out.values())
        for symbol, code in pairs:
            if code not in out:
                name = self.by_symbol.get(symbol, code)
                out[code] = self.by_code[code] = code if name in taken or self.sessions - self.last.get(name, self.sessions) > AWAY else name
                taken.add(out[code])
        for symbol, code in pairs:
            if self.by_symbol.get(symbol, out[code]) != out[code]:
                self.reused[symbol] = day
            self.by_symbol[symbol] = out[code]
        self.code |= {name: code for code, name in out.items()}
        for symbol, code in pairs:
            for name in (symbol, code):
                if not (past := self.past.setdefault(name, [])) or past[-1][1] != out[code]:
                    past.append((day, out[code]))
        self.last |= dict.fromkeys(out.values(), self.sessions)
        return [out[code] for _, code in pairs]

    def find(self, record: Mapping[str, Any]) -> str | None:
        """The company one of the exchange's records speaks of, as it was on the record's day (`day`, or the ex-date), by share code or else by symbol. None when no price file knows it."""
        when = record.get("day") or pd.to_datetime(record.get("exDate"), format="%d-%b-%Y", errors="coerce")
        for name in (str(record.get("isin") or "").strip(), str(record.get("symbol") or "").strip()):
            if past := self.past.get(name):
                return next((company for day, company in reversed(past) if day <= str(when)[:10]), past[0][1])
        return None


def tables(folder: Path, period: tuple[dt.date, dt.date] | None = None) -> tuple[Companies, dict[str, Frame]]:
    """(companies, {open, close, value, share, shares: one row a session, one column a company}). Every whole year inside `period` (PRICES) must have its sessions."""
    period = period or PRICES
    rows = pd.concat([pd.read_parquet(p) for p in sorted(folder.glob("*.parquet"))], ignore_index=True).sort_values("day", kind="stable")
    rows["shares"] = rows.get("shares", np.nan)          # files kept from before 26 Dec 2026 do not have them
    companies = Companies()
    rows["company"] = [name for day, part in rows.groupby("day") for name in companies.day(str(day.date()), list(zip(part["symbol"], part["isin"])))]
    out = {k: rows.pivot(index="day", columns="company", values=k).sort_index() for k in ("open", "close", "value", "share", "shares")}
    years = out["close"].index.year
    for year in range(period[0].year + 1, period[1].year):
        if (n := int((years == year).sum())) < rh.MIN_SESSIONS:
            raise RuntimeError(f"only {n} sessions in {year}")
    return companies, out | {k: out[k].where(out[k] > 0) for k in ("open", "close")}


# ---------------------------------------------------------------- one month's ranking
def rankings(sessions: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The last session of each month, without the last month (it may not be over)."""
    return pd.DatetimeIndex(pd.Series(sessions, index=sessions).groupby(sessions.to_period("M")).last())[:-1]


def members(close: Frame, value: Frame, days: pd.DatetimeIndex) -> Frame:
    """The MANY stocks with the highest usual traded value on each ranking day: traded that day, on at least TRADED of the last YEAR sessions, and for at least LEAST_VALUE rupees on a usual day."""
    there = (close.notna().rolling(YEAR, min_periods=YEAR).sum() >= TRADED) & close.notna()
    usual = value.fillna(0.0).rolling(HALF_YEAR, min_periods=HALF_YEAR).median().loc[days]
    usual = usual.where(there.loc[days] & (usual >= LEAST_VALUE))
    return usual.rank(axis=1, ascending=False, method="first") <= MANY


def signals(step: Frame, value: Frame, share: Frame, inside: Frame) -> dict[str, Frame]:
    """{signal: its rank among the month's stocks, -0.5 to 0.5; 0 where it cannot be known}, all from what was known at the close of the ranking day."""
    days, move = inside.index, np.log1p(step)
    usual = value.fillna(0.0).rolling(HALF_YEAR, min_periods=HALF_YEAR).median()
    whole = step.notna().rolling(YEAR, min_periods=YEAR).sum() == YEAR
    level = move.fillna(0.0).cumsum()
    strength = move.rolling(YEAR - MONTH, min_periods=YEAR - MONTH).sum().shift(MONTH)
    up_more = (np.sign(step).rolling(YEAR - MONTH, min_periods=YEAR - MONTH).mean()).shift(MONTH)
    own = step.sub(step.where(inside.reindex(step.index).shift().ffill().eq(True)).mean(axis=1), axis=0)
    raw = {"strength_year": strength, "strength_half": move.rolling(HALF_YEAR - MONTH, min_periods=HALF_YEAR - MONTH).sum().shift(MONTH), "last_month": move.rolling(MONTH, min_periods=MONTH).sum(),
           "near_high": (level - level.rolling(YEAR, min_periods=YEAR).max()).where(whole), "swings": step.rolling(HALF_YEAR, min_periods=HALF_YEAR).std(), "biggest_day": step.rolling(MONTH, min_periods=MONTH).max(),
           "hard_to_trade": (step.abs() / value.where(value > 0)).rolling(HALF_YEAR, min_periods=TRADED * HALF_YEAR // YEAR).mean(), "size": usual,
           "busier": value.fillna(0.0).rolling(MONTH, min_periods=MONTH).median() / usual, "steady": np.sign(strength) * up_more,
           "busy_days": own.where(value > BUSY * usual.shift(), 0.0).where(step.notna()).rolling(QUARTER, min_periods=QUARTER).sum(),
           "delivered": share.rolling(MONTH, min_periods=15).mean(), "delivered_more": share.rolling(MONTH, min_periods=15).mean() - share.rolling(HALF_YEAR, min_periods=100).mean()}
    return {name: ranked(raw[name].loc[days].where(inside)) for name in SIGNS}


def ranked(x: Frame) -> Frame:
    """The rank in its row, spread evenly over -0.5 to 0.5; blanks in the middle."""
    order = x.rank(axis=1)
    return order.sub(order.mean(axis=1), axis=0).div(x.notna().sum(axis=1).clip(lower=1), axis=0).fillna(0.0)


def month_returns(step: Frame, opens: Frame, close: Frame, inside: Frame) -> Frame:
    """What each stock did from the first open after a ranking day to the first open after the next one. On a day whose ex-date cannot be read, the step from the last close to the open counts as the average stock's."""
    sessions, days = step.index, inside.index
    now = inside.reindex(sessions).shift().ffill().eq(True)
    in_day = np.log(close / opens).fillna(0.0)
    night = np.log1p(step) - in_day                               # from the last close to the open
    night = night.where(night.notna() | close.ffill().isna(), np.log1p(np.expm1(night).where(now).mean(axis=1)), axis=0)
    at = sessions.get_indexer(days) + 1
    level = ((night + in_day).cumsum().ffill() - in_day).iloc[at]          # at the open
    return pd.DataFrame(np.expm1(level.to_numpy()[1:] - level.to_numpy()[:-1]), index=days[:-1], columns=step.columns)


def learnt(x: np.ndarray, y: np.ndarray, use: np.ndarray, until: int) -> np.ndarray:
    """The weights from the months before `until`, each month counting the same."""
    a, b = np.zeros((x.shape[2], x.shape[2])), np.zeros(x.shape[2])
    for m in range(until):
        rows = x[m][use[m]]
        a += rows.T @ rows / len(rows) / until
        b += rows.T @ y[m][use[m]] / len(rows) / until
    return np.linalg.solve(a + PENALTY * np.eye(len(b)), b)


def scores(marks: Mapping[str, Frame], after: Frame, inside: Frame) -> tuple[Frame, Frame]:
    """(the model's score of each stock, its weights) by ranking day. A ranking learns from the months sold on or before its day: all but the last two."""
    x = np.stack([marks[name].to_numpy() for name in SIGNS], axis=2)
    use = inside.to_numpy() & after.reindex(inside.index).notna().to_numpy()
    y = ranked(after.reindex(inside.index).where(inside)).to_numpy()
    first = int(np.argmax(use.any(axis=1)))                       # no stocks before a year of prices
    out, weights = np.full(inside.shape, np.nan), np.full((len(inside), len(SIGNS)), np.nan)
    for m in range(first + LEARN + 1, len(inside)):
        weights[m] = learnt(x[first:], y[first:], use[first:], m - first - 1)
        out[m] = np.where(inside.to_numpy()[m], x[m] @ weights[m], np.nan)
    return pd.DataFrame(out, index=inside.index, columns=inside.columns), pd.DataFrame(weights, index=inside.index, columns=list(SIGNS))


# ---------------------------------------------------------------- the 50 stocks held
def held(score: Frame, best: int = BEST, keep: int = KEEP) -> Frame:
    """Which stocks are held after each ranking: what was held stays while it is among the best `keep`, the free places go to the best of the rest."""
    out, before = pd.DataFrame(False, index=score.index, columns=score.columns), pd.Index([])
    for day, row in score.iterrows():
        before = choose(row, before, best, keep)
        out.loc[day, before] = True
    return out


def choose(score: pd.Series, before: pd.Index, best: int = BEST, keep: int = KEEP) -> pd.Index:
    """The stocks held after one ranking, given those held `before` it."""
    place = score.rank(ascending=False, method="first")
    mine = place.reindex(before)
    stay = mine[mine <= keep].nsmallest(best).index
    return stay.append(place.drop(stay).nsmallest(best - len(stay)).index)


def monthly(hold: Frame, after: Frame, inside: Frame) -> Frame:
    """By month: what the held stocks made, what the average stock made, and the share of the money traded (bought and sold), the first purchase and the last sale included."""
    weight = hold.div(hold.sum(axis=1), axis=0)
    mine = (weight * after.where(hold)).sum(axis=1)
    drifted = (weight * (1.0 + after.where(hold, 0.0))).div(1.0 + mine, axis=0).shift().fillna(0.0)
    traded = (weight - drifted).abs().sum(axis=1)
    traded.iloc[-1] += 1.0
    return pd.DataFrame({"mine": mine, "average": after.where(inside).mean(axis=1), "traded": traded})


def result(months: Frame) -> pd.Series:
    """Better than the average stock, in % a month, after cost."""
    return (months["mine"] - months["average"] - SIDE_COST * months["traded"]) * 100.0


def span(after: Frame) -> pd.DatetimeIndex:
    """The registered ranking days, all of them or none."""
    days = after.loc[FIRST:LAST].index
    if len(days) != MONTHS:
        raise RuntimeError(f"{len(days)} months to judge, not {MONTHS}")
    return days


def by_held_year(net: pd.Series) -> dict[str, float]:
    """The mean of the months held in each year (a ranking on the last session of a month is held the month after)."""
    return {str(y): float(x.mean()) for y, x in net.groupby((net.index + pd.Timedelta(days=15)).year)}


def look(net: pd.Series, seed: int = SEED) -> dict[str, Any]:
    """The registered look."""
    low, high = rl.interval(net.to_numpy(), BLOCKS, seed, POINTS)
    halves = [float(net[net.index < HALF].mean()), float(net[net.index >= HALF].mean())]
    return {"months": len(net), "after_cost": float(net.mean()), "low": low, "high": high, "halves": halves, "status": "CANDIDATE" if low > 0 and all(h > 0 for h in halves) else "NOT SHOWN"}


def _described(months: Frame) -> dict[str, float]:
    """The month's mean before and after cost, the share traded, and a year's growth of both sides."""
    grown = lambda r: float((np.prod(1.0 + r) ** (12.0 / len(r)) - 1.0) * 100.0)
    net = result(months)
    return {"after_cost": float(net.mean()), "before_cost": float((months["mine"] - months["average"]).mean() * 100.0), "months_ahead": float((net > 0).mean() * 100.0), "traded": float(months["traded"].mean()),
            "a_year": grown(months["mine"] - SIDE_COST * months["traded"]), "average_a_year": grown(months["average"])}


def sorting(score: Frame, after: Frame, inside: Frame, days: pd.DatetimeIndex) -> dict[str, float]:
    """How well a score sorts all the stocks of a month, not only the ones held: the mean rank correlation with what they did, that mean against its spread from month to month, the % of months above 0, and the best tenth less the worst tenth in % a month, before cost."""
    marks, did = score.loc[days].where(inside.loc[days]), after.loc[days].where(inside.loc[days])
    order, place = marks.corrwith(did, axis=1, method="spearman"), marks.rank(axis=1, pct=True, method="first")          # equal scores by name, as in held()
    spread = did.where(place > 0.9).mean(axis=1) - did.where(place <= 0.1).mean(axis=1)
    return {"order": float(order.mean()), "order_steady": float(order.mean() / order.std()), "order_months": float((order > 0).mean() * 100.0), "best_less_worst_tenth": float(spread.mean() * 100.0)}


def big_and_small(hold: Frame, after: Frame, inside: Frame, value: Frame) -> dict[str, float]:
    """The held stocks among the month's LARGE most traded and among the others, each against the average stock of its own group, in % a month, before cost."""
    place = value.fillna(0.0).rolling(HALF_YEAR, min_periods=HALF_YEAR).median().loc[hold.index].where(inside.loc[hold.index]).rank(axis=1, ascending=False, method="first")
    did, large = after.loc[hold.index], place <= LARGE
    return {name: float((did.where(hold & group).mean(axis=1) - did.where(group).mean(axis=1)).mean() * 100.0) for name, group in (("large", large), ("others", place > LARGE))}


def bad_months(months: Frame) -> list[list[Any]]:
    """The WORST worst months of the average stock: [ranking day, what the average stock did, what the held ones did better or worse after cost], in %."""
    worst, net = months["average"].nsmallest(WORST), result(months)
    return [[str(day.date()), round(float(x) * 100.0, 2), round(float(net[day]), 2)] for day, x in worst.items()]


def study(step: Frame, t: Mapping[str, Frame], inside: Frame) -> dict[str, Any]:
    """The registered look and what is described beside it."""
    marks, after = signals(step, t["value"], t["share"], inside), month_returns(step, t["open"], t["close"], inside)
    score, weights = scores(marks, after, inside)
    days = span(after)
    ways = {"model": held(score.loc[days]), "model_best_20": held(score.loc[days], 20, 40), "plain_sum": held(sum(sign * marks[n] for n, sign in SIGNS.items()).where(inside).loc[days]),
            "year_strength": held(marks["strength_year"].where(inside).loc[days])}
    months = {name: monthly(hold, after.loc[days], inside.loc[days]) for name, hold in ways.items()}
    net, last_trade = result(months["model"]), t["close"].apply(pd.Series.last_valid_index)
    ends = pd.Series([*days[1:], days[-1] + pd.Timedelta(days=31)], index=days)
    gone = sum(int((last_trade[row.index[row]] <= ends[day]).sum()) for day, row in ways["model"].iterrows())
    return {"version": "prereg12-v1", "ranked": f"{days[0].date()} to {days[-1].date()}", "look": look(net),
            "described": {**{name: _described(m) for name, m in months.items()}, "years": by_held_year(net), **sorting(score, after, inside, days), **big_and_small(ways["model"], after, inside, t["value"]), "bad_months": bad_months(months["model"]),
                          "stopped_trading": gone, "weights": {n: round(float(w), 4) for n, w in weights.loc[days[-1]].items()}}}


def check(step: Frame, t: Mapping[str, Frame], inside: Frame, reused: Mapping[str, str], actions: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """What the data is like; no result."""
    close, days = t["close"], inside.index[inside.any(axis=1)]
    now = inside.reindex(step.index).shift().ffill().eq(True)
    used = inside.columns[inside.any()]
    by_year = lambda s: {str(y): round(float(x.mean()), 3) for y, x in s.groupby(s.index.year)}
    big = step.where(now)[(step <= -rh.BIG) | (step >= rh.BIG)].stack()
    odd = Counter(r["purpose"] for name in used for r in actions.get(name, ()) if adj.parse_purpose(r["purpose"]) is None and not rh.BREAKS.search(r["purpose"]) and (rh.SHARES_OR_MONEY.search(r["purpose"]) or not rh.HARMLESS.search(r["purpose"])))
    usual = t["value"].fillna(0.0).rolling(HALF_YEAR, min_periods=HALF_YEAR).median().loc[days].where(inside.loc[days])
    return {"sessions": {str(y): int(n) for y, n in Counter(close.index.year).items()}, "companies": int(close.shape[1]), "symbols_reused": dict(reused), "first_ranking": str(days[0].date()), "last_ranking": str(days[-1].date()),
            "stocks": by_year(inside.loc[days].sum(axis=1)), "smallest_crore": by_year(usual.min(axis=1) / 1e7), "delivery_known": by_year((t["share"].notna() & now).sum(axis=1)[now.any(axis=1)] / now.sum(axis=1)[now.any(axis=1)]),
            "blank_days": int((step.isna() & now).sum().sum()), "in_the_middle": {n: round(float((x == 0).where(inside).loc[days].stack().mean()), 3) for n, x in signals(step, t["value"], t["share"], inside).items()}, "unread_purposes": odd.most_common(60),
            "big_moves": [[str(d.date()), name, round(float(x), 2), [r["purpose"] for r in actions.get(name, ()) if abs((r["ex_date"] - d.date()).days) <= 5]] for (d, name), x in big.items()]}


def ready(get: rh.Get, folder: Path, period: tuple[dt.date, dt.date] | None = None, today: pd.Timestamp | None = None) -> tuple[Companies, dict[str, Frame], Frame, Frame, dict[str, list[dict[str, Any]]]]:
    """(companies, prices, returns, the stocks of each month, ex-dates) from the quarter files and the exchange's list of ex-dates. `today`: a ranking day beside the ends of the finished months."""
    period = period or PRICES
    listed = [r for a, b in rh._pieces(*period, 182) for r in rh._ask(get, "corporates-corporateActions?index=equities", a, b)] + list(MISSING)
    companies, t = tables(folder, period)
    days = rankings(t["close"].index)
    actions = rh.read_actions(companies, listed)
    return companies, t, rh.returns(t["close"], actions), members(t["close"], t["value"], days if today is None else days.append(pd.DatetimeIndex([today]))), actions


def main(argv: Sequence[str] | None = None) -> int:
    """CLI. Needs nothing but the exchange."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--collect", action="store_true", help="the exchange's old files, quarter by quarter")
    which.add_argument("--check", action="store_true", help="what the data is like, no result")
    which.add_argument("--study", action="store_true", help="the registered look: once")
    parser.add_argument("--folder", type=Path, default=Path("old_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import exchange_probe as ep
    try:
        get = nse.make_get(ep.make_opener())
        if args.collect:
            collect(get, args.folder, *PRICES)
            return 0
        companies, t, step, inside, actions = ready(get, args.folder)
        out = check(step, t, inside, companies.reused, actions) if args.check else study(step, t, inside)
    except (RuntimeError, rh.ed.FactError) as exc:
        log.error("broke off: %s", exc)
        return 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

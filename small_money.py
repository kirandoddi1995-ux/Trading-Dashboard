"""PREREG42 and the count of missing companies: what is left of "buy the strongest stocks" with 50,000 rupees, whole shares, every fee and tax; and how many companies the chart tests of PREREG31 to 37 could not see. Rules in PREREG42_43_SMALL_MONEY_AND_MIX_2027-01-01.md.

`--read`: who was in the NIFTY 500 on each day (the open list of `large_then`'s source, at the same fixed state) and the daily bars of all of them and of NIFTYBEES, into a folder (the only step with keys). `--check`: what the data is like and who is missing, no result of a rule. `--study`: the registered look, once.
Research only: one reading of our own database (share codes), prices from Upstox; no order; prints counts, means and sums of pretend money, never a price or a name.
The exchange's own old files, for which this was first written, are gone from the run store (2 January 2027); the rules file says what that changes.
Failure model (written before the code):
- Today's list of companies flatters every old result: here the stocks of a day are the index's members of that day, and the list the chart tests used is set beside them.
- A company that is gone has no prices at the provider: it cannot be bought here, which makes the rule look better than it was. How many are missing each month is printed; a good answer is therefore no proof.
- The prices leave dividends out, the fund beside them does not: YIELD is added to every stock.
- A bonus or a split changes the number of shares: a purchase is counted in whole shares at the price of its day, what it is worth afterwards follows the returns with bonuses worked in.
- A stock without a trade on the day of the order can be neither bought nor sold: it waits. One that never trades again is settled at its last price, in a second count at nothing. A change to another series (BE) looks the same here: it is counted.
- A fee is a fixed sum: on a small order it weighs most. It is taken from the money before the number of shares is fixed, and money never becomes less than nothing by a purchase.
- Tax comes a year later and out of the same money: losses first, and what cannot be used yet is kept.
- One lucky day of the month: three other days are tried as well.
- The fund beside it pays the same fees and its own tax, and begins on the same day.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import io
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import large_then
import momentum_paper as paper
import month_model as mm
import reason_guesses as rg

log = logging.getLogger("small_money")
VERSION, MONEY, PLACES, SLIP = "prereg42-v2", 50_000.0, 20, 0.0025
END, HALF = pd.Timestamp("2025-02-28"), pd.Timestamp("2018-06-30")          # the second half begins with the review at the end of June 2018
SHIFTS, YEAR = (5, 10, 15), 252
SHORT, LONG, FREE = 0.208, 0.13, 125_000.0                                   # today's income tax with cess; gains on shares held more than a year above FREE
FUND = "NSE_EQ|INF204KB14I2"
YIELD = 0.012                                                                # dividends a year, added to every stock
START, INDEX = pd.Timestamp("2014-01-31"), 221                               # the first review; NIFTY 500 in the open list
LIST, LIST_SUM = "index_history/data/index_membership_history.csv", "e0d13dcbe33342cf41d3c895e62543fa481a933672959490a894bfe2d080d8f7"
RENAMES = "index_history/data/manual_overrides/symbol_renames.json"
CODES_SQL = "SELECT DISTINCT ON (trading_symbol) trading_symbol, isin, snapshot_date FROM quant_app.universe_membership WHERE exchange = 'NSE' AND isin IS NOT NULL ORDER BY trading_symbol, snapshot_date DESC"
SEEN = (pd.Timestamp("2016-01-01"), pd.Timestamp("2025-01-31"))              # the months the chart tests judged
STILL = 10                                                                   # sessions before the end of the files within which a living stock has traded
Frame, Array = pd.DataFrame, np.ndarray


@dataclasses.dataclass(frozen=True)
class Broker:
    """What a broker takes: rupees an order (never more than 2.5% of it), and for each stock sold out of the demat account, both with GST."""

    order: float
    demat: float

    def cost(self, value: float, side: str, slip: float) -> tuple[float, float]:
        """(everything one order of `value` rupees costs, the part of it that is securities tax)."""
        tax = value * paper.STT
        fees = (min(self.order, 0.025 * value) + value * (paper.EXCHANGE + paper.SEBI)) * (1 + paper.GST)
        return fees + tax + value * (slip + (paper.STAMP_BUY if side == "BUY" else 0.0)) + (self.demat if side == "SELL" else 0.0), tax


BROKERS = {"Upstox": Broker(20.0, 20.0 * 1.18), "no delivery brokerage": Broker(0.0, 15.34)}


def replaced(step: Frame, opens: Frame, close: Frame, inside: Frame) -> Frame:
    """The opening prices for returns (not for purchases): on a day whose move was left out (`inputs`), one that makes the time from open to close the average member's. Its night is made the average one by whoever uses `step`, so nothing at the open knows the close."""
    now = inside.reindex(step.index).shift().ffill().eq(True)
    odd = step.isna() & close.notna() & close.ffill().shift().notna()
    usual = (close / opens - 1.0).where(now & ~odd).mean(axis=1)
    return opens.where(~odd, close.div(1.0 + usual, axis=0))


class Prices:
    """The stocks as plain arrays, one row a session: raw opening price, and two running levels (logarithms) with bonuses, splits and YIELD worked in, at the open and at the close."""

    def __init__(self, step: Frame, opens: Frame, close: Frame, inside: Frame) -> None:
        """A day whose move was left out (`inputs`) counts as the average member's."""
        now = inside.reindex(step.index).shift().ffill().eq(True)
        in_day = np.log(close / replaced(step, opens, close, inside)).fillna(0.0)
        night = np.log1p(step) - in_day
        night = night.where(night.notna() | close.ffill().isna(), np.log1p(np.expm1(night).where(now).mean(axis=1)), axis=0)
        level = (night + in_day).cumsum().ffill().add(np.log1p(YIELD) * (step.index - step.index[0]).days.to_numpy() / 365.25, axis=0)
        self.days, self.names = step.index, step.columns
        self.open, self.at_close, self.at_open = opens.to_numpy(float), level.to_numpy(float), (level - in_day).to_numpy(float)
        self.trades = (opens.notna() & close.notna()).to_numpy()
        row = np.arange(len(step))[:, None]
        self.last = np.where(self.trades, row, -1).max(axis=0)          # the last session of each stock in these files


class Taxes:
    """The gains of a tax year, and losses kept for later ones."""

    def __init__(self) -> None:
        """No gain yet, no loss kept."""
        self.short = self.long = self.kept_short = self.kept_long = 0.0

    def sold(self, gain: float, bought: pd.Timestamp, sold: pd.Timestamp) -> None:
        """One sale; more than twelve months counts by the calendar, a leap year too."""
        if sold > bought + pd.DateOffset(years=1):
            self.long += gain
        else:
            self.short += gain

    def due(self) -> float:
        """The tax on the year that is over; the next one begins. A short loss may be set against both kinds, a long one only against long gains."""
        short, long = self.short - self.kept_short, self.long - self.kept_long
        if short < 0 < long:
            short, long = min(short + long, 0.0), max(short + long, 0.0)
        self.kept_short, self.kept_long, self.short, self.long = max(-short, 0.0), max(-long, 0.0), 0.0, 0.0
        return SHORT * max(short, 0.0) + LONG * max(long - FREE, 0.0)


def tax_year(day: pd.Timestamp) -> int:
    """The year in which the tax year of a day began (1 April)."""
    return day.year - (day.month < 4)


@dataclasses.dataclass
class Held:
    """One purchase."""

    day: int
    worth: float          # when bought, without cost
    paid: float           # with cost, without securities tax: what the tax office takes off


def strongest(prices: Prices, inside: Frame) -> dict[int, Array]:
    """{number of the review's session: the month's stocks by what they made over the last YEAR sessions, best first}."""
    out = {}
    for day, row in inside.iterrows():
        d = int(prices.days.get_loc(day))
        if d >= YEAR:
            made = np.where(row.to_numpy(bool), prices.at_close[d] - prices.at_close[d - YEAR], np.nan)
            order = np.argsort(-made, kind="stable")
            out[d] = order[np.isfinite(made[order])]
    return {d: x for d, x in out.items() if len(x)}


def play(prices: Prices, ranks: Mapping[int, Array], broker: Broker, *, money: float = MONEY, places: int = PLACES, keep: int | None = None, slip: float = SLIP, lost: bool = False,
         first: pd.Timestamp | None = None, end: pd.Timestamp = END) -> dict[str, Any]:
    """Pretend money from the first review on or after `first` to the opening price of the last session up to `end`. `keep`: a stock stays while it is among the best `keep`."""
    stop, keep = int(prices.days.searchsorted(end, side="right")) - 1, keep or places
    reviews = [d for d in sorted(ranks) if (first is None or prices.days[d] >= first) and d + 1 < stop]
    if not reviews:
        raise RuntimeError("no review in this period")
    cash, held, tax, year = money, {}, Taxes(), tax_year(prices.days[reviews[0] + 1])
    path, fees, taxed, orders, stopped, waited, start = np.full(stop + 1, np.nan), 0.0, 0.0, 0, 0, 0, reviews[0] + 1

    def worth(s: int, d: int, level: Array) -> float:
        """What one holding is worth."""
        h = held[s]
        return h.worth * float(np.exp(level[d, s] - prices.at_open[h.day, s]))

    def sell(s: int, d: int) -> None:
        """One stock sold whole, or settled when it never trades again; it waits when there is only no trade today."""
        nonlocal cash, fees, orders, stopped, waited
        gone = prices.last[s] < d
        if not gone and not prices.trades[d, s]:
            waited += 1
            return
        value = 0.0 if gone and lost else worth(s, d, prices.at_open)
        cost, stt = broker.cost(value, "SELL", slip) if value else (0.0, 0.0)
        h = held.pop(s)
        tax.sold(value - cost + stt - h.paid, prices.days[h.day], prices.days[d])
        cash, fees, orders, stopped = cash + value - cost, fees + cost, orders + 1, stopped + gone

    for d in reviews + [stop - 1]:
        at, over = d + 1, d == stop - 1
        path[start:at] = cash + sum(held[s].worth * np.exp(prices.at_close[start:at, s] - prices.at_open[held[s].day, s]) for s in held)
        start = at
        if over:
            for s in list(held):
                sell(s, at)
            for s in list(held):          # no trade on the last day: counted at its last price
                value = worth(s, at, prices.at_open)
                cost, stt = broker.cost(value, "SELL", slip)
                h = held.pop(s)
                tax.sold(value - cost + stt - h.paid, prices.days[h.day], prices.days[at])
                cash, fees, orders = cash + value - cost, fees + cost, orders + 1
            last = tax.due()
            taxed, cash = taxed + last, cash - last
            path[at] = cash
            break
        if tax_year(prices.days[at]) != year:
            last, year = tax.due(), tax_year(prices.days[at])
            taxed, cash = taxed + last, cash - last
        whole = cash + sum(worth(s, at, prices.at_open) for s in held)
        can = [int(s) for s in ranks[d] if s in held or (prices.trades[at, s] and prices.open[at, s] <= whole / places)]
        stays = set(can[:keep])
        before = set(held)          # what is sold today is not bought again today
        for s in [s for s in held if s not in stays or prices.last[s] < at]:
            sell(s, at)
        for s in reversed(can):          # the tax is larger than the cash: the weakest of what stays is sold too, nobody lends
            if cash >= 0:
                break
            if s in held:
                sell(s, at)
        for s in can:
            empty = places - len(held)
            if empty <= 0:
                break
            if s in before:
                continue
            budget, price = cash / empty, prices.open[at, s]
            units = int(max(budget, 0.0) // price)
            while units and units * price + broker.cost(units * price, "BUY", slip)[0] > budget:
                units -= 1
            if units:
                value = units * price
                cost, stt = broker.cost(value, "BUY", slip)
                held[s] = Held(at, value, value + cost - stt)
                cash, fees, orders = cash - value - cost, fees + cost, orders + 1
    line = pd.Series(path, index=prices.days[:stop + 1]).dropna()
    years = (line.index[-1] - prices.days[reviews[0] + 1]).days / 365.25
    grown = lambda x: float((max(x, 1e-9) / money) ** (1 / years) - 1) * 100          # noqa: E731
    return {"end": round(cash, 0), "a_year": round(grown(cash), 2), "fees": round(fees, 0), "fees_pct_a_year": round(100 * fees / years / line.mean(), 2), "tax": round(taxed, 0), "fall": round(float((1 - line / line.cummax()).max() * 100), 1),
            "orders": orders, "stopped": int(stopped), "waited": waited, "from": str(prices.days[reviews[0] + 1].date()), "years": round(years, 2)}


def fund(bars: Frame, day: str, broker: Broker, money: float = MONEY, slip: float = SLIP, end: pd.Timestamp = END) -> dict[str, float]:
    """The same money in the index fund from the opening price of `day` to that of the last session up to `end`, the same fees, tax when sold."""
    bars = bars[pd.Timestamp(day):end]
    if str(bars.index[0].date()) != day:
        raise RuntimeError("the fund has no price on the first day")
    first, last = float(bars["Open"].iloc[0]), float(bars["Open"].iloc[-1])
    units = int(money // first)
    while units * first + broker.cost(units * first, "BUY", slip)[0] > money:
        units -= 1
    (into, stt_in), (out, stt_out) = broker.cost(units * first, "BUY", slip), broker.cost(units * last, "SELL", slip)
    tax = Taxes()
    tax.sold(units * (last - first) - into - out + stt_in + stt_out, bars.index[0], bars.index[-1])
    left = money + units * (last - first) - into - out - tax.due()
    close = money - units * first - into + units * bars["Close"]
    return {"end": round(left, 0), "a_year": round(((left / money) ** (365.25 / (bars.index[-1] - bars.index[0]).days) - 1) * 100, 2), "fall": round(float((1 - close / close.cummax()).max() * 100), 1)}


def study(prices: Prices, inside: Frame, moved: Mapping[int, Frame], bars: Frame) -> dict[str, Any]:
    """The registered look for both brokers and what is described beside it."""
    ranks, later = strongest(prices, inside), {k: strongest(prices, x) for k, x in moved.items()}
    out: dict[str, Any] = {"version": VERSION}
    for name, broker in BROKERS.items():
        def both(x: Mapping[int, Array], *, broker: Broker = broker, **how: Any) -> dict[str, Any]:
            """The stocks and the fund from the same day, with the same money, fees and end."""
            mine = play(prices, x, broker, **how)
            plain = {k: how[k] for k in ("money", "slip", "end") if k in how}
            return {"mine": mine, "fund": fund(bars, mine["from"], broker, **plain)}
        asked = {"whole": both(ranks), "first half": both(ranks, end=HALF), "second half": both(ranks, first=HALF - pd.Timedelta(days=4)), "slippage doubled": both(ranks, slip=2 * SLIP),
                 **{f"{k} sessions later": both(x) for k, x in later.items()}, "stopped stocks lost": both(ranks, lost=True)}
        beside = {"5 places": both(ranks, places=5), "10 places": both(ranks, places=10), "5 lakh": both(ranks, money=5e5), "50 lakh": both(ranks, money=5e6), "kept to rank 40": both(ranks, keep=2 * PLACES)}
        out[name] = {"status": "SURVIVES" if all(x["mine"]["end"] > x["fund"]["end"] for x in asked.values()) else "DOES NOT SURVIVE", "asked": asked, "described": beside}
    return out


# ---------------------------------------------------------------- the companies the chart tests could not see
class Index:
    """Who was in the NIFTY 500 on each day, every company under its newest symbol."""

    def __init__(self, table: str, renames: str) -> None:
        """The open list's two files."""
        self.newer = {r["old"]: r["new"] for r in json.loads(renames)["renames"]}
        rows = pd.read_csv(io.StringIO(table))
        rows = rows[rows["index_id"] == INDEX]
        self.rows = [(self.name(r.symbol), pd.Timestamp(r.valid_from), pd.Timestamp(r.valid_to) if isinstance(r.valid_to, str) else pd.Timestamp.max) for r in rows.itertuples()]

    def name(self, symbol: str) -> str:
        """Today's symbol of the company."""
        seen = set()
        while symbol in self.newer and symbol not in seen:
            seen.add(symbol)
            symbol = self.newer[symbol]
        return symbol

    def on(self, day: pd.Timestamp) -> set[str]:
        """The members of a day; a wrong number ends the run."""
        found = {name for name, first, last in self.rows if first <= day < last}
        if not 495 <= len(found) <= 505:
            raise RuntimeError(f"{len(found)} members on {day.date()}")
        return found

    def ever(self) -> list[str]:
        """Every company that was a member at a review."""
        return sorted(set().union(*(self.on(day) for day in pd.date_range(START, END, freq="ME"))))

    def frame(self, days: pd.DatetimeIndex, close: Frame) -> Frame:
        """(days x stocks) whether a stock with a price that day was a member."""
        return pd.DataFrame([close.columns.isin(self.on(day)) for day in days], index=days, columns=close.columns) & close.loc[days].notna()


def missing(t: Mapping[str, Frame], step: Frame, inside: Frame, seen: pd.Index, index: Index) -> dict[str, Any]:
    """By year: of a month's 500 members, how many the chart tests could see, how many have prices although the tests could not see them, and how many have none that day; and what the average stock made with and without the unseen. "Seen" is the 500 most traded of today's list, as the tests chose them."""
    days = inside.loc[SEEN[0]:SEEN[1]].index
    now, known = inside.loc[days], pd.Series(inside.columns.isin(seen), index=inside.columns)
    table = pd.DataFrame([{"members": len(who := index.on(day)), "seen": int((now.loc[day] & known).sum()), "unseen, with prices": int((now.loc[day] & ~known).sum()), "no price that day": len(who) - int(now.loc[day].sum())} for day in days], index=days)
    opens = replaced(step, t["open"], t["close"], inside)
    mine = mm.members(t["close"][seen], t["value"][seen], inside.index)
    after, after_seen = (mm.month_returns(step[x.columns], opens[x.columns], t["close"][x.columns], x) for x in (inside, mine))
    grown = lambda r: round(float((np.prod(1 + r) ** (12 / len(r)) - 1) * 100), 2)          # noqa: E731
    judged = [d for d in days if d in after.index]
    every, some = after.where(inside).loc[judged].mean(axis=1), after_seen.where(mine).loc[judged].mean(axis=1)
    of = {name: round(float(after.where(inside).loc[judged, which].stack().mean() * 100), 2) for name, which in (("seen", known), ("unseen", ~known))}
    return {"months": len(days), "a_month_by_year": {str(y): {k: int(v) for k, v in x.mean().round(0).items()} for y, x in table.groupby(days.year)},
            "average_stock_a_year": {"all members with prices": grown(every), "only those the tests saw": grown(some)}, "a_month_pct": of,
            "years": {str(y): [round(float(a.mean() * 100), 2), round(float(b.mean() * 100), 2)] for (y, a), (_, b) in zip(every.groupby(every.index.year), some.groupby(some.index.year), strict=True)}}


def settle(market: Any, inside: Frame | None) -> Array:
    """Make a `classics_lab.Market` one of the members of each date (`inside`, by review; None leaves its own 500), and let a stock that stops leave at its last close, without the market's next night. Gives (sessions x stocks) from when on a stock is no longer held."""
    if inside is not None:
        market.all = inside.reindex(columns=market.f["C"].columns).reindex(market.index, method="ffill").eq(True).to_numpy()
    traded = np.isfinite(market.c)
    lasts = len(traded) - 1 - np.argmax(traded[::-1], axis=0)
    for s, last in enumerate(lasts):
        market.moves.level[last + 1:, s] = market.moves.level[last, s] * (1.0 + market.moves.day[last, s])
    return np.arange(len(traded))[:, None] >= lasts[None, :]


def rules_again(t: Mapping[str, Frame], step: Frame, inside: Frame, seen: pd.Index) -> dict[str, Any]:
    """Described only: seven chart rules that need closing prices, on the stocks the tests saw and on all. {rule: [a month against the average stock after cost, trades, a year, the average stock a year] for each}."""
    import classics_lab as cl
    import indicator_lab as il
    import scans_lab as sl
    names = ("RSI falls below 40 under the 50-day average", "RSI below 35 above the 200-day average", "RSI above 75", "weekly RSI above 60, daily goes through 60", "averages in order", "new one-year high")
    out: dict[str, Any] = {}
    for who, columns in (("seen", seen[seen.isin(inside.columns[inside.any()])]), ("all", inside.columns[inside.any()])):
        bars = {}
        for s in columns:
            close, known = t["close"][s], step[s].where(t["close"][s].notna())
            level = np.exp(np.log1p(known.fillna(0.0)).cumsum()).where(close.notna())
            rows = pd.DataFrame({"Open": level * t["open"][s] / close, "High": level, "Low": level, "Close": level, "Volume": t["value"][s] / level}).dropna()
            bars[s] = rows
        market = cl.Market(bars)
        gone = settle(market, inside if who == "all" else None)          # "seen" stays as the tests chose: the most traded of today's list
        moved, average = il.returns(market)
        held = {name: (sl.KEPT[name][1], sl.held(market, sl.KEPT[name][0], sl.KEPT[name][2])) for name in names}
        held["averages cross"] = (1, il.holdings(market, "averages cross", il.RULES["averages cross"]))
        for name, (side, hold) in held.items():
            hold = hold & ~gone
            m = il.money(market, hold, moved, average)
            net = side * m["made"] - m["cost"]
            out.setdefault(name, {})[who] = [round(float(net.mean()), 3), len(il.trades(market, hold, average)), round(il.a_year(market, m["whole"]), 2), round(il.a_year(market, np.r_[0.0, average[:-1]]), 2)]
        log.info("rules on %s: %s stocks", who, len(columns))
    return out


def moved_reviews(t: Mapping[str, Frame], inside: Frame, index: Index) -> dict[int, Frame]:
    """{k: the members as they were k sessions after each review}."""
    sessions, out = t["close"].index, {}
    for k in SHIFTS:
        at = sessions.get_indexer(inside.index) + k
        out[k] = index.frame(sessions[at[at < len(sessions)]], t["close"])
    return out


def read(folder: Path) -> None:
    """The list and the prices into the folder; needs the keys."""
    import requests

    import fundamental_load as fl
    import touch_model as tm
    texts = {}
    for name, checksum in ((LIST, LIST_SUM), (RENAMES, large_then.FILES[RENAMES])):
        answer = requests.get(large_then.STATE + name, timeout=(5, 60))
        if answer.status_code != 200 or hashlib.sha256(answer.content).hexdigest() != checksum:
            raise RuntimeError(f"{name} is not the state that was looked at")
        texts[name] = answer.content.decode("utf-8")
    index, token = Index(texts[LIST], texts[RENAMES]), os.environ["UPSTOX_ANALYTICS_TOKEN"].strip()
    with fl.Db(os.environ["DATABASE_URL"]).connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        codes = {index.name(symbol): isin for symbol, isin, _ in sorted(conn.execute(CODES_SQL).fetchall(), key=lambda r: r[2])}          # the newest code of a company, whatever it was called then
    wanted = index.ever()
    keys = {s: "NSE_EQ|" + codes[s] for s in wanted if s in codes}
    log.info("%s companies were members, %s have a share code today", len(wanted), len(keys))
    bars = tm.read(keys | {"": FUND}, lambda last, days: paper.upstox_loader(token, today=last, days=days))
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (folder / Path(name).name).write_text(text, encoding="utf-8")
    bars.pop("").loc[:END].to_parquet(folder / "fund.parquet")
    pd.concat(bars, names=["stock", "day"])[["Open", "High", "Low", "Close", "Volume"]].to_parquet(folder / "bars.parquet")


def inputs(folder: Path) -> tuple[dict[str, Frame], Frame, Frame, Index, Frame]:
    """(prices, returns, the members at each review, the list, the fund) from the folder. Nothing after END."""
    bars, whole = pd.read_parquet(folder / "fund.parquet"), pd.read_parquet(folder / "bars.parquet")
    index = Index((folder / Path(LIST).name).read_text(encoding="utf-8"), (folder / Path(RENAMES).name).read_text(encoding="utf-8"))
    f = rg.frames({s: b.droplevel("stock").loc[:END] for s, b in whole.groupby(level="stock")})
    good = f["O"].notna() & f["C"].notna()
    t = {"open": f["O"].where(good), "close": f["C"].where(good), "value": (f["C"] * f["V"]).where(good)}
    held = t["close"].ffill()
    step = held / held.shift() - 1.0
    ratio = step + 1.0
    step = step.where((ratio >= rg.JUMP[0]) & (ratio <= rg.JUMP[1]))          # a demerger or a fault in the prices: the average stock's move counts that day
    days = mm.rankings(t["close"].index)
    days = days[(days >= START - pd.Timedelta(days=4)) & (days < t["close"].index[-1])]          # a review on the last day has no day to buy on
    return t, step, index.frame(days, t["close"]), index, bars


def main(argv: Sequence[str] | None = None) -> int:
    """CLI; see the top of the file."""
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    for name, words in (("read", "the list and the prices into the folder; needs the keys"), ("check", "the data and the missing companies, no result of a rule"), ("study", "the registered look: once")):
        which.add_argument(f"--{name}", action="store_true", help=words)
    parser.add_argument("--folder", type=Path, default=Path("members"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.read:
            read(args.folder)
            return 0
        import nse_industry
        t, step, inside, index, bars = inputs(args.folder)
        prices, listed = Prices(step, t["open"], t["close"], inside), nse_industry.members()
        seen, ranks = step.columns[step.columns.isin({index.name(s) for s in listed})], strongest(prices, inside)
        ready = {"sessions": len(step), "first_review": str(prices.days[min(ranks)].date()), "reviews": len(ranks), "fewest_ranked": min(map(len, ranks.values())), "on_todays_list": len(listed), "stocks_with_prices": step.shape[1], "seen": len(seen),
                 "jumps": int((step.isna() & t["close"].ffill().shift().notna()).sum().sum()), "fund_sessions": len(bars), "fund_missing": int((~prices.days[min(ranks):].isin(bars.index)).sum()), "fund_biggest_move": round(float(bars["Close"].pct_change().abs().max()), 3)}
        found = {"data": ready, "missing": missing(t, step, inside, seen, index)}
        if args.study:
            found |= {"look": study(prices, inside, moved_reviews(t, inside, index), bars), "rules_again": rules_again(t, step, inside, seen)}
    except Exception as exc:          # a request's text could carry the address or the key
        log.error("broke off: %s", exc if type(exc) is RuntimeError else type(exc).__name__)
        return 1
    print(json.dumps(found, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

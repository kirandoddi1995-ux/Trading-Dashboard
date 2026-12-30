"""The diary of a trading day in the owner's private Drive: how the market went, every pretend trade of `live_paper.py` and how it was made, which candles and models gained or lost that day, and the day's price files. Asked for by the owner on 29 December 2026, every day.

Folder "Market diary (private)", a folder a month in it. Per day: a document to read, a workbook (market, candles and models, all trades, day prices of about 500 stocks) and the one-minute prices of the F&O stocks. Beside them the price files the evening jobs keep between runs.
Prices are taken from Upstox; from the exchange's files only what the evening job has stored already is used. Nothing is read from the exchange here (DATA_RIGHTS.md).
Failure model (written before the code):
- An evening run before the day's facts are stored would write half a diary and call it done: it waits (`MISSING`), a later run tries again. The run of the next morning is the last: it writes what there is and the document says what is missing.
- The document is written last. When it is there and was read back, the day is done; a run that broke off before it does all again and replaces its files.
- Today's quotes read the next morning before the open, or an old day: `day_prices` takes quotes only on the day itself, else the provider's daily history.
- Many prices not read: under LEAST of the stocks nothing is written in the evening.
- One day's best candle is luck as often as not: the words are "gained" and "lost that day", the coin toss stands beside them, and no average over many days is worked out (PREREG27 is judged once); only on how many days each gained.
- The public log gets counts, never a price, a stock or a result.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import io
import json
import logging
import os
import re
import sys
import time
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

import alert_rule_study as past
import day_minutes
import intraday_view as iv
import live_paper as lp
import live_paper_view as view
import market_home as mh
import opening_range as orb
import paper_models as pm
import private_drive as pd_drive
from daily_candles import fetch_daily_candles
from drive_archive import ArchiveError, DriveArchive, credentials
from paper_models_view import NAMES
from swing_setups import closed_day

log = logging.getLogger("daily_diary")

FOLDER, USE = "Market diary (private)", "market-diary"
LEAST, FAST, WHOLE, INDICES = 0.9, 0.25, 300, ("NIFTY 50", "BANKNIFTY", "India VIX")
CANDLES = ("engulfing", "hammer", "inside_break", "three_in_a_row", "big_candle")
NEEDED = {"index_close": "the indices' closing figures", "cash_flow": "what foreign and Indian funds bought and sold", "delivery": "the delivered shares"}
FACTS_SQL = "SELECT kind, symbol, value, detail FROM quant_app.exchange_daily_facts WHERE trade_date = %s AND kind IN ('index_close', 'cash_flow', 'delivery', 'fo_ban', 'fo_ban_file', 'notice') ORDER BY kind, symbol, key"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Facts = dict[str, dict[str, Any]]


# ---------------------------------------------------------------- reading
def facts_of(rows: Sequence[tuple[str, str, Any, Any]]) -> Facts:
    """{"index_close": {index: figures}, "cash_flow": {"FII": ..}, "delivery": {stock: %}, "fo_ban": {stock: 1}, "notice": {stock: [what]}}."""
    out: Facts = {k: {} for k in (*NEEDED, "fo_ban", "fo_ban_file", "notice")}
    for kind, symbol, value, detail in rows:
        if kind == "index_close":
            out[kind] |= detail or {}
        elif kind == "cash_flow":
            out[kind][symbol] = {"net": value, **(detail or {})}
        elif kind == "notice":
            what = str((detail or {}).get("what") or (detail or {}).get("kind") or "")
            if what and what not in out[kind].setdefault(symbol, []):
                out[kind][symbol].append(what)
        else:
            out[kind][symbol] = None if value is None else float(value)
    return out


def many(read: Callable[[str], Any], keys: Mapping[str, str], sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One request a name, twice at most; what stays unread is left out. A rejected token ends it."""
    out: dict[str, Any] = {}
    for name, key in keys.items():
        for _ in range(2):
            sleep(FAST)
            try:
                out[name] = read(key)
                break
            except PermissionError:
                raise
            except Exception as exc:
                log.warning("one was not read (%s)", type(exc).__name__)
    return out


def from_history(bars: pd.DataFrame, day: dt.date) -> dict[str, float] | None:
    """The figures of `day` from daily bars, None when the day or the one before is not there."""
    until = bars[bars.index <= pd.Timestamp(day)]
    if len(until) < 2 or until.index[-1].date() != day:
        return None
    now, before = until.iloc[-1], until.iloc[-2]
    return {"open": float(now["Open"]), "high": float(now["High"]), "low": float(now["Low"]), "last": float(now["Close"]), "volume": float(now["Volume"]), "before": float(before["Close"])}


def day_prices(token: str, stocks: Mapping[str, Mapping[str, str]], day: dt.date, today: dt.date) -> dict[str, dict[str, float]]:
    """{stock: open, high, low, last, volume, the close before, on the day itself also vwap}."""
    import requests
    keys = {s: f"NSE_EQ|{m['isin']}" for s, m in stocks.items()}
    if day != today:
        read = many(lambda key: from_history(fetch_daily_candles(requests, token, key, (today - day).days + 15, today=today), day), keys)
        return {s: f for s, f in read.items() if f}
    out, names = {}, list(keys)
    for begun in range(0, len(names), 400):
        answer = iv.fetch(token, {s: keys[s] for s in names[begun:begun + 400]})
        if "error" in answer:
            raise RuntimeError(f"the day's quotes were not read ({answer['error']})")
        for s, quote in answer["quotes"].items():
            if isinstance(found := iv._figures(quote, day), dict):
                out[s] = found
    return out


# ---------------------------------------------------------------- tables
def price_table(found: Mapping[str, Mapping[str, float]], stocks: Mapping[str, Mapping[str, str]], fno: Sequence[str], facts: Facts) -> pd.DataFrame:
    """One row a stock, by name."""
    rows, trades_fno = [], set(fno)
    for s in sorted(found):
        f = found[s]
        rows.append({"stock": s, "company": stocks[s]["name"], "industry": stocks[s]["industry"], "futures and options": "yes" if s in trades_fno else "", "close before": f["before"], "open": f["open"], "high": f["high"], "low": f["low"], "last price": f["last"],
                     "change %": round((f["last"] / f["before"] - 1.0) * 100.0, 2), "high to low %": round((f["high"] / f["low"] - 1.0) * 100.0, 2), "shares traded": f["volume"], "traded, crore rupees": round(f.get("vwap", (f["high"] + f["low"] + f["last"]) / 3.0) * f["volume"] / 1e7, 2),
                     "delivered %": facts["delivery"].get(s), "company news of the day": "; ".join(facts["notice"].get(s, []))})
    return pd.DataFrame(rows)


def industries(prices: pd.DataFrame) -> pd.DataFrame:
    """The middle move of each industry with at least five stocks, the strongest first."""
    seen = prices.groupby("industry")["change %"].agg(["median", "count", lambda x: int((x > 0).sum())])
    seen.columns = ["middle stock's move %", "stocks", "of them up"]
    return seen[seen["stocks"] >= 5].sort_values("middle stock's move %", ascending=False).round(2).reset_index()


def days_of(stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Any]]) -> dict[str, tuple[int, int]]:
    """{model: (days with a gain, days with a loss)} over the finished days with enough trades of it."""
    out = {m: (0, 0) for m in pm.MODELS}
    for _, members, _ in stored:
        for row in members:
            model, _, way = row["v"].partition("|")
            if way == "stop|all" and row["result"] is not None:
                up, down = out[model]
                out[model] = (up + (row["result"] > 0), down + (row["result"] <= 0))
    return out


def model_table(rows: pd.DataFrame, stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Any]]) -> pd.DataFrame:
    """One row a model in the order of the rules, the coin last: what it is, what it did that day in words, and its best and worst trade."""
    out, tally = [], days_of(stored)
    coin = rows[rows["_model"] == "coin"]["result %"].astype(float).dropna()
    luck = float(coin.mean()) if len(coin) >= pm.MIN_TRADES else None
    for model in pm.MODELS:
        every = rows[rows["_model"] == model]
        mine = every[every["result %"].astype(float).notna()].copy()          # a trade nobody took at the end has no result, but it was made
        mine["result %"] = mine["result %"].astype(float)
        enough, mean = len(mine) >= pm.MIN_TRADES, float(mine["result %"].mean()) if len(mine) else None
        said = "no trade" if not len(every) else f"under {pm.MIN_TRADES} finished trades" if not enough else "GAINED" if mean > 0 else "LOST"          # type: ignore[operator]
        against = "" if not enough or model == "coin" or luck is None else "better" if mean > luck else "worse" if mean < luck else "the same"          # type: ignore[operator]
        ends = {"best trade": _trade(mine.loc[mine["result %"].idxmax()]), "worst trade": _trade(mine.loc[mine["result %"].idxmin()])} if len(mine) else {"best trade": "", "worst trade": ""}
        out.append({"model": NAMES[model][0], "what it waits for (bought; sold first in the mirror case)": NAMES[model][1], "result": said, "against the coin toss": against, "trades": len(every), "gained": int((mine["result %"] > 0).sum()), "lost": int((mine["result %"] <= 0).sum()), "average trade %": None if mean is None else round(mean, 2),
                    "rupees": round(float(mine["rupees"].astype(float).sum())), "at the stop": int((mine["_why"] == "stop").sum()), "at the target": int((mine["_why"] == "target").sum()), "at 15:10": int((mine["_why"] == "15:10").sum()), **ends,
                    "days so far, gained / lost": f"{tally[model][0]} / {tally[model][1]}", "_model": model})
    return pd.DataFrame(out)


def _trade(t: Mapping[str, Any]) -> str:
    """One trade in words."""
    return f"{t['stock']} {t['way']} at {t['in']} for {t['price in']:.2f}, left at {str(t['left'])[:5]} for {t['price out or now']:.2f} ({str(t['left'])[7:]}): {t['result %']:+.2f}%"


def trade_table(trades: Mapping[str, Sequence[Mapping[str, Any]]], rows: pd.DataFrame) -> pd.DataFrame:
    """Every trade by time, with its stop and target."""
    marks = {(m, t["s"], view._clock(t["in"])): (t["stop"], t["target"]) for m in pm.MODELS for t in trades.get(m, ())}
    out = rows.copy()
    pairs = [marks[(m, s, i)] for m, s, i in zip(rows["_model"], rows["stock"], rows["in"], strict=True)]
    out["stop"], out["target"] = [p[0] for p in pairs], [p[1] for p in pairs]
    out["with the market"] = ["yes" if w else "no" for w in rows["_with"]]
    return out[["in", "stock", "model", "way", "shares", "price in", "stop", "target", "price out or now", "left", "result %", "rupees", "with the market"]].rename(columns={"price out or now": "price out", "left": "left at, why"}).sort_values(["in", "stock", "model"], kind="stable").round(2)


# ---------------------------------------------------------------- words
def market_points(facts: Facts, prices: pd.DataFrame, nifty: pd.DataFrame | None) -> list[str]:
    """How the market went, one point each."""
    out, close = [], {name.casefold(): v for name, v in facts["index_close"].items()}          # the exchange writes "Nifty 50" and "NIFTY Midcap 100"
    known = [f"{name} {close[name.casefold()][0]:,.2f} ({close[name.casefold()][1]:+.2f}%)" for name in ("Nifty 50", "Nifty Bank", "Nifty Midcap 100", "Nifty Smallcap 100") if close.get(name.casefold()) and close[name.casefold()][1] is not None]
    if known:
        out.append(f"**Indices at the close:** {', '.join(known)}.")
    if (vix := close.get("india vix")) and vix[1] is not None:
        out.append(f"**Fear index (India VIX):** {vix[0]:.2f} ({vix[1]:+.2f}%). {'Higher: options cost more, larger moves are expected.' if vix[1] > 0 else 'Lower: calmer.'}")
    if nifty is not None and len(nifty) > 60:
        out.append(f"**NIFTY through the day:** opened at {nifty['Open'].iloc[0]:,.2f}, highest {nifty['High'].max():,.2f} at {nifty['High'].idxmax():%H:%M}, lowest {nifty['Low'].min():,.2f} at {nifty['Low'].idxmin():%H:%M}, {nifty['Close'].iloc[-1]:,.2f} in the last minute. (The official close is an average of the last half hour.)")
    if len(prices):
        up, down = int((prices["change %"] > 0).sum()), int((prices["change %"] < 0).sum())
        out.append(f"**How many stocks:** of {len(prices)} stocks {up} rose and {down} fell against the day before. The middle one moved {prices['change %'].median():+.2f}%.")
        kinds = industries(prices)
        if len(kinds) >= 6:
            name, move = kinds["industry"], kinds["middle stock's move %"]
            out.append("**Strongest industries:** " + ", ".join(f"{name[i]} ({move[i]:+.2f}%)" for i in range(3)) + ". **Weakest:** " + ", ".join(f"{name[i]} ({move[i]:+.2f}%)" for i in range(len(kinds) - 1, len(kinds) - 4, -1)) + ".")
    for who, words in (("FII", "Foreign funds"), ("DII", "Indian funds")):
        if flow := facts["cash_flow"].get(who):
            out.append(f"**{words}:** bought shares for ₹{flow['bought']:,.0f} crore and sold for ₹{flow['sold']:,.0f} crore: {'more bought' if flow['net'] > 0 else 'more sold'} by ₹{abs(flow['net']):,.0f} crore.")
    if facts["fo_ban"]:
        out.append(f"**No new futures or options positions allowed that day in:** {', '.join(sorted(facts['fo_ban']))}.")
    return out


def _bold(text: str) -> str:
    """Safe HTML of a line whose **words** are bold."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))


def _cell(v: Any) -> str:
    """One field; GAINED on green, LOST on red."""
    if pd.isna(v):
        return "<td></td>"
    text = f"{v:,.2f}" if isinstance(v, float) else f"{v:,}" if isinstance(v, int) else str(v)
    colour = {"GAINED": "#c8e6c9", "LOST": "#ffcdd2"}.get(text)
    return f"<td style='background-color:{colour}'><b>{text}</b></td>" if colour else f"<td>{html.escape(text)}</td>"


def _html(table: pd.DataFrame) -> str:
    """A plain table a document can hold."""
    head = "".join(f"<th style='background-color:#eceff1'>{html.escape(str(c))}</th>" for c in table.columns)
    body = "".join("<tr>" + "".join(_cell(v) for v in row) + "</tr>" for row in table.itertuples(index=False))
    return f"<table border='1' cellpadding='4'><tr>{head}</tr>{body}</table>"


def in_short(facts: Facts, prices: pd.DataFrame, rows: pd.DataFrame, models: pd.DataFrame) -> list[str]:
    """The day in four lines."""
    out, nifty = [], next((v for n, v in facts["index_close"].items() if n.casefold() == "nifty 50" and v[1] is not None), None)
    if nifty:
        out.append(f"**Market:** NIFTY {'rose' if nifty[1] > 0 else 'fell' if nifty[1] < 0 else 'stood still:'} {abs(nifty[1]):.2f}%" + (f"; {int((prices['change %'] > 0).sum())} of {len(prices)} stocks rose." if len(prices) else "."))
    real = rows[(rows["_model"] != "coin") & rows["result %"].astype(float).notna()]
    if len(real):
        gains = real["result %"].astype(float)
        out.append(f"**Program:** {len(real)} pretend trades, {int((gains > 0).sum())} gained and {int((gains <= 0).sum())} lost, together ₹{real['rupees'].astype(float).sum():+,.0f}.")
    candle = models[models["_model"].isin(CANDLES)]
    for title, which in (("Candles that gained", "GAINED"), ("Candles that lost", "LOST")):
        some = candle[candle["result"] == which]
        out.append(f"**{title}:** " + (", ".join(f"{r['model'].removeprefix('Candle: ')} ({r['average trade %']:+.2f}% a trade)" for _, r in some.iterrows()) or "none") + ".")
    return out


def document(day: dt.date, facts: Facts, prices: pd.DataFrame, nifty: pd.DataFrame | None, rows: pd.DataFrame, stats: Mapping[str, Any] | None, models: pd.DataFrame, missing: Sequence[str]) -> str:
    """The day as a document to read."""
    real, title = rows[rows["_model"] != "coin"], f"Market diary, {day:%A %d %B %Y}"
    points = lambda some: "<ul>" + "".join(f"<li>{_bold(p)}</li>" for p in some) + "</ul>"          # noqa: E731
    out = [f"<h1>{title}</h1>", "<p>Written by the program for Kiran alone. All trades are pretend: no order was sent. Nothing here is advice.</p>"]
    if missing:
        out.append(f"<p><b>Missing in this diary:</b> {html.escape(', '.join(missing))}.</p>")
    out += ["<h2>In short</h2>", points(in_short(facts, prices, rows, models)), "<h2>1. The market</h2>", points(market_points(facts, prices, nifty))]
    if len(prices):
        short = ["stock", "change %", "last price", "industry", "company news of the day"]
        ordered = prices.sort_values("change %", kind="stable")
        out += ["<h3>Ten largest rises</h3>", _html(ordered[ordered["change %"] > 0].iloc[::-1][short].head(10)), "<h3>Ten largest falls</h3>", _html(ordered[ordered["change %"] < 0][short].head(10))]
    out.append("<h2>2. How the program traded</h2>")
    out.append(f"<p>Thirteen models and a coin toss followed every F&amp;O stock. At the end of each five-minute candle from {view._clock(pm.FROM * pm.FIVE + pm.FIVE)} to {view._clock(lp.LAST_SIGNAL)} each model looked for its pattern. When it was there, the trade began one minute later at the real waiting orders, with ₹{lp.VALUE / 1e5:g} lakh of pretend money. "
               f"It left at its stop, at its target ({pm.REWARD:g} times the distance of the stop), or at {view._clock(lp.OUT)}. All results are after taxes, charges and broker.</p>")
    if real.empty:
        out.append("<p><b>The program made no trade that day.</b></p>")
    else:
        said = [view.words(rows, "that day")]
        if day < lp.START:
            said.append("This was a trial day of the program: it began late and does not count for the test.")
        if verdict := view.counted(day, stats)[1]:
            said.append(verdict.replace("The trades below are shown as they were.", "").strip())
        out += [points([*said, *view.observation(rows, (stats or {}).get("market"))])]
        shown = ["model", "result", "average trade %", "trades", "gained", "lost", "rupees", "against the coin toss", "days so far, gained / lost"]
        candle = models["_model"].isin(CANDLES)
        out += ["<h2>3. The candles: which gained and which lost</h2>", _html(models[candle][shown]), "<h3>What each candle is, and its best and worst trade</h3>",
                points([f"**{r['model']}:** {r.iloc[1]}. Best: {r['best trade']}. Worst: {r['worst trade']}." if r["best trade"] else f"**{r['model']}:** {r.iloc[1]}. No finished trade." for _, r in models[candle].iterrows()]),
                "<h2>4. The other models and the coin toss</h2>", _html(models[~candle][shown]),
                f"<p>The coin toss buys or sells by luck alone. A candle that did not do better than it showed nothing that day, even with a gain. One day proves nothing: on every day some model is first by luck. The test is judged once, after 120 whole days. \"Days so far\" counts every finished day since {dt.date(2026, 12, 28):%d %B %Y}, also days that do not count for the test.</p>"]
    out += ["<h2>5. Where the rest is</h2>", "<p>In the same folder: the workbook with every trade and the day prices, and the one-minute prices of the F&amp;O stocks.</p>"]
    return f"<html><head><meta charset='utf-8'><title>{title}</title></head><body>{''.join(out)}</body></html>"


def workbook(tables: Mapping[str, pd.DataFrame]) -> bytes:
    """The tables as one Excel file, the first row fixed."""
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as book:
        for name, table in tables.items():
            table.to_excel(book, sheet_name=name, index=False)
            sheet = book.sheets[name]
            sheet.freeze_panes = "B2"
            for cells in sheet.iter_cols(max_row=min(sheet.max_row, 60)):
                sheet.column_dimensions[cells[0].column_letter].width = min(60, max(len(str(c.value or "")) for c in cells) + 2)
    return out.getvalue()


def minutes_file(bars: Mapping[str, pd.DataFrame], day: dt.date) -> bytes:
    """The one-minute prices as a zipped table that Excel opens."""
    parts = [b[["Open", "High", "Low", "Close", "Volume"]].assign(stock=s, time=b.index.strftime("%H:%M")) for s, b in bars.items() if len(b)]
    table = pd.concat(parts)[["stock", "time", "Open", "High", "Low", "Close", "Volume"]] if parts else pd.DataFrame()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
        box.writestr(zipfile.ZipInfo(f"{day} one-minute prices.csv", (day.year, day.month, day.day, 0, 0, 0)), table.to_csv(index=False), zipfile.ZIP_DEFLATED)
    return out.getvalue()


# ---------------------------------------------------------------- the evening
def make(repo: Any, token: str, drive: DriveArchive, day: dt.date, today: dt.date, *, again: bool = False, kept: int = 0) -> dict[str, Any]:
    """Write the diary of `day`; counts for the log. {"status": "DONE BEFORE" or "WAITS" ...} when there is nothing to write now."""
    import nse_industry
    top = pd_drive.folder(drive, FOLDER, USE)
    key = f"{day}/document"
    if not again and pd_drive.proven(pd_drive.find(drive, key)):
        return {"status": "DONE BEFORE", "day": str(day)}
    with repo.connect() as conn:
        facts = facts_of(conn.execute(FACTS_SQL, (day,)).fetchall())
        trades = dict(conn.execute(lp.LIVE_SQL, (day,)).fetchall())
        stored = conn.execute(lp.DAYS_SQL, (lp.LANE, lp.VERSION, day + dt.timedelta(days=1))).fetchall()
    missing = [words for kind, words in NEEDED.items() if not facts[kind]]
    rows, stats = view.standing(trades, {}), next((s[0] for d, _, s in stored if d == day and s), None)
    if stats is None:
        missing.append("the end of the program's trading day")
    if missing and today == day:
        return {"status": "WAITS", "day": str(day), "missing": len(missing)}
    if not facts["fo_ban_file"]:
        missing.append("the list of stocks without new futures or options")
    if not kept:
        missing.append("the copy of the kept price files")
    fno, stocks = past.stock_keys(repo, day), nse_industry.members()
    codes = {s: k.partition("|")[2] for s, k in fno.items()}
    stocks = {s: m | ({"isin": codes[s]} if s in codes else {}) for s, m in stocks.items()}          # today's code after a split
    found = day_prices(token, stocks, day, today)
    now = dt.datetime.now(iv.IST)
    bars = many(lambda k: orb.fetch_minutes(None, token, k, day, now=now), {**{n: mh.INDEX_KEYS[n] for n in INDICES}, **fno})
    bars = {s: b for s, b in bars.items() if len(b)}
    for got, wanted, words in ((len(found), len(stocks), "day prices"), (sum(len(b) >= WHOLE for b in bars.values()), len(fno) + len(INDICES), "whole one-minute prices")):
        if got < LEAST * wanted:
            if today == day:
                raise RuntimeError(f"{words} of {got} of {wanted} only")
            missing.append(f"{words} of {wanted - got} of {wanted}")
    if today == day:          # the whole day for the pages' short RSI tomorrow; the table takes today's rows only
        day_minutes.store(repo, day, {s: {at.hour * 60 + at.minute - 555: tuple(map(float, row)) for at, row in zip(b.index, b[["Open", "High", "Low", "Close", "Volume"]].to_numpy(), strict=True)} for s, b in bars.items() if s in fno}, 375)
    prices = price_table(found, stocks, list(fno), facts)
    models = model_table(rows, stored)
    index = pd.DataFrame([{"index": n, "close": v[0], "change %": v[1], "price to earnings": v[2]} for n, v in facts["index_close"].items()])
    market = [re.sub(r"\*\*", "", p) for p in [*market_points(facts, prices, bars.get("NIFTY 50")), *view.observation(rows, (stats or {}).get("market"))]]
    month = pd_drive.folder(drive, f"{day:%Y-%m}", f"{USE}-{day:%Y-%m}", top)
    book = workbook({"What happened": pd.DataFrame({"what happened": market}), "Candles and models": models.drop(columns="_model"), "All trades": trade_table(trades, rows), "Day prices": prices, "Industries": industries(prices) if len(prices) else prices, "Indices": index})
    pd_drive.store(drive, month, f"{day} Trades and prices.xlsx", book, f"{day}/workbook", XLSX)
    pd_drive.store(drive, month, f"{day} One-minute prices.zip", minutes_file(bars, day), f"{day}/minutes", "application/zip")
    text = document(day, facts, prices, bars.get("NIFTY 50"), rows, stats, models, missing)
    pd_drive.store(drive, month, f"{day} Market diary", text.encode(), key, "text/html", words=[f"Market diary, {day:%A %d %B %Y}", "Where the rest is"])
    return {"status": "WRITTEN", "day": str(day), "trades": len(rows), "day_prices": len(prices), "minute_stocks": len(bars), "missing": len(missing)}


def keep_price_files(drive: DriveArchive, files: Path) -> int:
    """Copy the price files the evening jobs keep between runs; one that is there with the same bytes is not sent again."""
    paths = sorted(files.glob("*.parquet")) if files.is_dir() else []
    if paths:
        place = pd_drive.folder(drive, "Price files", f"{USE}-price-files", pd_drive.folder(drive, FOLDER, USE))
        for path in paths:
            pd_drive.store(drive, place, path.name, path.read_bytes(), f"prices/{path.name}", "application/vnd.apache.parquet")
    return len(paths)


def main(argv: Sequence[str] | None = None) -> int:
    """Needs DATABASE_URL, UPSTOX_ANALYTICS_TOKEN and DRIVE_OAUTH_TOKEN_JSON. 0: written, there already, or it waits for the evening's facts; 1: broke off; 2: not set up."""
    import fundamental_load as fl
    import weak_live
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", type=dt.date.fromisoformat, help="another day than the newest finished one")
    parser.add_argument("--again", action="store_true", help="make a day that is there already anew")
    parser.add_argument("--files", type=Path, default=Path("live_days"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    env = os.environ
    url, token = env.get("DATABASE_URL", ""), env.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if not (url and token and env.get("DRIVE_OAUTH_TOKEN_JSON")):
        log.error("DATABASE_URL, UPSTOX_ANALYTICS_TOKEN and DRIVE_OAUTH_TOKEN_JSON are required")
        return 2
    now = dt.datetime.now(iv.IST)
    day = args.day or weak_live.last_session(now)
    if closed_day(day) or day > weak_live.last_session(now):
        log.error("no finished session on that day")
        return 2
    drive = None
    try:
        drive = DriveArchive(credentials(json.loads(env["DRIVE_OAUTH_TOKEN_JSON"])), "root")
        kept = keep_price_files(drive, args.files)          # first: they do not depend on the day
        out = make(fl.Db(url), token, drive, day, now.date(), again=args.again, kept=kept)
        log.info("%s", json.dumps(out | {"price_files": kept}, sort_keys=True))
    except (ArchiveError, RuntimeError) as exc:
        log.error("broke off: %s", exc if type(exc) in (ArchiveError, RuntimeError) else type(exc).__name__)
        return 1
    except Exception as exc:          # a library's text could carry an address or a key
        log.error("broke off: %s", type(exc).__name__)
        return 1
    finally:
        if drive is not None:
            drive.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

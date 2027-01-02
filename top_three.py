"""PREREG45: up to three stocks a day with a direction, from company facts, by a model that learns from new days only. Rules fixed in PREREG45_TOP_THREE_2027-01-02.md. The same file on both branches; pure but for `facts`, `rows` and `store`.

Failure model (written before the code):
- A late run would know the session: the caller stores only before 09:00 of the next session; a stored day is never changed, a missed one not filled in.
- The weights could know their own outcome: they come only from stored days whose five sessions are over on the last finished session.
- A split inside the five sessions looks like a crash: a step outside JUMP leaves that stock's outcome out.
- The same disclosure is told again days later: a promoter's trade counts from the day it was first told.
- A stock that stopped trading has no outcome: its call is closed without a result and counted as such, never dropped.
- Two rows of one filing (v2, v3) or another basis would make a profit jump: both quarters are of one basis, one row each.
- A group of facts that could not be read must not pass for "no news": an empty answer of a daily kind, or no delivery of the day itself, ends the run.
- A results meeting that was moved stands in older readings of the calendar: for each date the newest reading up to that date speaks.
- A session the provider left out would shift every end: `sessions` is the exchange's own calendar; what is missing in it stays blank.
- Calls of the last days of June end in July: until they are over, rows without calls keep only their ends. The verdict does not read those. The table takes no row without a member: such a row holds one empty member and is read as none.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

VERSION, LANE = "prereg45-v1", "models"
BEGIN, END = dt.date(2027, 1, 1), dt.date(2027, 6, 30)
HOLD, CALLS, LEAST_SCORE, LEAST_TRADE, COST = 5, 3, 0.03, 5e7, 0.5
SPREAD, SAME, CUT, JUMP = 0.05, 15.0, 3.0, (0.74, 1.35)
# reason -> (start, what it says for the stock, what it says against it)
REASONS: dict[str, tuple[float, str, str]] = {
    "owners_buy": (0.020, "its own promoters bought shares", "its own promoters bought shares"),
    "owners_sell": (0.0, "its own promoters sold shares", "its own promoters sold shares"),
    "profit": (0.020, "profit higher than a year before", "profit lower than a year before"),
    "order": (0.010, "won an order", "won an order"),
    "grows": (0.010, "adds capacity or starts a new plant", "adds capacity or starts a new plant"),
    "trouble": (-0.030, "trouble reported to the exchange", "trouble reported to the exchange"),
    "results_jump": (0.030, "jumped after its results", "dropped after its results"),
    "jump": (0.010, "rose far more than usual on heavy volume", "fell far more than usual on heavy volume"),
    "big_buyers": (0.010, "big deals: more bought than sold", "big deals: more sold than bought"),
    "delivery": (0.010, "rose while more shares than usual were kept", "fell while more shares than usual were kept"),
    "strength": (0.015, "among the stronger stocks of the year", "among the weaker stocks of the year")}
PRICE_ONLY = {"jump", "delivery", "strength"}
ORDER, GROWS = ("won an order",), ("adds capacity", "a new plant or site starts")
TROUBLE = ("the auditor resigned", "forensic audit", "missed a payment to lenders", "fraud, default or arrest reported", "insolvency proceedings in the news", "results are late", "work stopped at a plant or site", "the chief executive, managing director or finance chief leaves")

SQL = {
    "owners": "SELECT symbol, sum(value) FROM (SELECT symbol, key, max(value) AS value, min(trade_date) AS first FROM quant_app.exchange_daily_facts WHERE kind = 'owner_trade' AND symbol <> '*' GROUP BY symbol, key) t WHERE first > %(month)s GROUP BY symbol",
    "notices": "SELECT symbol, detail->>'what', trade_date FROM quant_app.exchange_daily_facts WHERE kind = 'notice' AND trade_date > %(fortnight)s",
    "deals": "SELECT symbol, sum(CASE WHEN detail->>'side' = 'BUY' THEN qty ELSE -qty END) FROM quant_app.exchange_daily_facts WHERE kind IN ('bulk_deal', 'block_deal') AND trade_date > %(week)s GROUP BY symbol",
    "delivery": "SELECT trade_date, symbol, value FROM quant_app.exchange_daily_facts WHERE kind = 'delivery' AND trade_date > %(two_months)s",
    "meetings": "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'results_date' AND trade_date > %(week)s ORDER BY observed_at",
    "profits": "SELECT symbol, basis, period_end, (lines->>'net_profit')::float8, available_at::date FROM quant_app.fundamental_filings WHERE period_type = 'quarterly' AND statement = 'profit-loss' AND lines->>'net_profit' IS NOT NULL ORDER BY source"}
NEEDED = ("owners", "notices", "delivery", "meetings", "profits")          # a week without a single big deal is possible, without these never
ROWS_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"
PAGE_SQL = "SELECT list_date, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"
INSERT_SQL = """INSERT INTO quant_app.ranked_lists (lane, version, list_date, members, universe, observed_at)
VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s) ON CONFLICT (lane, version, list_date) DO NOTHING"""
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
Frame = pd.DataFrame


def _held(value: Any) -> Any:
    """A json column as the driver gave it."""
    return json.loads(value) if isinstance(value, str) else value


def facts(conn: Any, day: dt.date) -> dict[str, list[tuple]]:
    """What is stored about the companies for the morning after `day`. RuntimeError when a kind that is never empty is."""
    back = {"week": day - dt.timedelta(days=7), "fortnight": day - dt.timedelta(days=14), "month": day - dt.timedelta(days=30), "two_months": day - dt.timedelta(days=60)}
    found = {name: list(conn.execute(sql, back).fetchall()) for name, sql in SQL.items()}
    if empty := [n for n in NEEDED if not found[n]]:
        raise RuntimeError("no " + ", ".join(empty) + " stored")
    if not any(row[0] == day for row in found["delivery"]):
        raise RuntimeError("no delivery of the day itself stored")
    return found


def met(readings: Sequence[tuple], days: Sequence[dt.date]) -> set[str]:
    """The stocks with a results meeting on one of `days`, by the newest reading of the calendar up to that date. `readings`: (date, {stock: dates}), the oldest first."""
    out: set[str] = set()
    for day in days:
        until = [_held(calendar) for read, calendar in readings if read <= day]
        out |= {s for s, dates in until[-1].items() if day.isoformat() in dates} if until else set()
    return out


def profit_change(rows: Sequence[tuple], day: dt.date, until: dt.date) -> dict[str, float]:
    """{stock: the newest quarter's profit against the same quarter a year before, -1 to 1}, told up to `until`, the morning of the run, and not more than 60 days before `day`; consolidated where both quarters are."""
    held: dict[tuple[str, str], dict[dt.date, tuple[float, dt.date]]] = {}
    for stock, basis, quarter, profit, told in rows:
        if told <= until:
            held.setdefault((stock, basis), {})[quarter] = (float(profit), told)
    out: dict[str, float] = {}
    for (stock, _), quarters in sorted(held.items(), key=lambda x: x[0][1] == "consolidated"):          # consolidated last, so it stays
        newest = max(quarters)
        now, told = quarters[newest]
        before = next((p for q, (p, _) in quarters.items() if 360 <= (newest - q).days <= 371), None)
        if before is not None and (day - told).days <= 60 and abs(now) + abs(before) > 0:
            out[stock] = (now - before) / (abs(now) + abs(before))
    return out


def reasons(f: Mapping[str, Frame], found: Mapping[str, Sequence[tuple]], until: dt.date) -> Frame:
    """stocks x REASONS, and "swing" (the usual five-session swing of the lead) and "trade" (usual rupees a day), for the last session of the frames O, C, V. Only stocks that traded then and have both."""
    close, volume, day = f["C"], f["V"], f["C"].index[-1].date()
    ratio = close / close.shift()
    step = (ratio - 1.0).where((ratio >= JUMP[0]) & (ratio <= JUMP[1]))
    own = step.sub(step.mean(axis=1), axis=0)
    usual = own.shift().rolling(60, min_periods=60).std().iloc[-1]
    out = pd.DataFrame(0.0, index=close.columns, columns=list(REASONS))
    of = lambda pairs: pd.Series(dict(pairs), dtype=float).reindex(out.index).fillna(0.0)          # noqa: E731
    owners = of((s, float(v)) for s, v in found["owners"])
    out["owners_buy"], out["owners_sell"] = (owners > 0).astype(float), (owners < 0).astype(float)
    out["profit"] = of(profit_change(found["profits"], day, until).items())
    week = day - dt.timedelta(days=7)
    for name, said, since in (("order", ORDER, week), ("grows", GROWS, week), ("trouble", TROUBLE, None)):
        out[name] = of((s, 1.0) for s, what, told in found["notices"] if what in said and (since is None or told > since))
    size, heavy = own.iloc[-1] / usual.where(usual > 0), volume.iloc[-1] / volume.shift().rolling(20, min_periods=20).mean().iloc[-1]
    jump = (size / 4.0).clip(-1.0, 1.0).where((size.abs() >= 2.0) & (heavy >= 2.0), 0.0).fillna(0.0)
    told = pd.Series(out.index.isin(list(met(found["meetings"], [d.date() for d in close.index[-2:]]))), index=out.index)
    out["results_jump"], out["jump"] = jump.where(told, 0.0), jump.where(~told, 0.0)
    shares = volume.rolling(60, min_periods=40).median().iloc[-1]
    out["big_buyers"] = (of((s, float(q or 0.0)) for s, q in found["deals"]) / shares.where(shares > 0)).clip(-1.0, 1.0).fillna(0.0)
    kept = pd.DataFrame(found["delivery"], columns=["day", "stock", "share"]).astype({"share": float}).pivot_table(index="day", columns="stock", values="share").sort_index()
    if day in kept.index:
        before = kept.loc[:day].iloc[:-1].iloc[-20:]
        more = ((kept.loc[day] - before.mean()) / before.std().where(lambda x: x > 0)).where(before.notna().sum() >= 15)
        out["delivery"] = ((more / 3.0).clip(0.0, 1.0).reindex(out.index) * np.sign(own.iloc[-1])).fillna(0.0)
    held = close.ffill()
    if len(held) > 252:
        odd = ((ratio < JUMP[0]) | (ratio > JUMP[1])).iloc[-252:].any()
        whole = (step.iloc[-252:].notna().sum() >= 240) & ~odd          # a year with an unexplained jump or long gaps has no place
        out["strength"] = ((held.iloc[-21] / held.iloc[-253]).where(whole).rank(pct=True) * 2.0 - 1.0).fillna(0.0)
    out["swing"], out["trade"] = usual * HOLD ** 0.5, (close * volume).rolling(60, min_periods=40).median().iloc[-1]
    return out[close.iloc[-1].notna() & (volume.iloc[-1] > 0) & (out["swing"] > 0) & out["trade"].notna()]


def outcome(f: Mapping[str, Frame], day: dt.date, stocks: Sequence[str]) -> Frame | None:
    """What came of `day`'s stocks: "entry", "exit", "made" and "lead" over the average of them (parts of 1); blank where unknown. None while its five sessions are not over, or when the day is no session of the frames."""
    close, opens = (f[k].reindex(columns=list(stocks)) for k in ("C", "O"))
    at = next((n for n, d in enumerate(close.index) if d.date() == day), None)
    if at is None or at + HOLD >= len(close):
        return None
    span, before = close.iloc[at + 1:at + 1 + HOLD], close.iloc[at:at + HOLD].to_numpy()
    steps = np.concatenate([span.to_numpy() / before, opens.iloc[at + 1:at + 1 + HOLD].to_numpy() / before])
    with np.errstate(invalid="ignore"):
        fine = ((steps >= JUMP[0]) & (steps <= JUMP[1])).all(axis=0)
    out = pd.DataFrame({"entry": opens.iloc[at + 1], "exit": span.iloc[-1]})
    out[~fine] = np.nan
    out["made"] = out["exit"] / out["entry"] - 1.0
    out["lead"] = out["made"] - out["made"].mean()
    return out


def learn(days: Sequence[tuple[Sequence[Mapping[str, Any]], Frame]]) -> pd.Series:
    """The weights after these finished days: (stored members, their `outcome`)."""
    names = list(REASONS)
    start = np.array([REASONS[n][0] for n in names])
    left, right = np.eye(len(names)) / SPREAD ** 2, start / SPREAD ** 2
    for members, came in days:
        x = np.array([[float(m["f"].get(n, 0.0)) for n in names] for m in members])
        y = (came["lead"].reindex([m["s"] for m in members]).to_numpy() / np.array([float(m["w"]) for m in members])).clip(-CUT, CUT)
        known = np.isfinite(y)
        left, right = left + x[known].T @ x[known] / SAME, right + x[known].T @ y[known] / SAME
    return pd.Series(np.linalg.solve(left, right), index=names)


def chance(score: float) -> float:
    """In 100: how often a stock with this score does better (or, below 0, worse) than the average one, if the weights are right."""
    return 100.0 * statistics.NormalDist().cdf(abs(score))


def choose(table: Frame, weights: pd.Series, taken: set[str]) -> list[dict[str, Any]]:
    """The day's calls: {"s", "side" 1 or -1, "score", "chance", "why": [[reason, its part, its value]]}, the strongest first."""
    parts = table[list(REASONS)] * weights
    score, out = parts.sum(axis=1), []
    for stock in score.abs().sort_values(ascending=False, kind="stable").index:
        if len(out) == CALLS or abs(score[stock]) < LEAST_SCORE:
            break
        side = 1 if score[stock] > 0 else -1
        why = [[n, round(float(v), 4)] for n, v in (parts.loc[stock] * side).sort_values(ascending=False).items() if v >= 0.001]
        if stock in taken or table.at[stock, "trade"] < LEAST_TRADE or len(why) < 2 or all(n in PRICE_ONLY for n, _ in why):
            continue
        out.append({"s": stock, "side": side, "score": round(float(score[stock]), 4), "chance": round(chance(score[stock]), 1), "why": [[n, v * side, round(float(table.at[stock, n]), 3)] for n, v in why]})
    return out


def ended(f: Mapping[str, Frame], stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Mapping[str, Any]]]) -> tuple[list[tuple], list[dict[str, Any]], list[list[Any]]]:
    """(all finished days for `learn`, the calls that ended and were not told yet, [[day, rank correlation, stocks]] of the days not told yet)."""
    told = {d for _, _, more in stored for d, *_ in more["order"]}
    days, done, order = [], [], []
    for day, members, more in stored:
        came = outcome(f, day, [m["s"] for m in members]) if members else None          # a row of July holds only ends
        if came is None:
            continue
        days.append((members, came))
        if day.isoformat() in told:
            continue
        pair = pd.DataFrame({"score": [float(m["m"]) for m in members], "lead": came["lead"].to_numpy()}).dropna().rank()
        corr = pair["score"].corr(pair["lead"]) if len(pair) > 2 else math.nan
        order.append([day.isoformat(), None if math.isnan(corr) else round(float(corr), 4), len(pair)])
        for call in more["calls"]:
            row = came.loc[call["s"]] if call["s"] in came.index else pd.Series(dtype=float)
            good = bool(len(row)) and math.isfinite(row["made"])
            done.append({"day": day.isoformat(), "s": call["s"], "side": call["side"], "entry": round(float(row["entry"]), 2) if good else None, "exit": round(float(row["exit"]), 2) if good else None,
                         "made": round(100.0 * float(row["made"]), 2) if good else None, "lead": round(100.0 * float(row["lead"]), 2) if good else None})
    return days, done, order


def on(f: Mapping[str, Frame], sessions: Sequence[dt.date]) -> dict[str, Frame]:
    """The frames with a row for every session, blank where the provider left it out."""
    return {k: v.reindex(pd.DatetimeIndex(sessions)) for k, v in f.items()}


def make(f: Mapping[str, Frame], found: Mapping[str, Sequence[tuple]], stored: Sequence[tuple[dt.date, Any, Any]], ranges: Mapping[str, tuple[float, float]], sessions: Sequence[dt.date], until: dt.date) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(members, the day's book) for the last session. `ranges`: {stock: (low, high)} of the next five sessions in rupees. `sessions`: every session the exchange held, up to the last one of the frames."""
    table = reasons(f, found, until)
    days, done, order = ended(on(f, sessions), stored)
    weights = learn(days)
    runs = set(sessions[-HOLD:])          # a call of these days still runs
    taken = {c["s"] for day, _, more in stored if day in runs for c in more["calls"]}
    calls = choose(table, weights, taken)
    for call in calls:
        call["p"] = round(float(f["C"][call["s"]].iloc[-1]), 2)
        if call["s"] in ranges:
            call["low"], call["high"] = (round(float(v), 2) for v in ranges[call["s"]])
    score = (table[list(REASONS)] * weights).sum(axis=1)
    members = [{"s": s, "f": {n: round(float(table.at[s, n]), 3) for n in REASONS if abs(table.at[s, n]) >= 0.0005}, "w": round(float(table.at[s, "swing"]), 5), "m": round(float(score[s]), 5)} for s in table.index]
    return members, {"calls": calls, "weights": {n: round(float(v), 4) for n, v in weights.items()}, "learned": len(days), "done": done, "order": order}


def rows(conn: Any) -> list[tuple[dt.date, Any, Any]]:
    """[(day, members, book)] of all stored days, the oldest first."""
    return [(day, [m for m in _held(members) if m], _held(book)[0]) for day, members, book in conn.execute(ROWS_SQL, (LANE, VERSION)).fetchall()]


def store(repo: Any, f: Mapping[str, Frame], ranges: Mapping[str, tuple[float, float]], in_time: Callable[[], bool], now: dt.datetime, least: int, sessions: Sequence[dt.date], dry: bool = False) -> str:
    """Make and keep the last session's row; after END only the ends of calls that still ran. STORED, ALREADY STORED, TOO LATE, NOT ITS TIME, or with `dry` what it would hold, in counts only."""
    day = f["C"].index[-1].date()
    if day < BEGIN:
        return "NOT ITS TIME"
    with repo.connect() as conn:
        stored = [r for r in rows(conn) if r[0] < day]
        if day > END:
            _, done, order = ended(on(f, sessions), stored)
            if not order:
                return "NOT ITS TIME"
            members, book = [], {"calls": [], "weights": stored[-1][2]["weights"], "learned": stored[-1][2]["learned"], "done": done, "order": order}
        else:
            members, book = make(f, facts(conn, day), stored, ranges, sessions, now.astimezone(IST).date())
        if day <= END and len(members) < least:
            raise RuntimeError(f"only {len(members)} stocks, {least} needed")
        if dry:
            have = {n: sum(n in m["f"] for m in members) for n in REASONS}
            return f"{len(members)} stocks, {len(book['calls'])} calls, {sum(abs(m['m']) >= LEAST_SCORE for m in members)} strong enough; stocks with each reason: {have}"
        if not in_time():
            return "TOO LATE"
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, (LANE, VERSION, day, json.dumps(members or [{}]), json.dumps([book]), now))
            new = cur.rowcount
        conn.commit()
    return "STORED" if new else "ALREADY STORED"


def verdict(books: Sequence[Mapping[str, Any]], today: dt.date, interval: Callable[..., tuple[float, float]]) -> dict[str, Any]:
    """{"order", "calls"}: COUNTING until END, then PASSED or NOT SHOWN, by the registered rules. `books`: of the days up to END only. `interval`: `ranked_lists.interval`."""
    order = [c for b in books for _, c, _ in b["order"] if c is not None]
    by_day: dict[str, list[float]] = {}
    for call in (c for b in books for c in b["done"] if c["lead"] is not None):
        by_day.setdefault(call["day"], []).append(call["side"] * call["lead"])
    gains, many = [float(np.mean(v)) - COST for _, v in sorted(by_day.items())], sum(map(len, by_day.values()))
    out: dict[str, Any] = {"days": len(order), "judged": many}
    for name, line, enough in (("order", order, len(order) >= 60), ("calls", gains, many >= 60 and len(gains) >= 30)):
        out[name] = "COUNTING" if today < END else "PASSED" if enough and interval(np.asarray(line), (5, 10, 21), 20270145)[0] > 0 else "NOT SHOWN"
    return out

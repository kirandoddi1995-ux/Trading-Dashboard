"""PREREG46: do stocks that fell just before their results come back over the results days? Counted on new days only. Rules fixed in PREREG46_RESULTS_REBOUND_2027-01-03.md. The same file on both branches; pure but for `calendar`, `rows` and `store`.

Failure model (written before the code):
- A late run would know the opening: the caller stores only before 09:00 of the next session; a stored day is never changed, a missed one not filled in.
- A results meeting is moved: the newest reading of the calendar on the morning of the list speaks; a case already stored stays, as it was known then.
- An old calendar would miss most meetings and look like a quiet day: without a reading of the last session's date or later the run ends.
- A meeting on a Saturday or a holiday has no session of its own: its day is the first session from that date on.
- The fall before the results could hold a split: a step outside JUMP leaves the stock out; inside the three days held it leaves the case without a figure, and it is counted as such.
- The usual swing must not know the fall itself: it comes from the sixty sessions before those three.
- A stock that stopped trading has no end: the case is closed without a figure, never dropped.
- A session the provider left out would shift every end: `sessions` is the exchange's own calendar; what is missing in it stays blank, and with one of the last four blank no stock has a whole past: the run says so and stores nothing.
- Cases of the last days of June end in July: they are followed to their end, the verdict does not read them.
- The table takes no row without a member: a day without a case is kept as one empty member and read as none.
- One busy day holds many cases, a quiet one a single case: every case counts the same, and the chance is drawn over whole days.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

VERSION, LANE = "prereg46-v1", "models"
BEGIN, END = dt.date(2027, 1, 1), dt.date(2027, 6, 30)
FELL, HOLD, USUAL = 3, 3, 60          # sessions of the move before; held: the one before the results, theirs, the one after; sessions of the usual swing
EDGE, CUT, JUMP = 0.84, 3.0, (0.74, 1.35)          # 0.84 usual swings either way: about the outer fifth on each side
LEAST_TRADE, COST, DAYS = 5e7, 0.5, 25
CASES, CALLS = 300, 60          # without so many, no verdict
CALENDAR_SQL = "SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'results_date' AND trade_date >= %s AND trade_date <= %s ORDER BY trade_date DESC, observed_at DESC LIMIT 1"
ROWS_SQL = "SELECT list_date, members, universe FROM quant_app.ranked_lists WHERE lane = %s AND version = %s ORDER BY list_date"
INSERT_SQL = """INSERT INTO quant_app.ranked_lists (lane, version, list_date, members, universe, observed_at)
VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s) ON CONFLICT (lane, version, list_date) DO NOTHING"""
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
Frame = pd.DataFrame


def _held(value: Any) -> Any:
    """A json column as the driver gave it."""
    return json.loads(value) if isinstance(value, str) else value


def calendar(conn: Any, day: dt.date, until: dt.date) -> dict[str, list[str]]:
    """{stock: dates of its results meetings} by the newest reading from `day` to `until`. RuntimeError without one."""
    row = conn.execute(CALENDAR_SQL, (day, until)).fetchone()
    if row is None:
        raise RuntimeError("no results calendar read since the last session")
    return _held(row[1])


def soon(meetings: Mapping[str, Sequence[str]], first: dt.date, second: dt.date) -> dict[str, str]:
    """{stock: date} of those whose results belong to the session `second`: a meeting after the session `first` and not after `second`."""
    found = {s: [d for d in dates if first.isoformat() < d <= second.isoformat()] for s, dates in meetings.items()}
    return {s: min(d) for s, d in found.items() if d}


def moves(f: Mapping[str, Frame]) -> Frame:
    """For each stock with a whole past: "z", its lead over the average stock in the last FELL sessions in usual swings; "w", the usual swing of its lead over HOLD sessions; "trade", usual rupees a day; "p", the last close."""
    close, volume = f["C"], f["V"]
    ratio = close / close.shift()
    step = (ratio - 1.0).where((ratio >= JUMP[0]) & (ratio <= JUMP[1]))
    own = step.sub(step.mean(axis=1), axis=0)
    usual = own.iloc[-FELL - USUAL:-FELL].std().where(own.iloc[-FELL - USUAL:-FELL].notna().sum() >= USUAL * 0.9)
    out = pd.DataFrame({"z": own.iloc[-FELL:].sum(min_count=FELL) / (usual * FELL ** 0.5), "w": usual * HOLD ** 0.5,
                        "trade": (close * volume).rolling(USUAL, min_periods=40).median().iloc[-1], "p": close.iloc[-1]})
    return out[(usual > 0) & (volume.iloc[-1] > 0)].dropna()


def cases(f: Mapping[str, Frame], meetings: Mapping[str, Sequence[str]], first: dt.date, second: dt.date) -> list[dict[str, Any]]:
    """The morning's cases: stocks whose results belong to the second session from now. "side": 1 fell before them, -1 rose, 0 neither."""
    table, due = moves(f), soon(meetings, first, second)
    table = table[(table["trade"] >= LEAST_TRADE) & table.index.isin(list(due))].sort_values("z", kind="stable")
    return [{"s": s, "on": due[s], "z": round(float(r.z), 3), "w": round(float(r.w), 5), "p": round(float(r.p), 2), "side": 1 if r.z <= -EDGE else -1 if r.z >= EDGE else 0} for s, r in table.iterrows()]


def outcome(f: Mapping[str, Frame], day: dt.date) -> Frame | None:
    """What every stock did after `day`, from the next opening price to the HOLD-th close: "entry", "exit", "made" and "lead" over the average of them, in %; blank where unknown. None while it is not over, or when `day` is no session of the frames."""
    close, opens = f["C"], f["O"]
    at = next((n for n, d in enumerate(close.index) if d.date() == day), None)
    if at is None or at + HOLD >= len(close):
        return None
    span, before = close.iloc[at + 1:at + 1 + HOLD], close.iloc[at:at + HOLD].to_numpy()
    steps = np.concatenate([span.to_numpy() / before, opens.iloc[at + 1:at + 1 + HOLD].to_numpy() / before])
    with np.errstate(invalid="ignore"):
        fine = ((steps >= JUMP[0]) & (steps <= JUMP[1])).all(axis=0)
    out = pd.DataFrame({"entry": opens.iloc[at + 1], "exit": span.iloc[-1]}).astype(float)
    out[~fine] = np.nan
    out["made"] = 100.0 * (out["exit"] / out["entry"] - 1.0)
    out["lead"] = out["made"] - out["made"].mean()
    return out


def ended(f: Mapping[str, Frame], stored: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]], Mapping[str, Any]]]) -> tuple[list[str], list[dict[str, Any]]]:
    """(days that are over and were not told yet, their cases with what came of them)."""
    told = {d for _, _, book in stored for d in book["over"]}
    over, done = [], []
    for day, members, _ in stored:
        if day.isoformat() in told or not members:
            continue
        came = outcome(f, day)
        if came is None:
            continue
        over.append(day.isoformat())
        for case in members:
            row = came.loc[case["s"]] if case["s"] in came.index else None
            good = row is not None and bool(np.isfinite(row["lead"]))
            done.append({"day": day.isoformat(), **{k: case[k] for k in ("s", "on", "z", "w", "side")}, **{k: round(float(row[k]), 2) if good else None for k in ("entry", "exit", "made", "lead")}})
    return over, done


def rows(conn: Any) -> list[tuple[dt.date, Any, Any]]:
    """[(day, cases, book)] of all stored days, the oldest first."""
    return [(day, [m for m in _held(members) if m], _held(book)[0]) for day, members, book in conn.execute(ROWS_SQL, (LANE, VERSION)).fetchall()]


def store(repo: Any, f: Mapping[str, Frame], in_time: Callable[[], bool], now: dt.datetime, least: int, sessions: Sequence[dt.date], ahead: tuple[dt.date, dt.date], dry: bool = False) -> str:
    """Make and keep the last session's row; after END only the ends of cases that still ran. `sessions`: all the exchange held up to it, `ahead`: the next two. STORED, ALREADY STORED, TOO LATE, NOT ITS TIME, or with `dry` what it would hold, in counts only."""
    day = f["C"].index[-1].date()
    if day < BEGIN:
        return "NOT ITS TIME"
    with repo.connect() as conn:
        stored = [r for r in rows(conn) if r[0] < day]
        f = {k: v.reindex(pd.DatetimeIndex(sessions)) for k, v in f.items()}
        over, done = ended(f, stored)
        found: list[dict[str, Any]] = []
        if day > END:
            if not over:
                return "NOT ITS TIME"
        else:
            if (known := len(moves(f))) < least:
                raise RuntimeError(f"only {known} stocks, {least} needed")
            found = cases(f, calendar(conn, day, now.astimezone(IST).date()), *ahead)
        if dry:
            return f"{len(found)} cases ({sum(c['side'] == 1 for c in found)} fell, {sum(c['side'] == -1 for c in found)} rose); {len(over)} days over"
        if not in_time():
            return "TOO LATE"
        with conn.cursor() as cur:
            cur.execute(INSERT_SQL, (LANE, VERSION, day, json.dumps(found or [{}]), json.dumps([{"over": over, "done": done, "results": ahead[1].isoformat()}]), now))
            new = cur.rowcount
        conn.commit()
    return "STORED" if new else "ALREADY STORED"


def _days(pairs: Sequence[tuple[str, float]]) -> np.ndarray:
    """One figure a day whose mean is the mean of all cases."""
    sums: dict[str, float] = {}
    for day, value in pairs:
        sums[day] = sums.get(day, 0.0) + value
    return np.array([v for _, v in sorted(sums.items())]) * len(sums) / max(len(pairs), 1)


def verdict(books: Sequence[Mapping[str, Any]], today: dt.date, interval: Callable[..., tuple[float, float]]) -> dict[str, Any]:
    """{"order", "calls"}: COUNTING until END, then PASSED, NOT SHOWN or TOO FEW, by the registered rules. `books`: of the days up to END only. `interval`: `ranked_lists.interval`."""
    known = [c for b in books for c in b["done"] if c["lead"] is not None]
    order = [(c["day"], -float(np.clip(c["z"], -CUT, CUT)) * float(np.clip(c["lead"] / (100.0 * c["w"]), -CUT, CUT))) for c in known]
    calls = [(c["day"], c["lead"] - COST) for c in known if c["side"] == 1]
    out: dict[str, Any] = {"cases": len(order), "fell": len(calls), "days": len({d for d, _ in order})}
    for name, pairs, least in (("order", order, CASES), ("calls", calls, CALLS)):
        line = _days(pairs)
        if today < END:
            out[name] = "COUNTING"
        elif len(pairs) < least or len(line) < DAYS:
            out[name] = "TOO FEW"
        else:
            out[name] = "PASSED" if interval(line, (5, 10, 21), 20270146)[0] > 0 else "NOT SHOWN"
    return out

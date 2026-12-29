"""The case against a stock the owner holds: what speaks against it today, what of that is new since he wrote down his reason, and what the price did since.

Pure (tables in, lines out); the page reads the data. The idea is the "thesis review" of TauricResearch/TradingAgents (Apache 2.0); no code of it is used and no AI is asked, because notes must not leave this app.
Failure model (written before the code):
- One looks for what one hopes to find: so only what speaks against it stands here, and the good side is named as standing elsewhere.
- What was filed later must not count as known on the day of the note: the same questions are asked of the filings public on that day.
- A figure that was not on file then is neither old nor new: it is said to be new on file, not that something got worse.
- A question whose name carries its quarter ("to Sep 2026") would look new every three months: the quarter is taken out before the two days are held against each other.
- An empty list must not read as "all is well": it says how many questions found an answer.
"""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

import holding_notes as hn

NEW, ON_FILE, OLD = "new since your note", "not on file when you wrote", "already so when you wrote"
SLACK = 10          # calendar days the first price may be older than the note (holidays)


def _question(name: str) -> str:
    """The name of a check without its quarter."""
    return re.sub(r" of the (last quarter|quarter to .*)$", " of the last quarter", name)


def readings(checks: Sequence[pd.DataFrame], flags: Sequence[str]) -> dict[str, tuple[str, str]]:
    """{question: (good, look closer or not known; the line to show)} of the checklist tables and of the rules of thumb that were broken."""
    out = {}
    for table in checks:
        for row in table.to_dict("records"):
            limit = f" (rule of thumb: {row['rule of thumb']})" if any(c.isdigit() for c in row["rule of thumb"]) else ""
            out[_question(row["check"])] = (row["reading"], f"{row['check']}: {row['the filings say']}{limit}")
    return out | {f: (hn.LOOK, f[:1].upper() + f[1:]) for f in flags}


def compare(now: Mapping[str, tuple[str, str]], then: Mapping[str, tuple[str, str]] | None) -> dict[str, list[str]]:
    """{"new", "on file", "old": the lines that speak against it now; "better": the questions that did when he wrote and no longer do}. Without `then` all lines are "old". A broken rule of thumb that is missing in `then` was not broken, if anything was on file then."""
    out: dict[str, list[str]] = {NEW: [], ON_FILE: [], OLD: [], "better": []}
    known = then is not None and any(reading != hn.UNKNOWN for reading, _ in then.values())
    for question, (reading, line) in now.items():
        if reading != hn.LOOK:
            continue
        before = then.get(question, (hn.GOOD if known else hn.UNKNOWN, ""))[0] if then is not None else hn.LOOK
        out[{hn.LOOK: OLD, hn.UNKNOWN: ON_FILE}.get(before, NEW)].append(line)
    out["better"] = [q for q, (reading, _) in (then or {}).items() if reading == hn.LOOK and now.get(q, (hn.GOOD, ""))[0] == hn.GOOD]
    return out


def answered(now: Mapping[str, tuple[str, str]]) -> tuple[int, int]:
    """(questions that found an answer, questions asked)."""
    return sum(reading != hn.UNKNOWN for reading, _ in now.values()), len(now)


def since(close: pd.Series, bench: pd.Series | None, day: dt.date) -> dict[str, Any] | None:
    """{"from", "stock", "nifty" (None when not known), "deepest"}: % from the last close before `day` ended to the newest one, and the deepest fall from a top in between. None when the prices do not reach back or nothing has come since."""
    start = close[close.index <= pd.Timestamp(day)]
    if start.empty or (pd.Timestamp(day) - start.index[-1]).days > SLACK or start.index[-1] == close.index[-1]:
        return None
    run = close[start.index[-1]:]
    same = bench is not None and run.index[0] in bench.index and run.index[-1] in bench.index
    return {"from": run.index[0].date(), "stock": float(run.iloc[-1] / run.iloc[0] - 1) * 100, "nifty": float(bench[run.index[-1]] / bench[run.index[0]] - 1) * 100 if same else None, "deepest": float((run / run.cummax() - 1).min()) * 100}


def since_words(found: Mapping[str, Any]) -> str:
    """The same as one sentence."""
    beside = "" if found["nifty"] is None else f"; NIFTY 50 {found['nifty']:+.1f}%, so it did {abs(found['stock'] - found['nifty']):.1f} points {'better' if found['stock'] >= found['nifty'] else 'worse'}"
    return f"Since {found['from']:%d %b %Y} the price changed by {found['stock']:+.1f}%{beside}. Its deepest fall from a top in that time: {abs(found['deepest']):.1f}%."

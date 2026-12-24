"""What the Reasons page shows of PREREG9 (`reason_guesses.py`): plain names, the past look, the newest guesses, how earlier ones did. Pure functions, no network."""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

import reason_guesses as rg

LOOK_FILE = Path(__file__).with_name("reason_guesses_look.json")
NAMES = {
    "sector": ("Strong sector", "its industry is one of the two best of the last five sessions"),
    "news": ("Company news", "it moved at least three times its usual size against the others"),
    "money": ("Big buyers", "it rose clearly on at least twice its usual volume"),
    "noise": ("Move with nobody behind it", "it fell a lot on ordinary volume: it should come back"),
    "trend": ("Strong for months", "it is in the best fifth of the last year, the last month left out"),
    "together": ("Reasons together", "at least two more of the reasons above say up than down"),
    "results": ("Good results", "it rose clearly on the first session after its results"),
    "delivery": ("Shares taken home", "far more shares than usual were delivered, and it rose"),
    "futures": ("New futures positions", "open interest grew 5% or more, and it rose"),
    "coin": ("Coin toss (control)", "a fixed random side for every stock"),
}
WORDS = {"PAYS": "right, and pays after costs", "RIGHT": "right more often than luck, does not pay after costs", "WRONG WAY": "wrong more often than right", "NOT SHOWN": "no better than luck", "TOO FEW DAYS": "too few days",
         "COUNTING": "still counting"}


def past_look(path: Path = LOOK_FILE) -> dict[str, Any] | None:
    """The committed result of the first look, None before it is there."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def reasons_table() -> pd.DataFrame:
    """Each reason in words."""
    return pd.DataFrame([{"reason": n, "says UP for a stock when ... (DOWN in the mirror case)": w} for n, w in NAMES.values()])


def _pct(share: float | None) -> float | None:
    """A share as %."""
    return None if share is None else 100.0 * share


def look_table(look: Mapping[str, Mapping[str, Any]]) -> pd.DataFrame:
    """A registered look, in the registered order."""
    rows = []
    for name in (n for n in NAMES if n in look):
        r = look[name]
        rows.append({"reason": NAMES[name][0], "guesses": r["guesses"], "right after 1 day %": _pct(r.get("right_1")), "right after 5 days %": _pct(r.get("right_5")), "right after 20 days %": _pct(r.get("right_20")),
                     "average gain in 5 days %": r.get("mean"), "at worst": r.get("low"), "at best": r.get("high"), "after costs %": r.get("after_cost"), "verdict": "control" if name == "coin" else WORDS[r["status"]]})
    return pd.DataFrame(rows)


def guess_table(members: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """The guesses of one stored session: a row a reason, names in alphabetical order, no ranking."""
    rows = [{"reason": NAMES[r["reason"]][0], "up": len(r["up"]), "down": len(r["down"]), "should do better than the average stock": ", ".join(r["up"]), "should do worse": ", ".join(r["down"])}
            for r in members if r.get("reason") in rg.FORWARD]
    return pd.DataFrame(rows, columns=["reason", "up", "down", "should do better than the average stock", "should do worse"])


def scored_days(days: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]]]]) -> dict[str, Mapping[str, Mapping[str, Any]]]:
    """{session of the guess: its scores}, newest first."""
    found = {r["scored"]: r["of"] for _, members in days for r in members if "scored" in r}
    return dict(sorted(found.items(), reverse=True))


def score_table(of: Mapping[str, Mapping[str, Any]]) -> pd.DataFrame:
    """How one session's guesses did."""
    rows = [{"reason": NAMES[n][0], "guesses": s["guesses"], "right": s["right"], "right %": _pct(s["right"] / s["guesses"]) if s["guesses"] else None, "average gain in 5 days %": s["mean"]} for n in NAMES if (s := of.get(n)) is not None]
    return pd.DataFrame(rows)


def progress_table(found: Mapping[str, Mapping[str, Any]], scores: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> pd.DataFrame:
    """Per reason: counted days, right guesses so far, and the verdict once there is one."""
    rows = []
    for name, r in found.items():
        mine = [of[name] for day, of in scores.items() if name in of and day >= str(rg.START)]
        guessed, right = sum(s["guesses"] for s in mine), sum(s["right"] for s in mine)
        rows.append({"reason": NAMES[name][0], "counted days": r["days"], "of": rg.LOOK, "guesses so far": guessed, "right so far %": _pct(right / guessed) if guessed else None, "average gain in 5 days %": r.get("mean"), "verdict": WORDS[r["status"]]})
    return pd.DataFrame(rows)

"""What the Paper trading page shows of the stored PREREG8 days (`paper_models.py`): plain names, the day's table, the running account. Pure functions, no network."""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd

import paper_models as pm

LOOK_FILE = Path(__file__).with_name("paper_models_look.json")
NAMES = {
    "range_break": ("First-15-minute breakout", "closes above the high of 9:15 to 9:30"),
    "failed_break": ("Failed breakout", "falls out of the first 15 minutes, then closes back inside"),
    "vwap_pullback": ("Pullback to VWAP", "after six candles above VWAP, dips to it and closes above"),
    "stretch_back": ("Too far from VWAP", "2% or more below VWAP: bets on a return"),
    "gap_go": ("Gap that holds", "opened 1% or more up and is still above the open at 9:45"),
    "gap_fade": ("Gap that fades", "opened 1% or more down but is above the open at 9:45"),
    "day_trap": ("Trap at yesterday's low", "dips below yesterday's low, then closes back above it"),
    "morning_trend": ("Morning trend", "1% or more above the open at 10:15"),
    "engulfing": ("Candle: engulfing", "after three falling closes, a green candle covers the last red one"),
    "hammer": ("Candle: hammer", "after three falling closes, a candle with a long lower wick"),
    "inside_break": ("Candle: inside bar break", "a small candle inside the one before, then a close above both"),
    "three_in_a_row": ("Candle: three in a row", "three green candles with rising closes"),
    "big_candle": ("Candle: big candle", "2.5 times the usual size, closing near its high"),
    "coin": ("Coin toss (control)", "random time, random side: what luck alone gives"),
}


def models_table() -> pd.DataFrame:
    """Each model in words."""
    return pd.DataFrame([{"model": NAMES[m][0], "buys when a stock ... (sells in the mirror case)": NAMES[m][1]} for m in pm.MODELS])


def day_table(members: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """One stored day, a row a model in the registered order: no ranking."""
    rows = []
    for r in members:
        some = r.get("trades", 0) > 0
        rows.append({"model": NAMES[r["model"]][0], "trades": r.get("trades", 0), "winners %": _pct(r.get("winners")), "hit target %": _pct(r.get("target")), "hit stop %": _pct(r.get("stop")),
                     "average before costs %": r.get("before_cost"), "average after costs %": r.get("after_cost"), "paper account, rupees": sum(t["rupees"] for t in r["account"]) if some else None})
    return pd.DataFrame(rows)


def _pct(share: float | None) -> float | None:
    """A share as %."""
    return None if share is None else share * 100.0


def account_table(members: Sequence[Mapping[str, Any]], model: str) -> pd.DataFrame:
    """The account's trades of one model that day, in reading order: the database does not keep the order of the fields."""
    return pd.DataFrame(next((r["account"] for r in members if r["model"] == model), []), columns=["stock", "side", "in_at", "in", "out_at", "out", "why", "shares", "rupees"])


def running(days: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]]]]) -> pd.DataFrame:
    """Rupees made or lost so far by each model's account, a row a counted day (from START), oldest first."""
    counted = [(d, members) for d, members in days if d >= pm.START]
    frame = pd.DataFrame([{NAMES[r["model"]][0]: sum(t["rupees"] for t in r["account"]) for r in members} for _, members in counted], index=pd.Index([d for d, _ in counted], name="day"))
    return frame.fillna(0.0).cumsum()


def forward_look(days: Sequence[tuple[dt.date, Sequence[Mapping[str, Any]]]]) -> dict[str, Any]:
    """The registered verdict at LOOK counted days, on exactly the first LOOK; before that only the count."""
    counted = [(d, members) for d, members in days if d >= pm.START][:pm.LOOK]
    if len(counted) < pm.LOOK:
        return {"status": "COUNTING", "days": len(counted), "needed": pm.LOOK}
    return {"status": "LOOK", "days": pm.LOOK, "look": pm.look({m: {d: r["day_result"] for d, members in counted for r in members if r["model"] == m and r["day_result"] is not None} for m in pm.MODELS})}


def past_look(path: Path = LOOK_FILE) -> dict[str, Any] | None:
    """The committed result of the first look, None before it is there."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def look_table(look: Mapping[str, Mapping[str, Any]], described: Mapping[str, Mapping[str, Any]] | None = None) -> pd.DataFrame:
    """A registered look in words, in the registered order."""
    rows = []
    for m in pm.MODELS:
        r, more = look[m], (described or {}).get(m, {})
        rows.append({"model": NAMES[m][0], "days": r["days"], **({"trades": more.get("trades"), "winners %": _pct(more.get("winners")), "average before costs %": more.get("before_cost")} if described else {}),
                     "a day's average after costs %": r.get("mean"), "at worst": r.get("low"), "at best": r.get("high"), "better than the coin by": r.get("over_coin"),
                     "verdict": {"CANDIDATE": "pays and beats the coin", "TOO FEW DAYS": "too few days", "CONTROL": "control"}.get(r["status"]) or ("beats the coin, not shown to pay after costs" if r["beats_coin"] else "no use shown")})
    return pd.DataFrame(rows)


GAP_FILE = Path(__file__).with_name("quiet_gap_look.json")
GAP_VERDICTS = {"CANDIDATE": "It passed the first look. It is now checked once on 2026; until that agrees it is no signal.",
                "NOT SHOWN": "It did not pass. This was the last intraday idea: the search for intraday signals is closed.",
                "TOO FEW DAYS": "Too few days to judge, which counts as not passed. This was the last intraday idea: the search for intraday signals is closed."}


def gap_look(path: Path = GAP_FILE) -> tuple[str, pd.DataFrame] | None:
    """(what came out, the four groups of gaps) of PREREG10, None before its result is committed."""
    found = past_look(path)
    if found is None:
        return None
    look, groups = found["look"], found["described"]
    text = GAP_VERDICTS[look["status"]]
    if "mean" in look:
        text += f" A day's average after costs was {look['mean']:+.2f}% (between {look['low']:+.2f}% and {look['high']:+.2f}%), on {look['days']} days."
    names = {"quiet": "no news, few traders (the test)", "no news, many traders": "no news, many traders", "news, few traders": "news, few traders", "news, many traders": "news, many traders"}
    return text, pd.DataFrame([{"gap": label, "trades": groups[g]["trades"], "winners %": _pct(groups[g].get("winners")), "average before costs %": groups[g].get("before_cost"), "average after costs %": groups[g].get("after_cost")} for g, label in names.items()])


HOLD_FILE = Path(__file__).with_name("results_hold_look.json")
HOLD_VERDICTS = {"CANDIDATE": "It passed the first look. It is now counted on new results; until that agrees it is no signal.", "NOT SHOWN": "It did not pass: this rule is closed.", "TOO FEW DAYS": "Too few days to judge, which counts as not passed."}


def hold_look(path: Path = HOLD_FILE) -> tuple[str, pd.DataFrame] | None:
    """(what came out, the guesses by year and by side before costs) of PREREG11, None before its result is committed."""
    found = past_look(path)
    if found is None:
        return None
    look, parts = found["look"], found["described"]
    text = HOLD_VERDICTS[look["status"]]
    if "after_cost" in look:
        text += f" A day's average after costs was {look['after_cost']:+.2f}% (between {look['low']:+.2f}% and {look['high']:+.2f}%), on {look['days']} days with {look['guesses']:,} guesses."
    groups = {"all, after 20 sessions": parts["all"], "all, after 10": parts["after_10"], "all, after 5": parts["after_5"], "rise expected": parts["up"], "fall expected": parts["down"], **parts["years"]}
    return text, pd.DataFrame([{"guesses of": name, "number": g["guesses"], "right %": _pct(g.get("right")), "average before costs %": g.get("mean")} for name, g in groups.items()])

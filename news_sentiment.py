"""Headline sentiment for a stock: a transparent finance word-list scorer, no model, no network, fully deterministic.

Each headline gets a score in (-1, 1), a label (POSITIVE / NEGATIVE / NEUTRAL) and the words that produced it, so Kiran can
see why. A negation (not, no, never, without ...) within three words before a hit flips it, unless a comma or a word like but/as lies between; a headline phrased as a
question counts a quarter (speculation, not news); hits such as "narrows loss" are scored as phrases first. `summarise` turns a list of headlines into
one recency-weighted number and ignores headlines dated after `now` (point in time).

It is descriptive only: it never feeds a score, rank or order (`consumed_by_scoring` is always False). A word list misses
sarcasm, context and headlines about a different company; accuracy on real headlines is NOT measured here, only on a small
hand-written set in the tests, so treat the number as a hint beside the headlines, not as a signal.
"""
from __future__ import annotations

import datetime as dt
import math
import re

POSITIVE_THRESHOLD = 0.25      # a headline label needs at least this much (in either direction)
SUMMARY_THRESHOLD = 0.15       # the recency-weighted mean needs a little less: it averages out noise
HALF_LIFE_DAYS = 3.0           # a headline's weight halves every 3 days
MIN_HEADLINES = 3              # fewer than this is LOW_COVERAGE: the average is shown but flagged
NEGATION_WINDOW = 3
TOKEN = re.compile(r"[a-z][a-z']*|\d+(?:\.\d+)?%?|[,;:()]")   # punctuation marks that end a negation are tokens too
BOUNDARY = {",", ";", ":", "(", ")", "but", "while", "as", "after", "despite", "though", "although", "amid", "on"}
NEGATORS = {"not", "no", "never", "without", "unable", "cannot", "won't", "isn't", "hasn't"}   # "fail" words are hits, not negators

# Every form is listed by hand: automatic suffixing made "win" -> "wind". Weight 2 strong, 1 normal, 0.5 weak (one weak word alone stays NEUTRAL).
_UP2 = ("surge surges surged surging soar soars soared soaring jump jumps jumped jumping rally rallies rallied rallying upgrade upgrades upgraded "
        "beat beats beating beaten outperform outperforms outperformed bags bagged win wins won rebound rebounds rebounded skyrocket skyrockets skyrocketed zoom zooms zoomed")
_UP1 = ("rise rises rising rose risen gain gains gained gaining grow grows grew growing grown growth expand expands expanded expanding "
        "strengthen strengthens strengthened improve improves improved improving recover recovers recovered recovering boost boosts boosted approval approved approves "
        "secure secures secured robust healthy positive bullish upbeat")
_UP05 = "buyback dividend dividends launch launches launched strong gainers"
_DOWN2 = ("plunge plunges plunged plunging crash crashes crashed tumble tumbles tumbled slump slumps slumped collapse collapses collapsed default defaults defaulted "
          "downgrade downgrades downgraded fraud scam bankrupt bankruptcy insolvent insolvency raid raids raided")
_DOWN1 = ("fall falls fell fallen falling drop drops dropped dropping slip slips slipped slipping decline declines declined declining weaken weakens weakened "
          "miss misses missed fail fails failed failing lose loses lost losing loss losses loser losers penalty fined probe probes lawsuit ban bans banned banning halt halts "
          "halted shutdown recall recalls recalled resign resigns resigned resigning weak concern concerns warning warns warned bearish layoff layoffs delay delays delayed curb curbs")
_DOWN05 = "cautious pressure"
WEIGHT = {}
for _text, _w in ((_UP2, 2.0), (_UP1, 1.0), (_UP05, 0.5), (_DOWN2, -2.0), (_DOWN1, -1.0), (_DOWN05, -0.5)):
    for _word in _text.split():
        WEIGHT[_word] = _w
WEIGHT.update({"loss": -1.5, "losses": -1.5})
# word pairs scored as one unit before single words ("narrows loss" is good news although "loss" alone is bad). Ambiguous single words
# (cut, top, record, bonus, bag, fine) are NOT in WEIGHT; only the phrases that make them clear are.
PHRASES = {("narrows", "loss"): 1.5, ("narrowed", "loss"): 1.5, ("narrow", "loss"): 1.5, ("narrows", "losses"): 1.5,
           ("loss", "narrows"): 1.5, ("loss", "narrowed"): 1.5, ("loss", "shrinks"): 1.5, ("loss", "shrank"): 1.5,
           ("loss", "widens"): -2.0, ("loss", "widened"): -2.0, ("loss", "widen"): -2.0,
           ("turns", "profitable"): 2.0, ("turned", "profitable"): 2.0, ("returns", "profit"): 1.5,
           ("order", "win"): 2.0, ("order", "wins"): 2.0, ("profit", "falls"): -2.0, ("profit", "drops"): -2.0, ("profit", "slumps"): -2.0,
           ("profit", "jumps"): 2.0, ("profit", "rises"): 1.5, ("profit", "surges"): 2.0, ("beats", "estimates"): 2.0, ("misses", "estimates"): -2.0,
           ("record", "high"): 2.0, ("record", "profit"): 2.0, ("record", "revenue"): 2.0, ("record", "sales"): 2.0, ("record", "breaking"): 2.0,
           ("fiftytwoweek", "high"): 1.5, ("fiftytwoweek", "low"): -1.5, ("cut", "target"): -1.5, ("cuts", "target"): -1.5, ("cuts", "guidance"): -1.5,
           ("cuts", "forecast"): -1.5, ("cuts", "outlook"): -1.5, ("job", "cuts"): -1.5, ("raises", "target"): 1.5, ("raise", "target"): 1.5,
           ("raises", "guidance"): 1.5, ("top", "losers"): -1.0, ("top", "gainers"): 0.5}


def _label(score: float, threshold: float) -> str:
    """POSITIVE / NEGATIVE beyond the threshold in either direction, else NEUTRAL."""
    return "POSITIVE" if score >= threshold else "NEGATIVE" if score <= -threshold else "NEUTRAL"


def _unit(words: list[str], i: int):
    """(weight, span, text) of the phrase starting at i, else of the single word, else (None, 1, None)."""
    pair = tuple(words[i:i + 2])
    if pair in PHRASES:
        return PHRASES[pair], 2, " ".join(pair)
    if words[i] in WEIGHT:
        return WEIGHT[words[i]], 1, words[i]
    return None, 1, None


def _negated(words: list[str], i: int) -> bool:
    """True when a negator stands within NEGATION_WINDOW words before i with no boundary (comma, "but", "as" ...) between.
    "no" directly before a number ("No.1", "No 1 player") is a label, not a negation."""
    for j in range(i - 1, max(-1, i - 1 - NEGATION_WINDOW), -1):
        if words[j] in BOUNDARY:
            return False
        if words[j] in NEGATORS:
            return not (words[j] == "no" and j + 1 < len(words) and words[j + 1][:1].isdigit())
    return False


def score_headline(title: str) -> dict:
    """{"score": float in (-1, 1), "label", "hits": [words or phrases], "raw": float}; empty or non-text -> neutral, no hits."""
    text = title.lower().replace("52-week", "fiftytwoweek").replace("52 week", "fiftytwoweek") if isinstance(title, str) else ""
    words = TOKEN.findall(text.replace("\u2019", "'").replace("\u2018", "'"))   # typographic apostrophes in RSS titles keep "isn't" one word
    raw, hits, i = 0.0, [], 0
    while i < len(words):
        weight, span, name = _unit(words, i)
        if span == 2 and i + 1 < len(words):   # a stronger phrase starting on the next word wins ("record profit falls")
            later, later_span, _ = _unit(words, i + 1)
            if later_span == 2 and abs(later) >= abs(weight):
                weight, span, name = None, 1, None
        if weight is None:
            i += 1
            continue
        if _negated(words, i):
            weight, name = -weight, "not " + name
        raw += weight
        hits.append(name)
        i += span
    if isinstance(title, str) and title.rstrip().endswith("?"):
        raw *= 0.25
    score = raw / math.sqrt(raw * raw + 4.0)
    return {"score": round(score, 4), "label": _label(score, POSITIVE_THRESHOLD), "hits": hits, "raw": raw}


def annotate(items: list[dict]) -> list[dict]:
    """Copies of the headline dicts with `sentiment` (label) and `score` added; the input is not changed."""
    out = []
    for item in items:
        result = score_headline(item.get("title", ""))
        out.append({**item, "sentiment": result["label"], "score": result["score"]})
    return out


def summarise(items: list[dict], now: dt.datetime) -> dict:
    """Recency-weighted mean score of headlines with a `time` at or before `now`.

    {"status": OK | LOW_COVERAGE | NO_HEADLINES, "score", "label", "counts", "used", "future_ignored", "consumed_by_scoring": False}.
    Items need `title` and a tz-aware `time`; items without a usable time are ignored and counted in `undated_ignored`.
    """
    total, weights, counts = 0.0, 0.0, {"POSITIVE": 0, "NEGATIVE": 0, "NEUTRAL": 0}
    future = undated = used = 0
    for item in items:
        moment = item.get("time")
        if not isinstance(moment, dt.datetime) or moment.tzinfo is None:
            undated += 1
            continue
        if moment > now:
            future += 1
            continue
        result = score_headline(item.get("title", ""))
        weight = max(1e-9, 0.5 ** ((now - moment).total_seconds() / 86400.0 / HALF_LIFE_DAYS))
        total += weight * result["score"]
        weights += weight
        counts[result["label"]] += 1
        used += 1
    mean = round(total / weights, 4) if weights else None
    status = "NO_HEADLINES" if not used else "LOW_COVERAGE" if used < MIN_HEADLINES else "OK"
    return {"status": status, "score": mean, "label": None if mean is None else _label(mean, SUMMARY_THRESHOLD),
            "counts": counts, "used": used, "future_ignored": future, "undated_ignored": undated,
            "consumed_by_scoring": False}

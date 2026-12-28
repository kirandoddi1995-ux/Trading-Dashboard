"""The no-idea messages of `app_runtime` (frozen) in plain words, for the person who reads the page."""
from __future__ import annotations

import re

BIAS = {"bullish": "up", "mildly bullish": "a little up", "bearish": "down", "mildly bearish": "a little down", "neutral": "not clear"}
WORDS = (
    ("the verified options session is closed", "the market is closed"), ("the verified futures session is closed", "the market is closed"),
    ("the verified mcx session is closed", "the commodity market is closed"), ("the verified nse session is closed", "the market is closed"),
    ("the verified intraday entry window is closed", "it is too late in the day for a day trade"), ("the verified entry window is closed", "it is too late in the day to begin"),
    ("a live option chain is required", "there are no live option prices"), ("the current underlying quote is stale", "the price of the index or stock is too old"),
    ("the option-chain snapshot is not aligned with the current underlying quote", "the option prices and the index price are not from the same moment"),
    ("strict multi-timeframe confirmation is enabled but unavailable", "you asked that all trends agree, and they cannot be read now"),
    ("the 15-minute or 1-hour trend conflicts with the directional bias", "the 15-minute or hourly trend points the other way"),
    ("dated intraday futures tariff/deadline evidence unavailable; no fee default", "the fees of the day are not stored, and none is guessed"),
    ("directional evidence did not pass the options bias gate", "the signs do not agree on a direction"), ("directional evidence did not pass the futures bias gate", "the signs do not agree on a direction"),
    ("directional evidence is neutral", "the signs do not agree on a direction"), ("atr evidence is unavailable", "the usual daily move cannot be worked out"),
    ("current spot quote is unavailable", "there is no live index price"), ("current futures quote is unavailable", "there is no live futures price"), ("exchange lot size is unavailable", "the lot size is not known"),
    ("net reward/risk is below the 1:2 production minimum", "after costs it could win less than twice what it could lose"),
    ("production governance did not approve the mcx candidate", "no commodity idea has passed its test yet"), ("production governance did not approve the smc candidate", "no chart pattern has passed its test yet"),
    ("a current mcx quote is unavailable", "there is no live commodity price"), ("a current executable quote is unavailable", "there is no live price"),
    ("trade levels or reward/risk could not be calculated", "entry, stop and target could not be worked out"),
    ("no structured rejection reason was recorded", "the reason was not noted"),
)


SWITCHED_OFF = "current master/reviewed exchange rules unavailable"          # the frozen reason of a check whose data nobody loads: it does not pass by waiting
OFF = "**Ideas for options and futures are switched off in this app.** They need contract rules of the exchange that are not loaded, and they have passed no test. This does not change during the day. What one lot costs and what it can lose is shown without them."


GOVERNED = "promoted model prediction evidence is unavailable"          # one of some forty frozen reasons that always come together: they all say that no model has passed
UNTESTED = "Nothing that picks trades of this kind has passed a test in this app, so nothing is offered"


def _direction(match: re.Match[str]) -> str:
    """One line on the direction, with the score when there is one."""
    name = BIAS.get(match["bias"].casefold(), match["bias"])
    if match["few"] and name != "not clear":
        name += ", but with too few signs"
    return f"**Direction: {name}.**" + (f" {abs(float(match['net'])):g} points, needed {abs(float(match['need'])):g}." if match["net"] else "")          # the frozen text has the wrong sign for "mildly bearish"


def no_idea(message: str) -> str:
    """The same message, said plainly. A reason that is not in the list stays as it is: nothing is left out."""
    text = re.sub(r"\*\*(?P<bias>[A-Za-z ]+?) directional (?:bias passed:\*\* net (?P<net>\S+) versus required (?P<need>[-+0-9.]+)\.|evidence (?:passed|(?P<few>did not pass))\.\*\*)", _direction, message)
    text = re.sub(r"\*\*NO TRADE:\*\* no .+? passed all execution and production-evidence gates\.", "**No idea now.**", text)
    if SWITCHED_OFF in text.casefold():
        return "\n\n".join([line for line in text.split("\n\n") if line.startswith("**Direction:")] + [OFF])
    if GOVERNED in text.casefold():
        kept = [plain for theirs, plain in WORDS if theirs in text.casefold()]
        return "\n\n".join([line for line in text.split("\n\n") if line.startswith("**Direction:")] + ["**No idea now.**", "**Why:** " + "; ".join([UNTESTED, *kept]) + "."])
    text = text.replace("**Blocking reasons:**", "**Why:**").replace("**Decision context:**", "**What was looked at:**")
    for theirs, plain in WORDS:
        text = re.sub(re.escape(theirs), plain, text, flags=re.IGNORECASE)
    return re.sub(r"(\*\*Why:\*\* )([a-z])", lambda m: m[1] + m[2].upper(), text)

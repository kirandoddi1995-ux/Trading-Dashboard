"""plain_words: the frozen no-idea messages, said plainly, with nothing left out."""
import ast
from pathlib import Path

import pytest

import app_runtime
import plain_words

ROOT = Path(__file__).resolve().parents[1]


def test_direction_reasons_and_context_are_kept():
    """The mild bearish score is shown without the frozen text's wrong sign; an unknown reason stays word for word."""
    said = plain_words.no_idea(app_runtime.no_trade_message("options contract", bias="Mildly Bearish", bias_passed=True, net_score=-49.5, threshold=25,
                                                            blocking_reasons=["Net reward/risk is below the 1:2 production minimum", "Something new"], context="1:1.45 found"))
    assert said.split("\n\n") == ["**Direction: a little down.** 49.5 points, needed 25.", "**No idea now.**",
                                  "**Why:** After costs it could win less than twice what it could lose; Something new", "**What was looked at:** 1:1.45 found."]


@pytest.mark.parametrize("label", ["options contract", "futures contract", "equity candidate", "MCX contract", "SMC setup"])
def test_no_label_leaves_the_old_words(label):
    """Every kind of idea, without a direction or a reason."""
    assert plain_words.no_idea(app_runtime.no_trade_message(label, bias="Neutral", bias_passed=False)) == "**Direction: not clear.**\n\n**No idea now.**\n\n**Why:** The reason was not noted."


def test_a_direction_with_enough_signs_and_one_without_are_told_apart():
    """The frozen text says passed or did not pass; without a score that is all there is."""
    first = [plain_words.no_idea(app_runtime.no_trade_message("futures contract", bias="Bullish", bias_passed=p)).split("\n\n")[0] for p in (True, False)]
    assert first == ["**Direction: up.**", "**Direction: up, but with too few signs.**"]


def test_every_message_of_the_app_goes_through_it():
    """No page shows the frozen text as it is."""
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "runtime.no_trade_message"]
    wrapped = [n.args[0] for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "plain_words.no_idea"]
    assert len(calls) == 11 and all(c in wrapped for c in calls)


def test_a_part_that_is_switched_off_does_not_look_like_one_that_waits():
    """The reason that never passes by itself is said as such, with the direction kept; it is the frozen reason of app.py, letter for letter."""
    said = plain_words.no_idea(app_runtime.no_trade_message("options contract", bias="Bullish", bias_passed=True, blocking_reasons=["Current master/reviewed exchange rules unavailable", "Something new"]))
    assert said == "**Direction: up.**\n\n" + plain_words.OFF and "No idea now" not in said
    assert plain_words.no_idea(app_runtime.no_trade_message("futures contract", blocking_reasons="Current master/reviewed exchange rules unavailable")) == plain_words.OFF
    assert plain_words.SWITCHED_OFF in (ROOT / "app.py").read_text(encoding="utf-8").casefold()


def test_the_long_list_of_the_programs_own_checks_becomes_one_sentence():
    """What a person can use stays (the price is not worth the risk); codes and key names go."""
    frozen = ["Calibration evidence is unavailable", "Promoted model prediction evidence is unavailable", "{'code': 'PIT_COVERAGE', 'detail': 'coverage=0.000'}", "Provision a >=32-byte model-artifact key in the managed secret store", "Net reward/risk is below the 1:2 production minimum"]
    said = plain_words.no_idea(app_runtime.no_trade_message("MCX contract", bias="Bearish", bias_passed=True, blocking_reasons=frozen, context="1:1.89 found"))
    assert said.split("\n\n") == ["**Direction: down.**", "**No idea now.**", "**Why:** " + plain_words.UNTESTED + "; after costs it could win less than twice what it could lose."]

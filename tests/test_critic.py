"""The unkind second look, on invented months."""
import pandas as pd
import pytest

import critic

MONTHS = pd.period_range("2020-01", periods=40, freq="M")


def test_every_setting_is_moved_both_ways():
    """Never under the least that makes sense."""
    assert critic.settings({"entry": 20, "exit": 3}) == {"entry halved": {"entry": 10, "exit": 3}, "entry raised by half": {"entry": 30, "exit": 3}, "exit halved": {"entry": 20, "exit": 2}, "exit raised by half": {"entry": 20, "exit": 4}}


def test_a_few_lucky_months_are_no_result():
    """Steady and small holds, two large months do not."""
    steady, lucky = pd.Series(0.1, MONTHS), pd.Series(-0.1, MONTHS)
    lucky.iloc[[3, 9]] = 10.0
    assert critic.review(steady, {"one day later": steady * 0.2}) == {"holds": True, "means": {"without the best months": pytest.approx(0.1), "one day later": pytest.approx(0.02)}}
    assert lucky.mean() > 0 and not critic.review(lucky, {})["holds"] and critic.failed(critic.review(lucky, {})) == ["without the best months"]


def test_a_variant_that_fails_or_has_gaps_does_not_hold():
    """Below zero, a month short, a blank month, empty."""
    good = pd.Series(0.1, MONTHS)
    for bad in (good * -1, good.iloc[:-1], good.where(good.index != MONTHS[5]), pd.Series(dtype=float)):
        found = critic.review(good, {"moved": bad})
        assert not found["holds"] and critic.failed(found) == ["moved"]


def test_a_very_small_gain_is_not_lost_in_rounding():
    """What holds must not be listed as failed; only the printed means are rounded."""
    tiny = pd.Series(1e-5, MONTHS)
    found = critic.review(tiny, {"late": tiny})
    assert found["holds"] and not critic.failed(found) and critic.shown(found) == {"without the best months": 0.0, "late": 0.0}

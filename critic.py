"""A second, unkind look at a result that seems good: the same rule a little different must still be good.

Pure. Taken over as an idea from the "Critic" of Carm1ne6/quant-desk-24-7 (MIT); none of its code is used.
For new registered tests: the rules file names the variants before the look, and a candidate must hold in all of them. It can only take a candidate away, never make one.
Failure model (written before the code):
- A result that hangs on one candle, one setting or a few lucky months is no result: one day later, each setting halved and raised by half, and without the best months.
- A variant that is only a little weaker still counts as holding; one below zero does not. No share of the old size is asked for, or a strong rule would fail for being strong.
- An empty or half variant must not pass as "held": it has to cover the same months."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

BEST_SHARE = 0.05          # of the months are taken away, the best ones, at least one


def settings(chosen: Mapping[str, int], least: int = 2) -> dict[str, dict[str, int]]:
    """{name: all settings with one of them halved or raised by half}."""
    out = {}
    for name, value in chosen.items():
        for word, by in (("halved", 0.5), ("raised by half", 1.5)):
            out[f"{name} {word}"] = {**chosen, name: max(int(round(value * by)), least)}
    return out


def without_best(months: pd.Series) -> pd.Series:
    """The months without the best BEST_SHARE of them."""
    return months.sort_values().iloc[:-max(int(round(len(months) * BEST_SHARE)), 1)]


def review(base: pd.Series, variants: Mapping[str, pd.Series]) -> dict[str, Any]:
    """{"holds": is the mean above zero in every variant and without the best months?, "means": each variant's mean}. A variant on other months than the base, or with a gap, does not hold."""
    means = {"without the best months": float(without_best(base).mean())}
    whole = True
    for name, months in variants.items():
        same = months.index.equals(base.index) and months.notna().all()
        whole &= bool(same)
        means[name] = float(months.mean()) if same else float("nan")
    return {"holds": bool(whole and min(means.values()) > 0), "means": means}


def shown(found: Mapping[str, Any]) -> dict[str, float]:
    """The means to print."""
    return {name: round(mean, 4) for name, mean in found["means"].items()}


def failed(found: Mapping[str, Any]) -> Sequence[str]:
    """The variants that did not hold."""
    return [name for name, mean in found["means"].items() if not mean > 0]

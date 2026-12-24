"""Overfitting toolkit: Deflated Sharpe Ratio, Probability of Backtest Overfitting, combinatorial purged
cross-validation with embargo, and a trial counter. Pure numpy + stdlib; no data, network or database.

WHY: every pre-registered study here tries several rules, windows or variants. The best of N noisy trials
looks good by luck alone. These tools put a number on that, so a "shown" verdict can be stated net of the
number of things tried. They never place or size a trade.

References: Bailey & Lopez de Prado, "The Deflated Sharpe Ratio" (2014); Bailey, Borwein, Lopez de Prado &
Zhu, "The Probability of Backtest Overfitting" (2017); Lopez de Prado, "Advances in Financial Machine
Learning" ch. 7 and 12 (purging, embargo, combinatorial purged CV).

Conventions: Sharpe ratios are PER PERIOD (not annualised) and kurtosis is the plain (non-excess) kind
(3 for a normal). Non-finite input raises ValueError; nothing is silently dropped or defaulted.
"""
from __future__ import annotations

import itertools
import json
import math
from collections.abc import Iterator, Sequence
from pathlib import Path
from statistics import NormalDist

import numpy as np

EULER_GAMMA = 0.5772156649015329
_NORMAL = NormalDist()


def _series(values, name: str = "returns", *, minimum: int = 2) -> np.ndarray:
    """`values` as a finite 1-D float array of at least `minimum` values, else ValueError."""
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or array.size < minimum:
        raise ValueError(f"{name} must be a 1-D series of at least {minimum} values")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} holds a non-finite value")
    return array


def sharpe_ratio(returns) -> float:
    """Per-period Sharpe ratio: mean / sample standard deviation. Zero variance raises ValueError."""
    r = _series(returns)
    sd = r.std(ddof=1)
    if sd <= 0 or not math.isfinite(sd):
        raise ValueError("returns have zero variance; the Sharpe ratio is undefined")
    return float(r.mean() / sd)


def moments(returns) -> tuple[float, float]:
    """(skewness, non-excess kurtosis) of a return series, population moments (a normal gives 0 and 3)."""
    r = _series(returns, minimum=4)
    centred = r - r.mean()
    var = float((centred ** 2).mean())
    if var <= 0:
        raise ValueError("returns have zero variance")
    return float((centred ** 3).mean() / var ** 1.5), float((centred ** 4).mean() / var ** 2)


def probabilistic_sharpe_ratio(sr: float, benchmark: float, n_obs: int, skew: float = 0.0,
                               kurt: float = 3.0) -> float:
    """P(true Sharpe > benchmark) given an observed per-period `sr` over `n_obs` periods (Bailey & LdP 2012)."""
    if not all(math.isfinite(x) for x in (sr, benchmark, n_obs, skew, kurt)):
        raise ValueError("sr, benchmark, n_obs, skew and kurt must be finite numbers")
    if n_obs < 2:
        raise ValueError("n_obs must be at least 2")
    variance = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if not math.isfinite(variance) or variance <= 0:
        raise ValueError("the Sharpe estimator variance is not positive for these moments")
    return _NORMAL.cdf((sr - benchmark) * math.sqrt(n_obs - 1) / math.sqrt(variance))


def expected_max_sharpe(n_trials: int, trial_sr_variance: float) -> float:
    """Expected best per-period Sharpe among `n_trials` independent trials whose true Sharpe is zero,
    given the variance of the trials' Sharpe estimates (the DSR benchmark SR*). One trial gives 0."""
    if int(n_trials) != n_trials or n_trials < 1:
        raise ValueError("n_trials must be a whole number of at least 1")
    if not math.isfinite(trial_sr_variance) or trial_sr_variance < 0:
        raise ValueError("trial_sr_variance must be finite and not negative")
    if n_trials == 1:
        return 0.0
    n = int(n_trials)
    return math.sqrt(trial_sr_variance) * ((1 - EULER_GAMMA) * _NORMAL.inv_cdf(1 - 1 / n)
                                           + EULER_GAMMA * _NORMAL.inv_cdf(1 - 1 / (n * math.e)))


def deflated_sharpe_ratio(returns, n_trials: int, trial_sr_variance: float) -> dict:
    """The Deflated Sharpe Ratio of the SELECTED strategy's `returns`: the probability its true Sharpe beats
    the best Sharpe luck alone would give across `n_trials` trials. Returns the inputs and the parts so the
    number can be checked: {"sr", "sr_star", "dsr", "n_obs", "skew", "kurt", "n_trials"}.
    Read dsr < 0.95 as "not distinguishable from the best of the trials by chance"."""
    r = _series(returns, minimum=4)
    sr = sharpe_ratio(r)
    skew, kurt = moments(r)
    sr_star = expected_max_sharpe(n_trials, trial_sr_variance)
    dsr = probabilistic_sharpe_ratio(sr, sr_star, r.size, skew, kurt)
    return {"sr": sr, "sr_star": sr_star, "dsr": dsr, "n_obs": int(r.size), "skew": skew, "kurt": kurt,
            "n_trials": int(n_trials)}


class TrialCounter:
    """Counts the distinct trials (rules, windows, variants, parameters) tried in one study, and keeps each
    trial's per-period Sharpe so the variance DSR needs comes from the trials themselves, not a guess.

    A trial is counted once by name (re-registering the same name replaces its Sharpe, never adds a trial).
    `to_json` / `from_json` / `save` / `load` keep the ledger in a small file next to the pre-registration."""

    def __init__(self, study: str):
        """An empty ledger for the named study."""
        if not isinstance(study, str) or not study.strip():
            raise ValueError("a study needs a name")
        self.study = study.strip()
        self._sharpes: dict[str, float] = {}

    def register(self, name: str, returns=None, *, sharpe: float | None = None) -> None:
        """Record one trial by `name`, with its `returns` or its per-period `sharpe` (exactly one)."""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("a trial needs a name")
        if (returns is None) == (sharpe is None):
            raise ValueError("give exactly one of returns or sharpe")
        value = sharpe_ratio(returns) if returns is not None else float(sharpe)
        if not math.isfinite(value):
            raise ValueError("the trial's Sharpe ratio is not finite")
        self._sharpes[name.strip()] = value

    @property
    def n_trials(self) -> int:
        return len(self._sharpes)

    def sharpe_variance(self) -> float:
        """Sample variance of the registered Sharpe ratios (needs at least 2 trials)."""
        if self.n_trials < 2:
            raise ValueError("the variance of trial Sharpe ratios needs at least 2 trials")
        return float(np.var(list(self._sharpes.values()), ddof=1))

    def deflate(self, name: str, returns) -> dict:
        """DSR of trial `name`'s `returns`, deflated by this ledger's trial count and Sharpe variance."""
        if str(name).strip() not in self._sharpes:
            raise ValueError(f"trial {name!r} was never registered")
        return deflated_sharpe_ratio(returns, self.n_trials, self.sharpe_variance())

    def to_json(self) -> str:
        return json.dumps({"study": self.study, "trials": dict(sorted(self._sharpes.items()))}, indent=2)

    @classmethod
    def from_json(cls, text: str) -> "TrialCounter":
        """Rebuild a ledger written by `to_json`."""
        data = json.loads(text)
        counter = cls(data["study"])
        for name, value in data["trials"].items():
            counter.register(name, sharpe=value)
        return counter

    def save(self, path) -> None:
        Path(path).write_text(self.to_json() + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path) -> "TrialCounter":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))


def probability_of_backtest_overfitting(returns, n_blocks: int = 16, *, max_combinations: int = 20000) -> dict:
    """PBO by combinatorial symmetric cross-validation (CSCV). `returns` is a T x N matrix: one column per
    trial, all over the same T periods. Rows are cut into `n_blocks` (even) contiguous blocks; for every way
    to pick half of them as in-sample, the in-sample best trial (by Sharpe) is ranked among all trials on the
    other half. PBO is the share of splits where that best trial lands at or below the out-of-sample median.
    Returns {"pbo", "n_splits", "n_trials", "logits"} (logit of the relative OOS rank; <= 0 is a miss).
    More combinations than `max_combinations` raises ValueError instead of sampling quietly."""
    matrix = np.asarray(returns, dtype=float)
    if matrix.ndim != 2 or matrix.shape[1] < 2:
        raise ValueError("returns must be a T x N matrix with at least 2 trials")
    if not np.isfinite(matrix).all():
        raise ValueError("returns hold a non-finite value")
    if n_blocks < 2 or n_blocks % 2:
        raise ValueError("n_blocks must be an even number of at least 2")
    rows, trials = matrix.shape
    if rows < 2 * n_blocks:
        raise ValueError("each block needs at least 2 periods")
    if math.comb(n_blocks, n_blocks // 2) > max_combinations:
        raise ValueError("too many combinations; lower n_blocks or raise max_combinations")
    edges = np.linspace(0, rows, n_blocks + 1).astype(int)
    blocks = [matrix[edges[i]:edges[i + 1]] for i in range(n_blocks)]

    def sharpes(parts):
        data = np.vstack(parts)
        sd = data.std(axis=0, ddof=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            out = data.mean(axis=0) / sd
        return np.where(sd > 0, out, -np.inf)          # a flat trial can never be the best

    logits = []
    for chosen in itertools.combinations(range(n_blocks), n_blocks // 2):
        train = sharpes([blocks[i] for i in chosen])
        test = sharpes([blocks[i] for i in range(n_blocks) if i not in chosen])
        best = int(np.argmax(train))
        rank = 1 + int((test < test[best]).sum())       # 1 = worst .. N = best out of sample
        relative = rank / (trials + 1)
        logits.append(math.log(relative / (1 - relative)))
    return {"pbo": float(np.mean([x <= 0 for x in logits])), "n_splits": len(logits),
            "n_trials": trials, "logits": logits}


def combinatorial_purged_splits(n_samples: int, n_groups: int = 6, n_test_groups: int = 2, *,
                                embargo: int = 0, label_end: Sequence[int] | None = None
                                ) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """Yield (train_index, test_index) for every choice of `n_test_groups` of `n_groups` contiguous groups.

    Purge: a training sample is dropped when its label window [i, label_end[i]] overlaps any test sample's
    window. `label_end[i]` is the last index the label of sample i looks at (default i, no look-ahead).
    Embargo: `embargo` more samples after the last outcome of each test block are dropped from training, so serial correlation
    cannot leak across the boundary. Every split has non-empty train and test sets or ValueError is raised.
    The number of backtest paths this scheme assembles is `n_paths(n_groups, n_test_groups)`."""
    if not (isinstance(n_samples, (int, np.integer)) and n_samples >= n_groups >= 2):
        raise ValueError("need n_samples >= n_groups >= 2")
    if not (1 <= n_test_groups < n_groups):
        raise ValueError("n_test_groups must be at least 1 and below n_groups")
    if embargo < 0 or int(embargo) != embargo:
        raise ValueError("embargo must be a whole number of samples, not negative")
    ends = np.arange(n_samples) if label_end is None else np.asarray(label_end, dtype=float)
    if ends.shape != (n_samples,) or not np.isfinite(ends).all() or (ends < np.arange(n_samples)).any():
        raise ValueError("label_end needs one finite end index per sample, never before the sample itself")
    edges = np.linspace(0, n_samples, n_groups + 1).astype(int)
    starts = np.arange(n_samples)
    for chosen in itertools.combinations(range(n_groups), n_test_groups):
        test_mask = np.zeros(n_samples, dtype=bool)
        keep = np.ones(n_samples, dtype=bool)      # purging also removes the test samples themselves
        for g in chosen:
            lo, hi = edges[g], edges[g + 1]
            test_mask[lo:hi] = True
            # The block's own labels look as far as `reach`, past its last sample: a training sample that
            # starts before then shares outcomes with the test, as does one whose label reaches into the block.
            reach = max(int(ends[lo:hi].max()), int(hi) - 1)
            keep &= ~((starts <= reach) & (ends >= lo))
            keep[reach + 1:reach + 1 + int(embargo)] = False      # embargo after the last outcome of the block
        train, test = np.flatnonzero(keep), np.flatnonzero(test_mask)
        if train.size == 0 or test.size == 0:
            raise ValueError("purge and embargo left no training samples; use fewer test groups or a smaller embargo")
        yield train, test


def n_paths(n_groups: int, n_test_groups: int) -> int:
    """Number of complete backtest paths combinatorial CV assembles: C(N, k) * k / N."""
    if not (1 <= n_test_groups < n_groups):
        raise ValueError("need 1 <= n_test_groups < n_groups")
    return math.comb(n_groups, n_test_groups) * n_test_groups // n_groups

"""overfitting: DSR, PBO (CSCV), combinatorial purged CV and the trial counter on invented return series."""
import json
import math

import numpy as np
import pytest

import overfitting as ov


def _noise(n=250, seed=0, drift=0.0, vol=0.01):
    """Seeded normal returns."""
    return np.random.default_rng(seed).normal(drift, vol, n)


def test_sharpe_and_moments_match_definitions():
    """Sharpe is mean over sample sd; a normal sample has skew near 0 and kurtosis near 3."""
    r = _noise(20000, 1, 0.001)
    assert ov.sharpe_ratio(r) == pytest.approx(r.mean() / r.std(ddof=1))
    skew, kurt = ov.moments(r)
    assert abs(skew) < 0.1 and kurt == pytest.approx(3, abs=0.2)


@pytest.mark.parametrize("bad", [[1.0], [1.0, float("nan"), 2.0], [[1.0, 2.0], [3.0, 4.0]], [2.0, 2.0, 2.0]])
def test_bad_series_raise(bad):
    """Too short, non-finite, 2-D or zero-variance input is refused, never defaulted."""
    with pytest.raises(ValueError):
        ov.sharpe_ratio(bad)


def test_moments_need_four_points_and_variance():
    """Moments of fewer than four points or a flat series raise."""
    with pytest.raises(ValueError):
        ov.moments([1.0, 2.0, 3.0])
    with pytest.raises(ValueError):
        ov.moments([1.0, 1.0, 1.0, 1.0])


def test_psr_is_half_at_the_benchmark_and_rises_with_sample_and_edge():
    """PSR equals 0.5 when sr equals the benchmark, grows with more observations, and falls with fat tails."""
    assert ov.probabilistic_sharpe_ratio(0.1, 0.1, 100) == pytest.approx(0.5)
    assert ov.probabilistic_sharpe_ratio(0.1, 0.0, 400) > ov.probabilistic_sharpe_ratio(0.1, 0.0, 100) > 0.5
    assert ov.probabilistic_sharpe_ratio(0.1, 0.0, 100, kurt=10) < ov.probabilistic_sharpe_ratio(0.1, 0.0, 100)
    assert ov.probabilistic_sharpe_ratio(0.1, 0.0, 100, skew=-1) < ov.probabilistic_sharpe_ratio(0.1, 0.0, 100, skew=1)
    expected = 0.5 * (1 + math.erf((0.1 * math.sqrt(99) / math.sqrt(1 + 0.25 * 0.01 * 2)) / math.sqrt(2)))
    assert ov.probabilistic_sharpe_ratio(0.1, 0.0, 100) == pytest.approx(expected)


def test_psr_rejects_bad_inputs():
    """One observation, or a moment set that makes the variance non-positive, raises."""
    with pytest.raises(ValueError):
        ov.probabilistic_sharpe_ratio(0.1, 0.0, 1)
    with pytest.raises(ValueError):
        ov.probabilistic_sharpe_ratio(10.0, 0.0, 100, skew=5.0, kurt=1.0)


def test_expected_max_sharpe_known_value_and_monotone():
    """100 trials with unit variance expect a best Sharpe near 2.53; more trials or more spread raise it."""
    assert ov.expected_max_sharpe(100, 1.0) == pytest.approx(2.53, abs=0.01)
    assert ov.expected_max_sharpe(1, 5.0) == 0.0
    assert ov.expected_max_sharpe(10, 1.0) < ov.expected_max_sharpe(1000, 1.0)
    assert ov.expected_max_sharpe(50, 0.01) < ov.expected_max_sharpe(50, 0.04)
    assert ov.expected_max_sharpe(50, 0.0) == 0.0


@pytest.mark.parametrize("n, var", [(0, 1.0), (2.5, 1.0), (-3, 1.0), (10, -1.0), (10, float("nan")), (10, float("inf"))])
def test_expected_max_sharpe_rejects_bad_inputs(n, var):
    """A non-whole or non-positive trial count and a negative or non-finite variance raise."""
    with pytest.raises(ValueError, match="n_trials|trial_sr_variance"):
        ov.expected_max_sharpe(n, var)


def test_dsr_with_one_trial_equals_psr_against_zero():
    """With a single trial there is nothing to deflate."""
    r = _noise(300, 2, 0.001)
    out = ov.deflated_sharpe_ratio(r, 1, 0.0)
    skew, kurt = ov.moments(r)
    assert out["sr_star"] == 0.0
    assert out["dsr"] == pytest.approx(ov.probabilistic_sharpe_ratio(ov.sharpe_ratio(r), 0.0, 300, skew, kurt))
    assert out["n_trials"] == 1 and out["n_obs"] == 300


def test_dsr_falls_as_the_trial_count_rises():
    """The same returns look less impressive the more trials were tried."""
    r = _noise(500, 3, 0.0008)
    low = ov.deflated_sharpe_ratio(r, 2, 0.0004)["dsr"]
    high = ov.deflated_sharpe_ratio(r, 500, 0.0004)["dsr"]
    assert high < low


def test_trial_counter_counts_names_once_and_deflates():
    """Re-registering a name replaces it; the variance and the DSR come from the ledger."""
    c = ov.TrialCounter("swing-v1.3")
    for k in range(5):
        c.register(f"t{k}", _noise(250, k, 0.0005 * k))
    assert c.n_trials == 5
    c.register("t0", sharpe=0.01)
    assert c.n_trials == 5
    assert c.sharpe_variance() == pytest.approx(np.var([c._sharpes[f"t{k}"] for k in range(5)], ddof=1))
    best = _noise(250, 4, 0.002)
    out = c.deflate("t4", best)
    assert out["n_trials"] == 5 and 0.0 <= out["dsr"] <= 1.0


def test_trial_counter_errors_and_roundtrip(tmp_path):
    """Needs a name, exactly one of returns/sharpe, 2 trials for a variance; saves and loads the same ledger."""
    c = ov.TrialCounter("s")
    with pytest.raises(ValueError):
        c.sharpe_variance()
    for bad in ({"name": ""}, {"name": "a"}, {"name": "a", "returns": [1, 2, 3], "sharpe": 0.1},
                {"name": "a", "sharpe": float("nan")}, {"name": 5, "sharpe": 0.1}):
        with pytest.raises(ValueError):
            c.register(**bad)
    with pytest.raises(ValueError):
        ov.TrialCounter(" ")
    c.register("a", sharpe=0.1)
    c.register("b", sharpe=0.3)
    with pytest.raises(ValueError):
        c.deflate("zzz", _noise())
    path = tmp_path / "trials.json"
    c.save(path)
    again = ov.TrialCounter.load(path)
    assert again.study == "s" and again.n_trials == 2 and json.loads(path.read_text())["trials"] == {"a": 0.1, "b": 0.3}
    assert again.sharpe_variance() == pytest.approx(c.sharpe_variance())


def test_pbo_is_high_for_pure_noise_and_zero_for_a_real_edge():
    """Twenty noise trials: the in-sample winner is a coin flip out of sample. One trial with a real edge wins both halves."""
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 0.01, (320, 20))
    out = ov.probability_of_backtest_overfitting(noise, 8)
    assert 0.3 <= out["pbo"] <= 0.7 and out["n_splits"] == math.comb(8, 4) and out["n_trials"] == 20
    edge = noise.copy()
    edge[:, 5] += 0.01
    assert ov.probability_of_backtest_overfitting(edge, 8)["pbo"] == 0.0


def test_pbo_flags_a_regime_flip():
    """Two trials that each win one half and lose the other: the in-sample best is the out-of-sample worst."""
    t = 400
    sign = np.where(np.arange(t) < t // 2, 1.0, -1.0)
    rng = np.random.default_rng(1)
    matrix = np.column_stack([sign * 0.01 + rng.normal(0, 0.002, t), -sign * 0.01 + rng.normal(0, 0.002, t)])
    assert ov.probability_of_backtest_overfitting(matrix, 4)["pbo"] >= 0.5


def test_pbo_input_checks():
    """Shape, finite values, even blocks, block size and combination cap are all enforced."""
    ok = np.random.default_rng(0).normal(0, 1, (64, 3))
    for bad, kw in ((ok[:, :1], {}), (np.where(ok > 5, ok, np.nan), {}), (ok, {"n_blocks": 3}), (ok, {"n_blocks": 0}),
                    (ok[:10], {"n_blocks": 8}), (ok, {"n_blocks": 16, "max_combinations": 10})):
        with pytest.raises(ValueError):
            ov.probability_of_backtest_overfitting(bad, **kw)
    with pytest.raises(ValueError):
        ov.probability_of_backtest_overfitting(ok.ravel())


def test_pbo_flat_trial_never_wins():
    """A trial with zero variance is ranked last in sample, not used to divide by zero."""
    rng = np.random.default_rng(2)
    m = np.column_stack([np.zeros(80), rng.normal(0, 0.01, 80), rng.normal(0, 0.01, 80)])
    out = ov.probability_of_backtest_overfitting(m, 4)
    assert all(math.isfinite(x) for x in out["logits"])


def test_cpcv_counts_coverage_and_disjoint_sets():
    """6 groups, 2 test: 15 splits, each sample is tested 5 times, train and test never overlap, 5 paths."""
    splits = list(ov.combinatorial_purged_splits(120, 6, 2))
    assert len(splits) == 15 and ov.n_paths(6, 2) == 5
    seen = np.zeros(120, dtype=int)
    for train, test in splits:
        assert not set(train) & set(test)
        seen[test] += 1
    assert set(seen) == {5}


def test_cpcv_purges_overlapping_labels_and_embargoes():
    """With 3-step labels no training window touches a test window; the embargo removes samples after a test block."""
    n, h, emb = 120, 3, 4
    ends = np.minimum(np.arange(n) + h, n - 1)
    for train, test in ov.combinatorial_purged_splits(n, 6, 2, embargo=emb, label_end=ends):
        for i in train:
            assert not any(i <= j and ends[i] >= j or j <= i and ends[j] >= i for j in test)
        last = np.flatnonzero(np.diff(test) > 1).tolist() + [len(test) - 1]
        for k in last:
            after = test[k] + 1
            assert not set(range(after, min(n, after + emb))) & set(train)
    plain = [len(tr) for tr, _ in ov.combinatorial_purged_splits(n, 6, 2)]
    purged = [len(tr) for tr, _ in ov.combinatorial_purged_splits(n, 6, 2, embargo=emb, label_end=ends)]
    assert all(p < q for p, q in zip(purged, plain))


def test_cpcv_label_window_starting_before_a_block_is_purged():
    """A training sample whose label shares a day with a test label is dropped, before the block and after it; the next one is kept."""
    n = 60
    ends = np.arange(n) + 2
    ends = np.minimum(ends, n - 1)
    train, test = next(ov.combinatorial_purged_splits(n, 6, 1, label_end=ends))      # test = group 0: samples 0..9
    assert test.tolist() == list(range(10)) and train[0] == 12          # sample 9 looks as far as 11
    train, test = list(ov.combinatorial_purged_splits(n, 6, 1, label_end=ends))[1]   # test = 10..19
    assert 8 not in train and 9 not in train and 7 in train and 21 not in train and 22 in train


@pytest.mark.parametrize("args, kw", [
    ((10, 1, 1), {}), ((3, 6, 2), {}), ((60, 6, 6), {}), ((60, 6, 0), {}), ((60, 6, 2), {"embargo": -1}),
    ((60, 6, 2), {"embargo": 1.5}), ((60, 6, 2), {"label_end": [1, 2, 3]}),
    ((60, 6, 2), {"label_end": [float("nan")] * 60}), ((60, 6, 2), {"label_end": list(range(60))[::-1]}),
    ((60, 6, 2), {"embargo": 200})])
def test_cpcv_rejects_bad_setups(args, kw):
    """Bad group counts, embargo, label ends or an embargo that empties training all raise, each with its own message."""
    want = {"label_end": "label_end", "embargo": "embargo"}
    key = next((k for k in kw if k in want), None)
    if key == "embargo" and kw["embargo"] == 200:
        message = "left no training"
    elif key:
        message = want[key]
    else:
        message = "n_samples >= n_groups|n_test_groups"
    with pytest.raises(ValueError, match=message):
        list(ov.combinatorial_purged_splits(*args, **kw))


def test_n_paths_values():
    """C(N,k) k / N: the textbook (6,2) gives 5, (10,2) gives 9; bad k raises."""
    assert ov.n_paths(6, 2) == 5 and ov.n_paths(10, 2) == 9 and ov.n_paths(4, 1) == 1
    with pytest.raises(ValueError):
        ov.n_paths(4, 4)


def test_pbo_default_sixteen_blocks_runs_in_reasonable_time():
    """The default 16 blocks means 12,870 splits; it must still finish quickly on a normal-sized matrix."""
    m = np.random.default_rng(5).normal(0, 0.01, (640, 12))
    out = ov.probability_of_backtest_overfitting(m)
    assert out["n_splits"] == 12870 and 0.2 <= out["pbo"] <= 0.8


def test_cpcv_accepts_numpy_sample_counts():
    """A numpy integer length (len of an array, shape entry) is a valid n_samples."""
    assert len(list(ov.combinatorial_purged_splits(np.int64(60), 6, 2))) == 15


def test_moments_refuse_non_finite_and_have_the_right_skew_sign():
    """NaN or inf raises; an exponential sample is right-skewed (positive), its mirror negative."""
    for bad in ([1.0, 2.0, float("nan"), 4.0], [1.0, 2.0, float("inf"), 4.0]):
        with pytest.raises(ValueError, match="non-finite"):
            ov.moments(bad)
    sample = np.random.default_rng(4).exponential(1.0, 5000)
    assert ov.moments(sample)[0] > 1.5 and ov.moments(-sample)[0] < -1.5
    with pytest.raises(ValueError, match="non-finite"):
        ov.deflated_sharpe_ratio([0.1, float("nan"), 0.2, 0.3, 0.1], 3, 0.01)


    """A zero or overflowing estimator variance raises instead of dividing by zero or returning a non-finite probability."""
    """A zero or NaN estimator variance raises instead of dividing by zero or returning NaN."""
    with pytest.raises(ValueError, match="variance"):
        ov.probabilistic_sharpe_ratio(1.0, 0.0, 100, skew=1.0, kurt=1.0)
        ov.probabilistic_sharpe_ratio(10.0, 0.0, 100, skew=1e308)
        ov.probabilistic_sharpe_ratio(0.1, 0.0, 100, skew=float("nan"))


def test_expected_max_sharpe_scales_with_the_standard_deviation():
    """The benchmark is proportional to the sd of trial Sharpes: variance 0.25 gives half the unit-variance value."""
    assert ov.expected_max_sharpe(100, 0.25) == pytest.approx(ov.expected_max_sharpe(100, 1.0) / 2)


def test_one_trial_has_no_sharpe_variance():
    """A single registered trial cannot give a variance, and cannot deflate."""
    c = ov.TrialCounter("s")
    c.register("a", sharpe=0.1)
    with pytest.raises(ValueError, match="at least 2"):
        c.sharpe_variance()
    with pytest.raises(ValueError, match="at least 2"):
        c.deflate("a", _noise())


def test_pbo_median_rank_counts_as_a_miss():
    """Three trials where the in-sample best is exactly the out-of-sample median (logit 0): a miss, so PBO is 1."""
    wave = np.tile([1.0, -1.0], 10)
    level = np.array([[3.0, 2.0], [2.0, 3.0], [1.0, 1.5]])          # trial x block mean
    matrix = np.column_stack([np.concatenate([wave + level[i, 0], wave + level[i, 1]]) for i in range(3)])
    out = ov.probability_of_backtest_overfitting(matrix, 2)
    assert out["logits"] == [0.0, 0.0] and out["pbo"] == 1.0


def test_pbo_flat_trial_is_never_the_in_sample_best():
    """A flat trial is last in sample even when every other trial loses there, so a trial that turns up later still wins."""
    t = 200
    flip = np.where(np.arange(t) < t // 2, -1.0, 1.0) * 0.01 + np.tile([0.002, -0.002], t // 2)
    out = ov.probability_of_backtest_overfitting(np.column_stack([np.zeros(t), flip]), 4)
    assert out["pbo"] == 0.0


def test_cpcv_purges_a_long_label_that_spans_a_whole_test_block():
    """A sample before the block whose label runs past the block end overlaps it and is purged."""
    n = 60
    ends = np.arange(n)
    ends[5] = 50
    for train, test in ov.combinatorial_purged_splits(n, 6, 1, label_end=ends):
        if test[0] == 10:
            assert 5 not in train.tolist()


@pytest.mark.parametrize("args", [(0.1, float("nan"), 100), (0.1, float("inf"), 100), (float("nan"), 0.0, 100), (0.1, 0.0, float("nan")),
                                  (0.1, 0.0, float("inf")), (0.1, 0.0, 100, float("nan")), (0.1, 0.0, 100, 0.0, float("inf"))])
def test_psr_refuses_any_non_finite_input(args):
    """A NaN or infinite sharpe, benchmark, n_obs, skew or kurtosis raises instead of returning a NaN probability."""
    with pytest.raises(ValueError, match="finite"):
        ov.probabilistic_sharpe_ratio(*args)


def test_cpcv_no_training_label_shares_a_day_with_a_test_label():
    """Labels look 5 days ahead, so those of a test block end after it: training starts again 6 days after the block, then waits out the embargo. Labels past the data's end are allowed."""
    n = 60
    ends = np.arange(n) + 5
    for train, test in ov.combinatorial_purged_splits(n, 6, 2, label_end=ends):
        assert not any(i <= ends[t] and ends[i] >= t for i in train for t in test)
    for wait, first in ((0, 15), (3, 18)):
        train, _ = next(ov.combinatorial_purged_splits(n, 6, 1, label_end=ends, embargo=wait))
        assert train[0] == first and len(train) == n - first
    ends[4] = 30          # the longest label of the block is not its last one
    assert next(ov.combinatorial_purged_splits(n, 6, 1, label_end=ends))[0][0] == 31

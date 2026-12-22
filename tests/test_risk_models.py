"""regime_hmm, monte_carlo and portfolio_opt: recovery of known truths, point-in-time filtering, loud failures, determinism."""
import numpy as np
import pandas as pd
import pytest

import monte_carlo as mc
import portfolio_opt as po
import regime_hmm as hmm


def two_regime_returns(n=1500, seed=1, calm=0.007, stress=0.02):
    """Markov-switching returns with known calm and stress volatility (stay 98% / 95%)."""
    rng, state, out = np.random.default_rng(seed), 0, []
    stay = (0.98, 0.95)
    for _ in range(n):
        state = state if rng.random() < stay[state] else 1 - state
        out.append(rng.normal((0.0006, -0.001)[state], (calm, stress)[state]))
    return np.array(out)


# ---------------------------------------------------------------- HMM

def test_hmm_recovers_known_regimes_and_sorts_calm_first():
    """Fitted variances land near 0.007^2 and 0.02^2 (within 30%), state 0 is the calm one, and rows of the transition matrix sum to 1."""
    model = hmm.fit_hmm(two_regime_returns())
    assert model["status"] == "OK" and model["converged"] and model["names"] == ("CALM", "STRESS")
    assert model["variance"][0] < model["variance"][1]
    assert model["variance"][0] == pytest.approx(0.007 ** 2, rel=0.3) and model["variance"][1] == pytest.approx(0.02 ** 2, rel=0.3)
    assert np.allclose(np.array(model["transition"]).sum(axis=1), 1.0) and all(p > 0.85 for p in model["stay_probability"])
    assert model["consumed_by_scoring"] is False and sum(model["pi"]) == pytest.approx(1.0)


def test_hmm_is_deterministic_and_em_never_lowers_the_likelihood():
    """Two fits of the same data are identical; allowing more iterations never gives a lower log-likelihood."""
    x = two_regime_returns(800, seed=5)
    assert hmm.fit_hmm(x) == hmm.fit_hmm(x)
    original, last = hmm.MAX_ITERATIONS, -np.inf
    try:
        for limit in (1, 2, 4, 8, 16):
            hmm.MAX_ITERATIONS = limit
            current = hmm.fit_hmm(x)["log_likelihood"]
            assert current >= last - 1e-9
            last = current
    finally:
        hmm.MAX_ITERATIONS = original


def test_hmm_filtered_probabilities_are_point_in_time():
    """Probabilities for the first 1000 days are identical whether or not later days exist; each row sums to 1."""
    x = two_regime_returns(1200)
    model = hmm.fit_hmm(x[:1000])
    short, long = hmm.filter_probabilities(x[:1000], model), hmm.filter_probabilities(x, model)
    assert np.allclose(short, long[:1000]) and np.allclose(long.sum(axis=1), 1.0)


def test_hmm_current_regime_reads_stress_after_a_volatile_tail():
    """After 15 violent days the latest state is STRESS; after 15 quiet days it is CALM."""
    x = two_regime_returns(1200)
    model = hmm.fit_hmm(x)
    rng = np.random.default_rng(9)
    assert hmm.current_regime(np.concatenate([x, rng.normal(-0.01, 0.03, 15)]), model)["regime"] == "STRESS"
    assert hmm.current_regime(np.concatenate([x, rng.normal(0.0005, 0.004, 15)]), model)["regime"] == "CALM"


def test_hmm_three_states_have_three_names():
    """n_states=3 gives CALM / NORMAL / STRESS with variances in increasing order."""
    model = hmm.fit_hmm(two_regime_returns(2000), n_states=3)
    assert model["names"] == ("CALM", "NORMAL", "STRESS") and model["variance"] == sorted(model["variance"])


def test_hmm_fails_loudly_on_bad_short_flat_or_unconverged_data():
    """Short, NaN, non-numeric, flat data and a bad state count are refused; a one-iteration fit is NOT_CONVERGED and not usable."""
    assert hmm.fit_hmm(np.zeros(10))["status"] == "INSUFFICIENT_HISTORY"
    assert hmm.fit_hmm([float("nan")] * 300)["status"] == "BAD_INPUT" and hmm.fit_hmm(["a"] * 300)["status"] == "BAD_INPUT"
    assert hmm.fit_hmm(np.full(300, 0.001))["status"] == "DEGENERATE" and hmm.fit_hmm(two_regime_returns(), n_states=4)["status"] == "BAD_INPUT"
    original = hmm.MAX_ITERATIONS
    try:
        hmm.MAX_ITERATIONS = 1
        weak = hmm.fit_hmm(two_regime_returns())
    finally:
        hmm.MAX_ITERATIONS = original
    assert weak["status"] == "NOT_CONVERGED" and hmm.current_regime([0.0] * 5, weak) == {"status": "NOT_CONVERGED", "regime": None, "consumed_by_scoring": False}
    with pytest.raises(ValueError):
        hmm.filter_probabilities([0.0], {"status": "BAD_INPUT"})
    with pytest.raises(ValueError):
        hmm.filter_probabilities([float("nan")], hmm.fit_hmm(two_regime_returns()))


# ---------------------------------------------------------------- Monte Carlo

def test_monte_carlo_is_seeded_and_ordered():
    """Same seed gives identical results, another seed differs; terminal quantiles increase; drawdown is between 0 and 1."""
    x = np.random.default_rng(3).normal(0.0005, 0.01, 500)
    first = mc.simulate(x, 20, n_paths=3000, seed=1)
    assert first == mc.simulate(x, 20, n_paths=3000, seed=1) and first != mc.simulate(x, 20, n_paths=3000, seed=2)
    values = [first["terminal"][str(q)] for q in mc.QUANTILES]
    assert first["status"] == "OK" and values == sorted(values) and 0 <= first["max_drawdown"]["median"] <= first["max_drawdown"]["p95"] < 1
    assert first["expected_shortfall_5"] <= values[0] and first["consumed_by_scoring"] is False and "history" in first["caveat"]


def test_monte_carlo_matches_exact_answers_on_constant_returns():
    """Constant +1% days: terminal is exactly 1.01^h - 1, no loss, no drawdown. Constant -1%: certain loss, drawdown equals the loss."""
    up = mc.simulate(np.full(200, 0.01), 10, n_paths=100)
    assert up["terminal"]["0.5"] == pytest.approx(1.01 ** 10 - 1) and up["probability_of_loss"] == 0.0 and up["max_drawdown"]["p95"] == 0.0
    down = mc.simulate(np.full(200, -0.01), 10, n_paths=100)
    assert down["probability_of_loss"] == 1.0 and down["max_drawdown"]["median"] == pytest.approx(1 - 0.99 ** 10)


def test_monte_carlo_blocks_keep_short_term_structure():
    """Alternating +5%/-5% days: with 2-day blocks every path ends at the same value; with 1-day blocks the paths differ."""
    x = np.tile([0.05, -0.05], 100)
    paired = mc.simulate(x, 4, n_paths=500, block=2, seed=0)
    assert paired["terminal"]["0.05"] == pytest.approx(paired["terminal"]["0.95"]) and paired["terminal"]["0.5"] == pytest.approx((1.05 * 0.95) ** 2 - 1)
    single = mc.simulate(x, 4, n_paths=500, block=1, seed=0)
    assert single["terminal"]["0.05"] < single["terminal"]["0.95"]


def test_monte_carlo_horizon_not_a_multiple_of_the_block_is_cut_exactly():
    """Horizon 3 with 2-day blocks uses exactly 3 days: constant 1% days give 1.01^3 - 1."""
    assert mc.simulate(np.full(200, 0.01), 3, n_paths=10, block=2)["terminal"]["0.5"] == pytest.approx(1.01 ** 3 - 1)


def test_monte_carlo_refuses_bad_input():
    """Short history, NaN, a -100% day, silly sizes, bool or float arguments and a block longer than the history are refused."""
    good = np.full(200, 0.001)
    assert mc.simulate(good[:50], 5)["status"] == "INSUFFICIENT_HISTORY" and mc.simulate(good, 5, block=500)["status"] == "INSUFFICIENT_HISTORY"
    for bad in (np.append(good, np.nan), np.append(good, -1.0), ["x"] * 200):
        assert mc.simulate(bad, 5)["status"] == "BAD_INPUT"
    for kwargs in ({"horizon": 0}, {"horizon": True}, {"horizon": 2.5}, {"horizon": 5, "n_paths": 0}, {"horizon": 5, "block": 0}, {"horizon": 10 ** 6, "n_paths": 10 ** 4}):
        assert mc.simulate(good, **kwargs)["status"] == "BAD_INPUT", kwargs


# ---------------------------------------------------------------- portfolio optimiser

def sample_returns(seed=0, days=1000, vols=(0.01, 0.02, 0.03)):
    """Independent normal columns with the given daily volatilities, as a DataFrame with stock names."""
    rng = np.random.default_rng(seed)
    return pd.DataFrame(rng.normal(0, 1, (days, len(vols))) * np.array(vols), columns=[f"S{i}" for i in range(len(vols))])


def test_shrunk_covariance_properties():
    """Trace is preserved, the result is positive definite even with more stocks than days, and shrinkage is in [0, 1]."""
    wide = np.random.default_rng(1).normal(0, 0.01, (30, 60))
    cov, shrink = po.shrunk_covariance(wide)
    assert 0 <= shrink <= 1 and np.linalg.eigvalsh(cov).min() > 0
    raw = np.cov(wide.T, bias=True)
    assert np.trace(cov) == pytest.approx(np.trace(raw))
    flat, zero = po.shrunk_covariance(np.zeros((100, 3)))
    assert zero == 0.0 and np.allclose(flat, 0)


def test_min_variance_beats_equal_weight_and_respects_the_cap():
    """Weights sum to 1 inside [0, cap]; the lowest-vol stock gets the most; volatility is below the equal-weight portfolio's."""
    r = sample_returns()
    best, equal = po.optimise(r, "min_variance", cap=0.6), po.optimise(r, "equal_weight", cap=1.0)
    w = best["weights"]
    assert best["status"] == "OK" and sum(w.values()) == pytest.approx(1.0) and all(0 <= v <= 0.6 + 1e-9 for v in w.values())
    assert w["S0"] > w["S1"] > w["S2"] and best["volatility_daily"] < equal["volatility_daily"] and best["consumed_by_scoring"] is False
    assert po.optimise(r, "min_variance", cap=0.4)["weights"]["S0"] == pytest.approx(0.4, abs=1e-6)


def test_risk_parity_equalises_risk_contributions():
    """With a loose cap every stock contributes about a third of the risk; the weights follow 1/volatility for uncorrelated stocks."""
    out = po.optimise(sample_returns(days=5000), "risk_parity", cap=1.0)
    assert out["status"] == "OK" and max(out["risk_contribution"].values()) - min(out["risk_contribution"].values()) < 0.02
    w = out["weights"]
    assert w["S0"] / w["S1"] == pytest.approx(2.0, rel=0.1) and w["S0"] / w["S2"] == pytest.approx(3.0, rel=0.1)


def test_max_sharpe_uses_the_given_expected_returns():
    """The stock with the best return per unit risk hits the cap; a missing, wrong-sized or non-finite `expected_returns` is BAD_INPUT."""
    r = sample_returns(days=3000)
    out = po.optimise(r, "max_sharpe", cap=0.5, expected_returns=[0.0006, 0.0002, 0.0001])
    assert out["status"] == "OK" and out["weights"]["S0"] == pytest.approx(0.5, abs=1e-6)
    for bad in (None, [0.1, 0.1], [0.1, float("nan"), 0.1], ["a", "b", "c"]):
        assert po.optimise(r, "max_sharpe", cap=0.5, expected_returns=bad)["status"] == "BAD_INPUT"
    assert po.optimise(r, "max_sharpe", cap=0.5, expected_returns=[-0.001, -0.002, 0.0])["status"] == "NO_POSITIVE_EXCESS_RETURN"
    assert po.optimise(r, "max_sharpe", cap=0.5, expected_returns=[0.0006, 0.0, 0.0], risk_free=0.001)["status"] == "NO_POSITIVE_EXCESS_RETURN"


def test_optimiser_fails_loudly():
    """Infeasible cap, short history, NaN, one stock, unknown method, bad cap and non-numeric input are refused with a status and no weights."""
    r = sample_returns()
    assert po.optimise(r, cap=0.3)["status"] == "INFEASIBLE_CAP" and po.optimise(r, "equal_weight", cap=0.2)["status"] == "INFEASIBLE_CAP"
    assert po.optimise(r.iloc[:20], cap=0.5)["status"] == "INSUFFICIENT_HISTORY"
    assert po.optimise(r.assign(S0=np.nan), cap=0.5)["status"] == "BAD_INPUT" and po.optimise(r[["S0"]], cap=1.0)["status"] == "BAD_INPUT"
    assert po.optimise(r, "magic")["status"] == "BAD_INPUT" and po.optimise(r, cap=0)["status"] == "BAD_INPUT" and po.optimise(r, cap=1.5)["status"] == "BAD_INPUT"
    assert po.optimise([["a", "b"]] * 100)["status"] == "BAD_INPUT"
    assert "weights" not in po.optimise(r, cap=0.3)


def test_optimiser_reports_solver_trouble_and_names_arrays():
    """A solver that fails or returns weights that do not sum to 1 gives SOLVER_FAILED; plain arrays get asset_N names."""
    import types
    original = po.minimize
    try:
        po.minimize = lambda *a, **k: types.SimpleNamespace(success=False, x=np.zeros(3))
        assert po.optimise(sample_returns(), cap=0.5)["status"] == "SOLVER_FAILED"
        po.minimize = lambda *a, **k: types.SimpleNamespace(success=True, x=np.full(3, 0.2))
        assert po.optimise(sample_returns(), cap=0.5)["status"] == "SOLVER_FAILED"
    finally:
        po.minimize = original
    assert list(po.optimise(sample_returns().to_numpy(), cap=0.5)["weights"]) == ["asset_0", "asset_1", "asset_2"]


def test_duplicate_stocks_do_not_break_the_optimiser():
    """Two identical return columns (a singular covariance) still solve, thanks to shrinkage, and share the weight."""
    r = sample_returns(vols=(0.01, 0.02))
    r["S2"] = r["S0"]
    out = po.optimise(r, "min_variance", cap=0.7)
    assert out["status"] == "OK" and out["weights"]["S0"] == pytest.approx(out["weights"]["S2"], abs=1e-3)


def test_extra_edges_for_shrinkage_loss_probability_solver_flag_risk_free_and_state_order():
    """Shrinkage is capped at 1 on a tiny heavy-tailed sample; zero returns are not a loss; success=False fails even with sane weights;
    a higher risk-free rate changes the max-Sharpe choice; the HMM sorts states by variance even if its start order was reversed."""
    import types
    tiny = np.random.default_rng(9).standard_t(2, (6, 4))
    assert po.shrunk_covariance(tiny)[1] == 1.0
    assert mc.simulate(np.zeros(200), 5, n_paths=50)["probability_of_loss"] == 0.0
    original = po.minimize
    try:
        po.minimize = lambda *a, **k: types.SimpleNamespace(success=False, x=np.full(3, 1 / 3))
        assert po.optimise(sample_returns(), cap=0.5)["status"] == "SOLVER_FAILED"
    finally:
        po.minimize = original
    r = sample_returns(days=3000)
    mu = [0.0010, 0.0009, 0.0020]
    plain = po.optimise(r, "max_sharpe", cap=0.6, expected_returns=mu)["weights"]
    high_rf = po.optimise(r, "max_sharpe", cap=0.6, expected_returns=mu, risk_free=0.0008)["weights"]
    assert high_rf["S2"] > plain["S2"] + 0.1
    original_start = hmm._start
    try:
        hmm._start = lambda x, k, floor: tuple(np.asarray(part)[::-1] if i else part for i, part in enumerate(original_start(x, k, floor)))
        reordered = hmm.fit_hmm(two_regime_returns())
    finally:
        hmm._start = original_start
    assert reordered["variance"] == sorted(reordered["variance"])


def test_review_fixes_hmm_inputs_start_prior_collapse_and_empty():
    """Float or list state counts and many-column tables are BAD_INPUT; a single column works; the filter is shaped T x K and sums to 1 (it does depend on the window start);
    a series with many exact zeros is DEGENERATE or fits sanely (never an OK CALM state at the variance floor); empty filter input raises."""
    x = two_regime_returns()
    for bad in (2.0, [2], True, "2"):
        assert hmm.fit_hmm(x, n_states=bad)["status"] == "BAD_INPUT", bad
    assert hmm.fit_hmm(np.column_stack([x, x]))["status"] == "BAD_INPUT" and hmm.fit_hmm(x.reshape(-1, 1))["status"] == "OK"
    model = hmm.fit_hmm(x)
    assert np.allclose(hmm._stationary(np.array(model["transition"])).sum(), 1.0)
    window = hmm.filter_probabilities(x[-60:], model)
    assert window.shape == (60, 2) and np.allclose(window.sum(axis=1), 1.0)
    with pytest.raises(ValueError):
        hmm.filter_probabilities([], model)
    zeros = x.copy()
    zeros[np.random.default_rng(0).random(len(zeros)) < 0.4] = 0.0
    fit = hmm.fit_hmm(zeros)
    assert fit["status"] == "DEGENERATE"


def test_review_fixes_hmm_stops_when_likelihood_falls_or_states_collapse(monkeypatch):
    """A step that lowers the likelihood is NOT_CONVERGED (not 'converged'); NaN parameters or a near-empty state give DEGENERATE."""
    x = two_regime_returns()
    real = hmm._forward
    calls = {"n": 0}

    def falling(b, pi, a):
        """Forward pass whose likelihood gets worse on the third call."""
        alpha, scale = real(b, pi, a)
        calls["n"] += 1
        if calls["n"] == 3:
            scale = scale.copy()
            scale[0] *= 1e-200         # only the likelihood changes; the posterior is untouched
        return alpha, scale
    monkeypatch.setattr(hmm, "_forward", falling)
    assert hmm.fit_hmm(x)["status"] == "NOT_CONVERGED"
    monkeypatch.setattr(hmm, "_forward", real)
    monkeypatch.setattr(hmm, "MIN_STATE_SHARE", 0.9)
    assert hmm.fit_hmm(x)["status"] == "DEGENERATE"


def test_review_fixes_monte_carlo_memory_seed_and_shape():
    """The size guard counts the real index array (paths x blocks x block); bad seeds and many-column tables are BAD_INPUT."""
    x = np.full(300, 0.001)
    assert mc.simulate(x, 1, n_paths=1_000_000, block=250)["status"] == "BAD_INPUT"
    assert mc.simulate(x, 10, n_paths=100)["status"] == "OK"
    for seed in (-1, 1.5, None, True):
        assert mc.simulate(x, 5, seed=seed)["status"] == "BAD_INPUT", seed
    assert mc.simulate(np.column_stack([x, x]), 5)["status"] == "BAD_INPUT" and mc.simulate(x.reshape(-1, 1), 5, n_paths=10)["status"] == "OK"


def test_review_fixes_optimiser_names_cap_riskfree_and_binding_cap():
    """Duplicate names, bool or None caps and NaN risk-free are BAD_INPUT; a negative best mix is NO_POSITIVE_EXCESS_RETURN;
    cap_binding is reported; min variance does not change with the scale of the returns."""
    r = sample_returns()
    dup = pd.DataFrame(r.to_numpy(), columns=["A", "A", "B"])
    assert po.optimise(dup, cap=0.5)["status"] == "BAD_INPUT"
    for bad in (True, None, "0.5"):
        assert po.optimise(r, cap=bad)["status"] == "BAD_INPUT", bad
    assert po.optimise(r, "max_sharpe", cap=0.5, expected_returns=[0.001, 0.001, 0.001], risk_free=float("nan"))["status"] == "BAD_INPUT"
    four = sample_returns(vols=(0.01, 0.01, 0.01, 0.01))
    out = po.optimise(four, "max_sharpe", cap=0.25, expected_returns=[0.001, -0.01, -0.01, -0.01])
    assert out["status"] == "NO_POSITIVE_EXCESS_RETURN"
    assert po.optimise(r, "min_variance", cap=0.4)["cap_binding"] is True and po.optimise(r, "min_variance", cap=1.0)["cap_binding"] is False
    small = po.optimise(r * 0.001, "min_variance", cap=1.0)["weights"]
    big = po.optimise(r, "min_variance", cap=1.0)["weights"]
    assert all(small[k] == pytest.approx(big[k], abs=1e-3) for k in big)


def test_review_fix_edges_prior_nan_parameters_and_cap_after_renormalising(monkeypatch):
    """The filter's first row is the model's long-run distribution whatever `pi` says; NaN posteriors give DEGENERATE;
    weights that only meet the cap before renormalising are rejected."""
    import types
    model = {"status": "OK", "mean": [0.0, 0.0], "variance": [1e-4, 1e-4], "pi": [1.0, 0.0], "transition": [[0.9, 0.1], [0.3, 0.7]]}
    first = hmm.filter_probabilities([0.001], model)[0]
    assert first == pytest.approx([0.75, 0.25])
    monkeypatch.setattr(hmm, "_backward", lambda b, a, scale: np.full(b.shape, np.nan))
    assert hmm.fit_hmm(two_regime_returns())["status"] == "DEGENERATE"
    monkeypatch.undo()
    monkeypatch.setattr(po, "minimize", lambda *a, **k: types.SimpleNamespace(success=True, x=np.array([0.5, 0.2, 0.2999995])))
    assert po.optimise(sample_returns(), cap=0.5)["status"] == "SOLVER_FAILED"


def test_review_fixes_numpy_integers_overflow_and_non_converged_filter():
    """NumPy integer arguments behave like Python ints; compounding overflow is NUMERICAL_FAILURE, not OK; a non-converged model cannot filter."""
    x = np.random.default_rng(1).normal(0.0005, 0.01, 400)
    same = mc.simulate(x, 252, n_paths=50, block=5, seed=1)
    assert mc.simulate(x, np.uint64(252), n_paths=np.int64(50), block=np.uint8(5), seed=np.int64(1)) == same
    assert mc.simulate(np.full(120, 1.0), 2000, n_paths=1, block=1)["status"] == "NUMERICAL_FAILURE"
    original = hmm.MAX_ITERATIONS
    try:
        hmm.MAX_ITERATIONS = 1
        weak = hmm.fit_hmm(two_regime_returns())
    finally:
        hmm.MAX_ITERATIONS = original
    assert weak["status"] == "NOT_CONVERGED"
    with pytest.raises(ValueError):
        hmm.filter_probabilities([0.0, 0.01], weak)
    stationary = np.array([[0.99, 0.01], [0.01, 0.99]])
    model = {"status": "OK", "transition": stationary.tolist(), "mean": [0.0, 0.0], "variance": [0.000049, 0.0004]}
    assert not np.isclose(hmm.filter_probabilities([0.06, 0.0], model)[-1][1], hmm.filter_probabilities([0.0], model)[-1][1])


# ---------------------------------------------------------------- hierarchical weights and an own view
def _exact(cov, n=400):
    """Returns whose sample covariance is exactly `cov`."""
    x = np.random.default_rng(7).normal(size=(n, len(cov)))
    x -= x.mean(axis=0)
    x = x @ np.linalg.inv(np.linalg.cholesky(x.T @ x / n)).T
    return x @ np.linalg.cholesky(np.asarray(cov, dtype=float)).T


def test_hierarchical_weights_on_unrelated_stocks_are_inverse_variance():
    """Variances 1 and 4, unrelated: 80 / 20. Four alike and unrelated: a quarter each."""
    assert po.hierarchical_weights(np.diag([1.0, 4.0])) == pytest.approx([0.8, 0.2])
    assert po.hierarchical_weights(np.eye(4)) == pytest.approx([0.25] * 4)


def test_hierarchical_weights_treat_twins_as_one_bet():
    """Two near-identical stocks and one unrelated, equal risk: the twins sit side by side in the order and get about a quarter each, the other one half."""
    cov = np.array([[1, 0, .99], [0, 1, 0], [.99, 0, 1]])
    assert po.hierarchical_weights(cov) == pytest.approx([.25, .5, .25], abs=0.002)


def test_the_cap_moves_the_excess_to_the_others_in_proportion():
    """70 / 20 / 10 with a cap of 50: the extra 20 goes two to one, 50 / 33.3 / 16.7. A cap that then bites the second one too: 40 / 40 / 20."""
    assert po._cap(np.array([.7, .2, .1]), .5) == pytest.approx([.5, 1 / 3, 1 / 6])
    assert po._cap(np.array([.7, .25, .05]), .4) == pytest.approx([.4, .4, .2])
    assert po._cap(np.array([.4, .3, .3]), .5) == pytest.approx([.4, .3, .3]) and po._cap(np.array([.9, .1]), .5) == pytest.approx([.5, .5])


def test_hrp_through_optimise_reports_like_the_others_and_refuses_a_dead_stock():
    """Status OK, weights add to 1, none over the cap; a stock that never moves is covered by the shrinkage, not a crash."""
    r = pd.DataFrame(np.random.default_rng(1).normal(0, 0.01, (200, 5)), columns=list("ABCDE"))
    out = po.optimise(r, "hrp", cap=0.3)
    assert out["status"] == "OK" and sum(out["weights"].values()) == pytest.approx(1) and max(out["weights"].values()) <= 0.3 + 1e-9
    r["A"] = 0.0
    assert po.optimise(r, "hrp", cap=0.3)["status"] == "OK"


@pytest.mark.filterwarnings("ignore:invalid value")
def test_hrp_without_an_answer_says_so_instead_of_returning_blanks(monkeypatch):
    """When a group's risk cancels to exactly zero the weights are 0, 0, 0.5, 0.5: the cap has nobody to give the excess to. No blank weight is ever called OK."""
    monkeypatch.setattr(po, "hierarchical_weights", lambda cov: np.array([0.0, 0.0, 0.5, 0.5]))
    r = pd.DataFrame(np.random.default_rng(1).normal(0, 0.01, (200, 4)), columns=list("ABCD"))
    out = po.optimise(r, "hrp", cap=0.25 + 1e-6)
    assert out["status"] == "SOLVER_FAILED" and "weights" not in out


def test_a_view_moves_the_stock_by_its_confidence_and_its_relatives_with_it():
    """Book half / half on two stocks with correlation 0.5. The view lifts A's expected return by confidence x (view - implied) and B's by half of that; no confidence at either end is accepted."""
    r = pd.DataFrame(_exact([[1e-4, .5e-4], [.5e-4, 1e-4]]), columns=["A", "B"])
    cov, _ = po.shrunk_covariance(r)
    implied = 2.5 * cov @ [0.5, 0.5]
    got = po.with_view(r, {"A": 5, "B": 5}, "A", 0.252, confidence=0.4)
    step = 0.4 * (0.001 - implied[0])
    assert got[0] == pytest.approx(implied[0] + step) and got[1] == pytest.approx(implied[1] + step * cov[0, 1] / cov[0, 0]) and cov[0, 1] / cov[0, 0] == pytest.approx(0.5, abs=0.02)
    for bad in (dict(stock="Z"), dict(confidence=0), dict(confidence=1), dict(yearly_return=float("nan"))):
        with pytest.raises(ValueError):
            po.with_view(r, {"A": 5, "B": 5}, **{"stock": "A", "yearly_return": 0.1, "confidence": 0.5, **bad})

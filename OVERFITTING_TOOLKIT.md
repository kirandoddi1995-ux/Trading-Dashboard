# Overfitting toolkit (overfitting.py)

Four small tools for pre-registered studies. Pure numpy and stdlib; they read no data and place no orders.

| Tool | Answers |
|---|---|
| `TrialCounter` | How many distinct things did this study try (rules, windows, variants)? Keeps each trial's Sharpe and a JSON ledger to commit beside the pre-registration. |
| `deflated_sharpe_ratio(returns, n_trials, trial_sr_variance)` | Is the chosen strategy's Sharpe still above what the best of `n_trials` random ones would show? `dsr < 0.95` means not distinguishable by chance. |
| `probability_of_backtest_overfitting(matrix, n_blocks)` | Over all half/half splits (CSCV), how often does the in-sample best trial land at or below the out-of-sample median? Above 0.5 is overfit. |
| `combinatorial_purged_splits(n, groups, test_groups, embargo=, label_end=)` | Train/test indices where training samples whose labels overlap a test block are purged and an embargo follows each test block. `n_paths` gives the number of backtest paths the scheme assembles. |

Use: register every variant before looking at results (`counter.register(name, returns)`), then report `counter.deflate(best, best_returns)` next to the headline. Sharpe ratios here are per period, not annualised.

Limits: DSR assumes the trials' Sharpe estimates are roughly independent; correlated variants make the trial count an upper bound. PBO needs the same periods for every trial and at least 2 trials. Nothing here removes look-ahead inside a strategy's own features; that is a design review, not a statistic.

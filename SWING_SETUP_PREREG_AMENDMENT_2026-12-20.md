# SWING_SETUP_PREREG amendment, 20 Dec 2026 (replay v1.3, bad-bar guard)

Written before any rerun. Amends only the data-quality step of `SWING_SETUP_PREREG_2026-12-06.md`; the rules, horizon, costs, gates and the verdict thresholds are unchanged.

## Why
The 7 Dec replay (run 47748516835, report frozen in the Project at `claude/swing_replay_looks/2026-12-07_run47748516835_report.json`) gave NOT_SHOWN for both variants. The failed check `beats_baseline_60bp` was uninformative: the unconditional baseline had mean +29.24% against median -0.25% (implied SD about 3,700%), which only bad candles can produce. Upstox daily history is back-adjusted by the provider at fetch time, so unadjusted splits are not the likely cause.

## Change (v1.3)
- New `price_guard.py`. A bar is flagged when it cannot be real: INVALID (missing, non-finite or non-positive price), RANGE (High/Low above 2x), JUMP (Open or Close at least 2x or at most 0.5x the previous Close), RATIO (Open and Close both within 3% of one common split, bonus or consolidation ratio of the previous Close).
- Constants are fixed here, before the rerun, and are not tuned on outcomes.
- A trade is vetoed when any flagged bar lies in the 60 sessions before its signal or in its holding window. A baseline window is vetoed when it holds a flagged bar. Vetoed windows are written as `vetoed-window` rows and reported per variant and reason in `vetoed_windows`. Nothing is dropped silently.
- `VERSION` is `swing-setup-replay-v1.3`; shard files from v1.2 fail `problems()` and must not be mixed in.

## Limits stated now
- The veto is conditioned on the price path, which includes the outcome. A real 2x day is rare in NIFTY 500 members but not impossible, so the veto can remove a few true extremes. The report shows the count by reason; a veto share above 1% of windows means the result is read as inconclusive.
- `back_adjust` exists for raw sources (e.g. Bhavcopy). It is not applied to Upstox history, which is already adjusted. Dividends are not adjusted.

## Rules for the rerun
- The 7 Dec result is not re-summarised or re-cut. The v1.3 rerun is a new look on the same pre-registered rules and is read once.
- The same verdict thresholds apply. A different verdict is reported as is, not as a rescue of v1.2.

## Stage 2 replay (same guard, baseline only)
`stage2_rule_replay.py` moves to `stage2-rule-replay-v3`: a baseline window holding a flagged bar is refused (`SuspectPriceBar`) and the report carries `baseline_vetoed_windows` by reason, in the blind and the complete report (counts only). Stage 2 decisions are not vetoed by the guard; its engine and the files in STAGE2_CODE_FILES are untouched. v1 and v2 shard sets still summarise on their own; a set never mixes versions.

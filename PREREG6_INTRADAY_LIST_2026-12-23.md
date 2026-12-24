# PREREG6: one ranked intraday list and a 0-100 score, forward test only (v1, 23 Dec 2026, before any list was stored)

## Why, and what is expected
The question: does a stock that is strong (or weak) and unusually busy at 10:00 go on that way until 15:00, by more than it costs to trade? Two things are fixed here and tested separately: a 0-100 score for every F&O stock, and a list of 10 names a side.
No return was computed for this rule before this file was written. Published evidence is mixed: fourteen intraday momentum families failed on Nasdaq futures after costs (arXiv 2605.04004), and US stocks were found to reverse in the last half hour (discussed in arXiv 2611.09286). The honest expectation is NOT SHOWN. The test can also find the opposite (REVERSED).

## The snapshot (version `prereg6-v1`)
- One request for the full quotes of all F&O stocks, sent between 10:00 and 10:15 IST on a regular NSE session (started at 10:01; the exact second is stored). Later than that: no list that day, never a late one. The first stored list of a day is final (insert-only).
- Universe: every stock (not index) in the newest stored F&O file that is in the stored NIFTY 500 list.
- A stock is left out, and counted, when: it has no usable quote (the `intraday_view` checks; corrected 24 Dec 2026, after the first list and before any result: a price up to 0.5% beyond the day's high or low is a new high or low that the provider has not filed yet, not a bad quote); its last trade is more than 5 minutes before, or more than a minute after, the moment the quotes were asked for; its high equals its low; it has no normal day on file (15 to 20 earlier sessions of rupees traded); its open is more than 20% from the previous close; or NSE's calendar gives it a split, bonus, rights issue, demerger or any other ex-date except a plain dividend that day (yesterday's close is then another price basis).
- More than 10% left out, fewer than 150 ranked, or no such calendar read in the last 5 days: no list that day.

## Score, 0 to 100
The mean of three percentile ranks among the ranked stocks (0 = lowest, 100 = highest, ties share their mean rank), equal weights:
1. change from the previous close, in %
2. distance from the day's average traded price (VWAP), in %
3. place in the day's range (0 at the low, 100 at the high)

100 is strongest, 0 weakest. It says where a stock stood at that minute, not a chance of profit.

## List
- `busy` = rupees traded so far divided by the stock's own normal day (mean rupees of whole earlier days). It is only compared between stocks at the same moment, so the clock does not matter. Only the busiest third (rounded up) can be listed.
- Buy side: the 10 highest scores of that third. Sell side: the 10 lowest. Ties: symbol order.

## Result of one day
- Entry: the open of the first one-minute bar that starts at least 2 full minutes after the quotes were read (time for a person to see it), or of the next bar within 5 minutes. No bar by then: it could not be traded and is left out of its side. That is known at entry, so leaving it out favours nobody.
- Exit: the open of the first bar from 15:00 on, before the broker's square-off and the last half hour. No bar from 15:00 on although it was entered (halted, or locked at its circuit): the last price traded that day. An entered name is never dropped.
- Under 80% of a side, or under 80% of all ranked stocks, entered: no result that day, for the list and the score alike (so many missing prices mean broken data, not halts).
- List result = mean return of the buy side minus mean return of the sell side, in %. Cost 0.40% in all, off that difference: one round trip a side at 0.20% (same-day cash trades: charges about 0.09%, slippage 0.05% each way; an assumption, not a measured cost). Double cost is 0.80%.
- Score result = Spearman rank correlation between the score and the return over all ranked stocks that could be entered that day. The same for the busiest third alone is described beside it, never judged.

## Verdict
- One verdict, on the first 250 days with a result. At 125 days the means are described once, without a verdict. Before 125: a count only. No average, no running result, on no page and in no log.
- Mean over days with a circular block bootstrap, block lengths 5, 21 and 63 days, 10,000 draws each, seed 20261223; the interval runs from the lowest 0.5% point to the highest 99.5% point of the three (two questions).
- List: EDGE when the lower end after cost is above 0 and the mean stays above 0 at double cost. REVERSED when the upper end is below 0 with NO cost taken off (a cost alone must not look like a reversal). Otherwise NOT SHOWN.
- Score: SHOWN when the lower end is above 0, REVERSED when the upper end is below 0, otherwise NOT SHOWN. SHOWN means the order carried information, not that it pays.
- A changed rule is a new version that starts at zero days.

## What the page may say
The list and each stock's score with the minute they were taken, and UNPROVEN until a look says otherwise. The score is never recomputed for another minute: only the 10:00 one is under test.

## Second opinion before locking (Gemini notebook, 23 Dec 2026)
Taken: no verdict at 125 days, what happens to a halted or locked name, the cost spelled out, a shorter window, fresher quotes. Not taken: judging the score on the busiest third only. The page shows a score for every ranked stock, so every ranked stock is tested; the third is described.

## What it cannot say
About 215 large stocks, one market period, no real fills. Ten names a side can sit in one or two sectors, so a sector move can carry a day. Shorting is assumed possible; bans and circuits are shown as notes and not removed.

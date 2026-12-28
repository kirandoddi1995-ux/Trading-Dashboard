# PREREG28: does pair trading earn after costs on the largest Indian stocks? (v1.1, 28 Dec 2026, 20:30 IST, before any result; v1 of 19:20 had another source of prices, see Data; batch 8 of the test lab)

## Why
Kiran asked on 28 December which classic models the app has. Pair trading, the best known bet on a return to the middle, was missing. He said yes to this test.
Two shares that moved together drift apart; the dearer one is sold, the cheaper one bought, both are left when they are together again. It needs no opinion on the market's way.

## What is known already
- Gatev, Goetzmann and Rouwenhorst (2006): it earned in the USA, less in later years. Later studies found most of it gone after costs.
- India, stock futures 2011 to 2017 (Asia-Pacific Financial Markets, 2021): "significantly profitable", up to 34% a year after costs.
- India 2010 to 2025 (Dani, SSRN 7607942, October 2026): good before costs, clearly negative after taxes, fees and slippage, in all variants.
- PREREG20 tested falls and rises that turn back, stock by stock, on the same prices from 2013 on: nothing shown. No pair was ever computed here.
So the honest expectation is: something before costs, little or nothing after.

## Data
Daily bars of today's NIFTY 500 from Upstox, 1 September 2011 to 28 February 2025, read as in PREREG25 (`touch_model.read`), never stored. Nothing later is read. A step outside `reason_guesses.JUMP` is an unhandled split and counts as the average stock's; dividends are not worked in. At each month's end from October 2012 to December 2024: the 100 most traded of these stocks (`month_model.members`, `test_lab.groups`, "large") that traded on at least 250 of the last 252 sessions. Stocks of this size nearly always had a future, so they could be held short overnight; whether each one had is not checked.

**Why not the exchange's old files, as v1 said:** the run cache that held them was emptied by GitHub before the first run (seen in the data check, 20:27; no price was read). Reading about 6,900 files again from the exchange's site is against the decision of 28 December (no new automated reading there before the exchange answers).

**What this costs:** companies that failed since are missing from today's list. A pair with one of them would have lost most, so the result looks better than it was. A "no" is therefore safe; a "yes" is not a proof.

## Pairs, each month's last evening
From all pairs of these stocks the best 20 in which no stock stands twice, by one of two rules:
1. **closest**: the smallest summed squared gap of the two prices over the last 252 sessions, both begun at 1.
2. **returns most surely**: the gap of the two log prices went back towards its middle most strongly from evening to evening (lowest t of its slope, a Dickey-Fuller regression).
No other rule or setting is tried.

## Trades, the 126 sessions after it
- Gap = difference of the log prices less its mean of the 252 sessions, over its standard deviation of the 252 sessions.
- In: the gap is 2 or more away from 0 at a close. At the next open the dearer stock is sold and the cheaper one bought for the same money. A stock that does not open or opens 4.5% or more away is not entered; tried again the next day.
- Out: the gap has reached or passed 0 at a close, at the next open at which both open, whatever the gap does until then; or the 126 sessions are over, in the same way. A pair of which one stock never opens again is valued at its last price. No stop. The same pair may be entered again.
- Cost, for each stock: **0.10% a side**, and 0.10% for each 21 sessions held (the next month's contract). Taxes on futures sold, stamp, fees and half of the spread are about 0.06 to 0.08% a side today; the rest is for slipping. PREREG20 took 0.20% a side; the result at that cost is described beside it.

## Result
Six months' pairs run side by side. By month: what all of them made after cost, in % of the money set aside for all 120 pairs (both stocks of each), also for those that do not trade. Futures bind less money than that, but carry the same loss.

## Judged, once: April 2013 to January 2025 (142 months)
**CANDIDATE** needs both, for a rule:
1. the chance that the better of two rules worth nothing looks this good is at most **0.0195%** (`test_lab.chance_of_luck`: circular block bootstrap of the months, both rules drawn together, blocks of 3, 6 and 12, the largest of the three, 200,000 draws);
2. above 0 in both halves (to December 2018, from January 2019).
**NOT SHOWN**: anything else. It is then closed on these years: no other window, distance or group is tried on them.

## Described only
Result before cost and at 0.20% a side; the cost a side at which nothing is left; number of trades, share that came back, sessions held, share with a gain; the years; the deepest fall; and 200 runs of 20 pairs drawn by chance from the same stocks each month, traded by the same rules.

## What follows
Candidate: first the same rules once more on data that holds the companies that failed; then the sealed months (March 2025 to November 2026) once, under rules written before, then forward with pretend money. Not shown: said in the app under what was tested. No real money in any case.

## Limits
- Prices are those of the shares, not of the futures: the gap between them and dividends' timing are left out.
- One lot of a stock future is worth several lakh rupees, and a pair needs two of about the same size. With ₹50,000 it cannot be traded, whatever the result.

## Before the look
`--check`, no result: months, stocks and pairs a month. The look is taken only with at least 60 stocks and 20 pairs in every month, 142 judged months, and 235 to 252 sessions in each year from 2012 to 2024 (the guard PREREG12 and PREREG20 used for these years).

**The check, 28 December 2026, 21:20 IST (run 52327922504), before the look:** 467 stocks with bars, 147 months of pairs, at least 99 stocks and 20 pairs in each, 142 months judged, 22% of the pairs the same as a month before. Sessions a year 243 to 252. It said "not ready" because of a lower limit of 244 taken over from PREREG25, which began in 2016: 2014 has 243. 2014 had 261 weekdays and about 18 holidays (polling days among them), so 243 is what one expects; the limit is put right here, before any result.

---
# The look, 28 December 2026, 22:13 IST: NOT SHOWN, both rules
Run 52337907806, once, on 467 stocks and 142 months; the check before it (run 52335574740) said ready. Closed on these years, as fixed above.

| after cost, a month, in % of the money for all 120 pairs | closest | returns most surely |
|---|---|---|
| **result** | **-0.045** | **-0.080** |
| chance of luck (asked: at most 0.0195%) | 90% | 96% |
| to December 2018 / from January 2019 | -0.019 / -0.070 | +0.008 / -0.163 |
| before cost | +0.067 | +0.031 |
| cost | 0.112 | 0.111 |
| at 0.20% a side | -0.093 | -0.128 |
| cost a side at which nothing is left | 0.004% | below 0 |
| trades | 4,064 | 4,168 |
| came back within the half year | 44% | 45% |
| ended with a gain | 58% | 58% |
| a trade, after cost, of the money in both stocks | -0.15% | -0.33% |
| sessions held, middle trade | 50 | 46 |
| deepest fall | -12.1% | -17.1% |
| above the 200 random runs | 100% of them | 98% |

Random pairs by the same rule: -0.160 a month in the middle (-0.248 to -0.073).

Years, "closest": 2013 +0.6 (from April), 2014 +1.6, 2015 +0.8, 2016 -0.2, 2017 -2.6, 2018 -1.4, 2019 +3.3, 2020 -1.3, 2021 -4.2, 2022 +0.6, 2023 -0.7, 2024 -3.2, 2025 +0.6 (January).

**What it says.** Choosing alike stocks is better than choosing by chance, so there is something in it; it is smaller than what the trades and the monthly new contracts cost. More trades won than lost, but the pairs that never came back lost more than the others made. The companies that failed are missing here, which flatters the result: the "no" stands all the more. No screen, list or alert is built from it.

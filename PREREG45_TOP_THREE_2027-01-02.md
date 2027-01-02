# PREREG45: up to three stocks a day, from company facts, by a model that learns only from new days

Written on 2 January 2027, before its first day and before any result. Kiran asked for a few stocks (1 to 3) a day with a direction. Program: `top_three.py`, run each morning by `range_live.py`. First day: the session of 1 January 2027, stored before the open of 4 January. Ends 30 June 2027.

## Why new days only
Old files of promoters' trades, announcements and delivery are not held any more, and March 2025 and later is closed for tests on old data. So nothing before the first stored day is used: no outcome of an older day was looked at, and the starting weights below come from results already published here (PREREG12, 14, 22) or, where there is none, from a cautious guess.

## The reasons, known before 09:00 of the next session
Each is a number from -1 to 1, 0 when it does not apply. D = the last finished session.

| Reason | How it is measured | Start |
|---|---|---|
| owners_buy | promoters' purchases in the market, less sales, above 0: disclosures first told in the 30 days to D | +0.020 |
| owners_sell | the same, below 0 | 0 |
| profit | (profit - profit of the same quarter a year before) / (sum of both sizes), same basis, when the filing is at most 60 days old | +0.020 |
| order | won an order, told in the last 7 days | +0.010 |
| grows | adds capacity or a new plant starts, last 7 days | +0.010 |
| trouble | auditor or chief leaves, missed payment, fraud, insolvency, forensic audit, work stopped, late results: last 14 days | -0.030 |
| results_jump | the move of D less the average stock's, in its usual sizes / 4, when it is at least 2 and volume at least twice the usual, and a results meeting was on D or the session before | +0.030 |
| jump | the same without a results meeting | +0.010 |
| big_buyers | bulk and block deals of the last 7 days: shares bought less sold, over the usual shares of a day, cut at 1 | +0.010 |
| delivery | how much more of D's trade was delivered than usual (in its usual swings / 3, never below 0), with the sign of D's move | +0.010 |
| strength | place in the market by the year's change without the last month | +0.015 |

Start = expected lead over the average stock in the next five sessions, in units of the stock's usual five-session swing.

## Learning
After each finished day the lead of ALL stored stocks is known (about 500). Weights are those of a straight line with a normal starting belief: the means above, a spread of 0.05 each. Because the stocks of a day and overlapping weeks are not independent, 15 cases count as one. Lead: from the opening price of the session after D to the close of the fifth, less the average stored stock, over the usual swing, cut at 3. Every morning the weights are worked out anew from all finished days, so each day's forecast uses only what was known then. Nobody changes a weight by hand.

## The calls
Every stock has a score (weights times reasons). A call needs: a score of at least 0.03 either way; at least two reasons that point that way, one of them a company fact (not only jump, delivery, strength); usual trade of at least Rs 5 crore a day; no earlier call of it still open. The up to three strongest are called, up or down. Often there is none. The chance shown is the normal curve at the score: at the start about 51 to 53 in 100, because nothing is proven.

Calls of the last days of June are followed to their end in July; no new ones are made and the verdict of 30 June does not change.

A stored day is never changed. A morning that was missed is not filled in.

## Judging: once, on 30 June 2027, on days whose five sessions are over
- **A, the order**: each day's rank correlation between score and lead over all stocks. PASSED when at least 60 days and the lowest point of `ranked_lists.interval` (blocks 5, 10, 21; points 0.5 and 99.5; seed 20270145) is above 0.
- **B, the calls**: each day's mean lead of its calls in their direction, less 0.5%. PASSED when at least 60 calls on 30 days and the same lowest point is above 0.
Otherwise NOT SHOWN. Only B could make it a signal; A alone says the order carries something.

The page shows every call with its end and the running count from the first day, because Kiran wants to see it. That is a look in between, so it may change nothing: reasons, numbers, limits and dates above stay. A fault is mended and written here with its date; days stored before stay as they are.

## Honest expectation
The traces these reasons left on old years were worth 0.3 to 0.4% a month, and A can find a daily correlation of about 0.02 or more in six months. Three calls a day will swing widely: after 60 calls luck alone gives anything from 37 to 63 right in 100.

## Faults mended
- 3 January 2027, before the second stored day: the rows of July, which hold only ends, had no member, and the table refuses such a row; the ends of June's last calls would have been lost. They now hold one empty member. No rule and no stored day changed.

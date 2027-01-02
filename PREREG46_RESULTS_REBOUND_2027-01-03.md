# PREREG46: do stocks that fell just before their results come back over the results days?

Written on 3 January 2027, before its first day and before any result. Program: `results_rebound.py`, run each morning by `range_live.py`. First possible day: the session of 1 January 2027, stored before the open of 4 January. Ends 30 June 2027.

## Where the idea comes from
A list of published strategies (paperswithbacktest/awesome-systematic-trading, file `reversal-during-earnings-announcements.py`): of the largest US stocks, those with the lowest returns from four to two days before their results are bought and those with the highest sold, held from the day before the results to the day after. It names no Indian test. No outcome on Indian stocks was looked at here, old or new.

## The cases
T = the first session from the date of the results meeting on. D = the session two before T. In the morning after D, before 09:00:
- **Who**: NIFTY 500 members (roughly the largest fifth of NSE's shares) with a results meeting for T in the newest reading of the exchange's calendar, usual trade of at least Rs 5 crore a day, all three last sessions and 54 of the sixty before them known.
- **z**: the sum of the stock's daily moves less the average stock's over the three sessions up to D (T-4 to T-2), in its usual three-session swing (from the sixty sessions before those three).
- **Fell**: z at or below -0.84. **Rose**: z at or above 0.84. In calm times that is about a fifth on each side. Fixed limits and not fifths, because a season's fifths are only known when it is over.
- **Outcome**: from the opening price of the session after D (T-1) to the close of T+1, less the same for the average of all NIFTY 500 stocks read.

A stored day is never changed, a missed morning is not filled in. A meeting announced too late for the morning after D is missed. Cases with a step outside 0.74 to 1.35 in the days held have no figure; they are counted. That also leaves out a real crash of more than 26% on results, which would flatter the fallen ones a little.

## Judging: once, on 30 June 2027, on cases whose days are over
- **A, the order**: for each case, minus z (cut at 3) times the lead in the stock's usual three-session swing (cut at 3). PASSED when there are at least 300 cases on 25 days and the lowest point of `ranked_lists.interval` of the mean is above 0.
- **B, the fallen ones, bought**: lead less 0.5%. PASSED when there are at least 60 on 25 days and the same lowest point is above 0.
Every case counts the same; the interval draws whole days (blocks 5, 10, 21; points 0.5 and 99.5; seed 20270146). Otherwise NOT SHOWN, or TOO FEW. Only B could make it a signal; A alone says that the order carries something.

The page shows every case with its end and the running count, because Kiran wants to see it. That look in between may change nothing: numbers, limits and dates above stay. A fault is mended and written here with its date; days stored before stay as they are.

## Honest expectation
Two results seasons fall into the time: perhaps 600 to 900 cases and 120 to 180 fallen ones. Results days swing widely, so B passes only when the fallen ones gain well above 1% more than the average; a true effect of 1% would most likely end as NOT SHOWN. A has the better chance of finding something.

## Faults mended
None yet. (A morning without any case is stored too, with one empty member, so that a missed morning can be told from a quiet one.)

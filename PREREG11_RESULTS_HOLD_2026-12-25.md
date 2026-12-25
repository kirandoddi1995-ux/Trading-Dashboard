# PREREG11: hold a stock for a month in the direction of its first reaction to results (v1, 25 Dec 2026, before any return was computed)

## Why
PREREG9 looked at results filed from 1 April 2025 to 16 December 2026: after 20 sessions 56% of the guesses were right, about 0.96% better than the average stock. That was only described there, so it proves nothing; it is the reason for this test. Published studies call it drift after earnings.
Decided by Kiran on 25 Dec 2026: this is where the search goes after the last intraday test.
Honest expectation: smaller than 0.96%, perhaps gone after costs.

## Data: no names of today
PREREG9 used today's F&O stocks, so companies that failed or left were missing. Here everything comes from the exchange's own old files:
- A stock is a member in a month when the exchange listed a future on it on the month's first session. Fewer than 60 usable members: no guesses that day.
- Prices: the exchange's daily file (series EQ), weekdays from 1 August 2015 to 4 April 2025.
- Bonuses, splits and dividends: the exchange's list of ex-dates, worked into the day's return. A demerger, a rights issue or an action that cannot be read makes the stock unusable while that day is in any window used.
- Results: the exchange's list of quarterly filings with their time; the earliest filing of a company for a quarter, at most 65 days after it.
- A weekday without a price file is a holiday only when the futures file is missing too; otherwise the run ends.
- A renamed company or one with a new share code stays the same company.
- A stock that stops trading keeps its last price until the end of the holding time. A big real fall stays in.

## The guess (PREREG9's rule for results)
The first session that could react to the filing: filed before 15:00 that session, later the next one. Own move = the stock's return less the average member's. Usual size = the standard deviation of its own moves over the 60 sessions before.
UP when the own move is at least 1 usual size, DOWN when it is at most minus 1. Otherwise nothing.
- In: the next session's open. Out: the close 20 sessions after the reaction. Result: the stock's return less the average member's over the same time, turned round for DOWN.
- Cost: 0.50% (both sides of the pair, and a roll to the next expiry for most).

## The look (once)
Reactions from 1 January 2016 to 28 February 2025. A day's result is the mean of its guesses, with at least 1. Under 120 such days: count only.
Interval: `ranked_lists.interval`, blocks 21 and 63 days, 10,000 draws, seed 20261226, 0.5% to 99.5% points.
CANDIDATE when all hold:
1. the interval of the daily result after cost lies above 0;
2. the mean after cost is above 0 in 2016 to 2020 and in 2021 to February 2025.
Anything else: NOT SHOWN.
Described, never judged: UP and DOWN apart, each year, the share of right guesses, and the same guesses after 5 and 10 sessions.

## What follows
- CANDIDATE: counted forward on the results seasons from January 2027, with a page. No real money before the forward count agrees. 1 April 2025 to 16 December 2026 stays what it is: seen.
- NOT SHOWN: this rule is closed. No limit, holding time or side is changed and run again on these years. "Only UP" or "only small companies" would be such a change.

## Before the look
`--check` reads everything and prints only what the data is like: sessions a year, members, filings used, moves of more than a third without an ex-date. It never prints or works out a result. Faults found there are repaired before the look, and written here.

## Limits
- The market's own direction is not guessed: the other side of the pair is the average member, in practice a NIFTY future, which is not the same.
- Fills at the open and the close are assumed. DOWN needs a futures sale.
- Guesses of one season overlap; the block interval allows for it.
- Saturday sessions are left out; their move falls into the next session.
- Days weigh the same, with one guess or twenty.

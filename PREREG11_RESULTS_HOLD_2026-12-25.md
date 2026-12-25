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
- Results: a board meeting called for results (the exchange's list of meetings); told at the first announcement of the kind "Financial Result Updates" or "Outcome of Board Meeting" on that day or the day after. A meeting without one is not used.
- A weekday without a price file is a holiday only when the futures file is missing too; otherwise the run ends.
- A renamed company or one with a new share code stays the same company.
- A stock that stops trading keeps its last price until the end of the holding time. A big real fall stays in.

## The guess (PREREG9's rule for results)
The first session that could react: told before 15:00 that session, later the next one. Own move = the stock's return less the average member's. Usual size = the standard deviation of its own moves over the 60 sessions before.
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

## Repaired before the look (25 Dec 2026, no return computed)
The first `--check` (Actions 51696100138) read 2,388 sessions and about 6,000 result dates and showed two faults of the data:
- **The dates.** The first version took the times of the exchange's list of result filings. A probe of ten companies showed that these are the times of the data files, for years sent in days or weeks after the results were told (Reliance, June 2016 quarter: told 15 July, listed 29 September). The guess would have looked at the wrong day. Now: board meetings and announcements, as above.
  PREREG9's reason `results` uses filing times too (since March 2025, when the files are due within a day). Its 56% is therefore a hint only, and its forward count goes on by its own rule.
- **Splits in shorthand** ("Fv Splt Frm Rs 10 To Rs 2", 2016 and 2017) read as falls of 80 to 90%. The shorthand is now written out; the check lists every wording that is still not read.
- **A bad answer.** The second `--check` (51710924922) ended after 78 minutes at one announcement list that could not be read. Now such a list is asked for up to three more times, a stray character in a company's text does not spoil it, the error names the days, and the lists are read before the prices. No rule changed.
Every other move of more than a third (34) is a known event: PSU banks in October 2017, DHFL and Infibeam in September 2018, Yes Bank in March 2020 and the like. They stay.

## Limits
- The market's own direction is not guessed: the other side of the pair is the average member, in practice a NIFTY future, which is not the same.
- Fills at the open and the close are assumed. DOWN needs a futures sale.
- Guesses of one season overlap; the block interval allows for it.
- Saturday sessions are left out; their move falls into the next session.
- Days weigh the same, with one guess or twenty.

## Result (25 Dec 2026, looked at once)
Third `--check` (51725606417) found the data sound; the look was taken once (51737494812, main 5fce120). **NOT SHOWN**: after cost -0.09% a guess-day, interval -0.72% to +0.45%, 993 days, 4,021 guesses; both halves below zero. Line unchanged in `results_hold_look.json`. This rule is closed on these years.

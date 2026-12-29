# PREREG35: common stock scans on daily bars
Fixed 30 December 2026, before any result. Program: `scans_lab.py` (`prereg35-v1`), second look: `critic.py`.

## Why
The owner saw a list of ready-made scans on a website and asked for a test of those that were not tested here yet. The ideas are common ones (RSI, averages in order, new highs, gaps, central pivot range); the settings are the plain ones below. No setting was searched for, and nothing of the website is used.

## Data
As PREREG34: daily bars from Upstox of today's NIFTY 500, September 2011 to 28 February 2025; later months stay closed. Named are only the 500 most traded stocks known at the last month's end. The first 200 bars of a stock name nothing; a price step outside `reason_guesses.JUMP` begins its history anew.

**Companies that failed since are missing.** A "no" is safe. A "yes" is only a candidate, above all for a scan that buys what has fallen: those that never came back are not in the data.

## The scans
Seen at a day's close, done at the next opening price; a stock that opens 4.5% or more away from its last close is left out.

Kept 20 sessions (number 8: 5), a stock that is named again at the end is simply kept:
1. **RSI falls below 40 under the 50-day average** (RSI 14 goes through 40 from above): a warning, so it must do *less* than the average stock.
2. **RSI below 35 above the 200-day average**: bought.
3. **RSI above 75**: bought.
4. **Weekly RSI above 60 while the daily RSI goes through 60**: bought. The weekly RSI is that of the weeks that are over and the running week up to today.
5. **Averages in order**: close above the 20-, 50-, 150- and 200-day averages, each above the next longer: bought.
6. **New one-year high**: close above every high of the 252 sessions before today: bought.
7. **20-week high with volume**: on a week's last evening, its close above every high of the 20 weeks before and its volume at least 1.5 times their average: bought.
8. **Gap up that held**: opened more than 2% above the last close and closed above its open: bought.

Inside the next day only, in at the opening price, out at the close:
9. **Narrow range in a rise, next day up**: the central pivot range of the next day, |2 x close - high - low| / (high + low + close), is the narrowest of the last 10; close above the 20-day average and that above the 50-day one: bought.
10. **Narrow range in a fall, next day down**: the mirror: sold short.

No trade, a question:
11. **Narrow range, next day moves more**: (high - low) / open of the next day, as a share of its average over the 20 sessions up to tonight, against the same of the average stock on the same day.

**The money** as PREREG34: evenly over all stocks named, at most 5% in one, the rest without interest. A purchase or a sale costs 0.20% (1 to 8), a day trade 0.20% in all (9, 10); 11 has no cost.
**Every result counts against the average of the 500 over the same days.**

## Judged, once, all eleven together
Months January 2016 to January 2025 (109). **CANDIDATE** needs all of:
1. chance of luck at most **0.00015%** (0.05 / 2^15, the lab's fifteenth part; `test_lab.chance_of_luck`, 1,000,000 draws, so that the level can be reached);
2. above 0 to June 2020 and from July 2020;
3. the critic, above 0 each: twice the cost; one day later (not 11); each setting halved and raised by half; without the stock that gave most; without the best 5% of the months. For 11 the variants have no cost.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, cost, trades, share that rose, share that did better than the average stock, the average trade against it, stocks held, what the money made a year beside the average stock.

## What follows
Candidate in 1 to 10: forward with pretend money first. Candidate in 11: said in the app as "often moves more", with no direction. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check`, no result: the demands of PREREG31 and at least 500 trades or days of each scan. A scan that never speaks is a mistake of the program, not a result. Nothing is changed after it but a plain mistake of the program, and that is written here.

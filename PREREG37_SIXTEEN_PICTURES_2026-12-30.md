# PREREG37: fifteen rules out of sixteen trading pictures
Fixed 30 December 2026, before any result. Program: `pictures_lab.py` (`prereg37-v1`), second look: `critic.py`.

## Why
The owner sent sixteen pictures from social media (two of them the same) and asked for all to be checked. Several rules in them were tested here before (20/50 average cross, ADX, engulfing candle, 9/15 averages with a sweep, 4 hours / 1 hour / 15 minutes with order blocks and gaps, VWAP crosses with volume, RSI scans). These fifteen were not, by themselves, on daily bars.

## Data
As PREREG34 and 35: daily bars from Upstox of today's NIFTY 500, September 2011 to 28 February 2025; later months stay closed. Named are only the 500 most traded stocks known at the last month's end. The first 200 bars of a stock name nothing; a price step outside `reason_guesses.JUMP` begins its history anew. **Companies that failed since are missing**: a "no" is safe, a "yes" only a candidate. These years were read by earlier tests with other rules; the level below pays for that.

## The rules
Seen at a day's close, done at the next opening price; a stock that opens 4.5% or more away from its last close is not bought. Shares only. Most pictures give no numbers; those below are the plain ones, none was searched for. A top (bottom) is a high (low) beyond the two days before it and not passed by the two after it, known two days later, never before. "Green" = close above open. "Heavy volume" = at least 1.5 times the average of the 20 sessions before today.

Kept until their own exit:
1. **9 over 21 average with RSI**: the 9-day exponential average rises above the 21-day one, close above both, RSI (14) above 50. Out when they cross back.
2. **20 over 50 average on heavy volume** (exponential). Out when they cross back.
3. **Pull back in a strong rise**: 20-day plain average above the 50-day one, both higher and farther apart than 5 sessions ago; the low reaches the 20-day one and the day closes green above it. Out at a close below the 50-day one.
4. **9, 21 weighted, 21 volume-weighted average**: the first evening on which they stand in this order, highest first. Out when the first falls below the last.
5. **Five indicators say yes**: volume above its 20-day average, close above the volume-weighted price of 20 sessions (daily bars have no VWAP of the day), RSI (14) above 50, close above the 20-day above the 50-day exponential average, ADX (14) above 25: the first evening on which all hold. Out at a close below the 50-day one.

Kept 20 sessions:
6. **Flag or pennant**: a rise of 10% or more in 10 sessions; 10 sessions of rest that give back at most half of it and whose range is at most half of it; the first close above the rest's highest price.
7. **Triangle**: the last two tops fall, the last two bottoms rise, all within 60 sessions; the first close above the line through the tops.
8. **Rising wedge breaks down**: tops rise, bottoms rise faster, all within 60 sessions; the first close below the line through the bottoms. Shares cannot be sold short over night, so this is a warning and must do *less* than the average stock.
9. **Break of structure**: the last two bottoms rise and the close passes the last top, not older than 60 sessions.
10. **Fair value gap**: a low 0.5% or more above the high of two sessions before; bought at the first return into the gap within 20 sessions, if that day closes green and above the gap's bottom. A newer gap replaces an older one.
11. **Demand zone (order block)**: the red candle before a green one whose body is at least twice the average body of 20 sessions and which closes above the red one's high; bought at the first return into the red candle's range within 40 sessions, as in 10.
12. **Liquidity sweep**: above the 200-day average, the low dips under the lowest low of the last 20 sessions and the day closes green above that low.
13. **Fibonacci 50 to 61.8%**: in the last 60 sessions the highest price came after the lowest and is 10% or more above it; the first evening since that highest price on which the low is back at half of the rise or deeper, bought if the day closes green above the 61.8% line.
14. **Volume profile**: coming from above, the low reaches the price at which most was traded in the last 60 sessions (each session's volume at its middle price, 24 steps), and the day closes green above it.
15. **Volume-weighted band with absorption, a stand-in**: the low is two spreads below the volume-weighted price of 20 sessions, on heavy volume, with a body of at most a third of the day's range and a close in its upper half. The picture asks for buying and selling volume apart, which daily bars do not have. A "no" here says nothing certain about the picture's own rule.

The stops and targets of the pictures are not used: asked is whether the pattern says where the price goes. A stop cannot add that.

**The money** as PREREG34: evenly over all stocks held, at most 5% in one, the rest without interest; a purchase or a sale costs 0.20%. **Every result counts against the average of the 500 over the same days.**

## Not tested, and why
- **Elliott wave, Gann square and fan, pitchfork, Fibonacci arcs**: two people draw them differently on the same chart, and the angles change with the size of the screen. Without one fixed way of drawing there is no rule to test.
- **Order flow with real delta**: needs every trade with its side. We do not have it for past years. The order book at 09:20 is being counted (PREREG26).
- **Forex sessions, pips and lot sizes**: another market.
- **The twenty formulas**: tools for measuring, not signals.

## Judged, once, all fifteen together
Months January 2016 to January 2025 (109). **CANDIDATE** needs all of:
1. chance of luck at most **0.000038%** (0.05 / 2^17, the lab's seventeenth part; `test_lab.chance_of_luck`, 4,000,000 draws, so that the level can be reached);
2. above 0 to June 2020 and from July 2020;
3. the critic, above 0 each: twice the cost; one day later; each length in sessions halved and raised by half (the numbers in `RULES`: lengths of averages, RSI, ADX, windows, how long a zone counts, how long a stock is kept); without the stock that gave most; without the best 5% of the months. The fixed shares (1.5 times the volume, 10%, half, 61.8%, 0.5%, twice the body, 24 steps) say what a pattern is and are not varied; a candidate would be tried with others before anything is counted forward.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, cost, trades, share that rose, share that did better than the average stock, the average trade against it, sessions held, stocks held, what the money made a year beside the average stock. No rule may be picked from this table and called good.

## What follows
Candidate: forward with pretend money first. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check`, no result: the demands of PREREG31 and at least 500 trades of each rule. If a rule has fewer, the look is not taken and the rule is left out by a written change here, before any result. Nothing else is changed but a plain mistake of the program, and that is written here. Outside market hours, and not beside the study of PREREG36.

On invented random prices (four markets of 120 stocks, 1,000 days) the program gives a mean t of -0.13 over all rules before cost, spread 0.98: it makes no gain out of nothing.

**Written change of 1 January 2027, before any result.** The check counted 434 trades of rule 6, *flag or pennant*, fewer than the 500 asked for above: it is left out and gets no verdict. The other fourteen had 1,604 to 17,438 trades; the demands on the data were met (109 months, never fewer than 99 large stocks). Nothing else is changed: same rules, same level, same draws.

---
# The look, 1 January 2027 (run 53144856490, once)
109 months, fourteen rules. **All fourteen NOT SHOWN**, closed on these years: none made more than the average stock of the 500 after costs.

| Rule | trades | before cost, % a month against the average stock | after cost | to June 2020 / from July 2020 | rose, % | made a year, % (the average stock: 25) |
|---|---|---|---|---|---|---|
| 20 over 50 average on heavy volume | 2,255 | +0.09 | -0.05 | -0.21 / +0.10 | 39 | 23 |
| pull back in a strong rise | 5,515 | +0.12 | -0.18 | -0.25 / -0.12 | 37 | 20 |
| five indicators say yes | 6,430 | +0.01 | -0.25 | -0.62 / +0.11 | 39 | 18 |
| Fibonacci 50 to 61.8% | 1,604 | -0.08 | -0.34 | -0.27 / -0.40 | 51 | 8 |
| 9 over 21 average with RSI | 15,706 | +0.02 | -0.37 | -0.62 / -0.12 | 36 | 20 |
| rising wedge breaks down | 11,185 | +0.03 | -0.39 | -0.49 / -0.30 | 56 | 18 |
| volume-weighted band with absorption (stand-in) | 2,717 | -0.05 | -0.40 | -0.32 / -0.48 | 54 | 13 |
| triangle | 13,461 | -0.01 | -0.43 | -0.45 / -0.40 | 55 | 19 |
| fair value gap | 6,647 | -0.03 | -0.43 | -0.45 / -0.42 | 55 | 19 |
| break of structure | 13,322 | -0.09 | -0.51 | -0.66 / -0.37 | 55 | 17 |
| 9, 21 weighted, 21 volume-weighted average | 17,438 | +0.02 | -0.53 | -0.58 / -0.48 | 41 | 18 |
| liquidity sweep | 4,488 | -0.20 | -0.57 | -0.06 / -1.08 | 55 | 13 |
| volume profile, busiest price | 2,614 | -0.25 | -0.62 | -0.51 / -0.73 | 54 | 14 |
| demand zone | 2,543 | -0.29 | -0.66 | -0.70 / -0.61 | 54 | 13 |

The wedge is a warning, so its figures are turned round: before cost, +0.03 means that such shares did 0.03% a month *less* than the average stock; after cost, and in both halves, the figure is what using the warning would have been worth, that is this small lead less the cost of acting on it. It does not say that the shares did 0.39% worse. The chance of luck is above 0.99 for every rule. The best one before costs (the pull back, 0.12% a month) is less than half of what its trades cost.

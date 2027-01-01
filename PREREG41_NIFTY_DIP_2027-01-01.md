# PREREG41: buy the NIFTY when it dips in a rise (v1, 1 January 2027; result below)
Program: `index_dip.py`. The rules were written at 21:30 IST in the project's document `claude/PREREG41_buy_the_nifty_dip_2027-01-01.md`, before any price was looked at for them (only the number and the dates of the bars were known); this is their copy with the result.

## Why
The owner sent a Reddit post (r/algotrading 1x2owmo, about 700 versions tested on US shares). One of three rules that held up there buys the whole index after a dip. It picks no stock. The author says himself that over his last ten years it beat only 78 of 100 sets of random days. India rose over these years, so nearly any purchase gained: the question is whether these days gain more than other days of a rise.

## Data
Upstox daily bars: NIFTY 50 from 3 January 2000 (signals), its fund NIFTYBEES from 8 January 2002 (prices), both to 28 February 2025. Nothing later was read. Dividends are left out on both sides.

## The rule, the author's own, one version
On NIFTY's close, when flat and above the mean of 200 sessions, any of: RSI of 2 sessions (Wilder) under 10; three lower closes in a row; the close in the lowest 20% of the day's range. Bought at the fund's next open. Sold at the open after the first NIFTY close above its mean of 5 sessions, or after 10 sessions. Stop: the fund closes 8% or more under the price paid, sold at the next open; then no purchase before NIFTY closes above its 5-session mean. An opening more than 2% away from what NIFTY's opening says is a wrong print: that day's close is taken. Cost 0.15% for both ways.

## Judged, once, at 1% (the second of at most five tests with an own budget of 5%)
SHOWN needs all: at most 1% of 10,000 sets of random evenings of a rise, held as long, are as good; the lowest 1% point of the monthly sum after costs above 0; both halves (from 1 July 2013) above 0 after costs and above their random days; above 0 at twice the cost. Otherwise NOT SHOWN, and no other length, level or exit is tried on these years.

## Result, 1 January 2027 (one look): NOT SHOWN
524 trades.

| | before cost | after cost | random days, before cost |
|---|---|---|---|
| all | +0.100% | **-0.050%** | +0.212% |
| to June 2013 (242) | +0.115% | -0.035% | +0.272% |
| from July 2013 (282) | +0.088% | -0.062% | +0.159% |

88% of the random sets were at least as good. Lowest point -0.50% a month. At twice the cost -0.20%. None of the four demands is met.
Described: won 58%, worst trade -15.9%, 6 stopped, held on 29% of the days. Growth a year -1.6% with idle money at 0, +2.5% with 6% on it, against 14.6% for always holding the fund (deepest falls 48%, 29% and 60%). Each signal alone was behind random days too: RSI -0.22%, three falls -0.38%, close near the low -0.15% a trade.

## Found on the way
609 openings of the fund were more than 2% away from the index's own, 128 of them in 2021. Anyone who buys the fund with a market order at 9:15 can pay far too much.

## Limits
On invented prices the program finds a hidden gain of 0.3% a day after the dip in 19 of 20 cases, of 0.2% only in 8 of 20: a small lead would be missed. Here the rule was behind, not a little ahead. The fund traded thinly in early years.

## After the look
The review found five edge cases of the program (days before the index begins, a close before a missing day, no trade at all, random days at the end of a stretch). They were repaired the same evening and the same rule was run once more: every figure above is the same.

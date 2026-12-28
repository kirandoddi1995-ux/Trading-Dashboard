# PREREG26: do stocks with more waiting buyers than sellers at 09:20 do better until 15:15? (v1, 28 Dec 2026, 10:45 IST, before any result)

## Why
On 27 December Kiran asked what lies behind the prices that move on the exchange's screen. Behind them stand the waiting orders. Paper after paper says that more waiting buyers go with a rise of the next seconds or minutes. Nobody trades that by hand. The question here is whether anything of it is left for the rest of the day.

## What is known already
- `book_open.py` has stored the order book of every F&O stock once a day, about five minutes after the open, since 28 December 2026. Of the first row only counts, time and spread were read (217 stocks, 09:20:57, middle spread 0.046%). No price after it was read beside it.
- Waiting orders can be put in and taken out at will. PREREG6 to 10 found nothing in the first minutes that lasts. So the honest expectation is: nothing.

## Data
Days: every list day of `book-open-v1` from 29 December 2026 on, with at least 150 stocks. 28 December is a trial and does not count.
A stock's figure: I = (tb - ts) / (tb + ts), all waiting orders to buy and to sell as Upstox gives them. Left out: a stock with 0 on one side (at its limit), one whose best buyer and seller are more than 0.5% apart, one with an ex-date that day.
Entry: the opening price of the one-minute bar that begins two minutes after the stored time, rounded up to the minute. Exit: the opening price of the 15:15 bar. A stock without one of the two is left out.

## Judged, once
Each day the stocks are ranked by I. The day's figure: (mean move of the 20 highest minus mean move of the 20 lowest) / 2 minus 0.20%, the cost of one trade as in PREREG8. So it is what the average of 40 trades earned after costs, the market's own move taken out.
All days together, `ranked_lists.interval`: blocks of 5, 10 and 21 days, 10,000 draws, seed 20261229, points 0.039% and 99.961%. This is batch 6 of the test lab: wrong in at most 0.078% of cases, both directions together.
- **SHOWN**: the interval lies above 0.
- **NOT SHOWN**: anything else. An interval wholly below 0 is described as "the other way" and is no result of its own.
The look is on the first evening with 120 counted days, or on 30 June 2027 with at least 100; with fewer there is no verdict.

Described only: the same before costs; the two sides apart; months; I from the five visible levels (b5, a5); how the 20 highest did in the first 30 minutes.

## What follows
Shown: a list each morning, marked as passed, with its figures. Not shown: `book_open.py` stops and the page "What is proven" says so. No other time, number of stocks or formula is tried on these days.

## Until the look
Only counts, times and spreads of the stored rows may be read. No average of what the stocks did afterwards, here or anywhere.

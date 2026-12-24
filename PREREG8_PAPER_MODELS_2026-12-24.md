# PREREG8: which simple intraday model is worth following, and do candle patterns help? (v2, 24 Dec 2026 15:10 IST, before any return was computed)

## Why
Kiran wants the program to paper-trade by itself, to see how the market moves, which model is better and what candles are worth. Three trades by hand (24 Dec) cannot answer that. No return of any model below was computed before this file was committed. Known beforehand: PREREG7 (2024 and 2025): crosses of VWAP and of the first 15 minutes, held until 15:00, lost about 0.04% before costs.
Honest expectation: no model pays after costs; some patterns may do no better than a coin.

## Data
- One-minute bars from Upstox of the stocks PREREG7 used (in the newest F&O file and in the NIFTY 500; today's names, so stocks that left are missing).
- First look: 1 January 2024 to 31 December 2025. Kept for one confirmation: 1 January to 23 December 2026.
- A stock-day needs 9:15 to 15:10 with at most 5 minutes missing (a missing minute repeats the last close, no volume). NIFTY is not used.
- Candles are five minutes: the first is 9:15 to 9:20. VWAP is the day's so far, from one-minute typical prices.

## Models
Each is written for a buy; the sale is its mirror image. A model takes the FIRST signal of a stock's day, buy or sale, on candles that close from 9:45 to 14:30; a candle that gives both gives none. C, O, H, L are the candle's prices, k the candle that just closed.

| Name | Buy when |
|---|---|
| range_break | C is above the high of 9:15 to 9:30 and the close before was not |
| failed_break | one of the last three closes was BELOW the low of 9:15 to 9:30 and C is back above it |
| vwap_pullback | the six closes before were above VWAP, L touches VWAP and C is above it |
| stretch_back | C is 2% or more below VWAP |
| gap_go | at 9:45: opened 1% or more above yesterday's last price and C is above the open |
| gap_fade | at 9:45: opened 1% or more BELOW yesterday's last price and C is above the open |
| day_trap | the day opened at or above yesterday's low, one of the last three candles (this one included) traded below that low, and C is above it |
| morning_trend | at 10:15: C is 1% or more above the open |
| engulfing | three falling closes, the last candle red; this one is green, opens at or below that close and closes at or above that open |
| hammer | three falling closes before; lower wick at least half the range and twice the body, upper wick at most a quarter of the range |
| inside_break | the candle before lay inside the one before it; C is above that outer candle's high |
| three_in_a_row | three green candles with rising closes |
| big_candle | range at least 2.5 times the mean range of the day's candles before; C in its top fifth |
| coin (control) | a random candle and a random side, fixed by the date and the stock's name |

## Trade (the same for every model, so that only the entry differs)
- In: the open of the minute that starts one full minute after the candle closed.
- Stop: 1.5 times the mean range of the day's candles so far, in % of the candle's close, at least 0.4% and at most 1.5% from the entry. Target: twice that distance. Else out at the 15:10 open.
- On one-minute prices: a minute that touches both is the stop; a minute that opens past the stop or the target leaves at that open.
- Cost 0.20% a round trip, as in PREREG6 and PREREG7. Shorts are same-day.

## First look (once)
A day's result of a model is the mean result after cost of all its trades that day, with at least 5 trades. Under 120 such days: count only.
Interval: `ranked_lists.interval` (circular block bootstrap, blocks 5, 21 and 63 days, 10,000 draws, seed 20261224, 0.5% to 99.5% points).
1. PAYS: the interval of the daily result lies above 0.
2. BEATS THE COIN: the interval of the daily difference to the coin on the same days lies above 0.
A model with both is a CANDIDATE. Thirteen models at 0.5%: at most about a 7% chance of any false candidate.
Described, never judged: trades, share that reached target, stop or 15:10, share of winners, mean before cost, buys and sales apart, the same entries held to 15:10 without stop or target.

## What follows
- CANDIDATE: run once on 2026 with this same code. If it is one there too, it is CONFIRMED and gets a lane of its own on the page. Even then it is shown, not advised, until the forward days agree.
- None: said on the page. No model, limit or exit is changed and run again on 2024 and 2025.

## Forward paper trading (every session from 28 December 2026; 24 December is a trial day, never counted)
- After the close the same code trades that day's minutes; yesterday's last price, high and low are the provider's daily bar.
- Stored once a day, never changed: per model the numbers above, and a paper account of 10,00,000: its first five signals of the day (same minute: order fixed by the date and the name), 2,00,000 each.
- The page shows each day and the running account from the start. Those are luck until the verdict; the verdict is the same two questions at 125 stored days, once.
- A changed rule is a new version with its own count.

## Clarified (24 Dec 2026, still before any return was computed)
- Yesterday's last price needs a session whose prices reach 15:00 and no unread month in between; otherwise the gap models have no signal that day.
- A forward day is stored only when at least 95% of the stocks have a usable day and 95% of those a close of yesterday.

## v2 (24 Dec 2026, 15:10 IST)
One model added on Kiran's request, before the first look was started and before any day was stored: `day_trap`, the trap around yesterday's high (sale) and low (buy). Nothing else changed. In the past years yesterday's high and low come from its one-minute prices and need a session from 9:20 or earlier to 15:00 or later, with no unread month in between; otherwise the model has no signal that day.

## Limits
- Fills at the stop, the target and the open are assumed; the flat cost stands for spread and slippage. Shorts in every stock at every time are assumed.
- One exit was chosen for all; a model could do better with its own. That would be a new test.

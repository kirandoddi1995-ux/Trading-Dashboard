# PREREG24: is a large stock cheaper at 15:15 than at 09:20 of the same day? (v1, 28 Dec 2026, 03:30 IST, before any figure of it)

## Why
Kiran buys shares to hold them. Whoever has decided to buy (or to sell) today still chooses the hour. That choice costs nothing extra, so even a small steady difference is worth having; for day trading it is far smaller than the costs, and nothing here is about that.

## What is known already, so nobody takes a good result for a surprise
- "Intraday drift", registered on 6 December 2026 and CONFIRMED on 7 December: in every year from 2018 to 2026 the average NIFTY 500 stock lost from the exchange's opening to its closing price (9 to 26 hundredths of a percent a day) and gained overnight. The opening price comes from an auction and cannot simply be had.
- PREREG20: the average large stock lost 0.13% from open to close, 2019 to January 2025.
- PREREG21: 53.3% of large stocks fell from 09:20 to 15:15, January 2022 to January 2025. The mean move was not worked out.
So this asks one thing more: does it hold at prices anybody can have? It uses years read before. It can take the claim away; it cannot make it new evidence of its own.

## Data
One-minute bars of Upstox, 3 January 2022 (its first month) to 31 January 2025. Nothing later is read: the months from March 2025 on stay closed. No file of the exchange's website is read.
Stocks: the 100 F&O stocks with the largest mean traded value of the last 20 stored days on the day of the run (`intraday_view.NORMAL_SQL`), by today's share code. These are stocks that did well enough to be large today; that lifts their moves by day too, so it speaks against the claim, not for it. A stock without bars in a month is left out there.
Price of a minute: the opening price of its one-minute bar. A session counts with both bars, 09:20 and 15:15, for at least 60 of the stocks. The look needs 700 such sessions, else no verdict.

## Judged, once
A session's figure: the mean over the stocks of the move from 09:20 to 15:15, in percent. All sessions together, `ranked_lists.interval`: blocks of 5, 21 and 63 sessions, 10,000 draws, seed 20261228, points 0.15625% and 99.84375%. This is batch 4 of the test lab: wrong in at most 0.3125% of cases, both directions together.
- **LATER IS CHEAPER**: the interval lies below 0.
- **EARLIER IS CHEAPER**: it lies above 0.
- **NOT SHOWN**: anything else.

Described only: each year; the same from 09:16, 09:30 and 10:00; in how many of 100 sessions, and of 100 single purchases, 15:15 was cheaper; stocks that opened above and below their price of 15:15 the day before.

## What follows
Shown or not, it is said in "What is proven". If later is cheaper, the position size page and the helper say by how much on average, and how often it is the other way on a single day. No list, no signal, no order comes from it. No other hour, stock or year is tried for it.

## Before the look
`--check`: how many of the stocks have both bars in November 2024 to January 2025. No price, no result.

## Result, 28 December 2026, 05:23 IST (one look, run 52180783451; the check before it, run 52179806284: 62 of 62 days with 98.9 stocks)
**NOT SHOWN.** 760 sessions, 73,427 purchases. From 09:20 to 15:15 the average stock moved -0.0615%, interval -0.1488% to +0.0207%. Cheaper later: 47 of 100 sessions, 53.3 of 100 single purchases. By year: 2022 -0.118, 2023 +0.003, 2024 -0.049, January 2025 -0.273. From 09:16, 09:30 and 10:00: -0.058, -0.046, -0.026. Opened higher or lower than 15:15 of the day before: -0.078, -0.047.
Reading: the day's loss between the opening auction and the close is real as a description, but at prices anybody can have it is too small and too unsteady to use. The app says so in "What is proven" and advises no hour.

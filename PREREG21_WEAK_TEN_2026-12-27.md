# PREREG21: are the weak ten still weak a few minutes after the open? (v1, 27 Dec 2026, before any minute price of them was read)

## Why
PREREG20 passed nothing. Its best trace: the ten of the 100 largest stocks that the decision trees expect to do worst, sold short at the next open and bought back at the close. They fell in 59.5% of cases against 54.5% for an ordinary large stock, and lost 0.27% a trade more than the average one.
The opening price was taken as the price had. It comes from an auction. If these stocks merely open too high, nobody can sell at that price, and the trace is worth nothing.
**This test can only fail.** It uses years already judged, so a good result proves nothing and is no signal.

## Same as PREREG20, nothing chosen anew
Signals, stocks, the decision trees and their yearly learning, the ten of each evening, the 4.5% rule, 0.20% cost. Before anything else the program makes the ten again and wants PREREG20's own figures for them (14,684 choices, 59.5%, 60.0%; to 0.3 points, the choices to 1%); otherwise it stops.

## Prices
One-minute bars of Upstox for all 100 `large` stocks, January 2022 (its first month) to January 2025: 37 months. Sold at the opening price of the **09:20** bar, bought back at that of the **15:15** bar (brokers close day trades from about then). A day counts for a stock only with both bars. Bars are read, never stored or printed.
Fewer than 90% of the ten with both bars: no verdict.

## Judged, once
By session: the mean move of the ten less the mean move of all large stocks between the same two bars, turned round, less 0.20%; added up by month.
The trace **LIVES** when both hold:
1. the 37 months are above 0 in the mean, after cost;
2. before cost it keeps at least half of what the same stocks on the same days gave from the exchange's opening to closing price.
Otherwise it is **CLOSED**: no other minute, stock, model or year is tried for it.

Described only: the same from the 09:16, 09:30 and 10:00 bars; how often the ten and the ordinary large stock fell from 09:20 to 15:15; the two halves (to June 2023, from July 2023).

## What follows
- LIVES: ten names every evening for the next day, counted forward on new days only, under rules of their own, written before the first name. That count is batch 2 of the lab and gets its 1.25%. The app then shows them as expected to be weak and not proven, beside the count of the ordinary large stock.
- CLOSED: said in the app's list of what was tested.

## What was seen before
The ten's open-to-close figures for 2019 to January 2025 (PREREG20). Minute prices of these years were read for other questions by PREREG7, 8 and 10. No minute price of these ten.

## Before the look
`--check`, no result: the ten are PREREG20's; how many of them and of the large stocks have both bars, by year.

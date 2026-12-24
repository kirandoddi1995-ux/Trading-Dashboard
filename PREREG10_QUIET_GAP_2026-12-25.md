# PREREG10: does a gap without news go back? The last intraday test (v1, 25 Dec 2026, before any return was computed)

## Why
In PREREG8 (2024 and 2025) one model came near: "a gap that fades" earned 0.11% before costs and 0.20% is needed. That table cannot prove a better version of itself. A reason to expect one: a stock that opens far from yesterday's price with no news from the company and few people trading has nobody behind the move, so it should come back; a gap on news should stay.
Kiran decided on 25 Dec 2026: this is the last intraday idea. If it does not pass, the search for intraday signals is closed. Too few trades is not a pass.
Known beforehand: PREREG7 and PREREG8 on 2024 and 2025. PREREG9 read daily bars of 2019 to 2023 (moves over 5 sessions). Nobody here has computed a gap or a same-day result on 2022 or 2023.
Honest expectation: the quiet gaps do better than the others, and still do not pay after costs.

## Data
- One-minute bars from Upstox of the PREREG8 stocks (F&O stocks in the NIFTY 500, today's names). Its rules for a usable day hold.
- Company news: every announcement on NSE's own list, with its time. ANY announcement counts, also routine ones: no choice of what matters is made.
- Ex-dates: NSE's list of corporate actions.
- First look: 1 January 2022 to 31 December 2023. Kept for one confirmation: 1 January to 23 December 2026.

## The trade
PREREG8's `gap_fade`, unchanged: at 9:45 the stock opened 1% or more below yesterday's last price and stands above its open: buy (the mirror image: sale). In at the open of 9:46. Stop 1.5 times the mean range of the day's candles, 0.4% to 1.5%; target twice that; out at 15:10. Cost 0.20%.
It is QUIET when both hold:
1. No news: no announcement of the company from 15:30 of its last session to 9:45 (either of NSE's two stamps counts).
2. Few traders: the volume of 9:15 to 9:30 is less than 1.2 times its mean over the stock's 20 sessions before (at least 15 of them known). 1.2 is PREREG9's limit for "a move with nobody behind it".

Left out, and counted: an ex-date on the day; a bonus, split, rights issue or demerger in the 20 sessions before (volumes do not compare); a gap over 20%; a stock in a calendar month in which NSE's list has not one announcement of it (its news cannot be known, a renamed company for example).

## The look (once)
A day's result is the mean result after cost of its quiet trades, with at least 1. Under 120 such days: count only, no verdict and no pass.
Interval: `ranked_lists.interval`, blocks 5, 21 and 63 days, 10,000 draws, seed 20261225, 0.5% to 99.5% points.
1. PAYS: the interval of the daily result lies above 0.
2. BEATS THE COIN: so does the interval of the daily difference to PREREG8's coin trades of the same stocks on the same days.
Both: CANDIDATE. Anything else: NOT SHOWN.
Described, never judged: the four groups (news or none, few or many traders): trades, winners, mean before cost, buys and sales apart. A better looking group cannot be tested again on these years.

## What follows
- CANDIDATE: once on 2026 with this same code. A CANDIDATE there too is CONFIRMED; then it is counted forward before anyone trades it.
- Anything else: the search for intraday signals is closed. The work goes to holding for weeks after company results.
- No limit, exit or condition is changed and run again on 2022 and 2023.

## Limits
- Today's names: stocks that left are missing.
- "No news" means none from the company: a broker's note, a newspaper or a government order is not on NSE's list.
- Fills are assumed; the flat cost stands for spread and slippage. A sale needs shares that can be sold short the same day.
- A day with one trade weighs as much as a day with thirty: it is what a person earns who puts the same money to work every day.

## Clarified (before any return was computed)
- An ex-date between the last session and the day counts as one on the day. A stock with fewer than 15 usable sessions before it is counted with the volumes that do not compare.
- No verdict when over 2% of the stock-months cannot be read, or when NSE's list has a week without an answer.
- The years kept aside are opened by the program only when the committed first look says CANDIDATE.

# Two descriptions: did breakouts work lately, and what if one had begun in another month

Written on 2 January 2027, before any figure of either was seen. Both describe years already opened; neither can pass or fail, and neither changes a verdict, a list, a score or a gate. Idea for both: github.com/tradermonty/claude-trading-skills (MIT), read as text, no program taken over.

## A. Did breakouts work lately? (`breakouts.py`)
- **Breakout**: a stock closes above every price (high) of its 63 sessions before, for the first time in 20 sessions.
- **Bought** at the next session's opening price, **judged** at the close of the fifth session, the day of the purchase being the first. It **worked** when that is more than 0.5% higher: our usual cost of a purchase and a sale (0.25% a side).
- **Beside it**: the average stock of the list (every one, the breakouts among them) bought at the same opening and judged at the same close, weighed by the number of breakouts of each day. Without this a rising week would look like good breakouts.
- All breakouts judged in the last 20 sessions are thrown together, against the 20 sessions before. Under 30 breakouts no share is shown.
- A move of more than 35% up or 26% down in a day (a split, or a real crash) takes the stock out for that window.
- **On new days**: today's NIFTY 500, from breakouts of 1 December 2026 on. March 2025 to November 2026 stays closed. Stored by the morning job, one line of four counts a session, never changed.
- **Usual**: the same count on the members of each date, February 2014 to February 2025: the middle and the tenth and ninetieth share of all 20-session windows.
- It is not one of the counted lists (PREREG3, 5, 6, 8, 26, 27, 39): other stocks, other days, other entry; no average of those is taken.
- Whether a good stretch is followed by a good stretch is a forecast and is NOT looked at. That would need a registered test.

## B. What if one had begun in another month? (`look_back.py`)
- **Strongest stocks**: the rule of PREREG42 as it stands (Rs 50,000, 20 places, both brokers), begun at every monthly review from January 2014 on; everything sold at the opening price 3, 6, 12 and 36 months after the first purchase, fees and tax paid. Only starts whose end is not after 28 February 2025.
- **The fund**: the same money in NIFTYBEES from the same day to the same day, same fees and tax.
- **The mix of PREREG43** (48% shares, 20% gold, 32% safe), and the same shares with only the safe part, begun at the first session of every month from April 2007, put right each January, before tax; the price data is that of PREREG43.
- Told for each length: of how many starts less came back than went in, the worst, the middle one, and for the stocks how often they were behind the fund.
- Starts one month apart share almost all of their months: 130 starts are not 130 proofs.
- Companies that vanished are missing in the prices (see PREREG42), so the stocks look better than they were.

## Figures of the mix (taken 2 January 2027, 10:38 IST, after the rules above; prices 19 March 2007 to 28 February 2025)
Less came back than went in, in % of all starts, and the worst one:

| held | mix | same shares, rest safe | shares alone (NIFTYBEES) |
|---|---|---|---|
| 3 months (212 starts) | 26%, -18% | 30%, -18% | 36%, -39% |
| 6 months (209) | 18%, -20% | 20%, -20% | 32%, -46% |
| 12 months (203) | 7%, -19% | 10%, -22% | 21%, -55% |
| 36 months (179) | 0%, +13% | 0%, +8% | 2%, -8% |

The figures of the stocks and of the breakouts come from the run `back` of `small-money.yml`.

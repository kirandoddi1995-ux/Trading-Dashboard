# PREREG39: the careful model, six guards in one account
Fixed 30 December 2026, before any result; on 1 January 2027, still before any result, only the first live day was moved, because the program was not switched on in December. Programs: `careful_model.py` (the rules, and the live account inside `live_paper.py`), `careful_lab.py` (past years). Asked for by the owner: one more experimental model that joins price-bar confirmation, risk-based position sizing, stock-specific movement estimates, the chance of earning back the cost, sector confirmation and protection against oversized single losses. (Number 38 was given to an idea that was not built.)

## What is known already
A break of the first 15 minutes earned 0.036% a trade before cost in 2024 and 2025 (PREREG8): far less than its cost. Four of the six guards say how much is risked, not which way a price goes. They can make losses smaller and more even; they cannot turn a losing signal into a winning one. Only the confirmation by the next candle and by the sector could do that. The honest expectation is a small loss.

## The rules (F&O stocks of the NIFTY 500; five-minute candles; sold short is the same upside down)
1. **Price bars.** A candle closes above the high of the first 15 minutes, the one before did not. The very next candle must confirm: it closes above the high of the breaking candle, above its own open, and in the upper half of its own range. Only the first confirmation of a stock and day counts, and only when it closes from 9:45 to 13:00.
2. **How far this stock moves.** Its usual day: the mean of (high - low) / close of its last 15 sessions. Stop: 0.35 of the usual day away from the entry, at least 0.5% and at most 2%.
3. **Chance of earning back the cost.** The chance that a price that drifts nowhere goes the distance of the cost in the trade's direction before it reaches the stop and before 15:10, with the swings of this stock's usual day (usual day / 1.596 is the standard deviation of a day; time counts evenly). At least 75%, else no trade. It says that the cost is small against what this stock does; it is not a chance of a gain. Live the cost is what buying and selling again at that moment would lose, all charges included; on past years 0.20%.
4. **Sector.** The middle one of the other stocks of its industry (at least three; NSE's industries of today) stands on the trade's side of its open, and further that way than the middle of all stocks.
5. **Size.** A pretend account of 10,00,000 rupees. A stop costs 0.25% of it: shares = 2,500 / (price x (stop + 0.20%)).
6. **No oversized loss.** At most 25% of the account in one stock, so that even a jump of 4% through the stop costs 1%. At most 4 trades open. No new trade once the day's finished trades have lost 0.75% together. No stock that stands 5% or more from yesterday's close (near a price limit nobody may take the other side).

In one minute after the confirming candle's end. Trades of the same minute in an order drawn by lot. Out at the stop, or at 15:10: no target, so that the few large moves are kept.

## Past years: January 2022 to December 2023, once
Upstox's one-minute bars of today's stocks with a usual traded value. 2024 and 2025 stay closed for this model, because the break of the first 15 minutes was read there (PREREG7, 8). 2022 and 2023 were read by PREREG29, 33 and 36 with other rules. A stop is left at its price, or at the opening price of a minute that opens beyond it. Companies that lost their contracts since are missing and the industries are today's: a "no" is safe, a "yes" only a candidate.

The result is the account's gain in % by day, a day without a trade is 0, added up by week.
**CANDIDATE** needs all of:
1. the mean of the weeks over its standard error, one-sided Student t, has a chance of luck of at most 0.05 / 2^18 / 2 (part 18 of the lab's error budget, half for the past, half for live);
2. above 0 in each of the two years;
3. more than the same trades with the side drawn by lot;
4. above 0 with a cost of 0.30%.

Fewer than 200 trades: TOO FEW, no verdict. **NOT SHOWN**: anything else, and closed on these years. More than 2% of the months unread: no verdict, may be run again.

Described only: trades, share with a gain, mean win and mean loss, largest loss, deepest fall of the account, cost at 0.10%, and the account with each guard left out in turn (without the confirming candle, sector, chance, size by risk, limit of a day). From this no version may be chosen.

## Live, with pretend money
In the same run as PREREG27, with its prices, but with trades, account and rows of its own; nothing of PREREG27 changes and none of its figures uses this model. 4 January 2027 is a trial; days count from 5 January 2027 when that run followed the day as PREREG27 asks (90% of the candles, 80% of the stocks) every trade of this model was left, and no step of its program failed. Judged once, on 30 June 2027, with at least 80 counted days: the same t over the weeks and the same level. SHOWN or NOT SHOWN.
It runs whatever the past years say, because it is asked for as an observation; if they say NOT SHOWN the page says so.

## Limits
With half a year or two years only a very steady gain can reach this level; a small real one would be missed. On an account of 50,000 rupees the broker's 20 rupees an order weigh several times more than here. No order and no real money in any case.

## Before the look
`careful_lab.py --check` counts stocks, days and trades of October to December 2023, no result. Nothing is changed after it but a plain mistake of the program, and that is written here.

---
# The past years, looked at on 1 January 2027 (run 53127968633, once)
213 stocks, 491 sessions, no month unread, 2,578 trades on 476 days. **NOT SHOWN**, closed on these years: the weeks' mean over its error is -5.98.

| | account over two years, % (a fixed account, added up) | a trade before cost, % | won, % | largest single loss, % of the account |
|---|---|---|---|---|
| The model | -92.7 | +0.033 | 36 | 0.27 |
| cost 0.10% instead of 0.20% | -39.8 | +0.032 | 39 | 0.25 |
| without the confirming candle | -86.4 | +0.040 | 38 | 0.28 |
| without the sector | -90.0 | +0.044 | 37 | 0.26 |
| without the chance of earning the cost | -94.4 | +0.032 | 36 | 0.27 |
| without size by risk | -102.7 | +0.033 | 36 | 0.55 |
| without the limit of a day | -92.6 | +0.039 | 37 | 0.27 |

What the guards did: the size by risk halved the largest single loss. What they did not do: a trade gave 0.03% before a cost of 0.20%, with each guard and without it. The honest expectation written above ("a small loss") was too kind: about 5 trades a day, each paying its cost on up to a quarter of the account, take nearly half of the account a year. From this table no version may be chosen.

The live part runs from 5 January 2027 as written, as an observation, and the page says what the past years said.

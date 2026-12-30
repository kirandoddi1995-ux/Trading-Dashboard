# PREREG40: does a stock that the closing auction pushed down come back at the next open? (v1, 31 December 2026, before any result)
Fixed before the closing auction of 31 December 2026 and before any price after an auction was looked at for it. Program: `closing_auction.py`.

## Why
Since 3 August 2026 shares with futures close by auction; since 7 December normal trading ends at 15:30 and the auction runs to 15:40. Funds that must buy or sell at the close do it there. On 30 December 2026 the auction closed 56 of 224 stocks more than 1.5% away from their futures. If such a push is only somebody in a hurry, the price should come back when normal trading begins.
Honest expectation: part of it comes back; whether that is more than the cost is open. Everybody can see the same thing.

## What is known already
For 28 stocks the auction of 29 and 30 December was read: the last normal price, the auction's price, its share of the day's volume. For all stocks on 30 stored days: how far the closing price stood from the future. **No price of a next morning was read beside it, here or anywhere.**

## Data
`closing_auction.py`, every evening, one row a day: for each F&O stock that is also in the app's NIFTY 500 list (on 30 December all 224 but one, UJJIVANSFB, whose share code the app does not have) the opening price of the 9:15 minute, the last price of normal trading, the price of the auction, its shares and the day's. A day with fewer than 90% of these stocks is not stored. Counted nights: from the auction of **31 December 2026** on, when both the evening and the next session are stored.

## The rule
**Bought**: every F&O stock whose auction price is 1.5% or more below its last normal price, at the auction's price. One can have it: a limit order in the auction, 1.5% below the last normal price, is filled at the auction's price when that lies below the limit. When it lies exactly on the limit the order may be filled in part or not at all; here it is taken as filled. **Sold**: at the opening price of the 9:15 minute of the next session.
Left out: a stock with an ex-date on the next session, and one whose price steps by more than `stock_facts.JUMP` (a split).
A night's figure: the mean move of the stocks bought, less the mean move of all F&O stocks over the same night, less **0.30%** (taxes and charges of shares kept overnight about 0.24%, the rest for slipping at the open). A night without such a stock has no figure.

## Judged, once
On the first evening with **40 nights that have a figure**, or on 30 June 2027 with at least 20 (nights whose next session is later never count); with fewer there is no verdict.
**SHOWN** needs both: the lowest 1% point of `ranked_lists.interval` (blocks of 3, 5 and 10 nights, 10,000 draws, seed 20261231) lies above 0, and both halves of the nights are above 0. **NOT SHOWN**: anything else.

**Why 1% and not the lab's next part.** The lab halves its part with every batch because the same old years are read again and again; its next part (0.05 / 2^18) could only be passed by a lead no real rule has. These nights have never been read. So tests on new days only get a budget of their own from here on: 5% in all, 1% each, at most five of them. This is the first. Tests that already run keep their own lines.

Described only: before cost; without the average taken off; the stocks pushed UP by 1.5% or more (nobody without the shares or a future can sell them there); limits of 1.0 and 2.5%; the share of the push that came back; the heaviest night left out.

## What follows
SHOWN: a list at 15:41 is of no use, because the auction is over; the app would say before 15:30 at which price an order would have to stand. That needs its own rules and a small real trial by the owner's decision. NOT SHOWN: the count ends, and the page "What is proven" says so. No other limit or time is tried on these nights.

## Until the look
Only the number of nights and stocks may be read. No mean of what came after, here or anywhere.

## Limits
A stock that closes exactly on the limit counts as bought in full. Prices move in steps, so this should be rare; the look says how many closed on the limit or within 0.01% of it. A few heavy days (the end of a month, changes of an index) will hold most of the cases; each night counts once. All stocks of a night are taken to be bought with equal money, on a heavy day dozens at once. The exchange may change the auction again: the times stand at the top of the program, and a day without an auction is not stored.

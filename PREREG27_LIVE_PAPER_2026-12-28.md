# PREREG27: can an account that moves its pretend money by itself to what works earn after costs, trading while the market is open? (v1, 28 Dec 2026, 12:45 IST, before any result; the 1% for trades that cannot be left was added at 13:20 the same day, before any result was read)

## Why
Kiran wants paper trades while the market is open, with many models side by side and changes that happen by themselves. PREREG8 trades the same models after the close, on the day's finished prices and with an assumed cost of 0.20%. Here the program asks once a minute, enters at the price that somebody offers in that minute and pays the real charges.

## What is known already
None of the thirteen models passed PREREG8's look on 2024 and 2025. So the honest expectation is that most of them lose, and that the account below learns to keep its money at rest. No result of a live trade was computed before this file was committed.

## Trades
- Stocks: PREREG8's (in the newest F&O file and in the NIFTY 500). Models: its thirteen and the coin, its signals unchanged (`paper_models.signals`), asked when a five-minute candle has just finished, 9:45 to 14:30. A model trades a stock once a day. A signal seen late is not traded.
- In: one minute after the candle's end, about five seconds into that minute, 2,00,000 rupees' worth of shares (a stock above 30,000 a share is left out). A purchase takes the visible sellers' orders one after the other, a sale the buyers'; what the five visible levels do not hold is priced at the last of them.
- Stop and target as in PREREG8 (1.5 times the mean candle, 0.4% to 1.5%; twice that). They are looked at once a minute on the finished one-minute candles: a stop leaves at the order book of that moment, a target only when the price went through it, then at the target. A candle with both is the stop. Everything is left from 15:10 on.
- Costs: the charges of a same-day trade with a broker's 20 rupees an order (`live_paper.result`). The spread is in the prices.

## What is compared
Every model four ways, 52 in all: with stop and target ("stop") or held to 15:10 ("hold"); all its signals ("all") or only those that go the way of the middle stock since the open ("with"). A day's result of one is the mean result of its trades after costs, with at least 5 trades.

## The account that changes itself
Its money is split over the 52 and cash. On the first day all 53 parts are equal. After each counted day a part is multiplied by exp(0.5 x its result in %); cash earns nothing; a part without a result that day stays as it is. A day's weights come from the days before it only. Nobody changes a weight by hand. (This is the known "multiplicative weights" rule; the 0.5 was not tried on any data.)

## Judged, once
Only this account, not the 52: its daily results, `ranked_lists.interval` with blocks of 5, 10 and 21 days, 10,000 draws, seed 20261229, points 0.0195% and 99.9805%. This is batch 7 of the test lab: wrong in at most 0.039% of cases, both directions together.
- **SHOWN**: the interval lies above 0. **NOT SHOWN**: anything else.
The look is on the first evening with 120 counted days, or on 30 June 2027 with at least 100; with fewer there is no verdict.
A day counts from 29 December 2026 on, when at least 90% of its 58 candles were looked at on average 80% of the stocks had a usable day, and at most 1% of the trades found nobody to be left to by 15:15 (such a trade has no result). 28 December is a trial: stored, shown, never counted, and it teaches the account nothing.

## Shown meanwhile, never judged
Today's trades as they happen, each day's results of all 56 rows (the coin's four included), and where the account's money is. After the close also an observation in words: how the middle stock moved through the day, which models earned or lost that day beside the coin, and how purchases, sales, stops and targets did. It describes one day; no rule is changed because of it. With 52 tried side by side the best one looks good by luck alone; the page says so.

## What follows
Shown: it goes on for another 60 days before anything is built on it. Not shown: said on the page. A changed rule is a new version with its own count. No real money and no order in any case.

## Limits
- Once a minute is slower than a screen: a stop can be left up to a minute late, for better or worse.
- 2,00,000 rupees are assumed not to move the price. Sales of every stock are assumed to be possible for the day.
- Today's list of stocks is used, and the trades of one day move together: the days are counted, not the trades.

## Correction of 29 December 2026, evening (before any counted day)
The first day that could count, 29 December, does not: on average 169 of the 217 stocks had a usable day (78%; 80% are needed). The run began before 9:15, the opening minute of 49 stocks was not among the provider's live candles, and a stock without it gives no signal. The program read candles again only after requests had failed, and none had. From 30 December on each stock without its opening minute, or with more than two missing minutes, is read again, at most once in 15 minutes and for at most 20 seconds of each minute. Models, exits, costs, the account's rule and the conditions for a counted day are unchanged; no counted day existed when this was written.

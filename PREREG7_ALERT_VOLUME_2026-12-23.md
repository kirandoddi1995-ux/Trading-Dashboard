# PREREG7: does heavy volume make a cross worth a message? (v1, 23 Dec 2026, before any return was computed)

## Why
`shortlist_alerts.py` sends a message when a stock crosses its VWAP or leaves its first 15 minutes on at least twice the day's volume per minute. The factor 2 was chosen, not tested. A source Kiran collected proposes 1.5 times the normal volume of that time of day. So far only the NUMBER of alerts on four days was counted; no return after a cross was looked at.
Honest expectation: NOT SHOWN after costs. Short intraday continuation is mostly smaller than what it costs to trade.

## Data
- One-minute bars from Upstox, 1 January 2024 to 31 December 2025, for the stocks (not indices) that are in the newest stored F&O file and in the stored NIFTY 500 list. These are today's names: stocks that left are missing, which flatters levels more than differences.
- 2026 is not read. It is kept for one confirmation run.
- A stock-day needs all of 9:15 to 15:00 with at most 5 minutes missing (a missing minute repeats the last close with no volume); otherwise it is left out. NIFTY itself is not used.

## Events
Exactly the live rule, on minute closes, for every stock and both directions (the live rule only follows the direction of a list):
- lines: the day's VWAP so far; the high (up) or low (down) of 9:15 to 9:30.
- the price was on the other side, closes past the line, and is still past it at a later close at most 5 minutes after the first; that close is the event when the volume condition holds.
- known from 9:31 to 14:30. The first event a day per stock, line and direction.

Volume conditions (one set of events each):
- ANY: none.
- X1.5, X2 (live), X3: shares a minute in the last five minutes, over the day's shares a minute before them.
- CLOCK1.5: shares in the last five minutes, at least 1.5 times the stock's own mean for the same five minutes over its previous 20 usable days (at least 15).

## Result of an event
Entry: the open of the bar that starts 2 minutes after the event. Exit: the open of the 15:00 bar. Return in % in the event's direction.
A day's result for a condition is the mean of two means: all upward events and all downward events (so the market's own direction that day mostly cancels). A side with fewer than 5 events: no result that day for that condition.
Cost: 0.20% a round trip, as in PREREG6.

## Questions and verdict (one look)
For X1.5, X2, X3 and CLOCK1.5, over the days with a result:
1. HELPS when the mean daily difference to ANY (same days) has its lower end above 0; HURTS when its upper end is below 0; otherwise NOT SHOWN.
2. PAYS when the mean after cost has its lower end above 0; otherwise NOT SHOWN.
Interval: `ranked_lists.interval` (circular block bootstrap, blocks 5, 21 and 63 days, 10,000 draws, seed 20261223, lowest 0.5% to highest 99.5% point). Eight questions at 0.5% a side: about a 4% chance of any false HELPS or PAYS. Fewer than 250 days: no verdict.
VWAP and range events are also described apart, never judged.

## What follows
- X2 HELPS: the rule stays.
- X2 does not, another condition HELPS: that one is run once on 2026 with this same code. If it HELPS there too, it becomes the live rule.
- None HELPS: the condition stays only to keep the number of messages down, and the page says so.
- PAYS never turns an alert into advice; it would need the 2026 confirmation and the lists' own forward tests.
- A changed rule is a new version. This look is not repeated on 2024 and 2025.

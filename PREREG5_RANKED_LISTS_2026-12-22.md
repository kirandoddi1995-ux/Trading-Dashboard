# PREREG5: ranked daily lists, forward test only (v1, 22 Dec 2026, before any list was stored)

## Why forward only
Daily prices of 2015 to 2026 were already read by earlier studies (width rule, out-of-time replay, VCP), and those found no edge. A new rule judged on them would reuse seen data. So each rule below is fixed now, its list is stored every evening before the next session opens, and only sessions after that day count. No return was computed for any of these rules before this file was written.

## Lists (version `prereg5-v1`)
Day D is the newest stored F&O file. The universe of the first three is every stock (not index) in that file that is in the stored NIFTY 500 list and passes the data checks.

| Lane | Score | List | Held | Judged against | Cost |
|---|---|---|---|---|---|
| swing | close D / highest close of the last 252 sessions, D included | top 10, long | 10 sessions | equal weight of the universe | 0.60% |
| futures | change in total futures open interest over 5 sessions | top 10 among stocks that rose over those 5 sessions (long), top 10 among those that fell (short) | 5 sessions | long minus short | 0.40% (an assumption, the project's futures cost sheet is not reviewed yet) |
| options | at-the-money implied volatility / realised volatility of the last 20 daily log returns | 10 richest, 10 cheapest | 10 sessions | (implied minus later realised volatility), rich minus cheap, in volatility points | none: no premium is traded in this test |
| sectors | 126-session return of 13 fixed NSE sector indices | top 3 | 21 sessions | equal weight of the 13 | 0.40% |
| quality | mean percentile rank of ROCE (high), operating cash flow / profit (high), debt / equity (low), latest annual filing | top 20, first list day of a month | 126 sessions | equal weight of the universe | 0.60% |

Ties: symbol order. Funds: no list. Only 15 direct growth plans have a matched expense ratio, too few to rank.

## Data checks (a stock that fails is left out and counted, never guessed)
- 252 closes: the 251 sessions before D and D itself (wording corrected 23 Dec 2026, before any result; the code always did this). The close of the session before D within 1% of the F&O file's own price for that day (another basis means an unhandled bonus or split).
- Prices are read under a stock's current share code (ISIN), taken from the live scanner's newest stored key when a split has changed it (added 23 Dec 2026, before any result; no rule changed).
- No one-day move beyond +35% / -26% in those closes.
- futures: the F&O file of D minus 5 sessions exists and names the same nearest futures expiry (no list when a monthly expiry falls inside the window, because open interest then moves for calendar reasons). options: 7 or more calendar days to the option expiry.
- quality: not a financial company (NSE industry Financial Services), financial year end at most 18 months before D and all three ratios present.
- More than 10% of the F&O stocks left out, fewer than 60 stocks ranked, or a missing index file: that lane stores nothing that day.
- A list is stored only until 09:00 IST of the weekday after D. The first stored list of a day is final (insert-only).

## Quality lane counted anew (26 Dec 2026, before any result of any list was computed)
- Fault: for companies with outside owners in their subsidiaries, one of the two filing sources counts those owners' part into the equity, and its later-dated file always won. For the year to March 2026, 105 of 296 companies had an equity more than 1% too high (33 by more than 10%), so their debt / equity was too low and they ranked too well.
- Repair: equity is the part of the parent's own shareholders, from NSE's file where there is one (`fundamental_ingest._owners_equity`). The rule of the lane (score, checks, 20 stocks, 126 sessions) is unchanged.
- The lane is stored and counted as `prereg5-quality-v2` from the first list day of January 2027, at zero. The single list of version 1 (22 Dec 2026) stays stored, gets no successor and is left out of the 24 lists to be described.
- The other lanes use no filing and stay on `prereg5-v1`.

## Result of one list day
Entry at the next session's open, exit at the close of the last held session, equal weights. A stock with no usable price at either end is left out of its side; a day with under 80% of a side usable has no result.

## Verdict
- Looks at the first 125 and the first 250 list days with a finished holding period. Before 125: count only, no average is shown anywhere.
- Mean daily result after cost, circular block bootstrap over list days, three block lengths (twice the holding period, 21 and 63 list days), 10,000 draws each, seed 20261222. The interval is the lowest 0.5% point to the highest 99.5% point of the three (two lanes with a verdict, two looks).
- Only swing and futures can get a verdict. options and sectors are DESCRIBED at the looks and never called an edge: no option is priced here, and most sector indices cannot be bought.
- EDGE: the lower end is above 0 and the mean stays above 0 at double cost. REVERSED: the upper end is below 0. Otherwise NOT SHOWN.
- quality: monthly lists overlap for six months, so 24 lists are described and never called an edge.
- A changed rule is a new version that starts at zero days.

## Second opinion before locking (Gemini notebook, 22 Dec 2026)
Taken: options and sectors only described, financial companies out of quality, no futures list across a monthly expiry, longer blocks with the worst bound deciding. Already there: the jump guard. Not taken: waiting until 1 Mar 2027 for the futures lane (storing a forward list reads no sealed data and starts the clock), and dropping the 125-day look (the 99% bound already pays for two looks).

## What it cannot say
Ten names a day from about 200 large stocks, one market period, no execution. The page must say UNPROVEN until a look says otherwise.

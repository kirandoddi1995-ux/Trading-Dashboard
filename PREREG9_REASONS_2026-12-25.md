# PREREG9: do the reasons behind a move let us guess the next one? (v1, first committed 24 Dec 2026 23:48 IST, before any result was computed)

## Why
PREREG8 showed that simple intraday models and candles do not pay. Kiran asked: if we know the reasons why stocks move, use them, guess, and check whether the guess is right. This does that, one reason at a time and all together.
Known beforehand: PREREG7 and PREREG8 (intraday, 2024 and 2025), the swing replay on daily bars, and published studies (drift after results, momentum, short-term reversal). No return of any guess below was computed before this file was committed.
Honest expectation: most reasons are right only slightly more often than not, and few or none pay after costs.

## What a guess is
After the close of a session, a reason says UP, DOWN or nothing for a stock. UP means: the stock will do better than the average F&O stock over the next 5 sessions. The market's own direction is not guessed.
- In: the next session's open. Out: the close 5 sessions after the guess. The same for the average of all usable stocks.
- Result: the stock's return minus that average, with the sign turned for DOWN. A guess is right when the result is above 0.
- Cost: 0.40% (both sides of a pair, as for PREREG5's futures list).

## Data
Daily bars from Upstox of the F&O stocks that are in the NIFTY 500 (today's names). A day-to-day step outside 0.74 to 1.35 makes that stock unusable while the step is inside any window used. Fewer than 60 usable stocks: no guesses that day.
"Own move" = the stock's return of the session minus the average stock's. "Usual size" = the standard deviation of its own moves over the 60 sessions before. Industry = NSE's; one with fewer than 5 usable stocks is not used.

## Reasons (UP shown; DOWN is the mirror image)
| Name | Reason | UP when |
|---|---|---|
| sector | the sector is strong | its industry is among the 2 with the best average over the last 5 sessions |
| news | something happened to the company | own move of at least 3 times the usual size |
| money | big buyers | own move of at least 1 usual size on at least twice the mean volume of the 20 sessions before |
| noise | a move with nobody behind it | own move of at least 2 usual sizes DOWN on less than 1.2 times that mean volume (it should come back) |
| trend | strong for months | return from 252 to 21 sessions ago in the top fifth |
| together | the five above agree | at least 2 more of them say UP than DOWN |
| results | good results | the first session that could react to a results filing, own move of at least 1 usual size |
| delivery | shares were taken home | delivery share at least 1.5 times its mean of the 20 sessions before, own move of at least half a usual size |
| futures | new futures positions | open interest up at least 5% in the session (same expiry), own move above 0 |
| coin | control | a side fixed by the date and the name, every stock |

## Looks
1. **First look, once: 1 January 2019 to 31 December 2023** for sector, news, money, noise, trend, together.
2. **Kept aside: 1 January 2024 to 16 December 2026**, read once, only for a reason that was RIGHT in the first look.
3. **results** has filing times only since March 2025: its one look is 1 April 2025 to 16 December 2026. Its confirmation is the forward days.
4. **delivery, futures**: too little history (since 28 October 2026). Forward only.
A day's result of a reason is the mean of its guesses, with at least 5 guesses (results: at least 1). Under 120 such days: count only.
Interval: `ranked_lists.interval`, blocks 10, 21 and 63 days, 10,000 draws, seed 20261225, 0.5% to 99.5% points.
- RIGHT: the interval of the daily result before cost lies above 0.
- PAYS: the interval after cost lies above 0.
- WRONG WAY: the interval before cost lies below 0. That is no licence to turn the rule round; it would be a new test.
Described, never judged: the share of right guesses, and the same after 1 and 20 sessions.
Six reasons at 0.5%: at most about a 3% chance of any false RIGHT in the first look.

## Forward, from the first stored day after 25 December 2026
Before 09:00 on the next session the program stores its guesses of the last closed session, once, never changed, together with the score of the guesses made 5 sessions earlier. The page shows both. The verdict per reason: the same questions, once, at 125 scored days.

## Limits
- Today's names: stocks that left are missing. That flatters trend, and a little sector.
- Guesses of neighbouring days overlap; the block interval allows for it.
- Fills at the open and the close are assumed. DOWN needs a futures sale.
- news and money can both fire on one move, so "together" can be one event counted twice.
- No rule, limit or horizon is changed and run again on a period that was read.

## Clarified (still before any result was computed)
- A results filing published before 15:00 IST of a session belongs to that session, a later one to the next.
- The top fifth is a rank above 80% of the usable stocks, the bottom fifth at or below 20%. Industries are ranked only when at least 5 of them can be used; a tie goes by name.
- A stock is usable on a day when it has an own move that day and all 60 before.
- "together" counts sector, news, money, noise and trend only, in the past and forward, so that both mean the same.
- Forward, a day is stored only when at least 95% of the stocks were read.
- futures: the exchange file as stored adds up a stock's futures of all expiries, so "open interest" is that sum (rolling from one month to the next then changes nothing); no guess on a session in which the nearest expiry changed or the session before has no file. (Changed on review, before any result; this reason is forward only.)
- The years kept aside are opened by the program only for a reason whose first look, worked out again in the same run, is RIGHT.

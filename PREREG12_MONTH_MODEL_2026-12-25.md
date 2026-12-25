# PREREG12: one trained model, stocks held a month or longer (v1, 25 Dec 2026, before any return was computed)

## Why
Every rule tested so far looks at one reason at a time and holds for minutes, days or a few weeks. What each was worth was smaller than its cost (best intraday reason 0.11% against 0.20%, results 0.41% against 0.50%). Many weak signals together, held longer, share one cost. That was never tested here, and no model of this project was ever trained.
Decided by Kiran on 25 Dec 2026.
Honest expectation: published studies find most of these signals in India, but smaller after they became known, and mostly on paper costs. A true lead of 0.5% a month would be found by this look in fewer than half of all tries (assumed spread of the monthly lead 3%, 110 months). So NOT SHOWN will not prove that nothing is there.

## Data: no names of today
Only the exchange's own old files, 12 September 2011 (from about then on they name each company's share code) to 7 March 2025:
- the daily price file, series EQ, share codes that begin with INE (no funds, no bonds): open, close, rupees traded;
- the daily delivery file: the share of the traded stock that was delivered. A day without the file stays, with blanks (at most 5 a quarter, otherwise the run ends);
- the list of ex-dates: bonuses, splits and dividends are worked into the day's return (`results_hold.returns`).
A renamed company, or one with a new share code, stays the same company. The share code decides: a symbol that goes to another company, or comes back with a new code after more than 60 sessions, starts a new one. Saturdays and Sundays are asked for too (the exchange opened on some). A weekday without a price file is a holiday only when the futures file is missing too; otherwise the run ends.

## The stocks of a month
On the last session of each month, the 500 stocks with the highest median traded value of the last 126 sessions, if they traded that day, on at least 240 of the last 252 sessions, and for at least Rs 1 crore on the median day.

## The 13 signals
All known at the close of that session. Each is turned into its rank among the month's stocks, -0.5 to 0.5. What cannot be known (a demerger or a rights issue in the window) is put in the middle.
- `strength_year`, `strength_half`: the return of the last 252 and 126 sessions, both without the last 21;
- `last_month`: the return of the last 21 sessions;
- `near_high`: how far below the highest close of 252 sessions;
- `swings`: the spread of the daily returns, 126 sessions;
- `biggest_day`: the best day of the last 21 sessions;
- `hard_to_trade`: the day's move for each rupee traded, mean of 126 sessions;
- `size`: the median traded value itself;
- `busier`: the median traded value of 21 sessions against that of 126;
- `steady`: up days less down days of the year, in the direction of `strength_year`;
- `busy_days`: the stock's own moves on days with more than 3 times the usual traded value, last 63 sessions (results and news show here without being read);
- `delivered`: the share delivered, 21 sessions; `delivered_more`: that share less the one of 126 sessions.
Left out, and why: yearly accounts (no free source with the day of publication for these years; stored ones cover about three years a company), sector (only today's list exists), the words of the news (a test of their own).

## The model
Ridge regression, penalty 0.02, never tuned. It learns which signals went with a better rank of the next month's return. Each month counts the same. Before each ranking it is trained again on all months already sold by then, at least 36 months. It never sees a later month; a test replaces the future and wants the same ranking.

## The portfolio
- In at the first open after the ranking, in equal parts. The best 50 by the model. A stock that is held stays while it is among the best 100; the free places go to the best of the rest.
- Measured against all stocks of the month in equal parts, which pay no cost.
- Cost: 0.25% a side on everything really bought or sold, the return to equal parts, the first purchase and the last sale included (about 0.11% taxes and fees, the rest for the price paid).
- A stock that stops trading keeps its last price. On a day whose ex-date cannot be read, the step from the last close to the open counts as the average stock's; what the stock did after that open is its own.

## The look (once)
Rankings from 31 December 2015 to 31 January 2025: 110 months held, January 2016 to February 2025.
Interval of the monthly lead after cost: `ranked_lists.interval`, blocks 3, 6 and 12 months, 10,000 draws, seed 20261227, the 2.5% to 97.5% points.
(The earlier studies used 0.5% to 99.5%. With 110 months that would need a lead of about 0.8% a month. This is one model, not one of 13, and two more gates follow, so 95% was chosen, here, before the look.)
CANDIDATE when both hold:
1. the interval lies above 0;
2. the mean after cost is above 0 in rankings before July 2020 and in those from July 2020 on.
Anything else: NOT SHOWN.
Described, never judged: the best 20 only, all 13 signals simply added with the signs of the literature, `strength_year` alone, each year, a year's growth of the portfolio and of the average stock, the share traded, how many held stocks stopped trading, the last weights.

## What follows
- CANDIDATE: the same model, unchanged, is run once on the rankings from 28 February 2025 to 30 November 2026, kept aside until then. If its mean after cost is above 0 there, it is counted forward from January 2027 with a page and a paper portfolio. No real money before the forward count agrees.
- NOT SHOWN: this model is closed on these years. No signal, number of stocks, penalty or cost is changed and run again on them. Taking the "described" one that looks best would be such a change.

## What was seen before
Not a clean slate, said openly. Daily prices of 2015 to 2026 were read by earlier studies: chart setups of swing trades, reasons for the next day (2019 to 2023), results held 20 sessions (2016 to February 2025). None ranked stocks by month, and none of their results was used to choose a signal, a number or a sign here. The signals are chosen because they are published, and parts of those publications rest on these years.

## Before the look
`--collect` reads the files, `--check` prints only what the data is like: sessions, stocks, delivery known, moves of more than a third without an ex-date, symbols used by two companies. Never a result. Faults found there are repaired before the look and written here.

## Limits
- Fills at the open. In a small stock the open can be far from the price paid.
- Taxes on gains are not counted. Most sales here are short term.
- The lead is against the average stock. In a falling market the portfolio falls too.
- Stocks in series BE (trade for trade) are outside while they are there; a held one shows its last EQ price until it is back.

## Repaired before the look (25 Dec 2026, no return computed)
- The first `--collect` (Actions 51775046705) ended at Sunday 11 November 2012: a file with 14 stocks. A weekend file with fewer than 1,000 stocks is no session.
- A record of an ex-date is given to the company that had the share code or symbol on that day, not to its last owner.
- Added to what is described, never judged: how well the score sorts all stocks of a month (rank correlation with what they did, months above 0, best tenth less worst tenth before cost). It shows whether a miss comes from the model or from the cost. The verdict does not change.
- Added with it, also only described: the held stocks among the 100 most traded and among the others, each against its own group before cost; and the three worst months of the average stock.
- The list of what is described is closed with this. Nothing is added after the look.
- The `--check` (Actions 51784555546, 25 Dec 2026) read 13.5 years without a gap: 244 to 252 sessions a year, 500 stocks a month from 2017 (311 to 498 before: fewer reached Rs 1 crore), delivery known for 99.6% and more. 41 moves of more than a third without an ex-date. One is a fault: Tide Water Oil on 16 March 2016 fell to a quarter, which no price limit allows; its bonus or split is not on the exchange's list. It is now an ex-date that cannot be read. The others looked up (Suzlon, Opto Circuits) or known (Core Education, Financial Technologies, PSU banks in October 2017, DHFL, Infibeam, Jet Airways, Yes Bank) are real and stay.
- Not looked for: missing ex-dates that moved a price by less than a third.

## Result (25 Dec 2026, looked at once)
Actions 51813811148, main 67b5ea0. **NOT SHOWN.** After cost +0.43% a month against the average stock, interval -0.18% to +1.07%, 110 months. First half +0.81%, second half +0.04%.
Described: 21.6% a year against 13.9% for the average stock (before taxes on gains); ahead in 53% of the months; 20% of the money moved to other stocks each month; rank correlation 0.080 (above 0 in 63% of the months), best tenth less worst tenth 1.81% a month before cost. The lead came from the smaller stocks (+0.88% before cost against their own group; the 100 most traded +0.04%), where the flat cost is probably too low. Ahead in the three worst months (+9.6%, +6.1%, +3.6%).
Also described: best 20 +0.62%, `strength_year` alone +0.73%, the 13 signals simply added +0.87% after cost (ahead in 70% of the months). These look better than the model and prove nothing: they were not the registered question and are not run again on these years.
This model is closed on these years; the months from March 2025 stay unopened for it.

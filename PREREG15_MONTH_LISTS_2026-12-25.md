# PREREG15: two plain monthly lists, counted forward (v1.2, 26 Dec 2026)

Written before the first list exists and before any return after February 2025 was computed for it.

## Why
PREREG12's trained model was NOT SHOWN. Beside it, only described: its 13 signals simply added, nothing learnt, did better (+0.87% a month after cost). That was seen after looking, so 2016 to February 2025 can prove nothing for it. The library of IIM Ahmedabad then showed that cheap stocks beat expensive ones by far after mid-2020; the 13 signals have nothing for cheap. That too was seen after looking.
Kiran, 25 Dec 2026: count both from January, with pretend money.
Honest expectation: less than what was seen. Things picked because they looked best usually look worse later.

## The lists
Stocks of the month, signals, ranks, ranking day (last session of the month), the best 50 kept while among the best 100, in and out at the first open: exactly PREREG12.
- `sum13`: the 13 ranks added, each with the sign of the literature (`month_model.SIGNS`).
- `sum14`: the same plus the rank of `cheap`: the profit per share of the latest yearly accounts public on the ranking day, divided by that day's close, bonuses and splits since then worked in. Group accounts, or the company's own where there are none. A loss counts as below every profit. Not known: in the middle. Under 70% of the stocks known: no `sum14` list that month.
First ranking 31 December 2026. A list is stored once, before 09:00 of the next weekday, and never changed. A month without a list in time is a month without that list: what was held stays held.

## Cost
0.25% a side for the 100 most traded stocks of the month, 0.50% a side for all others. PREREG12 used 0.25% for all, which is probably too low for small ones.

## The looks
Each month's lead: the list less the average stock of the month, after cost.
- `sum13`, first look in January 2027: the 22 rankings from 28 February 2025 to 30 November 2026, kept aside until then. Mean after cost 0 or below: closed. Above 0: goes on. Nothing is called shown by it.
- `sum14`, first look after 24 months of its own lists: the same.
- Verdict of each, once, at 48 months (for `sum13` the 22 are counted in): SHOWN when the interval (as in PREREG12, seed 20261230 and 20261231) lies above 0 and both halves are above 0. Otherwise NOT SHOWN.
Between the looks the app shows the names and the number of months, never a result.
Described at each look: large and other stocks apart, the worst months, the share traded.
Described at the 48 months, never the verdict (v1.2): what is left of the lead when the monthly returns of small against big, cheap against expensive and past winners against losers (IIM Ahmedabad library) are taken out by one regression, these three and no others. It tells whether the lists are more than these three known tilts, not whether they earn money.

## What this can and cannot do
With a spread of 3.3% a month, 48 months find a true lead of 0.9% in fewer than half of all tries. `sum13` reaches 48 months in early 2029, `sum14` at the start of 2031. The stop date of 30 June 2027 stays: without something shown by then, the app is used for research and risk, not for signals. The count costs nothing and goes on beside it.

## Known beforehand
Everything described in PREREG12's result. The IIM Ahmedabad file was opened whole, so market-wide figures for cheap, small and past winners from March 2025 to September 2026 were visible. Nothing was computed from them, and the rules above were not argued from them. No return of these lists after February 2025 is known.

## Limits
Pretend money, assumed fills at the open. Yearly accounts can be more than a year old. No taxes on gains.

## v1.1, 26 December 2026, before the first list and before any result
A dry run of 24 December knew the yearly accounts of 316 of the 500 stocks: the store holds NIFTY 500 companies only, and the month's stocks reach further. Under the rules above there would never have been a `sum14`. So the accounts of the other stocks are read from the exchange's own filings in the same run. A year that ended before the year and a half of files a run reads is too old and counts as not known. Nothing else changes.

## v1.2, 26 December 2026, before the first list and before any result
One description added for the 48 months (three known tilts taken out). It cannot shorten the count: the 13 signals and "cheap" are themselves such tilts, so the lead may go with the swings. Verdict, lists, cost and number of months unchanged.

## v1.3, 26 December 2026, before the first list and before any result
One description added for each look: on the first day of every month held, the day's average price (rupees by shares traded, from the exchange's daily file) against the open, for the stocks bought and those sold, large and other stocks apart. It answers whether the first open is a bad moment to trade. A general jump at the open would hurt what is bought and help what is sold, so both are given. Entry stays at the open; if waiting looks better, that is for a later version that starts at zero.
Not added: leaving stocks for cash in a weak market. PREREG16 tried it on 32 years: not shown.

## First look at `sum13`, taken once on 2 January 2027 (Actions 53264478365, main)
A first start at 10:46 IST (53253039231) was refused by the exchange's page (403) before any file was read; nothing was seen. The second start gave the answer:

**GOES ON.** After cost +0.25% a month against the average stock, 22 rankings (28 February 2025 to 30 November 2026). By the rule above that only means "not closed": with a spread of about 3.3% a month, 22 months leave luck of 0.7% either way.
Described: 84% of the money was traded each month. Lead before cost: large stocks +0.98% a month, others +0.72%. In the three worst months of the market (September 2026 -5.2%, February 2026 -5.0%, December 2025 -4.9%) the list led by 0.7, 1.1 and 2.6 points after cost. First open against the day's average price: large stocks bought -0.31% (39 trades) and sold -0.09% (41), others bought +0.17% (398) and sold +0.09% (345), so no clear gain from waiting. No rule is changed by any of it. Both lists of 31 December 2026 were stored on that day at 19:51 IST.

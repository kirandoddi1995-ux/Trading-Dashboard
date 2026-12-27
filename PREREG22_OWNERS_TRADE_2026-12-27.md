# PREREG22: do stocks do better after their own promoters bought them in the market, and worse after they sold? (test lab, batch 3; v1.1, 27 Dec 2026)

Written before any price or return was joined to these disclosures. Program: `owner_trades.py`.
Seen before writing: how many disclosures there are, their columns and words (three trials on 27 Dec, 15:46 to 15:56 IST). No price.

## Why
Promoters know their company better than anyone outside. What they buy or sell in the market must be told to the exchange within days, and everybody can read it. An NSE and IGIDR study (working paper 4 of 2014-15; 35,000 insiders' trades of 2008 to 2014) found that such trades foretell returns: the gap between bought and sold stocks grew from 1.5% after three months to 8.2% after a year, most of it from the sales. Its years are not ours, so ours are an independent trial.
Honest expectation: the sign is right, the size after cost is small, and a true effect of less than about 0.5% a month would be missed.

## Same as PREREG12, not repeated here
Prices, who is who, ex-dates, the 500 stocks of a month, ranking days, in and out at the first open, cost 0.25% a side, the average stock to beat, 110 months from the ranking of 31 December 2015 to that of 31 January 2025, blocks of 3, 6 and 12 months.

## The trades
- The exchange's list of disclosures under the insider rules, 1 November 2015 (it starts there) to 31 January 2025.
- Only "Market Purchase" with "Buy" and "Market Sale" with "Sell", only equity shares, only persons called promoter, promoters or promoter group. Gifts, transfers between promoters, pledges, options for staff, directors and staff are left out.
- The same person, quantity, dates and kind twice for one stock: once, from the first time it was told.
- Known from the time the exchange published it. Counts for a ranking when published up to 15:00 of that day.
- Worth = quantity times that stock's last close on or before the day of publication. The rupee figure in the disclosure is not used: it is typed by hand.

## The two tests
On each ranking day, over the disclosures of the last 126 sessions: bought less sold, in rupees.
- **Bought:** the month's stocks with at least 1 crore more bought than sold, all of them, equal weights. Tested: better than the average stock after cost.
- **Sold:** the month's stocks with at least 1 crore more sold than bought, all of them, equal weights. Tested: worse than the average stock, the same cost taken off.
A month with fewer than 10 such stocks: nothing held, difference 0, the cost of getting out counted.
Half a year of disclosures lies between the study's three months and its year. No other window, limit or group is tried.

## The look (once)
Batch 3 of the lab may be wrong in 0.625%, so each of the two tests in 0.3125%. CANDIDATE: the lowest 0.3125% point of the block bootstrap (10,000 draws, seed 20270103, the worst of the three block lengths) lies above 0, and both halves (to June 2020, from July 2020) are above 0. Otherwise NOT SHOWN.
Described, never judged: each year, the number of stocks, before cost, the share traded, how many stocks beat the average stock in their month.

## What follows
- CANDIDATE: counted forward on new months only, under rules of its own; the app then shows the names as "promoters bought" or "promoters sold", tested once, not yet proven on new days.
- NOT SHOWN: closed on these years. No other window, limit or group is tried on them. The app may still show promoters' trades as a plain fact.
- The months from March 2025 on stay closed.

## Before the look
`--check` prints counts only. Needed: at least 90% of each year's trades belong to a company the price files know, or to one that is rightly not in them (v1.1, below); at least 10 stocks on each side in 90% of the 110 months. Otherwise no look.

## The first check and v1.1 (27 Dec 2026, before any return was computed)
The first check (run 52099945050, 17:00 IST) said "not ready": in 2024 the price files knew the company of 79% of the trades, in January 2025 of 31%. Looked into, names only: of 1,314 trades of unknown companies (from three periods), 817 are of the board for small companies, which the price files do not hold and which can never be among the 500 largest; 173 of companies that came to the main board after the files end; 263 of companies renamed since, because the exchange shows today's symbol on old lines; 61 are not explained.
So, v1.1: renames after the price files end are undone first, older ones only while the symbol is unknown; the company is the one that had the older symbol on the day it was given up, because somebody else may have had it on the day of the trade. The first two kinds count as explained. Nothing else changes: not the trades, the window, the limits, the look.

## Limits
- From 2022 on some disclosures (790 of about 4,300 in the two months of 2024 looked at) do not name the kind of person; they are left out, so later years hold somewhat fewer promoters.
- A sale can be forced (a pledge sold by a lender is left out only when it is called that).
- A split between the trade and its publication makes the worth too small or too large; rare, and only the sign and the limit of 1 crore matter.
- Short selling most of these stocks for a month is not possible in the cash market. "Sold" can say what to avoid, not more.

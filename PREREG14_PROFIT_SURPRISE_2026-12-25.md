# PREREG14: profit against the same quarter a year before, stocks held a month or longer (v1.1, 25 Dec 2026)

Written before any return for it was computed and before the results of PREREG12 and PREREG13 were known. Program: `surprise_model.py`.

## Why
Prices move on what was not expected. What analysts expected is not free to have for past years. The oldest stand-in in the literature: the profit of the quarter against the same quarter a year before, measured by how much that difference usually swings. PREREG11 tested only the first price reaction to results; the profit itself was never tested here.
Honest expectation: small, and smaller in large stocks than in small ones.

## Same as PREREG12, not repeated here
Prices, who is who, ex-dates, the 500 stocks of a month, ranking days, in and out at the first open, the best 50 kept while among the best 100, cost 0.25% a side, the average stock to beat, 110 months from the ranking of 31 December 2015 to that of 31 January 2025, the interval (blocks 3, 6 and 12 months, 2.5% to 97.5%, seed 20261229 here), both halves above 0.

## The profits
- The exchange's list of quarterly results from 2010 on and the result page or data file behind each: net profit after tax for the quarter; after minority interest and associates where that line exists.
- Group figures when the company gave them for both quarters that are compared, otherwise the company alone for both. Never one against the other.
- Only the quarter itself, never the figures of several quarters added up. The first version told of a quarter; later corrections are not used.

## When it was told
The first results or board meeting announcement on the day of a board meeting called for results or the day after, as in PREREG11. Not the time in the list of results: for years that is the time of a file sent in later. Counts for a ranking when told up to 15:00 of that day.

## The surprise
d = profit of the quarter less profit of the same quarter a year before. Surprise = d divided by the standard deviation of the d of the 8 quarters before, at least 4 of them known. Older than 63 sessions at the ranking: not known.
Score = the rank of the surprise among the month's stocks. Not known: in the middle. Nothing is learnt or tuned.

## The look (once)
CANDIDATE and NOT SHOWN as in PREREG12.
Described, never judged: the best 20 only, each year, the share of stocks with a known surprise.

## What follows
- CANDIDATE: run once, unchanged, on the rankings from 28 February 2025 to 30 November 2026, then counted forward.
- NOT SHOWN: closed on these years. No other window, scale or basis is tried on them.
- This is the third look at the same months. With three looks one comes out above 0 by luck in about 1 of 13 cases. The months kept aside and the forward count are there for that.

## Before the look
`--check` prints how many of the month's stocks have a known surprise, by year, and never a result. Under 60% in any year: no look before the data are repaired. Known already: in August 2018 about half of the listed results have neither a page nor a data file.

## Limits
- One-time gains and losses are in the profit.
- For companies with a strong year (sugar, fertiliser) the same quarter a year before is the fair comparison; for a company that bought another one it is not.

## How the data are read (v1.1, 25 Dec 2026, before any return was computed; no rule above changes)
- Every filing listed from January 2010 to March 2025 that holds one quarter's own figures. The profit comes from the exchange's own detail answer, for filings before July 2012 from the old page. This also covers the filings of 2018 and 2019 that have neither a page nor a data file.
- Which quarter a meeting told: the oldest one not told yet that ended before it, at most 125 days before. When in doubt a profit is dated later, never earlier.
- A wrong unit: left out when the filing's own earnings per share contradict the profit by more than 5 times and the company's other quarters by more than 10 times. Counted by `--check`.
- The company alone is read only where two group figures cannot be compared.

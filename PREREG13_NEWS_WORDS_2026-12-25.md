# PREREG13: the words of company announcements, stocks held a month or longer (v1, 25 Dec 2026, before any return was computed)

## Why
Kiran, 25 Dec 2026: we even built news, and the prediction does not work. True so far: the app shows headlines and tags, but no test ever read what a text says. The exchange keeps every announcement since 2009 with its words and its time, so this can be tested on past years at once; nothing has to be stored first.
Honest expectation: small. Prices react within minutes; what is left for the month after is known to be weak.

## Same as PREREG12, not repeated here
Prices, who is who, ex-dates, the 500 stocks of a month, ranking days, in and out at the first open, the best 50 kept while among the best 100, cost 0.25% a side, the average stock to beat, 110 months from the ranking of 31 December 2015 to that of 31 January 2025, the interval (blocks 3, 6 and 12 months, 2.5% to 97.5%, seed 20261228 here), both halves above 0.

## The words
- All announcements of the exchange's list, 1 April 2012 to 31 January 2025: kind and text, the first 1,500 letters.
- For a ranking: what was told up to 15:00 of that day and after the third ranking day before (about three months, so that the portfolio is not turned over every month).
- Words of 3 letters and more, small letters, no numbers, without the words of the company's own name. A word counts once for a stock, however often it was said.
- The 2,000 commonest words that at least 100 stocks had in all and that came up in at least 12 months. Chosen anew at the first ranking of each year, from the months already sold.

## The model
Ridge regression on "said or not", each month less its own mean, on the rank of the next month's return. Penalty 1.0, never tuned: with thousands of rare words and a link as weak as is usual here (a rank correlation of about 0.03), a much smaller one would learn noise. Trained again before each ranking on the months already sold, at least 36.

## The look (once)
CANDIDATE and NOT SHOWN as in PREREG12.
Described, never judged: the best 20 only, each year, the 25 best and 25 worst words at the end.

## What follows
- CANDIDATE: run once, unchanged, on the rankings from 28 February 2025 to 30 November 2026, then counted forward from January 2027.
- NOT SHOWN: words of announcements with this model are closed on these years. No other penalty, window or list of words is tried on them.
- PREREG12 and this are two looks on the same months. Each at 95% means that one of the two comes out by luck in up to about 1 of 20 cases (an interval above 0 by luck is 1 of 40 for each). The months kept aside and the forward count are there for that.

## Before the look
`--check` prints counts, the share of stocks with words, the commonest words. Never a result. Written before PREREG12's result was known; nothing here is changed after it.

## Limits
- Only what companies tell the exchange. Not newspapers, brokers, rumours: their old texts are not free to use here.
- Attached PDF files are not read; for many announcements the text only says that a file is attached.
- What a reader understands from a sentence, single words do not carry ("no longer under investigation").

## Repaired before the look (25 Dec 2026, no return computed)
- The first `--collect` (Actions 51780737256) ended at Sunday 30 September 2012, asked for on its own: no announcements that day. Each quarter is now read in pieces of a week or a little more.
- Added to what is described, never judged: how well the score sorts all stocks of a month (rank correlation with what they did, months above 0, best tenth less worst tenth before cost). It shows whether a miss comes from the model or from the cost. The verdict does not change.
- Added with it, also only described: the held stocks among the 100 most traded and among the others, each against its own group before cost; and the three worst months of the average stock.
- The list of what is described is closed with this. Nothing is added after the look.
- The `--check` (Actions 51788498707) read 1.16 million announcements, April 2012 to January 2025; 98.6% and more of the month's stocks have words, about 100 to 143 different ones each.

## Result (25 Dec 2026, looked at once)
Actions 51813896274, main 67b5ea0. **NOT SHOWN.** After cost +0.19% a month against the average stock, interval -0.17% to +0.55%, 110 months. First half +0.41%, second half -0.02%.
Described: 17.2% a year against 13.9%; rank correlation 0.044 (above 0 in 66% of the months), best tenth less worst tenth 1.09% a month before cost; best 20 -0.03%. Best words: dividend, analysts, call, meet, institutional, investor. Worst: issue, resignation, officer, credit, rating, preferential.
Words of announcements with this model are closed on these years.

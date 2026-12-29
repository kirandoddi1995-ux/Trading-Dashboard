# PREREG32: four fund rules that were listed but not tested
Fixed 29 December 2026, before any result. Program `funds_lab.py` (`prereg32-v1`), second look `critic.py`. The owner asked to go through his twelve projects again, line by line; these four had been left out.

## Data
As PREREG31: daily bars of today's NIFTY 500 from Upstox, September 2011 to 28 February 2025; traded are the 100 most traded stocks of each month's end. Later months stay closed. The years were read by earlier tests with other rules; the level pays for that. Companies that failed since are missing, which flatters: a "no" is safe.

## Why Qlib once more
PREREG31 bought ten stocks anew each week: 83% changed, the order was worth 0.56% a month and the changes cost 1.44%. Qlib itself does not trade like that. Its `TopkDropoutStrategy` keeps a longer list and replaces only its worst names. That is a different rule and gets its own part of the error budget. The model and its 158 measures stay exactly as in PREREG31.

## The rules
Each purchase and sale of shares 0.20%, at the next open. A stock opening 4.5% or more away is not bought.

1. **Qlib, few changes.** Weekly. 20 held, at most 2 replaced: the best new ones are put beside the held ones, and what then stands among the last 2 goes (Qlib's own choice). A held stock that is no longer large goes first. What is held is left to run.
2. **101 formulas, few changes.** WorldQuant's "101 alphas" (arXiv 1601.00991) with the engine of Carm1ne6/quant-strategies (MIT, commit 0338f66), run in a step without keys. All that daily bars and an industry allow (they leave out those that need market value or finer groups); (high + low + close) / 3 stands for the volume-weighted price. Each formula's rank among the large stocks, high is good as the paper says, averaged with equal weight; a blank counts as the middle. Traded like rule 1. Not chosen among: one line, not 101.
3. **Low beta** (Frazzini, Pedersen). At each month's end the 20 lowest betas (spread of 252 sessions, togetherness of overlapping 3-session steps over up to 1,260, at least 750; 0.6 of it and 0.4 of 1; market: the average large stock). Bought only. Counted against beta times the average large stock and 6.5% interest a year on the rest: the question is whether calm stocks give more than their share of the market.
4. **Beside its industry** (Avellaneda, Lee). Each evening, for each large stock, 60 sessions of its steps against the average step of its industry in the NIFTY 500 (at least 5 stocks, itself among them); the sum of what is left as a movement that comes back; distance s from its usual place, that place counted from the mean of all stocks. Only when it comes back at a speed over 252/30 a year. Bought below -1.25 until above -0.5, sold short above +1.25 until below +0.75, the industry times beta against it. One hundredth of the money each. Futures: 0.10% a side and 0.10% a month, as PREREG28; the industry's side is counted as free, which flatters.

Rules 1 to 3 count against the average large stock over the same days, rule 4 is counted as it stands.

## Judged, once, all four together
Months January 2016 to January 2025 (109). **CANDIDATE** needs all of:
1. chance of luck at most **0.0012%** (0.05 / 2^12, the lab's twelfth part; 400,000 draws of `test_lab.chance_of_luck`);
2. above 0 to June 2020 and from July 2020;
3. the critic, above 0 in every variant: without the best 5% of the months; **without the stock that gave most** (new); bought one session later; rules 1 and 2: 10 or 30 held, 1 or 3 replaced; rule 3: 10 or 30 held, spread over 126 or 378 sessions; rule 4: 30 or 90 sessions, all four lines halved or raised by half.

**NOT SHOWN**: anything else, and closed on these years.

## Described only
Before cost, cost, share replaced, trades.

## Not tested here, and why
Trend on several markets, carry of currencies, All Weather: they need many markets at once; a handful of Indian ETFs with ten years cannot answer at this level. Shares alone against a trend line were tested in PREREG16. Variance premium: the lists of PREREG5 count it forward. Kelly and Almgren-Chriss say how much and how fast, not what.

## Before the look
`--check`, no result: the demands of PREREG31, at least 60 large stocks with a beta each month, at least 80 formulas that run on the last 420 sessions without a hole. Nothing is changed after it but a plain mistake of the program, and that is written here.

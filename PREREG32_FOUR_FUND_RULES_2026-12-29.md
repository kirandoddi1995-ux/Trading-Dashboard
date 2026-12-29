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

# The look, 29 December 2026 (run 52452180187 check, 52455991352 study)
The check: 109 months, at least 99 large stocks with a price, at least 94 with a beta, 86 formulas.

| % a month | Qlib, few changes | 101 formulas, few changes | Low beta | Beside its industry |
|---|---|---|---|---|
| after cost | -0.09 | +0.11 | -0.22 | -1.95, not trusted |
| before cost | +0.09 | +0.29 | -0.19 | -1.77, not trusted |
| cost | 0.18 | 0.18 | 0.03 | 0.17 |
| to June 2020 / from July 2020 | +0.02 / -0.19 | +0.35 / -0.12 | -0.05 / -0.39 | -0.03 / -3.83 |
| chance of luck | 98% | 63% | 99.6% | |

The first three: **NOT SHOWN**, closed on these years. Few changes did what they should: 10% changed each time and the cost fell from 1.44 to 0.18 a month. But the longer list also lost most of the gain, from 0.56 to 0.09. The formulas are ahead before 2020 and behind since.

## The fourth rule: a mistake of the program
With a third of the money in use the months swung by about 12%, which hedged shares cannot do. A reviewer (CodeRabbit, PR 368) found why: the program took a stock's step in its own level (1 at the start of the data) for a step in per cent. A share that had grown twentyfold counted twenty times too much, and the industry's average with it. The other three rules divide by the level and are not touched.

Corrected, and nothing else of the rule changed: the step is divided by the level. Besides, a step from opening price to opening price outside `reason_guesses.JUMP`, which the signals already leave out, now counts as nothing: one wrong opening price is a rise of 900% and the next day a fall of 90%, and a mean of days would keep 810%. `--check` counts such steps, among the large stocks apart, because a wrong price on the very day of a change could touch the first three rules too.

The fourth rule runs **once more, alone** (`--again`), at the same level of 0.0012%. That a first, wrong result was seen is no help to it: the rule and its figures stay as they were fixed.

## After the correction (check run 52463542335, second run of the fourth rule 52465143010)
The largest step from opening to opening price is 58%, so no opening price stands ten times off, and only 22 steps among the large stocks in nine years lie outside `reason_guesses.JUMP`. Whether each of these is a real move or a smaller error was not looked up; bars whose opening and closing price are both wrong are left out by the signals and not counted here. So few steps cannot turn the first three results, which miss the level by far (chance of luck 63% and more, 0.0012% asked), and those are taken as final. In the fourth rule the 22 steps count as nothing, as written above: even if all were 58% and on the same side they would be worth about 0.12% a month in the stocks themselves, too little for a candidate.

**Beside its industry: NOT SHOWN**, closed on these years. After cost -0.0004% a month (t -0.01), before cost +0.17, cost 0.17; +0.15 to June 2020, -0.15 since; chance of luck 50%. 7,909 trades, 35 stocks held on average. Critic: 30 sessions -0.19, 90 sessions 0.00, lines halved +0.01, raised by half +0.02, a day later -0.05, without its best stock -0.01, without the best months -0.08. Before cost it is ahead by just what trading it costs; whether that gain is more than luck was not judged.

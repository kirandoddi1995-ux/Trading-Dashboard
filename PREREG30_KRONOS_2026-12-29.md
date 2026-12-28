# PREREG30: does Kronos know which large stocks go up tomorrow?
Fixed 29 December 2026, before any result. Program: `kronos_lab.py` (`prereg30-v1`).

## Why
Kronos (shiyu-coder/Kronos, MIT; paper arXiv 2508.02739, AAAI 2026) is an AI model that was taught 12 billion candles of 45 exchanges, the NSE among them. Its paper reports a rank correlation of 0.054 with the coming returns of Indian stocks for the version used here. In the same table simple models reach 0.052, and no cost of buying is part of it. It is asked here as a trader would have to use it.

## Data
Daily bars from Upstox of today's NIFTY 500; on each evening the 100 most traded (`test_lab.groups`), with all of the last 256 sessions. Its teaching ended in **June 2024** (paper, appendix D), so the sessions asked are **1 July 2024 to 27 February 2025** (about 163). Later months stay closed. Companies that failed since are missing. A stock that does not open or close on the next session, or jumps as in a split, is left out of that session: it cannot be measured.

## The model as it is
Kronos-small and its tokenizer from Hugging Face, in the versions the check names; nothing is taught anew. Open, high, low, close, volume and amount of 256 sessions, one session ahead, warmth 0.6, top-p 0.90, mean of 10 samples: the authors' settings for returns (table 6). The forecast is the close of the next session over the last close.

## Judged, once
Each evening the 100 stocks are ranked by the forecast. The result of a session is the rank correlation with what they did **from the opening to the closing price**, which one could trade. **CANDIDATE** needs all of:
1. chance of luck of the mean at most **0.0049%** (0.05 / 2^10, the lab's tenth part; sessions drawn in blocks of 5, 10 and 21, the largest, 400,000 draws);
2. above 0 to October 2024 and from November 2024;
3. a higher mean than both simple rankings: what fell most yesterday, and what fell most in five sessions.
**NOT SHOWN**: anything else, and closed on these sessions. Under 150 sessions: no verdict.

## Described only
The rank correlation from close to close (as the paper measures); the ten first and the ten last against the average stock, how often they rose and fell, and after 0.20% cost a day.

## What follows
Candidate: the ten first and last of every evening, counted forward from then on with pretend money. Not shown: said in the app under what was tested. No real money in any case.

## Before the look
`--check`, no result: sessions, stocks, the largest difference between our quick way of asking (the long part of the work once for ten samples) and the authors' own program when both give their likeliest answer (under 0.01 points of %), and the time. The borrowed program runs in a step without any key.

---
# The look, 29 December 2026: NOT SHOWN
Run 52363310557, once, 168 sessions; the check before it (run 52361950602): 98 stocks at least, our quick way differs from the authors' program by 0.00001 points of %.

| | |
|---|---|
| **rank correlation, open to close** | **-0.0054** |
| chance of luck (asked: at most 0.0049%) | 67% |
| to October 2024 / from November 2024 | -0.0017 / -0.0092 |
| simple: what fell yesterday / in five sessions | +0.0113 / -0.0026 |
| described: close to close, as the paper measures | +0.0063 |
| ten first, against the average stock | -0.035%; rose 42.1% (all: 43.5%) |
| ten last, against the average stock | -0.051%; fell 56.5% (all: 56.2%) |
| ten first bought every day, after 0.20% | -0.46% a day |

Its first ten were 0.016 points a day better than its last ten, before any cost: far too little to trade, and nothing the ranking as a whole supports. The paper's 0.054 for India is not seen here: other stocks, other lengths of candles, and it does not say what it costs. Not to be asked again on these sessions, neither with other settings nor with the larger version.

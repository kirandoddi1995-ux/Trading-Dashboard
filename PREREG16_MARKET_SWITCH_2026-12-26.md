# PREREG16: out of stocks when the whole market is weak (v1, 26 Dec 2026, before any figure was computed)

## Why
Google's text (Kiran, 26 Dec 2026, 14:25): the lists always hold 50 stocks; money should go to cash when the market breaks down, because leaving out the worst months does more than a better choice of stocks. The second half of that sentence is hindsight: nobody knows the worst months beforehand. Whether a simple rule known beforehand helps is a fair question. It was never tested here. It says nothing about which stock to buy.

## Data
The library of Agarwalla, Jacob and Varma (IIM Ahmedabad), release 2026-09, monthly, dead companies included, October 1993 to September 2026: the whole market's return above the bank rate (MF), the bank rate (RF), and the return of small past winners (WS), the portfolio nearest to our two monthly lists. Dividends are in, costs are not. The files are not put into the repository.

## The rule (the usual one of the literature, one version only)
At the end of a month: the growth of the whole market (MF + RF) against the mean of its last 10 month-ends, this one included (about 200 sessions). Above it: the next month in stocks. Otherwise: the next month at the bank rate. The first ten months only fill the mean.
Used on two things: `market` (the whole market) and `small_winners` (WS, switched by the same reading of the whole market).
Cost of each change between stocks and cash: 0.25% of all the money for `market`, 0.50% for `small_winners`. No taxes. (WS's own monthly trading costs are the same with and without the switch, while in stocks, and are left out: its level is too good, the comparison leans a little against the switch.)

## Two questions, asked of each of the two
Halves: the months held are cut into two equal parts.
1. **PROTECTS**, all of these:
   - the deepest fall from a high (month-ends) is at least a quarter smaller than without the switch, in both halves;
   - it is also smaller, in both halves, than with the simple alternative: always the same part in stocks, that part being the switch's own average over all months (put right every month, no cost). Otherwise "hold less" does the same without any rule;
   - a year's growth is at most 1 point lower than without the switch, over all months.
2. **PAYS**: the monthly difference in log growth, with less without the switch, after cost. `ranked_lists.interval`, blocks 6, 12 and 24 months, 10,000 draws, seed 20261231 for `market` and 20270101 for `small_winners`, points 1.25% and 98.75% (two tries). The interval lies above 0 and both halves are above 0.

Described: share of months in stocks, number of changes, the five worst months without the switch and where the switch was then, growth a year and deepest fall by half.

## What follows
- PROTECTS for `small_winners`: at the looks of PREREG15 the same rule is described beside the lists (never the verdict, the lists do not change), and the app shows the reading of the market as a sentence about risk, with this result beside it.
- PROTECTS only for `market`: the sentence, for index funds only.
- Neither: no switch is built, and none is tried again on these years with another length, breadth, volatility index or half steps.
- PAYS changes nothing by itself: no real money on any signal before a forward count agrees.

## What was seen before
Not a clean slate. The rule is famous because it worked elsewhere in 2000 to 2003 and 2008; India fell with the world both times, so the first half will probably flatter it. The monthly figures of the files were on screen on 25 December; means of SMB, HML and WML by half were computed for 2016 to 2025, never a market timing rule.

## Limits
Month-ends hide falls inside a month. The step from the reading to the first open is not counted. One country, a handful of great falls: "deepest fall" rests on two or three events in each half.

## v1.1, 26 December 2026, before any result
The first run broke off without a figure: October 1993, the first month of the library, has no market return. The months begin in November 1993. All others are complete for the three rows used. Nothing else changes.

## Result, 26 December 2026, 14:29 IST (one look, rules saved before it in commits c8eb37c and 8cdeb45)
385 months held, September 1994 to September 2026; second half from September 2010. In stocks 66% of the months, 50 changes.

| | whole market | small past winners |
|---|---|---|
| PROTECTS | **no** | **no** |
| PAYS | **no** | **no** |
| Deepest fall, first half: always / switch / always 66% | 62% / 31% / 44% | 80% / 51% / 60% |
| Deepest fall, second half | 27% / 21% / 16% | 51% / 42% / 33% |
| Growth a year, first half: always / switch / always 66% | 10.4% / 18.8% / 10.4% | 11.2% / 24.8% / 11.8% |
| Growth a year, second half | 12.0% / 10.4% / 10.5% | 22.8% / 20.7% / 17.9% |
| Gain a month (log), interval | +0.25%, -0.24% to +0.82% | +0.41%, -0.34% to +1.28% |

Reading: it worked very well around 2000 to 2003 and 2008, as everywhere. Since September 2010 it cost growth and made the falls only a fifth smaller, less than simply holding two thirds all the time. Of the five worst months of the whole market it was out in three (October 2008, March 2001, March 2020) and in for two (April 2000, January 2008).
What follows, as fixed: no switch is built, and none is tried again on these years with another length, breadth or volatility index. The plain means against deep falls is to put less money into stocks.

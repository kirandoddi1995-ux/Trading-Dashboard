# PREREG42 and 43, and the count of missing companies

Rules saved in the project at 23:13 IST on 1 January 2027, before any result. Seen before: how far prices reach, fees and tax rules, and the published results named below. Nothing after 28 February 2025 is read.

## A. Count: which companies were missing from the chart tests? (a description, no verdict)
Fault found in the design: PREREG31, 32, 34, 35 and 37 took the members of TODAY's NIFTY 500 (list of 5 December 2026) and read their prices back to 2012. So they saw companies that later grew into the index, and none that left.
Measured on the exchange's own old daily files (September 2011 to February 2025, every company of each day, kept for PREREG12): for each month January 2016 to January 2025 the 500 most traded stocks of that day; how many are on the list the tests used, how many are off it but still traded at the end, how many had stopped trading. Growth a year of the average stock with all 500 and with only those the tests could see.
Then, described only and never a new chance to pass: seven chart rules that need closing prices only (RSI below 35 above the 200-day mean, RSI falling below 40, RSI above 75, weekly and daily RSI, averages in order, new one-year high on closes, averages 20/50), once with the stocks the tests saw, once with all. A stock that stops trading is taken out at its last price. Their verdicts stay NOT SHOWN whatever comes out.

## B. PREREG42: what is left of "buy the strongest stocks" with Rs 50,000?
A question of cost, not a new search: one-year strength was already seen to lead in 2016 to 2025 (+0.73% a month, PREREG12, described), and Thakker (December 2026) shows 24.4% a year against 12.3% before slippage and tax. So a good result proves nothing about the future; a bad one is the answer.
- **Stocks**: the 500 most traded of each review day (`month_model.members`), vanished companies included.
- **Review**: last session of each month, from the first possible month to January 2025. Ranked by the change of price over the last 252 sessions, newest month not left out (Thakker's rule). Orders at the next session's opening price.
- **Money**: Rs 50,000 once, 20 places. What is no longer among the best 20 is sold whole. The freed money and the rest are split evenly over the empty places; whole shares only; a stock whose single share costs more than a place's money is passed over and the next in rank is taken. What is kept is left alone. The rest stays as cash without interest.
- **Fees, today's for all years**: taxes, stamp, exchange, SEBI, GST; slippage 0.25% a side; (1) Upstox: Rs 20 + GST an order both ways (never more than 2.5% of it), Rs 20 + GST for each stock sold; (2) a broker without delivery brokerage: Rs 15.34 for each stock sold.
- **Income tax, today's law**: 20.8% on the year's net gains of shares held up to 12 months, losses first set off and carried forward; 13% on gains above Rs 1.25 lakh of longer ones. Paid after each end of March out of the money.
- A stock that stops trading is sold at the next review at its last price; a second count takes it as lost whole.
- **Beside it**: Rs 50,000 once in NIFTYBEES on the same first day, same fees, tax at the end.
- **SURVIVES** (for each of the two brokers) needs all: money at the end after fees and tax above NIFTYBEES after fees and tax; the same in both halves (each begun new with Rs 50,000, second half from July 2018); the same with slippage doubled; the same with the review moved by 5, 10 and 15 sessions; the same with stopped stocks lost whole. Otherwise **DOES NOT SURVIVE**.
- Described only: 5 and 10 places; Rs 5 lakh and Rs 50 lakh; fees and tax; deepest fall; stocks kept until they leave the best 40.
- Uses none of the tests with an own budget: it can only take away.

Made exact while building, before any result: "the best 20" are the best 20 of those one share of which fits into a twentieth of the whole money that day (a stock already held always fits); what was sold today is not bought again today; a stock without a trade on the order day waits; dividends count as if kept in the stock; a move from series EQ to BE looks like a stop here; when the tax is larger than the cash, the weakest stocks kept are sold for it; "only those the tests could see" are the 500 most traded of today's list, as the tests chose them; growth is counted for 108 months, because the month after the review of January 2025 ends in March.

## Change to PREREG42 and to the count of missing companies (2 January 2027, 00:22 IST), written before any result of a rule

**Why:** GitHub has emptied its store of the exchange's old daily files (last used 27 December), and no copy of the years 2011 to March 2025 lies in Drive. Reading them again means about 6,900 downloads from NSE, which has not answered the request for permission. Not done.

**Instead:**
- **Who was in the NIFTY 500 on each day**: the open history github.com/aditya-jha/nse-historical-membership (data CC0), fixed state 8f763c6e; its list agrees with NSE's own in 20 of 21 checks since 2014 (none between March 2015 and October 2018). This is also nearer to Thakker's rule, which uses the NIFTY 500 of each date.
- **Prices**: Upstox, daily, adjusted for splits and bonuses. Companies that fell out of the index and still trade are there. Companies that are gone are refused.
- **First review**: end of January 2014. The second half still begins with July 2018.
- **Dividends** are not in these prices, but are in the fund beside it: every stock held gets 1.2% a year, spread evenly.
- Share codes: the newest code per symbol in our own database.
- A move of more than 35% up or 26% down in one day counts as the average stock's move (a demerger or a fault cannot be told from a real crash). Real crashes of that size are softened by this, again in the rule's favour.

**What this does to the answer (said before it is known):** companies that vanished cannot be bought by the rule; old prices are lowered by later splits, so a dear share looks affordable; 1.2% is rather much for such stocks. All four make the rule look better than it was. So **DOES NOT SURVIVE is a firm answer; SURVIVES would only mean "not refuted"**.

**Count (already taken, from the list alone, no price):** today's NIFTY 500 list, which the chart tests used, held only 256 of the 500 members of 2016 on average, 288 of 2018, 329 of 2021, 398 of 2024. Of 868 companies that were ever a member from 2016 to January 2025, 444 are not on today's list: 349 still trade, 95 have stopped or carry another symbol.

"Only those the tests could see" stays as written; "all" now means every member that has prices. Everything else stays: money, places, fees, tax, slippage, the seven questions.

## C. PREREG43: a fixed mix of shares, gold and a safe part
- **Prices**: NIFTYBEES and GOLDBEES (Upstox, daily, 19 March 2007 to 28 February 2025). The bank rate (91-day bills, monthly, library of IIM Ahmedabad release 2026-09) stands for the safe part, like a liquid fund. Described from July 2016: the long government bond fund LTGILTBEES in its place.
- **Mixes, both from others**: M1 = 70% shares, 15% gold, 15% safe (FundsIndia); M2 = 48% shares, 20% gold, 32% safe (TipSheet). Put right once a year at the first session's close of a month; every one of the twelve months is tried, the middle one counts.
- **Cost**: 0.15% of what is bought or sold, no tax in the verdict, tax described.
- **Alternative without gold**: the same share of NIFTYBEES, the rest safe.
- **PROTECTS** (each mix), all of: deepest fall on closing prices at least a quarter smaller than NIFTYBEES alone in both halves (second from 1 March 2016); growth a year at most 1 point lower over all years; deepest fall smaller than with the alternative without gold in both halves.
- **PAYS**: growth higher than NIFTYBEES alone, and the lowest 1% point of the monthly difference (`ranked_lists.interval`, blocks 6, 12, 24, 10,000 draws, seed 20270102) above 0, both halves above 0.
- Known before: gold did very well in these years; TipSheet and FundsIndia publish good results for such mixes on overlapping years. Third use of the five tests with an own budget (1%).

Change saved at 23:15 IST, before any result: Upstox has no gold fund at all from January 2011 to December 2014 (nine codes tried). Filled with the world gold price in dollars (2012 to 2014 daily, Alpha Vantage; 2011 monthly means of the World Bank, CC BY 4.0, by way of github.com/datasets/gold-prices, joined by straight lines) times the rupee rate (FRED, DEXINUS), fitted to the fund at both ends. In 2015 to 2025 that line and the fund move together month by month (correlation 0.90). Limit: the higher import duties of 2012 and 2013 fall on the wrong days.

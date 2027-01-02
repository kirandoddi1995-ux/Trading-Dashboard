"""What was tested, on what, and how it ended: the one place that answers "does anything here work?". Written by hand after each look; the rules and results are the PREREG and RESULT files.

A row is added when its verdict is in, never before; no figure here is read by any score, list or gate."""
from __future__ import annotations

import statistics

import pandas as pd

UPDATED = "2 January 2027"
ANSWER = "Two forecasts have passed their tests: how FAR a stock moves, and how often a price is TOUCHED within a week. No idea that says WHICH WAY has passed. Use the app to study and to protect your money; do not put real money behind a list or signal."
TESTED = (
    ("How far a stock moves in a day, a week and a month: a range that should hold 8 times in 10", "500 stocks a day, 2016 to February 2025, 1.1 million cases each", "Yes. It held 80% of the time, for calm and for wild stocks. It does not say up or down, and in a crash it is wrong half of the time. On each company's page."),
    ("How often a price is touched within one week, for a stop or a target", "300 to 430 stocks a day, 2016 to February 2025, 821,000 cases", "Yes. When it said 30 in 100, it happened 29 times; the largest gap in any group was 3.3 points (up to 6 in single years), for calm and for wild stocks, and it beat two simple ways. It does not say which way, and in March 2020 falls came far more often. The same for the next session (one group 4.4 points off, 4 were allowed) and for a month (three years too far off) did not pass and is not shown."),
    ("Option prices mixed into that range, to make it better", "163 stocks with options a day, 2016 to 2024, 364,000 cases each", "No, not by enough. Better by 0.91% for a day, 0.997% for a week and 0.25% for a month; at least 1% was asked. The range stays as it is."),
    ("7,392 tests at once and two AI models: the ten stocks that go up or down next", "searched in 2013 to 2018, judged in 2019 to January 2025", "No. Costs ate almost all of them. The best trace: ten large stocks an AI model expected to fall during the next day did fall in 59.5% of cases; an ordinary large stock fell in 54.5%. After costs little was left, and luck can still explain it (9 in 100; at most 2.5 was asked)."),
    ("Those ten weak stocks again, sold at 09:20 at a real price and bought back at 15:15", "7,457 cases, January 2022 to January 2025", "No money in it. They did fall more often than ordinary large stocks (58.3% against 53.3% of cases), and before costs that was worth 3.9% a month. Trading them every day cost more than that: -0.2% a month was left."),
    ("Stocks whose profit surprised upwards, held month by month", "500 stocks, 110 months, 2016 to February 2025", "Not shown, by a hair. It led by 0.33% a month after costs, but luck can just explain it, and since 2022 nothing is left of it."),
    ("Stocks whose own promoters bought them in the market in the last half year", "500 stocks, 110 months, 2016 to February 2025", "Not shown, but the steadiest trace so far. They led by 0.37% a month after costs, the same in both halves and above 0 in 8 of 9 years. Luck is not ruled out as strictly as was asked, and fewer than half of the stocks (48%) beat the average: a few big winners made the lead."),
    ("Stocks whose own promoters sold them in the market in the last half year", "the same 110 months", "No. They did as well as the average stock: a promoter's sale is no warning by itself."),
    ("Waiting with a purchase until 15:15 instead of buying at 09:20 of the same day", "the 100 most traded stocks, 760 days, January 2022 to January 2025", "Not shown. The price was lower by 0.06% on average, but luck can explain that: in 2023 there was nothing, and on 53 of 100 days the average stock was dearer later. Buy at the hour that suits you."),
    ("The Turtle rules, the most famous way to follow a trend: buy a new 20-day or 55-day high, add while it rises, leave at a new low", "the 100 most traded stocks, 109 months, 2016 to January 2025, 8,743 trades", "No. Only 1 trade in 5 ended with a gain, and together they made less than the average large stock over the same days, even before costs, in 2016 to 2020 and after. Other day counts and buying a day later did not help."),
    ("Microsoft Qlib's 158 price measures with a learning model: the ten best large stocks each week", "taught each year on about 500 stocks, 477 weeks, 2016 to January 2025", "No money in it. Its order was a little better than chance (rank correlation 0.04; 1 would be perfect), worth 0.6% a month before costs. But 8 of the 10 change each week, that costs 1.4% a month, and 0.9% a month was lost."),
    ("The same Qlib model, but only 2 of 20 stocks changed each week, as Qlib itself trades", "the 100 most traded stocks, 109 months, 2016 to January 2025", "No. The costs fell from 1.4% to 0.2% a month, but the gain before costs fell too, from 0.6% to 0.1%. It ended 0.1% a month behind the average large stock."),
    ("WorldQuant's '101 alphas': 86 published price formulas together, 20 stocks held, 2 changed each week", "the same stocks and months", "No. 0.1% a month ahead after costs, which luck explains in 63 of 100 cases. Ahead until 2020, behind since."),
    ("Calm stocks (low beta): do they give more than their share of the market?", "the 20 calmest large stocks of each month, the same months", "No. 0.2% a month less than their share. They do move less, so they can still make a portfolio quieter."),
    ("A stock that has moved away from its industry comes back (Avellaneda and Lee), bought and sold short", "the same months, 7,909 trades", "No. It made 0.17% a month before costs, and the costs were just as high: nothing was left."),
    ("Kronos, an AI model that was taught 12 billion candles, NSE among them: which large stocks rise tomorrow?", "the 100 most traded stocks, 168 days after its teaching ended, July 2024 to February 2025", "No. Its ranking had nothing to do with what came (rank correlation -0.005; 1 would be perfect). Its ten best rose in 42 of 100 cases, the average stock in 44."),
    ("Picture '9, 15 EMA + liquidity sweep': two equal lows, a dip under them, the averages cross, target four times the risk", "99 F&O stocks on five-minute candles, January 2022 to January 2025, 8,605 trades", "No. After costs a trade lost 0.19%. Buying or selling by coin toss at the same moments did as well."),
    ("9 EMA with price action, 90 ways: touch, hammer or engulfing at the line, cross, break and return, on 3, 5, 15, 60 minute and daily candles", "214 F&O stocks, January 2022 to January 2025, 8.8 million trades", "No, none of the 90. Within the day not one made even 0.04% a trade before costs, and all lost 0.16% to 0.21% after them. On daily candles all were 0.2% to 0.6% a trade behind the average stock."),
    ("Picture 'trend on 4 hours, structure on 1 hour, entry on 15 minutes' with order blocks and fair value gaps", "210 F&O stocks, 37 months from January 2022, 2,869 trades (first 99 stocks: too few trades to judge)", "Not shown. The average trade lost 0.24% after costs. Before costs it lost too (0.04%), so the pattern itself did not say where the price goes; a side drawn by lot did no worse."),
    ("The 'best trading times' of the day", "the same stocks, 72,149 stock days; a description", "Right about speed: the first half hour moves 0.8%, an hour around noon 0.4%, and a sixth of the volume comes in the last half hour. Wrong about direction: at no time of the day does a move go on more often than about half of the time."),
    ("Moving averages cross (20 and 50 days): buy when the short one rises above the long one", "500 stocks, 109 months, 2016 to January 2025, 6,656 trades", "No. It made money (21% a year), but simply holding the average of the same stocks made more (25%). It was 0.2% a month behind after costs, with every other setting too."),
    ("Supertrend (10, 3): buy when it turns up, sell when it turns down", "the same stocks and months, 8,817 trades", "No. 0.5% a month behind the average stock after costs, and behind before costs as well."),
    ("ADX (14): buy when buyers take the lead in a strong trend", "the same stocks and months, 5,255 trades", "No. The weakest of the four: 1.4% a month behind the average stock. Only 31 trades in 100 ended with a gain."),
    ("Engulfing candle on daily bars, above the 200-day average, held 20 days", "the same stocks and months, 10,565 trades", "No. 53 trades in 100 ended with a gain, as stocks rose in those years, but it was 0.4% a month behind the average stock after costs."),
    ("Averages in order: price above the 20-, 50-, 150- and 200-day averages, each above the next", "500 stocks, 109 months, 2016 to January 2025, 6,564 trades, held 20 days", "Not shown. The best of eleven scans: 0.23% a month ahead of the average stock after costs. Luck explains that in 75 of 100 cases, and without its few best months nothing is left."),
    ("20-week high on heavy volume", "the same, 4,182 trades", "No. 0.02% a month ahead of the average stock after costs, which is nothing."),
    ("New one-year high", "the same, 5,768 trades", "No. 0.3% a month behind the average stock after costs, before and after 2020."),
    ("RSI above 75, very strong stocks", "the same, 4,832 trades", "No. 0.15% a month behind the average stock after costs."),
    ("Weekly RSI above 60 while the daily RSI rises through 60", "the same, 9,068 trades", "No. 0.06% a month behind the average stock after costs."),
    ("RSI below 35 in a stock above its 200-day average: buy the dip", "the same, 3,018 trades", "No. 0.3% a month behind the average stock, and nothing before costs either. Companies that never came back are missing in the data, so the truth is rather worse."),
    ("RSI falls below 40 under the 50-day average: a warning that it falls further", "the same, 12,589 cases", "Not shown. Such stocks did 0.3% a month worse than the average one, too little to pay the costs of using it."),
    ("Gap up of more than 2% that held until the close", "the same months, 6,121 trades, held 5 days", "No. The worst to hold: 1.1% a month behind the average stock."),
    ("Narrow CPR (central pivot range): the next day goes with the trend", "the same months, 47,782 day trades, up in a rise and down in a fall", "No. Both ways lost about 2% a month after costs."),
    ("Narrow CPR: the next day moves more than usual", "the same stocks and months, 77,795 days", "No, rather the reverse: the next day moved 3.5% less than a usual day of the stock."),
    ("Pair trading: two stocks that move alike; when the gap between them is unusually wide, buy the cheap one and sell the dear one", "the 100 most traded stocks, 142 months, April 2013 to January 2025, 8,232 trades", "No. Before costs it made 0.07% a month, after costs it lost 0.05%. 58 trades in 100 ended with a gain, but the pairs that never came back lost more than the others made. It did beat pairs drawn by chance, so there is something in it, only less than it costs."),
    ("Shares gain overnight and lose a little during the day", "NIFTY 500 stocks, 2018 to 2026, from the opening auction to the close", "Yes, as a description and no signal: every year the average stock lost 0.09% to 0.26% a day during the hours and gained overnight. Charges are larger than that, and at prices anybody can get after the open it was not shown (the line above)."),
    ("Thirteen day-trading models: breakouts, VWAP, gaps, candles", "every F&O stock, 2024 and 2025", "No. Every one lost after costs, like the coin toss."),
    ("A cross of VWAP or of the first 15 minutes, also on heavy volume", "306,915 crosses, 2024 and 2025", "No. About 0.24% lost a trade after costs; heavy volume did not help."),
    ("A gap without news comes back the same day", "2022 and 2023", "No. A day's average was -0.14% after costs. The search for day-trading signals ended here."),
    ("Six reasons for a move: strong sector, big news, big buyers and others", "217 stocks for five sessions, 2019 to 2023", "Not shown. Right about half of the time, which is luck."),
    ("Holding a month after strong or weak results", "2016 to February 2025", "No. A day's average was -0.09% after costs."),
    ("Swing set-up: a stock that calms down, then breaks out", "4,563 entries in 3,000 days", "No. The typical entry ended 1.6% behind the market after costs."),
    ("A model that learns from 13 monthly signals", "500 stocks, 110 months, 2016 to February 2025", "Not shown. It led by 0.43% a month after costs, but luck can explain that, and in the later years the lead was gone."),
    ("Leaving stocks for cash while the whole market is below its ten-month average", "the whole Indian market, 385 months, 1994 to 2026", "Not shown. It halved the great falls around 2001 and 2008, but since 2010 it cost growth and protected less than simply keeping a third of the money in the bank."),
    ("The words of company announcements", "the same 110 months", "Not shown. It led by 0.19% a month, which luck can explain."),
    ("The careful model on past years: a confirmed break of the first 15 minutes with six guards against large losses", "213 F&O stocks, January 2022 to December 2023, 2,578 trades", "No. A trade made 0.03% before costs of 0.20%, and the pretend account lost 93% in two years. The guards halved the largest single loss, but they cannot turn a losing idea into a gain. With half the cost it still lost 40%."),
    ("Picture 'pull back in a strong rise': the averages rise, the price dips to the 20-day one and turns up", "500 stocks, 109 months, 2016 to January 2025, 5,515 trades", "No. 0.2% a month behind the average stock after costs."),
    ("Pictures with crossing averages: 9 over 21 with RSI, 20 over 50 on heavy volume, three averages in order, 'five indicators say yes'", "the same stocks and months, 41,829 trades", "No, none of the four: 0.05% to 0.5% a month behind the average stock after costs. 6 trades in 10 ended with a loss."),
    ("Pictures with chart patterns: triangle, break of structure, and the rising wedge as a warning", "the same, 37,968 trades", "No, none of the three: 0.4% to 0.5% a month behind after costs. After a broken wedge shares did as well as others, so it is no warning."),
    ("Pictures with 'smart money' zones: liquidity sweep, fair value gap, demand zone", "the same, 13,678 trades", "No, none of the three: 0.4% to 0.7% a month behind the average stock after costs, and behind before costs too."),
    ("Pictures with levels: Fibonacci 50 to 61.8%, the busiest price of the volume profile, a volume-weighted band", "the same, 6,935 trades", "No, none of the three: 0.3% to 0.6% a month behind the average stock after costs, and behind before costs too."),
    ("Buy the 20 strongest stocks of the past year with Rs 50,000, look again every month; whole shares, every fee, income tax paid", "the NIFTY 500 members of each date, February 2014 to February 2025; since 2016 about 7 of 100 members have no prices any more, 16 of 100 in 2016 itself", "Not refuted, which is no proof. It grew 19% a year at Upstox's fees and 24% at a broker without delivery brokerage, the NIFTY fund 13% (all three after fees and tax), and it led in both halves and on four different review days. But it once fell by 59% (the fund by 36%), fees ate about 5% a year at Upstox, it was known beforehand that these years were good for it, and companies that vanished are missing: one more total loss a year would eat the whole lead at Upstox's fees. Only new months can prove it: a related momentum list is counted from January 2027."),
    ("A fixed mix put right once a year: 70% shares, 15% gold, 15% safe; or 48%, 20%, 32%", "funds on NIFTY and gold, bank rate for the safe part, March 2007 to February 2025; gold of 2011 to 2014 from world prices", "As a way to fall less, yes, but gold was not the reason. The second mix grew 10.7% a year against 11.2% for shares alone and fell by 31% instead of 60%. The same shares with only the safe part fell just as little (30%) and grew 9.4%: gold added growth, not protection in the great falls. So it failed the rule set beforehand. More money than with shares alone: not shown."),
    ("Which companies did the chart tests on this page not see?", "the list of NIFTY 500 members on each date; seven chart rules counted again with all members that have prices", "Many: they used today's list, which held only 256 of the 500 members of 2016 and 396 of 2024. The average stock made 17% a year with the others included, not the 25% given in those rows. None of the seven rules turned from No to Yes: the verdicts stay, their yearly figures are too high."),
    ("Buy the whole NIFTY (its fund) when it dips in a rising market: two-day RSI under 10, three falls in a row, or a close near the day's low", "January 2002 to February 2025, 524 trades", "No. A trade lost 0.05% after costs. Random days of the same rise did better in 88 of 100 tries. It won 58 trades in 100, but the losses were larger. In the USA the same rule earned about 0.25% a trade."),
)

def finds(looks: int, strict: float, unit: str) -> str:
    """What a test of `looks` results can find, 4 times in 5, when luck may fool it in `strict` of all cases on that side: the share of results an idea must win, with gains as large as losses."""
    bell = statistics.NormalDist()
    size = (bell.inv_cdf(1 - strict) + bell.inv_cdf(0.8)) / looks ** 0.5          # the average over the swing
    return f"an idea that wins on about {50 + 50 * size / (1 + size * size) ** 0.5:.0f} of 100 {unit}"


COUNTING = (          # the idea, when it is judged, and how large an effect must be for the test to see it
    ("A stock that the closing auction pushed down by 1.5% or more: does it come back at the next open?", "every night from 31 December 2026; after 40 nights with such a stock, at the latest on 30 June 2027", finds(40, 0.01, "nights")),
    ("Ten large stocks that may fall in the next session, on the start page: do they fall more often than other large ones?", "every trading day from 28 December 2026; one look between 26 and 30 June 2027", "a difference of about 5 points (say 58 against 53 falls in 100); that is what it was on old years, so even a true one may be missed"),
    ("The scanner's stocks, held 15 sessions", "first look taken on 2 January 2027, a description: over 20 days they did as well as NIFTY (-0.06% a trade after costs, 45 of 100 better than NIFTY). First verdict after 60 days, about the end of February", "a lead of about 1.1% a trade after 60 days, 0.5% after 250"),
    ("The swing and futures lists of every evening", "after 125 list days, and once more after 250", finds(125, 0.005, "days") + "; rather more, because neighbouring days hold the same stocks"),
    ("The ten o'clock list", "a first look after 125 list days that judges nothing; the verdict after 250", finds(250, 0.005, "days")),
    ("The day-trading models and the reasons, on new days", "from 28 December 2026, 125 sessions", finds(125, 0.005, "days")),
    ("The same models trading with pretend money while the market is open, and one account that changes its own weights", "every trading day from 29 December 2026; after 120 days, at the latest on 30 June 2027", finds(120, 0.000195, "days")),
    ("The careful model: a confirmed break with six guards against large losses, with pretend money", "every trading day from 5 January 2027; one look on 30 June 2027", finds(25, 0.05 / 2 ** 19, "weeks") + ": hardly anything in the world is that steady, so a pass is not to be expected"),
    ("What the order book says at 09:20", "every trading day from 29 December 2026; after 120 days, at the latest on 30 June 2027", finds(120, 0.00039, "days")),
    ("Two monthly lists of 50 stocks", "first list on 31 December 2026; the verdict after 48 months", "a lead of about 1.3% a month for the first, 0.8% for the second"),
    ("The momentum list, beside the Nifty 200", "monthly from January 2027, 36 months", "nothing by itself: it is described, without a verdict"),
    ("The ranges on new days", "every trading morning from 28 December 2026; the share that was right stands on each company's page", "small faults too: about 500 stocks are counted each morning"),
    ("An AI that reads the companies' filings every morning", "after 100 mornings from January 2027, at the latest on 30 June 2027", finds(100, 0.005, "mornings")),
)
# look_back.py on main (rules in DESCRIPTIONS_BREAKOUTS_AND_STARTS_2027-01-02.md): of all starting months, how many of 100 gave back less than was put in after 3, 6, 12 and 36 months, and the worst year
STARTS: tuple[tuple[str | float, ...], ...] = (
    ("The 20 strongest stocks with Rs 50,000, Upstox's fees, 2014 to 2025", 42, 46, 36, 19, "-41%"),
    ("The same at a broker without delivery brokerage", 32, 35, 31, 4, "-31%"),
    ("NIFTY fund with Rs 50,000, the same months", 35, 28, 21, 1, "-26%"),
    ("NIFTY fund, 2007 to 2025", 36, 32, 21, 2, "-55%"),
    ("The mix 48% shares, 20% gold, 32% safe, 2007 to 2025", 26, 18, 7, 0, "-19%"),
    ("The same shares, the rest safe, no gold, 2007 to 2025", 30, 20, 10, 0, "-22%"),
)


def show(st) -> None:
    """The answer, then both tables, as plain tables whose lines wrap: a wide grid cut the verdict off at the right edge."""
    st.subheader("What is proven")
    st.warning(ANSWER)
    st.write("**Tested on the past, with rules fixed beforehand**")
    st.table(pd.DataFrame(TESTED, columns=["idea", "tested on", "did it work?"])[["idea", "did it work?", "tested on"]].set_index("idea"))
    st.write("**If you had begun in another month**: of 100 starting months, how many had given back less than was put in")
    st.table(pd.DataFrame(STARTS, columns=["what was held", "after 3 months", "6 months", "12 months", "3 years", "worst 12 months"]).set_index("what was held"))
    st.caption("A description of the same old years, no test. Starts a month apart share almost all of their days, so 100 of them are not 100 proofs. The first three lines are after fees and tax, those over 2007 to 2025 before tax. Companies that vanished are missing in the prices, so the strongest stocks look better than they were. "
               "Begun in any month and held 3 years, they ended behind the fund in 48 of 100 cases at Upstox, in 31 of 100 without delivery brokerage.")
    st.write("**Being counted on new days**")
    st.table(pd.DataFrame(COUNTING, columns=["idea", "when it is judged", "what it can find"]).set_index("idea"))
    st.caption("'What it can find': an effect of that size is found 4 times in 5; a smaller one is missed more often. The shares hold when gains are as large as losses. So 'not shown' at the end will mean 'not large', never 'nothing there'.")
    st.caption(f"As of {UPDATED}. An idea is judged only on the days fixed beforehand, after costs, and is not changed and tried again on the same years: that would only find luck. Figures are before income tax unless the row says otherwise; the tax takes about a fifth (20.8%) of a gain on shares held up to 12 months; for same day, futures and options it is one's own slab.")

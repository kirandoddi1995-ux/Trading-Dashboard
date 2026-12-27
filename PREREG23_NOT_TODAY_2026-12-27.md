# PREREG23: "not today": do the ten large stocks the frozen trees expect to be weakest really fall more often? (v1, 27 Dec 2026, before the first list)

Counted on new days only. Program: `weak_live.py`, the frozen model: `weak_trees.json`.

## Why, and what this is not
PREREG20's best trace and PREREG21: ten of the 100 most traded stocks, chosen in the evening by decision trees, fell from 09:20 to 15:15 of the next day in 58.3% of cases (January 2022 to January 2025); an ordinary large stock in 53.3%. As a trade it is closed: the costs of ten sales and purchases a day ate all of it.
**The question here is another one, asked after that result was known:** not "does it pay to sell them?" but "is it true that they fall more often?" It is a question about how often, not about money: whether waiting with a purchase pays is not measured here and is not claimed. Because the question was changed after a look, no old year can answer it. Only days that do not exist yet can, and only they are counted.
It uses the 1.25% of batch 2 of the test lab, which was kept for exactly this count.

## The model, frozen
- PREREG20's decision trees, with its own settings, signals and stocks (`test_lab._tree_model`, `signals`, `groups`, `scenarios`).
- Learnt once, from all evenings from January 2013 on whose next session lies before 1 February 2025. Those years are open. Nothing from February 2025 on is learnt from, and no hit rate of these months is worked out.
- Kept as plain numbers in the repository (`weak_trees.json`, 200 trees, 1,421,711 cases, sha256 e9de95730654636a2350f38e5d610513422d28a1228a854a5ee689c7ab2f9489). It is never learnt again during the count.
- Compared on 27 December 2026: on the last five evenings of 2024 the ten from a year and a half of files are the same as from all files, 10 of 10 each time.

## Every evening
- The exchange's own files of the last year and a half: prices, delivery; the F&O files of the last eight sessions for the three option signals. All as in PREREG20. (Prices and option files of recent weeks are read as input; outcomes of the closed months are not looked at.)
- The 500 stocks of the last month's end; of them the 100 most traded ("large"). The ten large stocks with the lowest score. On a month's last session that evening's ranking counts, as in PREREG20.
- Stored once with all 100 names, before 09:00 of the next weekday, never changed. No list when: a file of the day is missing, the delivery file does not cover half of the 500, under 50 of the 100 have an option figure, or it is too late. Such an evening is not made up for.

## Judged, once
- Lists stored for sessions up to 25 June 2027. The look: from 26 to 30 June 2027, once.
- For each session: a stock fell when the opening price of its 15:15 bar lies below that of its 09:20 bar (Upstox one-minute bars). x = share of the ten that fell less share of the other 90 that fell, in points. A session counts when at least 8 of the ten and 70 of the others have both bars.
- Fewer than 90 sessions: no verdict, nothing is claimed.
- **PASSED** when the lowest 1.25% point of the mean of x lies above 0 (circular block bootstrap, blocks of 5, 10 and 20 sessions, the worst of the three, 10,000 draws, seed 20270626). Otherwise **NOT SHOWN**.
- Described only: both shares, the mean move of the ten and of the others, months.
- What it can find (worked out before the first list from the swing of x alone, 765 sessions of January 2022 to January 2025, opening to closing price; its mean was not looked at): x swings by 18.8 points from session to session, without memory. About 115 sessions then find a true difference of 5 points three times in four, one of 3 points three times in ten. NOT SHOWN will therefore not mean "proven wrong".

## What follows
- PASSED: the app says so, with the numbers. It says how often such stocks fall between 09:20 and 15:15, nothing more: not that waiting pays, and no trade. PREREG21 is not reopened.
- NOT SHOWN or no verdict: the list leaves the app; the idea is closed.
- Until the look nobody works out any average or hit rate of the lists, here or in the app.

## What the app says until then
"Large stocks that may be weak today: UNPROVEN, being counted. In old data such stocks fell 58 times in 100, ordinary large ones 53. Four of ten will not fall. How often, not how much: whether waiting pays was not tested, and selling them short did not pay."

## Limits
- Frozen trees get older; a market that changed makes the edge smaller, not larger.
- Stocks under special news can be on the list or miss it: the model reads prices, not news.

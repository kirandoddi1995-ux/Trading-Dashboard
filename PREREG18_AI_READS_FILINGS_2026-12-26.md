# PREREG18: an AI reads the company filings and says up or down (v1, 26 Dec 2026, before any guess was made)

## Why
Kiran, 26 Dec 2026: the app should read and judge like an AI expert. PREREG13 counted words and was not shown. A language model understands the text. For the USA a published study (Lopez-Lira and Tang, 2023 to 2025) found that a large model knows the first jump after a headline very well, which cannot be traded, and that a smaller drift follows, mostly in small stocks and after bad news, shrinking as more people use such models. Whether anything is left in India at the first open is not known.

An AI of today has read about the past. Asking it about old filings would prove nothing. So this can only be counted forward.

## What it reads
Every session, between 06:00 and 09:00 IST: the announcements on NSE's list by companies of the NIFTY 500, told between 15:30 of the last session and now. Routine kinds (`ROUTINE` in `ai_news.py`: newspaper copies, trading windows, certificates, lost shares, meeting notices and the like) are left out. A stock with several filings is one case. At most 160 cases; results, outcomes of board meetings and orders first. The AI gets the company's name and industry, the kind, the company's own words, and the filing itself (PDF) where it is smaller than 3 MB. It gets no price.

## What it says
One of four free models of Google (v1.1 below), temperature 0, the fixed text `ASK` in `ai_news.py`, at most 10 stocks a request. For each stock: `up`, `down` or `none` over the next five sessions against the average large stock, counted from the next open, a strength from 1 to 5, and the reason in a few words. A stock it does not answer counts as `none`. If more than a fifth are not answered, nothing is stored that day. Stored before 09:00 in `quant_app.ranked_lists` (lane `models`, version `prereg18-v1`), never changed afterwards.
Another model, text or rule is a new version that starts at zero.

## Judged
A guess counts from the first open after it to the close of the fifth session (that day is the first), against the mean of all NIFTY 500 stocks over the same time, times 1 for up and -1 for down. Only guesses of strength 3 or more. A day's figure is the mean of its guesses; days without any are left out.
One look after 100 days with guesses whose five sessions are over, at the latest on 30 June 2027 with the days there are (under 60: "too few"). `ranked_lists.interval`, blocks 5, 10 and 20 days, 10,000 draws, seed 20270118, points 0.5% and 99.5%.
- **TELLS**: the interval of the mean before cost lies above 0.
- **PAYS**: after 0.50% cost of one purchase and sale the interval of the `up` guesses alone lies above 0 (a stock without futures cannot be sold short for five days).
Described: share right for up and down apart, by strength, results against other filings, the 100 most traded against the rest, the jump from the last close to the first open (what came too early to be traded).
Until the look the app shows the guesses and their reasons, and how many days were counted, never an average.

## What was seen before
Nothing. The first counted day is the first session in 2027 on which guesses are stored; earlier days are trials.

## Limits
Free use: about 20 requests a day; Google may use what is sent, which is public already. The reader sees one morning, not what was expected beforehand. Text inside a filing could try to steer it: it can only answer up, down or none for the stocks it was asked about.

## v1.1, 26 December 2026, 21:00 IST, before any guess was stored or looked at
The first trial (nothing stored, counts only) failed: `gemini-3.8-flash` was overloaded or silent in 14 of 16 requests, and only 20 of 80 stocks were answered. That is known of the free service. So the reader is now a fixed ladder: `gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`. Each request goes to the first that answers. One that is busy twice running is left alone for that round; one that refuses for good (its daily limit, an unknown name) for that morning; too many requests in a minute only counts as busy. What stays open is asked again after five minutes, up to four rounds, and no request starts after 08:50.
Who read which stock is stored with each guess (`by`) and described at the look. The verdict is on all guesses together, whoever read them: that is what the app shows every morning. Another ladder is a new version. If one of the four is withdrawn, the others go on; if all are, the count ends.

## v1.2, 28 December 2026, before the first counted guess: how the look reads its figures
The rules above stay. The program of the look is `ai_news_look.py`. What the rules left open is fixed here:
- A guess's result is `reason_guesses.outcome` over five sessions: from the first open after the list day to the close of the fifth session, less the mean of all usable stocks of the NIFTY 500 of the day of the look. A guessed stock that has left the index is held against that mean and is no part of it, so a later guess cannot change an earlier result. A stock without one of these prices, with a step outside `JUMP` on the way (an unhandled split), or with less than 60 sessions of history is left out; how many is said.
- The days are the first 100, by date, that have a counted guess with a result, from the list day 31 December 2026 on. If there are fewer on 30 June 2027, those there are.
- TELLS and PAYS each need 60 days; PAYS uses the days that have an `up` guess of strength 3 or more. PAYS is only said together with TELLS.
- "Results" are filings whose kind holds the word result or outcome. "100 most traded": by the mean traded value of the 20 sessions up to the list day.
- Started before its day, the program says how many days count and reads no price.

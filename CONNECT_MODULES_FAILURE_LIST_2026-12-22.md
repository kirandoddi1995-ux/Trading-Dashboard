# Failure list, written before the code (22 Dec 2026): connecting the eight unused modules

| Input | Bad | Missing | Late / stale | Library error |
|---|---|---|---|---|
| Stock bars (Upstox) | non-positive close: refused by the module, shown as an error | stock left out and named | existing stale warning | caught per stock, named |
| NIFTY bars (for beta) | same | stress table not shown, reason shown, the rest of the tab still works | common sessions only | same |
| Industry (beta/sector stress) | n/a | a stock with no industry: stress not shown, stock named | snapshot | n/a |
| Corporate actions (database) | unreadable purpose: listed as "not checked", never guessed | no rows: said so | only ex-dates inside the bars are judged | page keeps working without the table |
| Two actions on one ex-date | judged on the combined factor, applied all or none; one unreadable action leaves the day unjudged | | | |
| Bonus of 1:10 and similar | too small to tell from a normal day: said so, never applied | | | |
| Backtest file | text, blank or infinite cell, flat column, one column, duplicate names: refused with the reason | | | |
| Weight solver | status other than OK is shown, no weights | | | |
| Regime model | status other than OK is shown, no regime word | under 250 returns: said so | | |
| Exit replay | every sale is checked, the early half included; stop at or below zero, no bar after the entry day: refused with the reason | | an open trade is called open, not closed | |
| Circuit band | entry or exit that could not be filled is named, not hidden | band not chosen: only the volume check runs | | |

One stock, one method or one rule set failing never stops the others.

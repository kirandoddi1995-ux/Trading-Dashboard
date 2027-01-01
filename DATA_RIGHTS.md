# Whose data this is, and what may be done with it

Looked up on 27 December 2026. Not legal advice.

| Source | What its terms say | What we do |
|---|---|---|
| Upstox API (upstox.com/developer/api-documentation/api-usage-policy) | For one's own private use: reading, storing without a time limit (order book too), backtests, machine learning, slippage study and paper trading are allowed, and no licence of the exchange is needed. Showing or passing its market data to anybody else is not allowed, free or paid. | The first choice for every price. |
| NSE website and archive (nseindia.com, terms of use, clauses 8 and 9) | Automated collection is forbidden without written permission, with no exception for private use. Copying, storing (other than what is offered for download), publishing, and use for games, virtual trading or simulation are forbidden. | Read once a day, a few files, for the owner alone. **This does not agree with the terms.** The owner accepted the risk for private use on 3 November 2026. Only NSE's written permission, or a data licence, removes it. |
| AMFI (amfiindia.com/terms-of-use, read on 1 January 2027) | Personal, non-commercial use only. No significant portion of the site may be stored electronically; what is significant is not said, and the page names no exception for the daily file of fund values that it offers for download. | The evening job stores the values of all open-ended schemes (about 8,500 a day; 26,665 rows on 1 January 2027, older days go to the private archive). No page reads the stored values, only their number is shown: the fund pages ask AMFI afresh. **Storing them does not clearly agree with the terms**; whether to stop is the owner's decision. |
| Members of the NIFTY 500 on each day (github.com/aditya-jha/nse-historical-membership) | The data are CC0: free for any use. | Read by `large_then.py` and `small_money.py` at one fixed state; not copied here. |
| Other sites (RBI, NSDL and others) | Each has its own terms. | Public files or links; NSDL's data is linked, not copied. |

## Rules
1. The app stays behind its sign-in, for the owner only. No second person gets access, no price is posted, sold or sent on.
2. This repository is public. No price, quote, order book, exchange file or licensed record is committed, printed in a run's log or uploaded as an artifact. `tests/test_data_rights.py` refuses data files that are not on its list, JSON too, and keeps the one job whose run files hold prices (`stage2-rule-replay.yml`) from running here.
3. A price that Upstox gives is taken from Upstox. No new automated reading of NSE's site is added until NSE has answered; what runs already is not made more frequent.
4. Before a second user, a payment or any publication: written permission or a licence first (NSE Data & Analytics Ltd., or an authorised vendor), and for signals to others a look at SEBI's rules for research analysts.

## Known exceptions
- Three run files of that job (23 and 24 November 2026, `replay-shards-of-...`) held opening prices, stops and targets. With the owner's yes they were copied to his private Drive on 28 December 2026 by `run-files-to-drive.yml`, the copies proved, and then deleted here. Nobody can download them any more.
- `nse_industries.json` and `momentum_lists/` hold names of index members and industries of NSE's public lists, without prices. The registered tests PREREG3 and PREREG4 read them from here; to be moved out of the public repository after their looks (February 2027).
- Caches of workflow runs hold exchange files. They cannot be downloaded from the site, but a run started by a pull request could read them. Repository setting to choose: Settings, Actions, General, "Require approval for all external contributors".
- The diary of each trading day (`daily_diary.py`, asked for by the owner on 29 December 2026) puts the day's prices and the program's pretend trades into his private Drive, into a folder nobody else can see; the program stops when it is shared. Prices come from Upstox. The indices' closing figures, the funds' flows, the delivered shares, the ban list and the kept price files come from what the evening job had read from NSE already; nothing more is read there.

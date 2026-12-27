# Whose data this is, and what may be done with it

Looked up on 27 December 2026. Not legal advice.

| Source | What its terms say | What we do |
|---|---|---|
| Upstox API (upstox.com/developer/api-documentation/api-usage-policy) | For one's own private use: reading, storing without a time limit (order book too), backtests, machine learning, slippage study and paper trading are allowed, and no licence of the exchange is needed. Showing or passing its market data to anybody else is not allowed, free or paid. | The first choice for every price. |
| NSE website and archive (nseindia.com, terms of use, clauses 8 and 9) | Automated collection is forbidden without written permission, with no exception for private use. Copying, storing (other than what is offered for download), publishing, and use for games, virtual trading or simulation are forbidden. | Read once a day, a few files, for the owner alone. **This does not agree with the terms.** The owner accepted the risk for private use on 3 November 2026. Only NSE's written permission, or a data licence, removes it. |
| Other sites (AMFI, RBI, NSDL and others) | Each has its own terms. | Public files or links; NSDL's data is linked, not copied. |

## Rules
1. The app stays behind its sign-in, for the owner only. No second person gets access, no price is posted, sold or sent on.
2. This repository is public. No price, quote, order book, exchange file or licensed record is committed, printed in a run's log or uploaded as an artifact. `tests/test_data_rights.py` refuses data files that are not on its list, JSON too, and keeps the one job whose run files hold prices (`stage2-rule-replay.yml`) from running here.
3. A price that Upstox gives is taken from Upstox. No new automated reading of NSE's site is added until NSE has answered; what runs already is not made more frequent.
4. Before a second user, a payment or any publication: written permission or a licence first (NSE Data & Analytics Ltd., or an authorised vendor), and for signals to others a look at SEBI's rules for research analysts.

## Known exceptions
- Three run files of that job (23 and 24 November 2026, `replay-shards-of-...`) hold opening prices, stops and targets and can be downloaded until 21 to 22 February 2027. The owner said yes on 28 December 2026: `run-files-to-drive.yml` copies them to his private Drive, proves the copies and then deletes these.
- `nse_industries.json` and `momentum_lists/` hold names of index members and industries of NSE's public lists, without prices. The registered tests PREREG3 and PREREG4 read them from here; to be moved out of the public repository after their looks (February 2027).
- Caches of workflow runs hold exchange files. They cannot be downloaded from the site, but a run started by a pull request could read them. Repository setting to choose: Settings, Actions, General, "Require approval for all external contributors".

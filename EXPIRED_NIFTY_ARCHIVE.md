# Expired NIFTY archive (Upstox Plus, sealed for 2025+)

`expired_nifty_archive.py` + workflow **Expired NIFTY archive** save every expired NIFTY option and
future contract the provider lists: its daily candles of the last 366 days and its 1-minute candles
for every month in which it traded. One Drive batch per expiry, oldest first, in the option-capture
Drive folder. No orders, no database.

## Why every strike, oldest first, 1-minute
- Every strike: choosing "useful" strikes would need prices, and 2025/2026 is the frozen F&O holdout.
- Oldest first: the provider listed 114 expiries (3 Oct 2024 to 1 Dec 2026) on 8 Dec 2026; if it
  drops old months, the oldest are lost first.
- 1-minute: the finest interval expired candles offer (1minute, 30minute, day, week, month; there is
  no 5minute). Coarser bars can be built later; finer ones cannot.

## Stages
| Stage | Expiries | Rule |
|---|---|---|
| `dev2024` | up to 2024-12-31 | Development data. Run first; its counts show file sizes, calls per expiry, and whether the provider accepts a one-month 1-minute range. |
| `sealed` | 2025 onward | Frozen holdout. Files are written and verified, never read, until a pre-registered study opens them (`open_rule: PRE_REGISTERED_STUDY_ONLY` in each manifest). |

Both stages print counts and bar times only (contracts, rows, months, calls, bars outside
09:15-15:29 IST, earliest/latest bar minute, most bars on one day), never a price.

## Files
- `...-<expiry>-contracts.parquet`: every contract's full provider record (key, type, strike, lot size,
  tick size...). It is a data file, not manifest text, because strikes show where NIFTY traded.
- `dev-` or `sealed-expired-nifty-<expiry>-partNNN-<12 hex>.parquet` (the hex is the file's sha256 start): columns `expiry, instrument_key,
  instrument_type, strike, interval (day|1minute), ts (provider bar start, raw), open, high, low,
  close, volume, oi, quality_flags`. A contract is never split across parts (about 1,000,000 rows per
  part). Written without column min/max statistics, so no Parquet footer reveals a sealed price.
- `quality_flags` (bit mask, 0 = clean): 1 zero/negative price, 2 low above open or close, 4 high below
  open or close, 8 negative volume, 16 negative OI. The archive keeps the provider's bar as given and
  only marks it; the manifest counts flagged bars per rule (`flagged_rows`). A manifest without a
  `columns` field predates this column (the first 11 dev2024 expiries: 12 columns, no flags; those
  expiries had no bar that broke a rule, or they would have failed).
- Still refused (each its own code): a row of the wrong shape (`INVALID_CANDLE_SHAPE`), a time without
  a zone (`INVALID_CANDLE_TIME`), a value that is not a finite number (`INVALID_CANDLE_NUMBER`), a bar
  outside the asked dates (`CANDLE_OUTSIDE_RANGE`), two bars at one instant
  (`DUPLICATE_OR_REVISED_TIMESTAMP`).
- `...-<expiry>.manifest.json`: written last, after every part was downloaded back and matched its
  sha256. It holds counts, bar times, file checksums and the commit (`code_version`), never a price or
  a strike. `expiry_day_minute_gaps` counts contracts with a daily bar on expiry day but no 1-minute bar
  that day (dev2024: none). An expiry whose every contract came back empty is refused
  (`NO_DATA_FOR_EXPIRY`), and so is one where more than half the contracts have no bar at all
  (`SPARSE_EXPIRY_<empty>_OF_<contracts>`); both are marked and held, never marked done.
  `multi_bar_contract_days` counts (contract, IST date) pairs with more than one daily bar.
- Done = checked: each run counts an expiry as done only after re-checking its manifest. Its bytes must
  parse as this expiry's manifest, and every file it names must be on Drive, not trashed, with the
  recorded sha256 (Drive's checksum; only when Drive has none are the bytes downloaded and hashed, never
  parsed). A manifest that fails this, or a file gone meanwhile, is reported every run as
  `MANIFEST_UNVERIFIED` (exit 1), retry_failed included. Repair: in Drive, move that expiry's
  `.manifest.json` (and any part file that changed) to the trash, then run again; the expiry is fetched
  and written afresh. A Drive outage during the check stops the run.
- Every data file's Drive identity includes its sha256, so a rerun after a changed provider answer writes
  new files instead of stalling; only the manifest names the files that count, and an earlier attempt's
  files are harmless leftovers.
- `...-<expiry>.failed.json`: a failed expiry's code (count-only). Later runs hold that expiry instead of
  re-spending its calls every night; run the workflow with **retry_failed** ticked to try held expiries again.

## Running
1. Actions -> **Expired NIFTY archive** -> Run workflow: stage `dev2024`, minutes `300`, tick
   **confirm_archive**. About 13 expiries; it resumes if stopped.
2. Review the dev2024 lines (sizes, calls, times). Then run stage `sealed` the same way, or set the
   repository variable `EXPIRED_ARCHIVE_NIGHTLY=true` to run it every night at 18:30 IST until done
   (each run stops starting new expiries after 300 minutes).

Rate: under the provider's Standard API limits (45/s, 450/min, 1,900 per 30 min), counting every send,
retries included. One run at a time. The provider's limit is per user, so it also counts an earlier
run's or option capture's calls: a 429 answer waits a minute and sends again, for up to 30 minutes in
total across retries; the wait also stops for the time budget and market hours.
The job shares the Upstox token with option capture, so it refuses to start, and stops between
contracts, on weekdays 09:00-17:15 IST (`MARKET_HOURS_RESERVED` / `BUDGET_REACHED`).

Only expiries at least 5 days old are taken, and an expiry with no bar on its expiry day is refused
(`NO_EXPIRY_DAY_BARS`): a sealed expiry is never re-read, so it must not be sealed half-loaded.

Failures: an error in one expiry is printed (`EXPIRY_FAILED` + code) and the run moves to the next;
the run then ends `STAGE_INCOMPLETE` with exit 1 (phone alert). Errors that would hit every expiry
(auth, transport, retries exhausted, Drive) stop the run at once. A failed candle call names its
shape (`..._ON_DAY_RANGE`, `..._ON_1MINUTE_MONTH`). Held expiries (marked failed earlier) keep the
status `STAGE_INCOMPLETE`, are listed in `held_failed`, and keep the exit status 1 (alert) until a
**retry_failed** run archives them. The marker keeps the first failure's code. The time budget is checked between
contracts; parts already on Drive are reused by the next run, but the next run fetches the expiry again
from its first contract.

Limit: an expiry needing more calls than one run allows (about 19,000 in 300 minutes) never finishes.
The probe's expiries had 198-316 contracts (about 1,000-1,500 calls each); dev2024 shows the real
numbers before any sealed run.

Futures: the provider's future list decides. An empty list means the expiry has no future (weekly
expiries; the probe saw exactly that). Any error on the future list fails the expiry (marked, alert),
so an error never hides a future. An empty answer for a monthly expiry would be the provider's own data:
it shows as `FUT: 0` in that expiry's summary line and manifest, and is not caught automatically. No calendar rule guesses which expiry is the
monthly one: holidays move expiries, and the newest month is not finished yet. If the first dev2024
run shows weekly expiries answering with an error instead, that answer gets handled from that evidence.

First dev2024 run (9 Dec 2026, run 48294706914): 11 of 13 expiries archived, about 9.5 million 1-minute
rows, about 100 MB (7 MB a weekly expiry, 22 MB a monthly one), 6,984 calls in 1 h 40 min, no rate
errors; a one-month 1-minute range is accepted; weekly future lists came back empty, the November
monthly had its future. Bars outside 09:15-15:29 (up to 19:14) are the Diwali Muhurat evening
sessions. The two monthly expiries (31 Oct, 26 Dec) failed on odd daily bars under the old
all-or-nothing check and were archived by the retry with `quality_flags` (run 48347522901): 31 Oct is
healthy (230 options + the future, 3.1 M minute bars, 363 zero-price bars flagged). 26 Dec 2024 is a
provider gap: 280 of 282 contracts without a bar; the one strike with data (27000 CE/PE) has two daily
bars a day (03:30 and 09:15 IST). It was archived before `SPARSE_EXPIRY` existed and stays as a
documented gap in the development data; the guard keeps any such expiry out of the sealed stage.

Limits of dev2024: 13 weeks around SEBI's Nov 2024 weekly-expiry change. It proves the pipeline; it is
too short and too unusual to tune a strategy on.

## NIFTY 50 and India VIX 1-minute bars (index_minute_archive.py, first step of the same workflow)

Weekly expiries have no future and IV or moneyness work needs the spot, so the underlying and the volatility
index are kept beside the contracts, from January 2022 (wider than the contracts' October 2024 start: the spot's
provider history goes back that far, and 2022-2024 is development data). Upstox V3 (`/v3/historical-candle/<key>/minutes/1/<to>/<from>`, keys
`NSE_INDEX|Nifty 50` and `NSE_INDEX|India VIX`) serves 1-minute history from January 2022, one month per request.

- One Drive batch per index-month: `<dev|sealed>-index-<nifty50|indiavix>-<YYYY-MM>-<sha12>.parquet` (columns
  instrument_key, timestamp, open, high, low, close, volume, oi, quality_flags; raw provider bar starts), then
  `<...>-<YYYY-MM>.manifest.json` last. Months up to 2024-12 are `dev`; 2025+ are `sealed` (written and verified,
  never read before a pre-registered study). The same strict candle rules and quality_flags bits as above.
- A month is due 5 days after it ends (IST date; MIN_AGE_DAYS, as for expiries). Every run re-checks stored months
  against Drive (MANIFEST_UNVERIFIED if one does not check out) and adds the due ones; a new month costs one call per
  index.
- Stages, as for expiries: dev2024 = months up to 2024-12, sealed = all due months. Sealed index months are written
  only when the repo variable `INDEX_ARCHIVE_SEALED` is `true` (Kiran sets it after the dev months' counts are
  reviewed) AND the run is sealed (nightly, or a dispatch with stage sealed); otherwise the step runs dev2024.
- Manifest counts only, against NSE's cash calendar (`nifty_session_calendar`): expected_sessions,
  missing_sessions, short_days (< 375 bars), long_days, other_days_with_bars (closed or special days), fewest /
  most bars per day, outside_session, flagged_rows, earliest / latest bar minute, calls, bytes.
- Refused (marked failed and held, like an expiry): SPARSE_MONTH_<missing>_OF_<expected> (more than half the
  regular sessions without a bar), any strict candle code. Not refused: the month where an index's history begins
  (`first_month_of_history: true`), whose missing sessions are counted only.
- NIFTY 50's history is known to start in January 2022, so any empty or sparse NIFTY 50 month is a failure.
  Empty months before India VIX's history begins are counted in `before_history`, not failed, and asked again
  next run; a month with a failure record counts as data, so a retried empty answer stays a failure. An index with no data in any due month is listed in
  `no_history` (exit 1): a wrong request answered empty must never look complete. (On dev2024 runs this also
  fires if India VIX has no data before 2025.)
- Known calendar error (pinned `nifty_session_calendar.py`, pre-existing): NSE moved the 2023 Bakri Id holiday to
  28 Jun 2023, but the calendar still closes 29 Jun, so the 2023-06 manifests show one false missing session and
  one false other-day. Fix together with the 2027 holiday update (pinned file, supersession record).
- A month whose year NSE's calendar does not cover yet (`ANNUAL`) waits, unfetched, in `waiting_calendar` (exit 1)
  until the year is added.
- 15-minute cap (`INDEX_ARCHIVE_MINUTES`); the expired step runs after it even if it failed (the job still turns
  red and alerts). Calls: ~118 on the first run, then 2 a month plus the empty months before India VIX's history
  begins; they share the provider's 2,000 / 30 min window with the expired step, whose 429 wait covers an overlap.

Shortcut: long-dated contracts lose trading older than 366 days before expiry; widen `LOOKBACK_DAYS`
if a study needs it.

## Late or dropped GitHub triggers (10 Dec 2026)
GitHub delivered the first nightly trigger (18:30 IST, 9 Dec) at 09:27 IST the next morning, inside market hours: the
run refused (MARKET_HOURS_RESERVED) and alerted. Now a SCHEDULED start inside weekday 09:00-17:15 IST exits 0 with
`SKIPPED_MARKET_HOURS` (both steps); a manual dispatch there still refuses with exit 1. A second trigger at 22:00 IST
covers a dropped or late 18:30 one; if the 18:30 run is still going, it waits behind it (one run at a time) and then
continues the remaining expiries.


# Gap modules: failure list (written before the code)

Scope: exit_engine, price_bands, ex_date_adjuster, stress_scenarios (pure, no network, no database), plus exchange_daily (participant OI, delivery trades/turnover)
and macro_series (FRED). None of it places orders; none of it feeds a score (research only, like price_guard).

## External files
| Source | Bad | Missing | Late | Overwritten tomorrow | Library error |
|---|---|---|---|---|---|
| NSE `fao_participant_oi_DDMMYYYY.csv` (title line, then header, rows Client/DII/FII/Pro/TOTAL) | title date != day, header changed, a participant row twice or missing, a part not summing to the total, TOTAL long != TOTAL short, negative or non-numeric figure: FactError, file unwritten | 404 = holiday, status `missing` | stored `observed_at` shows when we saw it | dated file, never overwritten; insert is `ON CONFLICT DO NOTHING` | csv.Error / non-UTF-8: FactError (existing `_table`) |
| delivery file trades and turnover | non-numeric or negative: FactError (same as other columns) | a blank cell: skipped, delivery row kept without that field | as above | as above | as above |
| FRED `fredgraph.csv?id=X&cosd=D` (`observation_date,X`, empty cell = missing) | wrong header, bad date, non-finite value, date before `cosd` or after today: MacroError, that series unwritten | HTTP 404: `missing`; 5xx or no answer: `unavailable`; others still run, and the run exits 1 unless all three are `ok` | daily series post weekly, so `available_at` = observation date + 10 days; monthly yield = + 110 days; never the observation date itself | `ON CONFLICT DO NOTHING`: a revised value is NOT overwritten (the first value we saw stays, as point in time) | csv.Error: MacroError |
Loops: one bad file or series never stops the others; the run raises one combined error AFTER the loop (same as exchange_daily).

## New pure code
- exit_engine: no bars, NaN/zero/negative price or ATR, stop at or above entry, bar with High < Low: ValueError (never a silent skip). Stop for bar t uses only bars before t (no look-ahead). Gap through a stop fills at the open, not at the stop. Stop only ratchets up. A same-bar stop and target is resolved as the stop (worst case).
- price_bands: band not in 2/5/10/20 or None: ValueError. Prices rounded to the 0.05 tick. A bar outside the band is flagged OUT_OF_BAND (bad data), never "filled". Lock = the bar traded only at the limit.
- ex_date_adjuster: unparseable purpose is returned as unparsed and counted, never guessed. Actions with an ex-date after `as_of` are not applied (point in time). Dividends are flagged, never adjusted into prices (price-only series, same as price_guard).
- stress_scenarios: unknown position kind (option, future) raises (never ignored, which would understate loss). Loss capped at 100% of position value. Scenarios are assumptions, labelled so.

## Not done here, and why (stated, not hidden)
- Fundamentals (134 of about 393) and pledge history: DataStandard quota, loads by SQL after the 00:00 IST refill.
- Delisted price history: no verified free source.
- Repo rate, CPI, IIP, PMI, GIFT Nifty, DXY: FRED ids for CPI, IIP and the dollar index returned errors; no source verified.

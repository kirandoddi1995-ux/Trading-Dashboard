# Swing setup replay: pre-registration (frozen 6 Dec 2026, before any run)

Research only. No live change: the live Stage-2 rule is `app.py` (pinned); any change is Kiran's decision.

## Why
The live Stage-2 rule gives 0 Buys. All four Stage-2 replay variants (17 Nov) keep its 15-session horizon and
ATR stops. An outside study (heysanjeevv/market-lab, `lab/swing.py`, `lab/swing_live.py`) tested 23 daily
swing setups x 7 exits on 5 years of NIFTY 500 + F&O stocks with an in/out-of-sample split and an
equal-weight benchmark, and kept one: the VCP tightening break with a NIFTY 200-day gate, 3R target, 40
sessions. Their data (Yahoo) and code are theirs; their result is a claim, not evidence for us. A 3R target
on their usual 6-13% risk is ~18-40% per trade, close to Kiran's 20-30% aim, which is why it is worth one
replay on our own data, outcome engine and costs.

## Rules (`swing_setups.py`, copied unchanged from market-lab `s_vcp`)
At a session's close, using that close and earlier only:
- trend: close > SMA200, SMA50 > SMA200, EMA20 > SMA50
- near: close >= 0.92 x the highest high of the 252 sessions before
- tight: highest high - lowest low of the 10 sessions before < 3.6 x ATR14
- trigger: close > that 10-session high and volume > 1.3 x the 50-session average volume before
- trade: entry at the next session's open; stop = that 10-session low - 0.3 x ATR14; target = entry + 3 x
  risk; skipped when risk > 25% of entry; time exit after 40 NIFTY sessions

## Variants
| name | rule |
|---|---|
| `vcp-mkt200-3r40-v1` | the rules, signal only while NIFTY closes above its SMA200 |
| `vcp-3r40-v1` | the rules without the NIFTY gate (what the gate adds) |
| `baseline-open-40-sessions` | every 5th session per stock (stage2's offsets): buy the open, sell after 40 sessions |

## Data and outcome
- Universe: the current NIFTY 500 (`stage2_rule_replay.py members --universe nifty500`), survivorship disclosed.
- History: 3,000 days of Upstox daily bars to the members file's `as_of` (stage2's `recent` period).
- Every session's close is checked (not every 5th: the trigger is a one-day event).
- Outcome: `stage2_rule_replay.outcome` over 40 NIFTY sessions: stop first, gap stop at the open, target
  never improved; net of 30 / 60 / 100 bp; excess = minus NIFTY's return from entry open to exit close.
- Buys are non-overlapping per stock and variant.

## Verdict (per variant, complete run only)
`SHOW_KIRAN` only when all hold, else `NOT_SHOWN`:
1. at least 30 Buys
2. mean net return at 100 bp > 0
3. mean excess at 60 bp > 0 and above the baseline's mean excess at 60 bp
4. mean excess at 60 bp positive in at least half of the calendar years with 5 or more Buys

The report also gives the gate's effect (gated minus ungated mean excess at 60 bp). An incomplete run
(missing shard, mixed data, over 2% of stocks failed) is blind: counts only.

## Limits
Survivorship (current members); daily bars (a bar touching both levels counts as a stop); dividends not
adjusted; Buys cluster on dates, so t-stats overstate certainty; costs are scenarios, not fills.

## Intraday drift (second question, same data pass; `intraday_drift.py`)
Kiran's F&O trades are intraday only. market-lab claims the average NSE stock fell 0.04-0.17% a day from
09:15 to 15:15 in every year 2023-2026, with the market's gains overnight. Measured here on the same bars:
- per stock-day: intraday = ln(close / open), overnight = ln(open / previous close); a stock-day with either
  beyond ln(1.35) is left out (corporate-action risk) and counted
- per calendar year: pooled mean over stock-days, in basis points
- verdict: `CONFIRMED` when, in every full year from 2023 to the year before `as_of`, the intraday mean is
  below 0 and below the overnight mean; `NOT_CONFIRMED` otherwise; `UNDECIDED` with fewer than 2 such years
- limits: daily open (09:15 auction) to close (15:30 closing price), not 09:15-15:15; survivorship;
  dividends fall in the overnight leg. A measurement, not a trading rule. Blind on an incomplete run.

## F&O cost-to-risk rule (recorded now, applied when the F&O replay exists)
market-lab found Indian round-trip costs take 0.3-0.5R from trades with 5-minute stops and kept only setups
whose cost is under 0.2R. When the intraday F&O replay is built (blocked on the derivative pilot), it reports
every result twice: all setups, and setups whose round-trip cost (intraday_fo_costs tariffs) is under 0.2 x
the risk to the stop. Neither is a live gate until Kiran decides.

## v1.1 (6 Dec 2026, before any run; independent review)
- A signal whose entry is invalid (next open at or below the stop, i.e. a gap down through it, or risk over
  25% of entry) is still not traded, as in market-lab, but is counted by reason in the report
  (`skipped_entries`), so a gap-down skip (a small upward bias) is visible. Report version
  `swing-setup-replay-v1.1`.
- Check 4 fails when no calendar year has 5 or more Buys.
- Checks compare means as `stage2_rule_replay._stats` reports them (3 decimals); a mean of 0.000 is not
  positive.

## v1.2 (7 Dec 2026, before any run; independent review minor)
- A run counts as complete only when every shard file names the pre-registered universe (`nifty500`, recorded
  from the members file) and the pre-registered history (3,000 days). A run on another universe or window,
  even one that agrees with itself, is blind (counts only), so it can never print a verdict. Report version
  `swing-setup-replay-v1.2`.

## Run
Actions > "Swing setup replay (research)" > Run workflow (manual only, outside the 10:07 / 14:37 IST scans).

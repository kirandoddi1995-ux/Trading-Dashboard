"""Does the average NSE stock lose from the open to the close and gain overnight? (research only)

WHY: Kiran's F&O trades are intraday only. market-lab's intraday study (heysanjeevv/market-lab
lab/report.py) claims the average NSE stock fell 0.04-0.17% a day from 09:15 to 15:15 in every year
2023-2026 while the market's gains came overnight, and that no intraday setup it tried survived Indian
costs. If our data agree, long-only intraday signals start against a headwind; that is worth knowing
before F&O signals are built. Their numbers are their claim; this measures ours.

PRE-REGISTERED (frozen 6 Dec 2026, before any run; SWING_SETUP_PREREG_2026-12-06.md, "Intraday drift"):
  data      the swing replay's pass (current NIFTY 500, 3,000 days of Upstox daily bars): no extra requests
  per day   intraday = ln(close / open); overnight = ln(open / previous close); a stock-day with either
            beyond ln(1.35) is left out (corporate-action risk, as momentum_list.JUMP) and counted
  per year  pooled mean over stock-days, in basis points
  verdict   CONFIRMED when, in every full calendar year from 2023 to the year before as_of, the intraday
            mean is below 0 and below the overnight mean; else NOT_CONFIRMED. Fewer than 2 such years:
            UNDECIDED.
LIMITS: daily open/close (09:15 auction to the 15:30 closing price), not 09:15 to 15:15; current members
(survivorship); dividends not adjusted (ex-dates fall in the overnight leg). Not a trading rule.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

import pandas as pd

FIRST_YEAR = 2023
JUMP = math.log(1.35)


def stock_years(bars: pd.DataFrame) -> dict[str, list[float]]:
    """year -> [stock-days, sum of intraday ln returns, sum of overnight ln returns, days left out]."""
    opens, closes = bars["Open"].astype(float), bars["Close"].astype(float)
    intraday = (closes / opens).map(math.log)
    overnight = (opens / closes.shift(1)).iloc[1:].map(math.log)
    out: dict[str, list[float]] = {}
    for day, night in overnight.items():
        day_ret = intraday[day]
        year = out.setdefault(str(day.year), [0, 0.0, 0.0, 0])
        if not (math.isfinite(day_ret) and math.isfinite(night)) or abs(day_ret) > JUMP or abs(night) > JUMP:
            year[3] += 1
            continue
        year[0] += 1
        year[1] += day_ret
        year[2] += night
    return out


def summarise(records: Mapping[str, Mapping[str, list[float]]], as_of: str) -> dict:
    """Pooled per-year means (bp a day) over every stock's records, and the pre-registered verdict."""
    years: dict[str, list[float]] = {}
    for per_stock in records.values():
        for year, (n, intra, over, skipped) in per_stock.items():
            total = years.setdefault(year, [0, 0.0, 0.0, 0])
            total[0] += n
            total[1] += intra
            total[2] += over
            total[3] += skipped
    table = {y: {"stock_days": int(t[0]), "left_out": int(t[3]),
                 "intraday_bp": round(t[1] / t[0] * 1e4, 2) if t[0] else None,
                 "overnight_bp": round(t[2] / t[0] * 1e4, 2) if t[0] else None} for y, t in sorted(years.items())}
    full = [y for y in table if FIRST_YEAR <= int(y) < int(as_of[:4]) and table[y]["stock_days"]]
    if len(full) < 2:
        verdict = "UNDECIDED"
    elif all(table[y]["intraday_bp"] < 0 and table[y]["intraday_bp"] < table[y]["overnight_bp"] for y in full):
        verdict = "CONFIRMED"
    else:
        verdict = "NOT_CONFIRMED"
    return {"stocks": len(records), "years": table, "verdict_years": full, "verdict": verdict}

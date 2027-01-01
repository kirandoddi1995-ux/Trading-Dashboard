"""Two questions about the days of one stock: did it move today by itself or with its sector and the market, and how far did it move on its results days? Facts about size; no forecast, no order.

Failure model (written before the code):
- A move of 1% is nothing for one stock and much for another: it is held against the stock's own usual day.
- Today's move read from yesterday's prices: the day is the newest day on which any of the stocks traded, and a stock without a trade on it has no answer.
- A sector of two companies is no sector: fewer than LEAST others leave it out, and the page says so.
- The exchange's time is that of the company's data file, not of the announcement: results told during a session are filed that evening. So the day of the file AND the next session are looked at, and the larger move counts. An ordinary pair of days is measured in the same way; one day alone against the larger of two would invent a difference.
- A file that came days late shows the wrong days: the middle one is taken, not the average, and the page says it.
- A handful of results can show a usual size (from FEW on), but not a direction: ups and downs are only counted.
"""
from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

import intraday_view as iv

LEAST, USUAL_DAYS, FEW = 5, 60, 4          # others that make a sector; sessions of a usual day; results days needed for a comparison
QUIET = 1.0          # a move under this many usual days needs no reason
OPENS = pd.Timedelta(hours=9, minutes=15)


def percent(value: float) -> str:
    """+0.25%; almost nothing is +0.00%, never -0.00%."""
    return f"{round(value, 2) + 0.0:+.2f}%"


def newest_day(quotes: Mapping[str, Mapping[str, Any]]) -> dt.date | None:
    """The last day on which one of the stocks traded."""
    days = []
    for quote in quotes.values():
        try:
            days.append(dt.datetime.fromtimestamp(int(quote["last_trade_time"]) / 1000.0, iv.IST).date())
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    return max(days, default=None)


def changes(quotes: Mapping[str, Mapping[str, Any]], day: dt.date) -> dict[str, float]:
    """{stock: its change of that day in %}; a stock without a usable quote is left out."""
    found = {name: iv._figures(quote, day) for name, quote in quotes.items()}
    return {name: (f["last"] / f["before"] - 1.0) * 100.0 for name, f in found.items() if isinstance(f, dict)}


def usual_day(bars: pd.DataFrame, before: dt.date) -> float | None:
    """The middle size, in %, of the last USUAL_DAYS daily moves that ended before a day."""
    close = bars["Close"][[pd.Timestamp(d).date() < before for d in bars.index]] if len(bars) else pd.Series(dtype=float)
    sizes = (close.pct_change().abs() * 100.0).dropna().tail(USUAL_DAYS)
    return float(sizes.median()) if len(sizes) >= USUAL_DAYS and sizes.median() > 0 else None


def parts(symbol: str, moved: Mapping[str, float], industry: Mapping[str, str], usual: float | None) -> dict[str, Any] | None:
    """{"stock", "sector" (None with too few), "market", "others", "times" (usual days), "says"}; None when the stock or the market has no figure."""
    everyone = [v for name, v in moved.items() if name != symbol]
    if symbol not in moved or len(everyone) < LEAST:
        return None
    stock, market = moved[symbol], statistics.median(everyone)
    kind = industry.get(symbol)
    group = [v for name, v in moved.items() if name != symbol and kind and industry.get(name) == kind]
    sector = statistics.median(group) if len(group) >= LEAST else None
    times = abs(stock) / usual if usual else None
    base = market if sector is None else sector
    shares = {"the whole market": market, "its sector": 0.0 if sector is None else sector - market, "the stock itself": stock - base}
    way = 1 if stock >= 0 else -1
    if times is not None and times < QUIET:
        says = "**An ordinary day for it.** There may be no reason to look for."
    else:
        most = max(shares, key=lambda k: shares[k] * way)
        says = {"the whole market": "**Mostly the whole market.** Most stocks moved the same way.", "its sector": "**Mostly its sector.** The other companies of its kind moved the same way, more than the market.",
                "the stock itself": "**Mostly the stock itself.** Its sector and the market did not move like that: look for news of this company."}[most]
        if sector is None and most == "the stock itself":
            says = "**Mostly the stock itself.** The market did not move like that. Its sector has too few companies here to compare."
    return {"stock": stock, "sector": sector, "market": market, "others": len(group), "times": times, "says": says}


def show_today(st: Any, symbol: str, quotes: Mapping[str, Mapping[str, Any]], industry: Mapping[str, str], bars: pd.DataFrame, now: dt.datetime) -> None:
    """The answer for the newest day on the page."""
    day = newest_day(quotes)
    found = None if day is None else parts(symbol, changes(quotes, day), industry, usual_day(bars, day))
    if found is None:
        st.caption("Not known just now: the prices of today could not be read, or this stock has not traded yet.")
        return
    a, b, c = st.columns(3)
    a.metric(symbol, percent(found['stock']), None if found["times"] is None else f"{found['times']:.1f} times its usual day", delta_color="off", delta_arrow="off")
    b.metric(f"Its sector: {industry[symbol]}" if found["sector"] is not None else "Its sector", "n/a" if found["sector"] is None else percent(found['sector']), f"the middle of {found['others']} others" if found["sector"] is not None else "too few companies", delta_color="off", delta_arrow="off")
    c.metric("The whole market", percent(found['market']), "the middle stock of the NIFTY 500", delta_color="off", delta_arrow="off")
    st.markdown(found["says"])
    st.caption(f"{'So far today' if day == now.date() and now.time() < iv.CLOSE else 'Session of'} {day:%d %b %Y}, prices up to five minutes old. 'Usual day': the middle size of its last {USUAL_DAYS} daily moves. It says where the move came from, not where the price goes next.")


def results_days(bars: pd.DataFrame, announced: Sequence[dt.datetime]) -> dict[str, Any]:
    """{"table": one line a result, newest first, "results": the middle size, "usual": the middle size of other pairs of sessions (None under FEW results), "up", "down"}. Sizes in %: the larger move of the session before and the session after the file came."""
    move = bars["Close"].pct_change() * 100.0
    opens = pd.DatetimeIndex([pd.Timestamp(pd.Timestamp(d).date(), tz=iv.IST) + OPENS for d in bars.index])
    lines, near = [], set()
    for when in sorted(announced, reverse=True):
        at = int(opens.searchsorted(pd.Timestamp(when), side="left"))
        if not 2 <= at < len(bars):          # older than the prices, or the session after it is still to come
            continue
        two = (float(move.iloc[at - 1]), float(move.iloc[at]))
        if not np.isfinite(two).all():
            continue
        near |= {at - 1, at, at + 1}
        lines.append({"filed": when.astimezone(iv.IST).strftime("%d %b %Y, %H:%M"), "larger move %": max(two, key=abs), "session before %": two[0], "session after %": two[1]})
    table = pd.DataFrame(lines, columns=["filed", "larger move %", "session before %", "session after %"])
    sizes = move.abs().to_numpy()
    pairs = [max(sizes[k - 1], sizes[k]) for k in range(2, len(sizes)) if k not in near and np.isfinite(sizes[k - 1:k + 1]).all()]
    enough = len(table) >= FEW and len(pairs) >= USUAL_DAYS
    larger = table["larger move %"].astype(float)
    return {"table": table, "results": float(larger.abs().median()) if enough else None, "usual": float(np.median(pairs)) if enough else None, "up": int((larger > 0).sum()), "down": int((larger < 0).sum())}


def show_results(st: Any, bars: pd.DataFrame, announced: Sequence[dt.datetime]) -> None:
    """How far it moved around its results."""
    found = results_days(bars, announced) if len(bars) else None
    if found is None or found["table"].empty:
        st.caption("No results day of this stock with prices around it is stored yet.")
        return
    if found["results"] is not None:
        last = float(bars["Close"].iloc[-1])
        st.markdown(f"Around its results it usually moved **{found['results']:.1f}%** in one session, on other days **{found['usual']:.1f}%**. At today's price that is about **₹{last * found['results'] / 100:,.2f} a share**, up or down.")
        st.markdown(f"It went up {found['up']} times and down {found['down']} times: too few to say which way the next one goes.")
    else:
        st.caption(f"Fewer than {FEW} results days: too few to compare with other days.")
    st.dataframe(found["table"], hide_index=True, width="stretch", column_config={c: st.column_config.NumberColumn(format="%+.2f") for c in found["table"].columns[1:]})
    st.caption("The time is that of the company's data file at NSE, usually the evening of the results. Results told during the session move that day, later ones the next day, so the larger of the two counts, for ordinary days too. A file that came days late shows the wrong days. "
               "A stop does not protect you here: the price jumps while the market is closed.")

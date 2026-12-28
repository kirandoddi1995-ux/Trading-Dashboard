"""What moves a portfolio: a factor model of its daily returns on the exchange's own style indices (market, small companies, strong risers, cheap, quality, calm). Descriptive: it explains past days, it forecasts nothing.

Pure functions; the stored index closes come from `index_analytics.read`. Returns of the indices are the exchange's own daily changes, so a day that was not stored never becomes a two-day move.
Failure model (written before the code):
- The styles move together, so one alone says little: all are fitted at once, and a lean that chance could explain is called "not clear" (t under CLEAR).
- A few days fit anything: under LEAST common sessions nothing is shown.
- Shares of the ups and downs add to 100 only together with the stocks' own part; a share can be a little below 0 when two styles pull against each other.
- An index the exchange renames or stops: the day has no figure, and too few days are said, never filled.
- An index holds large and small, dear and cheap stocks for reasons of its own rules: the words say "like", never "is".
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np
import pandas as pd

import index_analytics as ia

LEAST, CLEAR = 120, 2.5
MARKET = "The whole market"
# style: (index, less this index, what a plus means, what a minus means)
STYLES: dict[str, tuple[str, str | None, str, str]] = {
    MARKET: ("nifty 500", None, "", ""),
    "Small companies": ("nifty smallcap 250", "nifty 100", "small companies", "large companies"),
    "Strong risers": ("nifty200 momentum 30", "nifty 200", "stocks that rose strongly in the last year", "stocks that lagged in the last year"),
    "Cheap stocks": ("nifty200 value 30", "nifty 200", "cheap stocks (low price against profit and assets)", "dear stocks (high price against profit and assets)"),
    "Quality companies": ("nifty200 quality 30", "nifty 200", "very profitable companies with little debt", "less profitable or more indebted companies"),
    "Calm stocks": ("nifty100 low volatility 30", "nifty 100", "calm stocks", "jumpy stocks"),
}


def style_returns(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """One row a session, one column a style, in %: the index's change less the change of the index it is measured against. Sessions without all of them are left out."""
    wanted = {x for index, less, _, _ in STYLES.values() for x in (index, less) if x}
    found = [(r["date"], r["key"], r["change_pct"]) for r in rows if r["key"] in wanted and r.get("change_pct") is not None]
    if not found:
        return pd.DataFrame(columns=list(STYLES), dtype=float)
    table = pd.DataFrame(found, columns=["day", "key", "change"]).pivot_table(index="day", columns="key", values="change", aggfunc="last").reindex(columns=sorted(wanted)).dropna()
    table.index = pd.to_datetime(table.index)
    return pd.DataFrame({name: table[index] - (table[less] if less else 0.0) for name, (index, less, _, _) in STYLES.items()})


def fit(returns: pd.DataFrame, amounts: Mapping[str, float], styles: pd.DataFrame) -> dict[str, Any]:
    """The factor model of the book and of each stock. `returns`: daily returns (0.01 = 1%), one column a stock; `amounts`: rupees in each. ValueError with the reason when it cannot be said.
    {sessions, table (lean, t, share of the ups and downs in %), own (the stocks' own share in %), stocks (each stock's leans)}. The book's lean is the average of its stocks' leans, weighted by money."""
    total = float(sum(amounts[c] for c in returns.columns))
    if not total > 0:
        raise ValueError("the book has no value")
    each = returns.copy() * 100.0
    each.index = pd.to_datetime(each.index).tz_localize(None).normalize()
    days = each.index.intersection(styles.index)
    if len(days) < LEAST:
        raise ValueError(f"only {len(days)} sessions have both your stocks' prices and the style indices: at least {LEAST} are needed")
    x, y = styles.loc[days].to_numpy(dtype=float), each.loc[days]
    book = y.to_numpy(dtype=float) @ np.array([amounts[c] / total for c in returns.columns])
    x = x - x.mean(axis=0)
    if np.linalg.matrix_rank(x) < x.shape[1] or not book.std() > 1e-9:
        raise ValueError("the prices do not move enough to tell the styles apart")
    inverse = np.linalg.inv(x.T @ x)
    leans = inverse @ x.T @ (book - book.mean())
    rest = book - book.mean() - x @ leans
    error = np.sqrt(np.diag(inverse) * (rest @ rest) / (len(days) - x.shape[1] - 1))
    spread = float(((book - book.mean()) ** 2).sum())
    share = leans * (x.T @ (book - book.mean())) / spread * 100.0
    table = pd.DataFrame({"lean": leans, "t": np.divide(leans, error, out=np.full(len(leans), np.inf), where=error > 1e-12), "share": share}, index=list(STYLES))
    stocks = pd.DataFrame((inverse @ x.T @ (y - y.mean()).to_numpy(dtype=float)).T, index=returns.columns, columns=list(STYLES))
    return {"sessions": len(days), "first": days[0].date(), "last": days[-1].date(), "table": table, "own": float(rest @ rest / spread * 100.0), "stocks": stocks}


def words(found: Mapping[str, Any], stocks: int) -> list[str]:
    """What the model says, one point each, in plain words."""
    table, market = found["table"], found["table"].loc[MARKET]
    if abs(market["t"]) < CLEAR:
        out = ["**Market:** no clear tie to the whole market in these sessions."]
    else:
        out = [f"**Market:** when the whole market moved 1%, this portfolio moved about **{abs(market['lean']):.1f}%** {'the same' if market['lean'] > 0 else 'the other'} way."]
    clear = [(name, row) for name, row in table.drop(index=MARKET).iterrows() if abs(row["t"]) >= CLEAR]
    for name, row in sorted(clear, key=lambda x: -abs(x[1]["t"])):
        _, _, plus, minus = STYLES[name]
        out.append(f"**{name}:** it behaves like {plus if row['lean'] > 0 else minus}. When {name.lower()} did 1% better than {'large companies' if name == 'Small companies' else 'the others'}, it {'gained' if row['lean'] > 0 else 'lost'} about {abs(row['lean']):.1f}%.")
    if not clear:
        out.append("**Styles:** no clear lean to small, strong, cheap, quality or calm stocks.")
    out.append(f"**Your own stocks:** {found['own']:.0f}% of the ups and downs come from these {stocks} stocks' own news, and {100.0 - found['own']:.0f}% from the market and the styles." if stocks > 1 else f"**The stock itself:** {found['own']:.0f}% of the ups and downs come from its own news, {100.0 - found['own']:.0f}% from the market and the styles.")
    if found["own"] < 25.0 and stocks > 1:
        out.append("Little of it is your own choice of stocks: an index fund would have moved much the same.")
    return out


def shown(found: Mapping[str, Any]) -> pd.DataFrame:
    """The table for the screen; the last row is the stocks' own part."""
    rows = [{"what": name, "lean": row["lean"], "clear?": "yes" if abs(row["t"]) >= CLEAR else "not clear", "share of the ups and downs %": row["share"]} for name, row in found["table"].iterrows()]
    return pd.DataFrame([*rows, {"what": "The stocks' own news", "lean": None, "clear?": "", "share of the ups and downs %": found["own"]}])


def read(repo: Any, since: Any) -> pd.DataFrame:
    """The styles' daily returns from the stored index closes."""
    return style_returns(ia.stored_rows(ia.read(repo, since)))

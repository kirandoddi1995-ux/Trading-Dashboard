"""Tables for the Market Home tab "Filings and deals": large-holder filings, bulk and block deals, NIFTY 500 changes, short sales, stock lending, the pre-open auction and three macro series.

Shows what the evening loads already store (`exchange_daily`, `exchange_extras`, `macro_series`). A description: nothing is scored, ranked or a signal; stocks are listed by name.
Failure model (written before the code):
- Nothing stored for a part -> an empty table, which the page names; it never hides another part.
- The per-stock lists come from different files with different days, so each keeps its own day. A stock missing from a list is blank: "not in the file", never zero.
- A row without a usable number is left out, never read as zero.
- The first reading of the NIFTY 500 (key 'base') is the starting set, not 500 additions.
`read` is the only impure function (one READ ONLY transaction).
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

import fo_positioning as fop

CRORE = 1e7
DAYS_BACK, MACRO_DAYS, MONTH, NEWS_BACK, STOCK_NEWS_BACK, OWNERS_BACK = 45, 200, 28, 14, 60, 183
STOCK_LISTS = {"short_sale": "shares sold short", "lending": "shares on loan", "pre_open": "opening auction gap %"}
MACRO = {"DEXINUS": "Rupees per US dollar", "DCOILBRENTEU": "Brent crude (US dollars)", "INDIRLTLT01STM": "India 10-year government yield (%)",
         "DGS10": "US 10-year government yield (%)", "SP500": "S&P 500", "DTWEXBGS": "US dollar index (broad, not DXY)"}

ROWS_SQL = """SELECT kind, symbol, trade_date, value, qty, detail FROM quant_app.exchange_daily_facts
WHERE trade_date >= %s AND (kind = 'holder_filing' OR (kind IN ('index_add', 'index_drop') AND key <> 'base')) ORDER BY trade_date DESC, symbol"""
DEALS_SQL = """SELECT kind, symbol, trade_date, value, qty, detail FROM quant_app.exchange_daily_facts WHERE kind IN ('bulk_deal', 'block_deal')
AND (kind, trade_date) IN (SELECT kind, max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind IN ('bulk_deal', 'block_deal') GROUP BY kind) ORDER BY symbol, kind"""
LISTS_SQL = """SELECT DISTINCT ON (kind) kind, trade_date, detail FROM quant_app.exchange_daily_facts
WHERE kind IN ('short_sale', 'lending', 'pre_open') AND symbol = '*' ORDER BY kind, trade_date DESC"""
NEWS_SQL = """SELECT symbol, trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'notice' AND value >= 2 AND trade_date >= %s
ORDER BY trade_date DESC, detail->>'at' DESC, symbol"""
STOCK_NEWS_SQL = """SELECT symbol, trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'notice' AND symbol = %s AND trade_date >= %s
ORDER BY trade_date DESC, detail->>'at' DESC"""
# The window goes by the first time a trade was told: an old one that is told again must not come back as a new one.
OWNERS_SQL = """SELECT trade_date, key, value, detail FROM (SELECT *, min(trade_date) OVER (PARTITION BY key) AS first_told FROM quant_app.exchange_daily_facts WHERE kind = 'owner_trade' AND symbol = %s) f
WHERE first_told >= %s ORDER BY trade_date, detail->>'at'"""
MACRO_SQL = "SELECT series_id, obs_date, value FROM quant_app.macro_series WHERE obs_date >= %s ORDER BY obs_date"


def read(repo: Any, today: dt.date) -> dict[str, list[dict[str, Any]]]:
    """{"rows", "deals", "lists", "macro", "news"}: the stored rows behind the tables."""
    return fop._read(repo, {"rows": (ROWS_SQL, (today - dt.timedelta(days=DAYS_BACK),)), "deals": (DEALS_SQL, ()), "lists": (LISTS_SQL, ()),
                            "macro": (MACRO_SQL, (today - dt.timedelta(days=MACRO_DAYS),)), "news": (NEWS_SQL, (today - dt.timedelta(days=NEWS_BACK),))})


def read_stock_news(repo: Any, symbol: str, today: dt.date) -> list[dict[str, Any]]:
    """The kept announcements of one stock, loud or not, newest first."""
    return fop._read(repo, {"news": (STOCK_NEWS_SQL, (symbol, today - dt.timedelta(days=STOCK_NEWS_BACK)))})["news"]


def read_owner_trades(repo: Any, symbol: str, today: dt.date) -> list[dict[str, Any]]:
    """What the promoters of one stock told of their trades in the market, oldest first."""
    return fop._read(repo, {"owners": (OWNERS_SQL, (symbol, today - dt.timedelta(days=OWNERS_BACK)))})["owners"]


def owner_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Promoters' purchases and sales in the market, newest first. A trade told again on a later day has the same key and counts once, from the first time. The files give the share held as a part of 1."""
    first: dict[str, Mapping[str, Any]] = {}
    for r in sorted((r for r in rows if r["value"]), key=lambda r: (r["trade_date"], (r["detail"] or {}).get("at") or "")):
        first.setdefault(r["key"], r)
    days = lambda d: " to ".join(dict.fromkeys(x for x in (d.get("from"), d.get("to")) if x))
    return pd.DataFrame([{"told on": r["trade_date"], "traded on": days(r["detail"] or {}), "side": "bought" if r["value"] > 0 else "sold", "shares": int(abs(r["value"])), "that holder has now %": None if (part := (r["detail"] or {}).get("after")) is None else round(100.0 * part, 2)}
                         for r in reversed(first.values())])


def owner_words(table: pd.DataFrame, price: float | None) -> str:
    """The sum of `owner_table` in a sentence; what it is worth only with a price."""
    if table.empty:
        return f"No purchase or sale of a promoter in the market is stored for the last {OWNERS_BACK // 30} months."
    bought, sold = (int(table.loc[table["side"] == side, "shares"].sum()) for side in ("bought", "sold"))
    more = f", {'more bought' if bought > sold else 'more sold'}: about {abs(bought - sold) * price / CRORE:,.1f} crore rupees at the last close" if price and bought != sold else ""
    return f"In the last {OWNERS_BACK // 30} months promoters bought {bought:,} and sold {sold:,} shares in the market{more}."


def news_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Company news as filed: day, time, stock, what kind it is, the company's own words where they add something, and the filing."""
    return pd.DataFrame([{"day": r["trade_date"], "time": d.get("at", ""), "stock": r["symbol"], "what": d["what"], "in its own words": d.get("said", ""), "filing": d.get("file")}
                         for r in rows if (d := r["detail"] or {}).get("what")])


def holder_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Takeover-rule filings, newest first: change in % of the company's shares (a sale is negative) and % held afterwards."""
    return pd.DataFrame([{"filed": r["trade_date"], "stock": r["symbol"], "change %": float(r["value"]), "held after %": (r["detail"] or {}).get("after"),
                          "who": "promoter" if (r["detail"] or {}).get("promoter") else "large holder", "how": (r["detail"] or {}).get("mode", "")}
                         for r in rows if r["kind"] == "holder_filing" and r["value"] is not None])


def index_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Stocks that joined or left the NIFTY 500 since the first stored list, newest first."""
    return pd.DataFrame([{"seen on": r["trade_date"], "stock": r["symbol"], "change": "joined" if r["kind"] == "index_add" else "left"} for r in rows if r["kind"] in ("index_add", "index_drop")])


def deals_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Bulk deals of their newest stored day and block deals of theirs (often an earlier one), by stock."""
    kept = [r for r in rows if r["value"] is not None and r["qty"] is not None]
    return pd.DataFrame([{"stock": r["symbol"], "day": r["trade_date"], "type": r["kind"].removesuffix("_deal"), "side": (r["detail"] or {}).get("side", ""), "client": (r["detail"] or {}).get("client", ""),
                           "shares": int(r["qty"]), "price": float(r["value"]), "crore": round(float(r["qty"]) * float(r["value"]) / CRORE, 2)} for r in kept])


def stock_table(rows: Iterable[Mapping[str, Any]]) -> tuple[pd.DataFrame, dict[str, dt.date]]:
    """(one row per stock by name, one column per stored list, blank where a list does not name the stock; the day of each list)."""
    stored = {STOCK_LISTS[r["kind"]]: r for r in rows if r["kind"] in STOCK_LISTS}
    names = [c for c in STOCK_LISTS.values() if c in stored]
    table = pd.DataFrame({c: pd.Series(stored[c]["detail"], dtype=float) for c in names}).sort_index()
    return table.rename_axis("stock").reset_index() if len(table) else pd.DataFrame(), {c: stored[c]["trade_date"] for c in names}


def macro_table(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Each macro series' newest value, its date, and the change from the newest value at least MONTH days older (blank without one)."""
    out = []
    history: dict[str, list[tuple[dt.date, float]]] = {}
    for r in rows:
        history.setdefault(r["series_id"], []).append((r["obs_date"], float(r["value"])))
    for series, label in MACRO.items():
        if series in history:
            day, value = max(history[series])
            older = [p for p in history[series] if (day - p[0]).days >= MONTH]
            out.append({"figure": label, "latest": round(value, 2), "of": day, "a month before": round(max(older)[1], 2) if older else None})
    return pd.DataFrame(out)

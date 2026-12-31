"""F&O views from stored exchange facts: who holds what (FII, DII, Pro, Client; kind participant_oi), figures per underlying (kind fo_chain) and FII / DII cash flows (kind cash_flow).

A description of open contracts, not a signal and not a ranking: every buyer has a seller, so one group's long is another's short. Contracts are counts, not rupees.
A participant or instrument missing from a day is left blank. `read_rows` and `read_chain` are the only impure functions (one READ ONLY transaction each).
"""
from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

INSTRUMENTS = {"FUTUREINDEX": "Index futures", "FUTURESTOCK": "Stock futures", "OPTIONINDEXCALL": "Index calls", "OPTIONINDEXPUT": "Index puts",
               "OPTIONSTOCKCALL": "Stock calls", "OPTIONSTOCKPUT": "Stock puts"}
NAMES = {"FII": "FII", "DII": "DII", "PRO": "Pro", "CLIENT": "Client"}
LOOKBACK_DAYS = 70
SQL = "SELECT symbol, trade_date, key, value FROM quant_app.exchange_daily_facts WHERE kind = 'participant_oi' AND trade_date >= %s ORDER BY trade_date"


CHAIN_SQL = """WITH newest AS (SELECT max(trade_date) AS day FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain'),
prior AS (SELECT max(trade_date) AS day FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND trade_date < (SELECT day FROM newest))
SELECT f.symbol, f.trade_date, f.detail, p.detail ->> 'future_expiry' AS expiry_before FROM quant_app.exchange_daily_facts f
LEFT JOIN quant_app.exchange_daily_facts p ON p.kind = f.kind AND p.symbol = f.symbol AND p.key = f.key AND p.trade_date = (SELECT day FROM prior)
WHERE f.kind = 'fo_chain' AND f.trade_date = (SELECT day FROM newest) ORDER BY f.symbol"""
AUCTION_SQL = """SELECT trade_date, detail FROM quant_app.exchange_daily_facts WHERE kind = 'closing_auction'
AND trade_date = (SELECT max(trade_date) FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain')"""          # {stock: opening price, last normal price, auction's price, its shares, the day's shares}, written by closing_auction.py on main
AUCTION_FROM = dt.date(2026, 8, 3)          # since then a stock with futures closes by auction
MOVED = 1.0          # %: beyond it the future itself traded on after the auction, and no pair of prices is of the same moment
AUCTION_NOTE = (f"Future vs spot is worked out from each stock's last price in normal trading, not from the closing auction. It is blank where the auction moved the stock by more than {MOVED:g}%: the two prices then belong to different moments. It is also blank for the few stocks whose auction could not be read. "
                "For an index the exchange gives only the close with the auction in it, so it can be a few tenths of a percent off.")
AUCTION_WAITS = "The closing auction of this day is not stored yet, so 'closing auction %' and 'future vs spot %' of all stocks are blank. It is tried again at 21:17 and 7:17 IST."
EXPIRY_NOTE = "On the day of the monthly expiry there are no futures groups: all contracts move to the next month then, and would look like new ones."
IV_SQL = """SELECT symbol, trade_date, (detail->>'atm_iv')::float AS iv FROM quant_app.exchange_daily_facts
WHERE kind = 'fo_chain' AND trade_date >= %s AND detail ? 'atm_iv' ORDER BY trade_date"""
ONE_DAY_SQL = "SELECT detail FROM quant_app.exchange_daily_facts WHERE kind = 'fo_chain' AND symbol = %s AND trade_date = %s"
CASH_SQL = "SELECT symbol, trade_date, value FROM quant_app.exchange_daily_facts WHERE kind = 'cash_flow' AND trade_date >= %s ORDER BY trade_date"
IV_DAYS = 365
MIN_IV_DAYS = 20                # earlier days needed before a volatility is placed against its own past
CHAIN_COLUMNS = {"spot": "spot", "auction_pct": "closing auction %", "basis_pct": "future vs spot %", "buildup": "futures", "rollover_pct": "rolled over %", "pcr": "put/call", "max_pain": "max pain", "put_wall": "heaviest put strike",
                 "call_wall": "heaviest call strike", "atm_iv": "volatility %", "gamma_crore": "dealer gamma (cr per 1%)"}
INDICES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI")


def _read(repo: Any, queries: Mapping[str, tuple[str, tuple]]) -> dict[str, list[dict[str, Any]]]:
    """Each query's rows by column name, in one READ ONLY transaction after the repository's role and schema checks."""
    repo.ensure_schema()
    out = {}
    with repo.connect() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        for name, (sql, params) in queries.items():
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description]
            out[name] = [dict(zip(names, r)) for r in cur.fetchall()]
    return out


def read_rows(repo: Any, today: dt.date) -> list[dict[str, Any]]:
    """The last ten weeks of participant rows."""
    return _read(repo, {"rows": (SQL, (today - dt.timedelta(days=LOOKBACK_DAYS),))})["rows"]


def read_chain(repo: Any, today: dt.date) -> dict[str, list[dict[str, Any]]]:
    """{"chain": the newest day's figures per underlying, "auction": that day's closing auction, "iv": a year of at-the-money volatility, "cash": ten weeks of FII / DII cash flows}."""
    return _read(repo, {"chain": (CHAIN_SQL, ()), "auction": (AUCTION_SQL, ()), "iv": (IV_SQL, (today - dt.timedelta(days=IV_DAYS),)), "cash": (CASH_SQL, (today - dt.timedelta(days=LOOKBACK_DAYS),))})


def likely_range(spot: float | None, iv_pct: float | None, day: dt.date, expiry: str | None) -> tuple[float | None, float | None]:
    """(low, high) at the nearest option expiry that the options' own volatility allows for, one standard deviation each way: if the options are right, about two of three expiries end inside. The size of a move, not its direction."""
    if not spot or not iv_pct or not expiry or (days := (dt.date.fromisoformat(expiry) - day).days) <= 0:
        return None, None
    move = spot * iv_pct / 100.0 * math.sqrt(days / 365.0)
    return spot - move, spot + move


def with_auction(figures: Mapping[str, Any], entry: Iterable[float | None] | None) -> dict[str, Any]:
    """A stock's figures with the auction's move and the basis from the last NORMAL price: the file's own `basis_pct` measured the auction's move (seen 30 December 2026: 99 of 224 stocks beyond 1%). Without the auction's row both stay blank."""
    out = {k: v for k, v in figures.items() if k != "basis_pct"}
    _, last, close, *_ = entry or (None, None, None)
    if last and close:
        out["auction_pct"] = (close / last - 1.0) * 100.0
        if out.get("future") and abs(out["auction_pct"]) <= MOVED:
            out["basis_pct"] = (out["future"] / last - 1.0) * 100.0
    return out


def chain_table(stored: Mapping[str, Iterable[Mapping[str, Any]]]) -> tuple[pd.DataFrame, dt.date | None]:
    """(one row per underlying, indices first then by name; the day). `volatility rank` is the share of the stored earlier days with a lower volatility, blank under MIN_IV_DAYS of them. A figure the file could not give is blank."""
    rows = list(stored["chain"])
    if not rows:
        return pd.DataFrame(), None
    day = rows[0]["trade_date"]
    past: dict[str, list[float]] = {}
    for r in stored["iv"]:
        if r["trade_date"] < day and r["iv"] is not None:
            past.setdefault(r["symbol"], []).append(float(r["iv"]))
    auction = next((a["detail"] for a in stored.get("auction") or () if a["trade_date"] == day), {})
    out = []
    for r in rows:
        figures, earlier = dict(r["detail"] or {}), past.get(r["symbol"], [])
        if day >= AUCTION_FROM and r["symbol"] not in INDICES:
            figures = with_auction(figures, auction.get(r["symbol"]))
        if r.get("expiry_before") and r["expiry_before"] != figures.get("future_expiry"):          # the near contract went out that day: what moved to the next month is not new (seen 29 December 2026: 221 of 223 "build-ups")
            figures["buildup"] = None
        iv = figures.get("atm_iv")
        rank = sum(v < iv for v in earlier) / len(earlier) * 100.0 if iv is not None and len(earlier) >= MIN_IV_DAYS else None
        low, high = likely_range(figures.get("spot"), iv, day, figures.get("option_expiry"))
        out.append({"underlying": r["symbol"], **{label: figures.get(k) for k, label in CHAIN_COLUMNS.items()}, "volatility rank": rank, "likely low": low, "likely high": high, "until": figures.get("option_expiry")})
    order = {name: i for i, name in enumerate(INDICES)}
    return pd.DataFrame(sorted(out, key=lambda r: (order.get(r["underlying"], len(order)), r["underlying"]))), day


def cash_table(stored: Mapping[str, Iterable[Mapping[str, Any]]]) -> pd.DataFrame:
    """Net cash-market buying in crore, one column each for FII and DII, one row per stored day."""
    rows = [{"day": r["trade_date"], "who": r["symbol"], "net": float(r["value"])} for r in stored["cash"]]
    return pd.DataFrame(rows).pivot(index="day", columns="who", values="net")[["FII", "DII"]] if {r["who"] for r in rows} == {"FII", "DII"} else pd.DataFrame()


def net(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Rows day, who, instrument, long, short, net, long_share (% of that group's open contracts that are long). A pair missing either side is dropped, not read as zero."""
    held: dict[tuple, dict[str, float]] = {}
    for r in rows:
        key = str(r["key"])
        side = "long" if key.endswith("LONG") else "short" if key.endswith("SHORT") else None
        stem = key.removesuffix("LONG").removesuffix("SHORT")
        if side and stem in INSTRUMENTS and r["symbol"] in NAMES and r["value"] is not None:
            held.setdefault((r["trade_date"], r["symbol"], stem), {})[side] = float(r["value"])
    out = [{"day": day, "who": NAMES[who], "instrument": INSTRUMENTS[stem], "long": v["long"], "short": v["short"], "net": v["long"] - v["short"],
            "long_share": v["long"] / (v["long"] + v["short"]) * 100.0 if v["long"] + v["short"] > 0 else None}
           for (day, who, stem), v in held.items() if len(v) == 2]
    return pd.DataFrame(out, columns=["day", "who", "instrument", "long", "short", "net", "long_share"])


def latest(table: pd.DataFrame) -> tuple[pd.DataFrame, dt.date | None, dt.date | None]:
    """(net contracts on the newest day with the change since the stored day before it, that newest day, the earlier day)."""
    if table.empty:
        return pd.DataFrame(), None, None
    days = sorted(table["day"].unique())
    pivot = table.pivot(index=["instrument", "who"], columns="day", values="net")
    now = pivot[days[-1]]
    out = pd.DataFrame({"net_contracts": now, "change": now - pivot[days[-2]] if len(days) > 1 else float("nan")})
    order = [(i, w) for i in INSTRUMENTS.values() for w in NAMES.values() if (i, w) in out.index]
    return out.loc[order].reset_index(), days[-1], days[-2] if len(days) > 1 else None


def index_long_share(table: pd.DataFrame) -> pd.DataFrame:
    """Index futures: % of each group's open contracts that are long, one column per group, one row per stored day."""
    part = table[table["instrument"] == INSTRUMENTS["FUTUREINDEX"]]
    return part.pivot(index="day", columns="who", values="long_share")[[w for w in NAMES.values() if w in set(part["who"])]] if len(part) else pd.DataFrame()
